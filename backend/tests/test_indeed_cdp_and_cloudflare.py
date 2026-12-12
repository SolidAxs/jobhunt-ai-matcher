"""Tests unitarios de soporte Chrome CDP para Indeed, flags de Windows y detección Cloudflare ES."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api.main import create_app
from app.core.config import Settings
from app.core.exceptions import ScraperError
from app.domain.models.search import SearchRunRequest
from app.infrastructure.playwright_manager import PlaywrightManager
from app.infrastructure.scrapers.indeed_scraper import IndeedScraper


# ---------------------------------------------------------------------------
# 1. Endpoint GET /api/v1/search/indeed-cdp/status (no configurado, conectado, desconectado)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_indeed_cdp_status_not_configured(
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    db_file = tmp_path / "cdp_unconfigured.db"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        INDEED_CDP_URL="",
    )
    app = create_app(
        settings=settings,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/search/indeed-cdp/status")

    assert resp.status_code == 200
    assert resp.json() == {
        "configured": False,
        "connected": False,
        "cdp_url": None,
        "browser": None,
    }


@pytest.mark.asyncio
async def test_indeed_cdp_status_connected_and_disconnected(
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "cdp_status.db"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        INDEED_CDP_URL="http://127.0.0.1:9222/",
    )
    assert settings.INDEED_CDP_URL == "http://127.0.0.1:9222"

    app = create_app(
        settings=settings,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        start_playwright_on_startup=False,
    )

    # Caso A: Chrome CDP responde 200 en /json/version
    real_async_client = httpx.AsyncClient
    captured_timeouts: list[float | None] = []

    class _FakeConnectedAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            captured_timeouts.append(kwargs.get("timeout"))

        async def __aenter__(self) -> "_FakeConnectedAsyncClient":
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def get(self, url: str) -> httpx.Response:
            assert url == "http://127.0.0.1:9222/json/version"
            return httpx.Response(
                200,
                json={"Browser": "Chrome/134.0.6998.89", "Protocol-Version": "1.3"},
            )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with real_async_client(transport=transport, base_url="http://testserver") as client:
            monkeypatch.setattr("app.api.routes.search.httpx.AsyncClient", _FakeConnectedAsyncClient)
            resp_ok = await client.get("/api/v1/search/indeed-cdp/status")

            assert resp_ok.status_code == 200
            assert captured_timeouts == [1.5]
            assert resp_ok.json() == {
                "configured": True,
                "connected": True,
                "cdp_url": "http://127.0.0.1:9222",
                "browser": "Chrome/134.0.6998.89",
            }

            # Caso B: Chrome CDP no responde (ConnectError / ECONNREFUSED)
            class _FakeDisconnectedAsyncClient:
                def __init__(self, *args, **kwargs) -> None:
                    pass

                async def __aenter__(self) -> "_FakeDisconnectedAsyncClient":
                    return self

                async def __aexit__(self, exc_type, exc, tb) -> None:
                    return None

                async def get(self, url: str) -> httpx.Response:
                    raise httpx.ConnectError("Connection refused")

            monkeypatch.setattr("app.api.routes.search.httpx.AsyncClient", _FakeDisconnectedAsyncClient)

            resp_down = await client.get("/api/v1/search/indeed-cdp/status")
            assert resp_down.status_code == 200
            assert resp_down.json() == {
                "configured": True,
                "connected": False,
                "cdp_url": "http://127.0.0.1:9222",
                "browser": None,
            }


# ---------------------------------------------------------------------------
# 2. Error descriptivo cuando CDP no responde y cierre seguro sin context.close()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_playwright_manager_indeed_cdp_connection_refused_descriptive_error(
    tmp_path: Path,
) -> None:
    pw = PlaywrightManager(
        nav_timeout_ms=5000,
        selector_timeout_ms=1000,
        jitter_range=(0.0, 0.0),
        debug_dir=tmp_path / "debug_cdp_err",
        indeed_cdp_url="http://127.0.0.1:9222",
    )

    fake_chromium = SimpleNamespace(
        connect_over_cdp=AsyncMock(side_effect=RuntimeError("connect ECONNREFUSED 127.0.0.1:9222"))
    )
    pw._playwright = SimpleNamespace(chromium=fake_chromium)  # type: ignore[assignment]

    with pytest.raises(ScraperError) as exc_info:
        async with pw.scraper_page("indeed", headless=False):
            pass

    err = exc_info.value
    assert err.portal == "indeed"
    assert err.error_type == "http_error"
    assert err.target_url == "http://127.0.0.1:9222"
    assert str(err) == (
        "No se detectó Chrome en modo CDP en http://127.0.0.1:9222. "
        "Abre Chrome con el comando de PowerShell mostrado en pantalla, "
        "valida Indeed una vez y vuelve a intentar."
    )
    assert err.__cause__ is None


@pytest.mark.asyncio
async def test_playwright_manager_indeed_cdp_reuses_default_context_and_never_closes_context(
    tmp_path: Path,
) -> None:
    pw = PlaywrightManager(
        nav_timeout_ms=12000,
        selector_timeout_ms=3000,
        jitter_range=(0.0, 0.0),
        debug_dir=tmp_path / "debug_cdp_ok",
        indeed_cdp_url="http://127.0.0.1:9222",
    )

    fake_page = SimpleNamespace(
        set_default_navigation_timeout=lambda ms: None,
        set_default_timeout=lambda ms: None,
        close=AsyncMock(),
    )
    fake_context = SimpleNamespace(
        new_page=AsyncMock(return_value=fake_page),
        close=AsyncMock(),
    )
    fake_browser = SimpleNamespace(
        contexts=[fake_context],
        close=AsyncMock(),
    )
    fake_chromium = SimpleNamespace(
        connect_over_cdp=AsyncMock(return_value=fake_browser),
    )
    pw._playwright = SimpleNamespace(chromium=fake_chromium)  # type: ignore[assignment]

    async with pw.scraper_page("indeed", headless=False) as page:
        assert page is fake_page

    fake_chromium.connect_over_cdp.assert_awaited_once_with("http://127.0.0.1:9222", timeout=5000)
    fake_context.new_page.assert_awaited_once()
    fake_page.close.assert_awaited_once()
    fake_browser.close.assert_awaited_once()
    # CRÍTICO: jamás llamar context.close() en CDP para no cerrar la ventana del usuario
    fake_context.close.assert_not_awaited()


def test_windows_launch_args_strip_sandbox_flags() -> None:
    win_args = PlaywrightManager.build_chromium_launch_args(
        ["--no-sandbox", "--disable-setuid-sandbox", "--mute-audio"],
        platform="win32",
    )
    assert "--no-sandbox" not in win_args
    assert "--disable-setuid-sandbox" not in win_args
    assert "--disable-blink-features=AutomationControlled" in win_args
    assert "--mute-audio" in win_args

    linux_args = PlaywrightManager.build_chromium_launch_args(
        ["--no-sandbox", "--disable-setuid-sandbox"],
        platform="linux",
    )
    assert "--no-sandbox" in linux_args
    assert "--disable-setuid-sandbox" in linux_args


# ---------------------------------------------------------------------------
# 3. Detector de Cloudflare reforzado con señales de bloqueo duro en español
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spanish_signal",
    [
        "Verificación adicional requerida",
        "ID de Ray: 9012abcd3456ef78",
        "Resolución de problemas de errores de Cloudflare",
    ],
)
def test_cloudflare_spanish_hard_block_signals_classified_immediately(spanish_signal: str) -> None:
    html = f"<!doctype html><html lang='es'><body><h1>{spanish_signal}</h1></body></html>"
    block = PlaywrightManager.classify_block(200, html, spanish_signal)
    assert block is not None
    assert block[0] == "cloudflare"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "spanish_signal",
    [
        "Verificación adicional requerida",
        "ID de Ray: 88aabbcc11223344",
        "Resolución de problemas de errores de Cloudflare",
    ],
)
async def test_indeed_scraper_marks_spanish_hard_block_immediately_without_waiting(
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
    spanish_signal: str,
) -> None:
    html_file = tmp_path / "indeed_cf_es.html"
    html_file.write_text(
        f"<!doctype html><html lang='es'><body><main><h1>{spanish_signal}</h1></main></body></html>",
        encoding="utf-8",
    )

    pw = PlaywrightManager(
        nav_timeout_ms=10000,
        selector_timeout_ms=2000,
        jitter_range=(0.0, 0.0),
        debug_dir=tmp_path / "debug_cf_es",
        browser_profiles_dir=tmp_path / "profiles_cf_es",
        prefer_real_chrome=False,
    )
    pw._playwright = playwright_manager._playwright  # reutilizar sesión de Playwright ya iniciada

    class _LocalSpanishCFIndeed(IndeedScraper):
        def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
            return html_file.as_uri()

    # Incluso con cf_wait_timeout_s=30.0 y headless=False, un bloqueo duro en español falla DE INMEDIATO
    scraper = _LocalSpanishCFIndeed(
        pw,
        cf_wait_timeout_s=30.0,
        cf_poll_interval_s=0.5,
        cf_stabilize_delay_s=0.1,
    )
    req = SearchRunRequest(
        keywords=[".NET"],
        portals=["indeed"],
        modalities=["remoto"],
        headless=True,
    )

    # 1. Con headless=True (flujo search completo)
    with pytest.raises(ScraperError) as exc_info:
        await scraper.search(req)

    err = exc_info.value
    assert err.portal == "indeed"
    assert err.error_type == "cloudflare"
    assert err.screenshot_path is not None and Path(err.screenshot_path).exists()
    assert err.html_path is not None and Path(err.html_path).exists()

    # 2. Con headless=False en _navigate_and_validate -> NO entra en espera de 30s; aborta de inmediato
    async with playwright_manager.scraper_page("test_cf_es", headless=True) as page:
        with pytest.raises(ScraperError) as exc_headful:
            await scraper._navigate_and_validate(page, html_file.as_uri(), headless=False)
        assert exc_headful.value.error_type == "cloudflare"
