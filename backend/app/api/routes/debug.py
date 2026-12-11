"""Endpoints FastAPI de Fase 3 para consultar evidencias de depuración en storage/debug."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse

from app.api.dependencies import get_debug_artifact_repo
from app.core.exceptions import NotFoundError
from app.core.paths import PROJECT_ROOT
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


@router.get("/artifacts/{artifact_id}/screenshot")
async def get_debug_artifact_screenshot(
    artifact_id: str,
    request: Request,
    repo: DebugArtifactRepository = Depends(get_debug_artifact_repo),
) -> FileResponse:
    artifact = await repo.get_by_id(artifact_id)
    if artifact is None or not artifact.screenshot_path:
        raise NotFoundError(f"Captura de depuración no encontrada para el artefacto '{artifact_id}'.")

    raw_path = Path(artifact.screenshot_path)
    if not raw_path.is_absolute():
        raw_path = PROJECT_ROOT / raw_path

    allowed_debug_dir = Path(request.app.state.debug_dir).resolve()
    resolved_path = raw_path.resolve()

    try:
        resolved_path.relative_to(allowed_debug_dir)
    except ValueError as exc:
        raise NotFoundError("La captura solicitada se encuentra fuera del directorio de depuración.") from exc

    if not resolved_path.is_file():
        raise NotFoundError(f"El archivo de captura '{resolved_path.name}' ya no existe en disco.")

    return FileResponse(
        path=str(resolved_path),
        media_type="image/png",
        filename=resolved_path.name,
    )
