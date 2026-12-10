"""Endpoint de salud del sistema (/api/v1/health)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_app_settings,
    get_db_session,
    get_playwright_manager,
)
from app.core.config import Settings
from app.infrastructure.pdf.font_loader import check_fonts_ready
from app.infrastructure.playwright_manager import PlaywrightManager

router = APIRouter(prefix="/api/v1", tags=["Health"])


@router.get("/health")
async def health_check(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    playwright_manager: PlaywrightManager = Depends(get_playwright_manager),
) -> dict:
    db_ok = False
    try:
        await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    fonts_ready = check_fonts_ready()
    return {
        "status": "ok" if (db_ok and fonts_ready) else "degraded",
        "db_ok": db_ok,
        "fonts_ready": fonts_ready,
        "default_llm_provider": settings.default_llm_provider,
        "playwright_ready": playwright_manager.is_started,
    }
