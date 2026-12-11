"""Endpoints FastAPI de Fase 3 para corridas de búsqueda multi-portal."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies import get_run_job_search_uc, get_search_run_repo
from app.application.use_cases.run_job_search import RunJobSearchUseCase
from app.core.exceptions import NotFoundError
from app.domain.models.search import (
    SearchRunAcceptedResponse,
    SearchRunDetail,
    SearchRunListResponse,
    SearchRunRequest,
)
from app.infrastructure.database.search_repository import (
    SearchRunRepository,
    search_run_orm_to_detail,
    search_run_orm_to_summary,
)

router = APIRouter(prefix="/api/v1/search", tags=["Search"])


@router.post(
    "/runs",
    response_model=SearchRunAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_search_run(
    payload: SearchRunRequest,
    request: Request,
    uc: RunJobSearchUseCase = Depends(get_run_job_search_uc),
) -> SearchRunAcceptedResponse:
    # Commit del registro search_runs en status="queued" ANTES de disparar la tarea asíncrona
    accepted = await uc.create_queued_run(payload)

    task = asyncio.create_task(
        uc.execute_run(accepted.run_id, payload),
        name=f"search-run-{accepted.run_id}",
    )
    tasks: set[asyncio.Task[None]] = request.app.state.background_tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)

    return accepted


@router.get("/runs", response_model=SearchRunListResponse)
async def list_search_runs(
    limit: int = Query(default=20, ge=1, le=100),
    repo: SearchRunRepository = Depends(get_search_run_repo),
) -> SearchRunListResponse:
    rows = await repo.list_runs(limit=limit)
    return SearchRunListResponse(
        items=[search_run_orm_to_summary(row) for row in rows],
        total=len(rows),
    )


@router.get("/runs/{run_id}", response_model=SearchRunDetail)
async def get_search_run_detail(
    run_id: str,
    repo: SearchRunRepository = Depends(get_search_run_repo),
) -> SearchRunDetail:
    row = await repo.get_by_id(run_id)
    if row is None:
        raise NotFoundError(f"Corrida de búsqueda '{run_id}' no encontrada.")
    return search_run_orm_to_detail(row)
