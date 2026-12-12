"""PlaywrightManager compartido con aislamiento entre carril PDF y carril Scraping."""

from __future__ import annotations

import asyncio
import logging
import random
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from app.core.exceptions import PDFGenerationError, ScraperError, URLFetchBlockedError
from app.core.paths import BROWSER_PROFILES_DIR, DEBUG_DIR, PROJECT_ROOT

logger = logging.getLogger(__name__)

_WINDOWS_UNSUPPORTED_FLAGS = frozenset({"--no-sandbox", "--disable-setuid-sandbox"})

_CLOUDFLARE_SIGNATURES = (
    "just a moment",
    "checking your browser",
    "cf-turnstile",
    "attention required! | cloudflare",
    "cloudflare ray id",
    "cf-browser-verification",
    "__cf_chl_",
    "verificación adicional requerida",
    "id de ray",
    "resolución de problemas de errores de cloudflare",
)

_CAPTCHA_SIGNATURES = (
    "verify you are human",
    "g-recaptcha",
    "hcaptcha",
    "captcha",
    "are you a robot",
    "verificación de seguridad",
    "no soy un robot",
)

_BLOCK_SIGNATURES = (
    *_CLOUDFLARE_SIGNATURES,
    *_CAPTCHA_SIGNATURES,
    "access denied",
)

_WINDOWS_CHROME_UAS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/132.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/133.0.0.0 Safari/537.36",
)

_WINDOWS_CHROME_UA = _WINDOWS_CHROME_UAS[0]

_STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['es-MX', 'es', 'en-US', 'en'] });
if (!window.chrome) {
    window.chrome = { runtime: {} };
}
"""


class PlaywrightManager:
    """Gestiona una instancia compartida de Playwright con carriles aislados PDF/Scraping."""

    def __init__(
        self,
        *,
        max_pdf_concurrency: int = 2,
        max_concurrent_portals: int = 2,
        nav_timeout_ms: int = 25000,
        selector_timeout_ms: int = 10000,
        jitter_range: tuple[float, float] = (1.5, 4.0),
        debug_dir: Path = DEBUG_DIR,
        browser_profiles_dir: Path = BROWSER_PROFILES_DIR,
        prefer_real_chrome: bool = True,
        indeed_cdp_url: str = "",
    ) -> None:
        self._playwright: Playwright | None = None
        self._pdf_browser: Browser | None = None
        self._scraper_browsers: dict[bool, Browser] = {}
        self._lock = asyncio.Lock()
        self._scraper_lock = asyncio.Lock()
        self._pdf_semaphore = asyncio.Semaphore(max_pdf_concurrency)
        self._global_scraper_semaphore = asyncio.Semaphore(max_concurrent_portals)
        self._portal_semaphores: dict[str, asyncio.Semaphore] = {}
        self._nav_timeout_ms = nav_timeout_ms
        self._selector_timeout_ms = selector_timeout_ms
        self._jitter_range = jitter_range
        self._debug_dir = debug_dir
        self._browser_profiles_dir = browser_profiles_dir
        self._prefer_real_chrome = prefer_real_chrome
        self._indeed_cdp_url = (indeed_cdp_url or "").strip().rstrip("/")

    @property
    def is_started(self) -> bool:
        return self._playwright is not None

    @property
    def nav_timeout_ms(self) -> int:
        return self._nav_timeout_ms

    @property
    def selector_timeout_ms(self) -> int:
        return self._selector_timeout_ms

    @property
    def debug_dir(self) -> Path:
        return self._debug_dir

    @property
    def browser_profiles_dir(self) -> Path:
        return self._browser_profiles_dir

    @property
    def jitter_enabled(self) -> bool:
        return self._jitter_range[1] > 0

    @property
    def indeed_cdp_url(self) -> str:
        return self._indeed_cdp_url

    @staticmethod
    def build_chromium_launch_args(
        extra_args: list[str] | tuple[str, ...] | None = None,
        *,
        platform: str | None = None,
    ) -> list[str]:
        """Construye args de lanzamiento de Chromium removiendo flags problemáticos en Windows."""
        active_platform = sys.platform if platform is None else platform
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if extra_args:
            for flag in extra_args:
                if flag not in args:
                    args.append(flag)
        if active_platform == "win32":
            return [flag for flag in args if flag not in _WINDOWS_UNSUPPORTED_FLAGS]
        return args

    def _get_portal_semaphore(self, portal: str) -> asyncio.Semaphore:
        sem = self._portal_semaphores.get(portal)
        if sem is None:
            sem = asyncio.Semaphore(1)
            self._portal_semaphores[portal] = sem
        return sem

    async def start(self) -> None:
        async with self._lock:
            if self._playwright is None:
                self._playwright = await async_playwright().start()

    async def stop(self) -> None:
        async with self._scraper_lock:
            for browser in list(self._scraper_browsers.values()):
                try:
                    await browser.close()
                except Exception:
                    pass
            self._scraper_browsers.clear()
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

    async def _ensure_scraper_browser(self, *, headless: bool = True) -> Browser:
        """Carril aislado para scraping (soporta headless=True y headless=False por ejecución)."""
        await self.start()
        async with self._scraper_lock:
            browser = self._scraper_browsers.get(headless)
            if browser is None or not browser.is_connected():
                assert self._playwright is not None
                browser = await self._playwright.chromium.launch(
                    headless=headless,
                    args=self.build_chromium_launch_args(),
                )
                self._scraper_browsers[headless] = browser
            return browser

    async def human_jitter(
        self,
        min_seconds: float | None = None,
        max_seconds: float | None = None,
    ) -> float:
        """Espera aleatoria anti-detección (1.5s-4.0s por defecto)."""
        low = self._jitter_range[0] if min_seconds is None else min_seconds
        high = self._jitter_range[1] if max_seconds is None else max_seconds
        if high <= 0:
            return 0.0
        delay = random.uniform(max(0.0, low), max(low, high))
        await asyncio.sleep(delay)
        return delay

    @staticmethod
    def build_anti_detection_context_kwargs() -> dict[str, Any]:
        """Genera parámetros anti-detección de Chrome Windows + es-MX + viewport aleatorio."""
        width = random.randint(1366, 1920)
        height = random.randint(768, 1080)
        return {
            "user_agent": random.choice(_WINDOWS_CHROME_UAS),
            "locale": "es-MX",
            "timezone_id": "America/Mexico_City",
            "viewport": {"width": width, "height": height},
            "extra_http_headers": {
                "Accept-Language": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        }

    async def _launch_persistent_portal_context(
        self,
        portal: str,
        *,
        headless: bool = True,
    ) -> BrowserContext:
        """Lanza contexto persistente en storage/browser_profiles/{portal} (Chrome real -> fallback Chromium)."""
        await self.start()
        assert self._playwright is not None

        safe_portal = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in portal.lower())
        profile_dir = self._browser_profiles_dir / safe_portal
        profile_dir.mkdir(parents=True, exist_ok=True)

        base_kwargs = self.build_anti_detection_context_kwargs()
        fallback_ua = base_kwargs.pop("user_agent")
        launch_args = self.build_chromium_launch_args()
        ignore_args = ["--enable-automation"]

        context: BrowserContext | None = None
        if self._prefer_real_chrome:
            try:
                # No sobrescribir user_agent con channel="chrome" para preservar UA + Sec-CH-UA nativos
                context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    channel="chrome",
                    headless=headless,
                    ignore_default_args=ignore_args,
                    args=launch_args,
                    **base_kwargs,
                )
                logger.info(
                    "[%s] Contexto persistente abierto con Chrome real (%s).",
                    portal,
                    profile_dir,
                )
            except Exception as exc:
                logger.info(
                    "[%s] Chrome real no disponible (%s); usando Chromium de Playwright con perfil persistente.",
                    portal,
                    exc,
                )

        if context is None:
            context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                ignore_default_args=ignore_args,
                args=launch_args,
                user_agent=fallback_ua,
                **base_kwargs,
            )

        await context.add_init_script(_STEALTH_INIT_SCRIPT)
        return context

    async def _connect_indeed_cdp(self, cdp_url: str) -> Browser:
        """Conecta a una instancia de Chrome existente vía CDP sin lanzar un navegador nuevo."""
        await self.start()
        assert self._playwright is not None
        try:
            browser = await self._playwright.chromium.connect_over_cdp(
                cdp_url,
                timeout=5000,
            )
            logger.info("[indeed] Conectado a Chrome en modo CDP en %s.", cdp_url)
            return browser
        except Exception:
            clean_msg = (
                f"No se detectó Chrome en modo CDP en {cdp_url}. "
                "Abre Chrome con el comando de PowerShell mostrado en pantalla, "
                "valida Indeed una vez y vuelve a intentar."
            )
            logger.warning("[indeed] %s", clean_msg)
            raise ScraperError(
                clean_msg,
                portal="indeed",
                target_url=cdp_url,
                error_type="http_error",
                screenshot_path=None,
                html_path=None,
            ) from None

    @asynccontextmanager
    async def scraper_page(
        self,
        portal: str,
        *,
        headless: bool = True,
        persistent_profile: bool | None = None,
    ) -> AsyncIterator[Page]:
        """Abre contexto y página aislados para un portal aplicando semáforos y anti-detección."""
        is_indeed = portal.lower() == "indeed"
        use_cdp = is_indeed and bool(self._indeed_cdp_url)
        use_persistent = (
            False
            if use_cdp
            else (is_indeed if persistent_profile is None else persistent_profile)
        )
        portal_sem = self._get_portal_semaphore(portal)
        async with self._global_scraper_semaphore:
            async with portal_sem:
                cdp_browser: Browser | None = None
                context: BrowserContext | None = None
                page: Page | None = None
                try:
                    if use_cdp:
                        cdp_browser = await self._connect_indeed_cdp(self._indeed_cdp_url)
                        if not cdp_browser.contexts:
                            raise ScraperError(
                                f"No se detectó un contexto activo en Chrome CDP ({self._indeed_cdp_url}). "
                                "Abre Chrome con el comando de PowerShell mostrado en pantalla, "
                                "valida Indeed una vez y vuelve a intentar.",
                                portal="indeed",
                                target_url=self._indeed_cdp_url,
                                error_type="http_error",
                            )
                        context = cdp_browser.contexts[0]
                        page = await context.new_page()
                    elif use_persistent:
                        context = await self._launch_persistent_portal_context(
                            portal,
                            headless=headless,
                        )
                        page = context.pages[0] if context.pages else await context.new_page()
                    else:
                        browser = await self._ensure_scraper_browser(headless=headless)
                        context = await browser.new_context(**self.build_anti_detection_context_kwargs())
                        await context.add_init_script(_STEALTH_INIT_SCRIPT)
                        page = await context.new_page()
                    page.set_default_navigation_timeout(self._nav_timeout_ms)
                    page.set_default_timeout(self._selector_timeout_ms)
                    yield page
                finally:
                    if use_cdp:
                        # CRÍTICO: cerrar únicamente la pestaña creada y desconectar CDP
                        # SIN llamar context.close() ni cerrar la ventana de Chrome del usuario.
                        if page is not None:
                            try:
                                await page.close()
                            except Exception:
                                pass
                        if cdp_browser is not None:
                            try:
                                await cdp_browser.close()
                            except Exception:
                                pass
                    else:
                        if not use_persistent and page is not None:
                            try:
                                await page.close()
                            except Exception:
                                pass
                        if context is not None:
                            try:
                                await context.close()
                            except Exception:
                                pass

    @staticmethod
    def classify_block(status_code: int, html: str, body_text: str = "") -> tuple[str, str] | None:
        """Detecta Cloudflare, CAPTCHA o HTTP de bloqueo devolviendo (error_type, reason)."""
        low_html = html.lower()
        low_text = body_text.lower()
        combined = f"{low_html}\n{low_text}"

        for sig in _CLOUDFLARE_SIGNATURES:
            if sig in combined:
                return "cloudflare", f"Desafío Cloudflare detectado ('{sig}')."

        for sig in _CAPTCHA_SIGNATURES:
            if sig in combined:
                return "captcha", f"Desafío CAPTCHA detectado ('{sig}')."

        if status_code >= 400:
            return "http_error", f"Respuesta HTTP {status_code} del portal."

        if "access denied" in combined and len(body_text.strip()) < 400:
            return "http_error", "Acceso denegado detectado en la página."

        return None

    async def capture_debug_evidence(
        self,
        page: Page | None,
        *,
        portal: str,
        html_fallback: str | None = None,
        debug_dir: Path | None = None,
    ) -> tuple[str | None, str | None]:
        """Guarda captura PNG y volcado HTML en storage/debug/{portal}_{timestamp}.{png,html}."""
        target_dir = debug_dir or self._debug_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        safe_portal = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in portal.lower())
        png_file = target_dir / f"{safe_portal}_{ts}.png"
        html_file = target_dir / f"{safe_portal}_{ts}.html"

        screenshot_rel: str | None = None
        html_rel: str | None = None

        if page is not None:
            try:
                await page.screenshot(path=str(png_file), full_page=True, timeout=10000)
                screenshot_rel = self._to_artifact_path(png_file)
            except Exception as exc:
                logger.warning("No se pudo guardar screenshot de depuración (%s): %s", portal, exc)

            try:
                html_dump = await page.content()
                html_file.write_text(html_dump, encoding="utf-8")
                html_rel = self._to_artifact_path(html_file)
            except Exception as exc:
                logger.warning("No se pudo guardar HTML de depuración (%s): %s", portal, exc)

        if html_rel is None and html_fallback is not None:
            try:
                html_file.write_text(html_fallback, encoding="utf-8")
                html_rel = self._to_artifact_path(html_file)
            except Exception as exc:
                logger.warning("No se pudo guardar HTML fallback (%s): %s", portal, exc)

        return screenshot_rel, html_rel

    @staticmethod
    def _to_artifact_path(file_path: Path) -> str:
        try:
            return file_path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError:
            return file_path.as_posix()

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
