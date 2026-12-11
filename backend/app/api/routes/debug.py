"""Endpoints FastAPI de Fase 3 para consultar evidencias de depuración en storage/debug."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_debug_artifact_repo
from app.domain.models.search import DebugArtifactListResponse
from app.infrastructure.database.search_repository import (
    DebugArtifactRepository,
    debug_artifact_orm_to_domain,
)

router = APIRouter(prefix="/api/v1/debug", tags=["Debug"])


@router.get("/artifacts", response_model=DebugArtifactListResponse)
async def list_debug_artifacts(
    search_run_id: str | None = Query(default=None),
    repo: DebugArtifactRepository = Depends(get_debug_artifact_repo),
) -> DebugArtifactListResponse:
    rows = await repo.list_artifacts(search_run_id=search_run_id)
    return DebugArtifactListResponse(
        items=[debug_artifact_orm_to_domain(row) for row in rows],
        total=len(rows),
    )
