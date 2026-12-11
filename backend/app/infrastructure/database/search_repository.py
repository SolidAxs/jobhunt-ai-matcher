"""Repositorios SQLite para corridas de búsqueda (search_runs) y evidencias (scrape_debug_artifacts)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.models.search import (
    DebugArtifactInfo,
    SearchRunDetail,
    SearchRunRequest,
    SearchRunStatus,
    SearchRunSummary,
)
from app.infrastructure.database.models import ScrapeDebugArtifactORM, SearchRunORM


def debug_artifact_orm_to_domain(orm: ScrapeDebugArtifactORM) -> DebugArtifactInfo:
    return DebugArtifactInfo(
        id=orm.id,
        search_run_id=orm.search_run_id,
        portal=orm.portal,
        target_url=orm.target_url,
        error_type=orm.error_type,  # type: ignore[arg-type]
        error_message=orm.error_message,
        screenshot_path=orm.screenshot_path,
        html_path=orm.html_path,
        created_at=orm.created_at,
    )


def search_run_orm_to_summary(orm: SearchRunORM) -> SearchRunSummary:
    return SearchRunSummary(
        id=orm.id,
        keywords=json.loads(orm.keywords_json),
        portals=json.loads(orm.portals_json),
        language_filter=orm.language_filter,  # type: ignore[arg-type]
        modalities_filter=json.loads(orm.modalities_filter_json),
        min_match_score=orm.min_match_score,
        headless=orm.headless,
        status=orm.status,  # type: ignore[arg-type]
        portal_status=json.loads(orm.portal_status_json),
        total_found=orm.total_found,
        total_new=orm.total_new,
        total_matched=orm.total_matched,
        started_at=orm.started_at,
        finished_at=orm.finished_at,
    )


def search_run_orm_to_detail(orm: SearchRunORM) -> SearchRunDetail:
    summary = search_run_orm_to_summary(orm)
    artifacts = [
        debug_artifact_orm_to_domain(a)
        for a in sorted(orm.debug_artifacts, key=lambda x: x.created_at, reverse=True)
    ]
    return SearchRunDetail(
        **summary.model_dump(),
        debug_artifacts=artifacts,
    )


class SearchRunRepository:
    """Persistencia de ciclo de vida y progreso de corridas multi-portal."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_run(self, request: SearchRunRequest) -> SearchRunORM:
        initial_portal_status: dict[str, dict[str, Any]] = {
            portal: {
                "status": "queued",
                "found": 0,
                "new": 0,
                "matched": 0,
                "error": None,
                "error_type": None,
            }
            for portal in request.portals
        }
        now = datetime.now(timezone.utc)
        orm = SearchRunORM(
            keywords_json=json.dumps(request.keywords, ensure_ascii=False),
            portals_json=json.dumps(request.portals, ensure_ascii=False),
            language_filter=request.language_filter,
            modalities_filter_json=json.dumps(request.modalities, ensure_ascii=False),
            min_match_score=request.min_match_score,
            headless=request.headless,
            status="queued",
            portal_status_json=json.dumps(initial_portal_status, ensure_ascii=False),
            total_found=0,
            total_new=0,
            total_matched=0,
            started_at=now,
            finished_at=None,
        )
        self.session.add(orm)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm

    async def get_by_id(self, run_id: str) -> SearchRunORM | None:
        stmt = (
            select(SearchRunORM)
            .options(selectinload(SearchRunORM.debug_artifacts))
            .where(SearchRunORM.id == run_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_runs(self, *, limit: int = 20) -> list[SearchRunORM]:
        stmt = (
            select(SearchRunORM)
            .order_by(desc(SearchRunORM.started_at))
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def update_status(
        self,
        run_id: str,
        *,
        status: SearchRunStatus,
        finished: bool = False,
    ) -> SearchRunORM | None:
        orm = await self.session.get(SearchRunORM, run_id)
        if orm is None:
            return None
        orm.status = status
        if finished:
            orm.finished_at = datetime.now(timezone.utc)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm

    async def update_portal_progress(
        self,
        run_id: str,
        *,
        portal: str,
        portal_update: dict[str, Any],
        delta_found: int = 0,
        delta_new: int = 0,
        delta_matched: int = 0,
    ) -> SearchRunORM | None:
        orm = await self.session.get(SearchRunORM, run_id)
        if orm is None:
            return None
        portal_status: dict[str, dict[str, Any]] = json.loads(orm.portal_status_json or "{}")
        current = portal_status.get(
            portal,
            {
                "status": "queued",
                "found": 0,
                "new": 0,
                "matched": 0,
                "error": None,
                "error_type": None,
            },
        )
        current.update(portal_update)
        portal_status[portal] = current
        orm.portal_status_json = json.dumps(portal_status, ensure_ascii=False)
        orm.total_found = max(0, orm.total_found + delta_found)
        orm.total_new = max(0, orm.total_new + delta_new)
        orm.total_matched = max(0, orm.total_matched + delta_matched)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm


class DebugArtifactRepository:
    """Persistencia y consulta de evidencias de depuración (scrape_debug_artifacts)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_artifact(
        self,
        *,
        search_run_id: str | None,
        portal: str,
        target_url: str,
        error_type: str,
        error_message: str,
        screenshot_path: str | None = None,
        html_path: str | None = None,
    ) -> ScrapeDebugArtifactORM:
        orm = ScrapeDebugArtifactORM(
            search_run_id=search_run_id,
            portal=portal,
            target_url=target_url,
            error_type=error_type,
            error_message=error_message,
            screenshot_path=screenshot_path,
            html_path=html_path,
            created_at=datetime.now(timezone.utc),
        )
        self.session.add(orm)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm

    async def get_by_id(self, artifact_id: str) -> ScrapeDebugArtifactORM | None:
        return await self.session.get(ScrapeDebugArtifactORM, artifact_id)

    async def list_artifacts(
        self,
        *,
        search_run_id: str | None = None,
        limit: int = 100,
    ) -> list[ScrapeDebugArtifactORM]:
        stmt = select(ScrapeDebugArtifactORM).order_by(desc(ScrapeDebugArtifactORM.created_at))
        if search_run_id:
            stmt = stmt.where(ScrapeDebugArtifactORM.search_run_id == search_run_id)
        stmt = stmt.limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())
