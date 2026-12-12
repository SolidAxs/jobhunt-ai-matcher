"""Punto de entrada FastAPI con lifespan (SQLite Async + PlaywrightManager) y handlers globales."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import config as config_routes
from app.api.routes import debug as debug_routes
from app.api.routes import documents as documents_routes
from app.api.routes import health as health_routes
from app.api.routes import jobs as jobs_routes
from app.api.routes import llm as llm_routes
from app.api.routes import search as search_routes
from app.core.config import Settings, get_settings
from app.core.exceptions import (
    ConfigValidationError,
    LLMGenerationError,
    LLMProviderNotConfiguredError,
    LLMRateLimitError,
    NotFoundError,
    PDFGenerationError,
    URLFetchBlockedError,
)
from app.core.logging import configure_logging
from app.core.paths import DEBUG_DIR, OUTPUTS_DIR, ensure_storage_dirs
from app.domain.ports.job_scraper import BaseJobScraper
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.database.session import DatabaseManager
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.pdf.harvard_generator import HarvardPDFGenerator
from app.infrastructure.playwright_manager import PlaywrightManager
from app.infrastructure.scrapers import build_default_scraper_registry


def create_app(
    *,
    settings: Settings | None = None,
    config_repo: ConfigRepository | None = None,
    llm_router: LLMRouter | None = None,
    outputs_root: Path | None = None,
    debug_dir: Path | None = None,
    playwright_manager: PlaywrightManager | None = None,
    scraper_registry: dict[str, BaseJobScraper] | None = None,
    start_playwright_on_startup: bool = True,
) -> FastAPI:
    configure_logging()
    ensure_storage_dirs()

    app_settings = settings or get_settings()
    db_manager = DatabaseManager(app_settings.database_url)
    cfg_repo = config_repo or ConfigRepository()
    router_llm = llm_router or LLMRouter(app_settings)
    pw_manager = playwright_manager or PlaywrightManager(
        nav_timeout_ms=app_settings.scraper_nav_timeout_ms,
        debug_dir=debug_dir or DEBUG_DIR,
        indeed_cdp_url=app_settings.INDEED_CDP_URL,
    )
    pdf_gen = HarvardPDFGenerator(pw_manager)
    scrapers = (
        scraper_registry
        if scraper_registry is not None
        else build_default_scraper_registry(pw_manager)
    )
    background_tasks: set[asyncio.Task[None]] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await db_manager.init_db()
        if start_playwright_on_startup:
            await pw_manager.start()
        try:
            yield
        finally:
            if background_tasks:
                for task in list(background_tasks):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*list(background_tasks), return_exceptions=True)
                background_tasks.clear()
            if playwright_manager is None:
                await pw_manager.stop()
            await db_manager.close()

    app = FastAPI(
        title="JobHunt AI Matcher & ATS Generator",
        version="0.3.0",
        description="Backend local Windows para scraping modular, matching de vacantes y generación bilingüe de PDFs Harvard ATS.",
        lifespan=lifespan,
    )

    app.state.settings = app_settings
    app.state.db_manager = db_manager
    app.state.config_repo = cfg_repo
    app.state.llm_router = router_llm
    app.state.playwright_manager = pw_manager
    app.state.pdf_generator = pdf_gen
    app.state.outputs_root = outputs_root or OUTPUTS_DIR
    app.state.debug_dir = debug_dir or DEBUG_DIR
    app.state.scraper_registry = scrapers
    app.state.background_tasks = background_tasks

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Exception handlers globales
    @app.exception_handler(NotFoundError)
    async def _not_found(_req: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ConfigValidationError)
    async def _config_err(_req: Request, exc: ConfigValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(URLFetchBlockedError)
    async def _url_blocked(_req: Request, exc: URLFetchBlockedError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(LLMProviderNotConfiguredError)
    async def _llm_unconfigured(_req: Request, exc: LLMProviderNotConfiguredError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(LLMRateLimitError)
    async def _llm_rate_limit(_req: Request, exc: LLMRateLimitError) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.exception_handler(LLMGenerationError)
    async def _llm_gen_err(_req: Request, exc: LLMGenerationError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(PDFGenerationError)
    async def _pdf_err(_req: Request, exc: PDFGenerationError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    app.include_router(health_routes.router)
    app.include_router(llm_routes.router)
    app.include_router(config_routes.router)
    app.include_router(jobs_routes.router)
    app.include_router(documents_routes.router)
    app.include_router(search_routes.router)
    app.include_router(debug_routes.router)

    return app


app = create_app()
