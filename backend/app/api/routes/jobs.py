"""Endpoints de vacantes: fallback manual, listado filtrado, detalle, rematch y seguimiento."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.dependencies import (
    get_analyze_manual_uc,
    get_job_repo,
    get_match_job_uc,
)
from app.application.use_cases.analyze_manual_job import AnalyzeManualJobUseCase
from app.application.use_cases.match_job import MatchJobUseCase
from app.core.exceptions import NotFoundError
from app.domain.models.job import (
    JobListResponse,
    JobOfferDetail,
    JobOfferListItem,
    ManualJobRequest,
    TrackingStatusUpdate,
)
from app.domain.models.match import JobMatchDetail, RematchRequest
from app.infrastructure.database.repositories import (
    JobRepository,
    job_orm_to_detail,
    job_orm_to_list_item,
)

router = APIRouter(prefix="/api/v1/jobs", tags=["Jobs"])


@router.post("/manual", response_model=JobOfferDetail, status_code=status.HTTP_201_CREATED)
async def create_manual_job(
    payload: ManualJobRequest,
    uc: AnalyzeManualJobUseCase = Depends(get_analyze_manual_uc),
) -> JobOfferDetail:
    return await uc.execute(payload)


@router.get("", response_model=JobListResponse)
async def list_jobs(
    min_score: int | None = Query(default=None, ge=0, le=100),
    modality: str | None = Query(default=None),
    language: str | None = Query(default=None),
    portal: str | None = Query(default=None),
    tracking_status: str | None = Query(default=None),
    search_run_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    sort_by: str = Query(default="match_score"),
    repo: JobRepository = Depends(get_job_repo),
) -> JobListResponse:
    rows, total = await repo.list_jobs(
        min_score=min_score,
        modality=modality,
        language=language,
        portal=portal,
        tracking_status=tracking_status,
        search_run_id=search_run_id,
        q=q,
        sort_by=sort_by,
    )
    return JobListResponse(
        items=[job_orm_to_list_item(r) for r in rows],
        total=total,
    )


@router.get("/{job_id}", response_model=JobOfferDetail)
async def get_job_detail(
    job_id: str,
    repo: JobRepository = Depends(get_job_repo),
) -> JobOfferDetail:
    job = await repo.get_by_id(job_id)
    if job is None:
        raise NotFoundError(f"Vacante '{job_id}' no encontrada.")
    return job_orm_to_detail(job)


@router.post("/{job_id}/rematch", response_model=JobMatchDetail)
async def rematch_job(
    job_id: str,
    payload: RematchRequest,
    uc: MatchJobUseCase = Depends(get_match_job_uc),
) -> JobMatchDetail:
    return await uc.rematch_by_id(
        job_id,
        min_match_score=payload.min_match_score,
        llm_provider=payload.llm_provider,
        llm_model=payload.llm_model,
    )


@router.patch("/{job_id}/status", response_model=JobOfferListItem)
async def update_job_status(
    job_id: str,
    payload: TrackingStatusUpdate,
    repo: JobRepository = Depends(get_job_repo),
) -> JobOfferListItem:
    updated = await repo.update_tracking_status(
        job_id,
        tracking_status=payload.tracking_status,
        user_notes=payload.user_notes,
    )
    return job_orm_to_list_item(updated)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: str,
    repo: JobRepository = Depends(get_job_repo),
) -> Response:
    await repo.delete_job(job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
