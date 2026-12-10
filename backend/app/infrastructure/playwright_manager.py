"""PlaywrightManager compartido con aislamiento entre carril PDF y carril Scraping."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright

from app.core.exceptions import PDFGenerationError, URLFetchBlockedError
from app.core.paths import DEBUG_DIR

logger = logging.getLogger(__name__)

_BLOCK_SIGNATURES = (
    "just a moment",
    "verify you are human",
    "checking your browser",
    "cf-turnstile",
    "attention required! | cloudflare",
    "access denied",
    "g-recaptcha",
    "hcaptcha",
)

_WINDOWS_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class PlaywrightManager:
    """Gestiona una instancia compartida de Playwright con carriles aislados PDF/Scraping."""

    def __init__(self, *, max_pdf_concurrency: int = 2, nav_timeout_ms: int = 25000) -> None:
        self._playwright: Playwright | None = None
        self._pdf_browser: Browser | None = None
        self._lock = asyncio.Lock()
        self._pdf_semaphore = asyncio.Semaphore(max_pdf_concurrency)
        self._nav_timeout_ms = nav_timeout_ms

    @property
    def is_started(self) -> bool:
        return self._playwright is not None

    async def start(self) -> None:
        async with self._lock:
            if self._playwright is None:
                self._playwright = await async_playwright().start()

    async def stop(self) -> None:
        async with self._lock:
            if self._pdf_browser is not None:
                try:
                    await self._pdf_browser.close()
                except Exception:
                    pass
                self._pdf_browser = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None

    async def _ensure_pdf_browser(self) -> Browser:
        await self.start()
        async with self._lock:
            if self._pdf_browser is None or not self._pdf_browser.is_connected():
                assert self._playwright is not None
                self._pdf_browser = await self._playwright.chromium.launch(headless=True)
            return self._pdf_browser

    async def render_html_to_pdf(self, html_content: str) -> bytes:
        """Renderiza HTML/CSS semántico a bytes PDF esperando document.fonts.ready."""
        async with self._pdf_semaphore:
            last_error: Exception | None = None
            for attempt in range(2):
                context = None
                page = None
                try:
                    browser = await self._ensure_pdf_browser()
                    context = await browser.new_context(
                        viewport={"width": 1024, "height": 1320},
                        device_scale_factor=1,
                    )
                    page = await context.new_page()
                    await page.set_content(html_content, wait_until="load")
                    loaded_count = await page.evaluate(
                        """async () => {
                            await document.fonts.ready;
                            let loaded = 0;
                            for (const f of document.fonts) {
                                if (f.status === 'loaded') loaded++;
                            }
                            return loaded;
                        }"""
                    )
                    if loaded_count == 0:
                        logger.warning("Playwright reportó 0 fuentes cargadas en document.fonts.")
                    pdf_bytes = await page.pdf(
                        format="Letter",
                        print_background=True,
                        prefer_css_page_size=True,
                    )
                    return pdf_bytes
                except Exception as exc:
                    last_error = exc
                    logger.warning("Error renderizando PDF (intento %d): %s", attempt + 1, exc)
                    # Reiniciar pdf_browser en el primer fallo por si el proceso Chromium cayó
                    async with self._lock:
                        if self._pdf_browser is not None:
                            try:
                                await self._pdf_browser.close()
                            except Exception:
                                pass
                            self._pdf_browser = None
                finally:
                    if page is not None:
                        try:
                            await page.close()
                        except Exception:
                            pass
                    if context is not None:
                        try:
                            await context.close()
                        except Exception:
                            pass
            raise PDFGenerationError(f"No se pudo renderizar PDF con Playwright: {last_error}") from last_error

    async def fetch_manual_url_text(
        self,
        url: str,
        *,
        headless: bool = True,
    ) -> dict[str, Any]:
        """Extrae título y texto visible de una URL manual; guarda evidencia en storage/debug si bloquea."""
        await self.start()
        assert self._playwright is not None
        browser = await self._playwright.chromium.launch(headless=headless)
        context = None
        page = None
        try:
            context = await browser.new_context(
                user_agent=_WINDOWS_CHROME_UA,
                locale="es-MX",
                timezone_id="America/Mexico_City",
                viewport={"width": 1366, "height": 768},
            )
            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
            )
            page = await context.new_page()
            response = await page.goto(url, wait_until="domcontentloaded", timeout=self._nav_timeout_ms)
            await page.wait_for_timeout(1500)

            page_title = (await page.title() or "").strip()
            body_text = (await page.evaluate("() => document.body ? document.body.innerText : ''") or "").strip()
            html_dump = await page.content()

            low_html = html_dump.lower()
            status_code = response.status if response else 0
            blocked = (
                status_code in (403, 429, 503)
                or any(sig in low_html for sig in _BLOCK_SIGNATURES)
                or len(body_text) < 120
            )
            if blocked:
                ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                png_path = DEBUG_DIR / f"manual_url_{ts}.png"
                html_path = DEBUG_DIR / f"manual_url_{ts}.html"
                await page.screenshot(path=str(png_path), full_page=True)
                html_path.write_text(html_dump, encoding="utf-8")
                raise URLFetchBlockedError(
                    f"La URL '{url}' presentó bloqueo anti-bot o contenido insuficiente (HTTP {status_code}). "
                    f"Evidencia guardada en {png_path.name}. Pega el texto de la vacante en modo manual."
                )

            return {
                "title": page_title,
                "text": body_text,
                "final_url": page.url,
            }
        except URLFetchBlockedError:
            raise
        except Exception as exc:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            if page is not None:
                try:
                    await page.screenshot(path=str(DEBUG_DIR / f"manual_url_err_{ts}.png"), full_page=True)
                    (DEBUG_DIR / f"manual_url_err_{ts}.html").write_text(
                        await page.content(), encoding="utf-8"
                    )
                except Exception:
                    pass
            raise URLFetchBlockedError(
                f"Error al extraer la URL '{url}': {exc}. Pega la descripción en modo texto manual."
            ) from exc
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            try:
                await browser.close()
            except Exception:
                pass
