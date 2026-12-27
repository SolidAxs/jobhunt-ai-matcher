"""Caso de uso de Fallback Manual (pegar texto o URL -> persistencia -> matching con IA)."""

from __future__ import annotations

import logging

from app.application.use_cases.match_job import MatchJobUseCase
from app.domain.models.job import JobOfferDetail, ManualJobRequest, ScrapedJob
from app.infrastructure.database.repositories import JobRepository, job_orm_to_detail
from app.infrastructure.playwright_manager import PlaywrightManager

logger = logging.getLogger(__name__)

_BOILERPLATE_HEADINGS = frozenset(
    {
        "acerca del empleo",
        "about the job",
        "descripción del empleo",
        "descripcion del empleo",
        "descripción completa del empleo",
        "descripcion completa del empleo",
        "job description",
        "detalles del empleo",
        "job details",
        "sobre el puesto",
        "sobre el rol",
        "about the role",
    }
)


def _infer_title_from_text(raw_text: str) -> str:
    fallback_line: str | None = None
    for line in raw_text.splitlines():
        cleaned = line.strip(" -•*#:\t")
        if not (4 <= len(cleaned) <= 120):
            continue
        if fallback_line is None:
            fallback_line = cleaned
        if cleaned.lower() in _BOILERPLATE_HEADINGS:
            continue
        return cleaned
    return fallback_line or "Vacante Manual"


class AnalyzeManualJobUseCase:
    def __init__(
        self,
        *,
        job_repo: JobRepository,
        match_use_case: MatchJobUseCase,
        playwright_manager: PlaywrightManager,
    ) -> None:
        self._job_repo = job_repo
        self._match_use_case = match_use_case
        self._playwright = playwright_manager

    async def execute(self, request: ManualJobRequest) -> JobOfferDetail:
        if request.mode == "url":
            assert request.url is not None
            extracted = await self._playwright.fetch_manual_url_text(request.url)
            description = (request.raw_text or "").strip() or extracted["text"]
            title = (request.title or "").strip() or extracted["title"] or _infer_title_from_text(description)
            final_url = extracted.get("final_url") or request.url
            source_mode = "manual_url"
        else:
            assert request.raw_text is not None
            description = request.raw_text.strip()
            title = (request.title or "").strip() or _infer_title_from_text(description)
            final_url = request.url.strip() if request.url and request.url.strip() else None
            source_mode = "manual_text"

        company = (request.company or "").strip() or "Confidencial"

        scraped = ScrapedJob(
            portal="manual",
            source_mode=source_mode,  # type: ignore[arg-type]
            url=final_url,
            title=title,
            company=company,
            salary_raw=request.salary.strip() if request.salary else None,
            location_raw=request.location.strip() if request.location else None,
            description_full=description,
        )

        job_orm, is_new = await self._job_repo.upsert_job(scraped)
        received_preview = " ".join(description.split())[:80]
        saved_preview = " ".join(job_orm.description_full.split())[:80]
        logger.info(
            "ManualJobUpsert: created_vs_reused=%s job_id=%s title=%r description_length=%d "
            "received_preview_80=%r saved_preview_80=%r",
            "created" if is_new else "reused",
            job_orm.id,
            job_orm.title,
            len(job_orm.description_full),
            received_preview,
            saved_preview,
        )
        await self._match_use_case.evaluate_job(
            job_orm,
            min_match_score=request.min_match_score,
            llm_provider=request.llm_provider,
            llm_model=request.llm_model,
        )
        reloaded = await self._job_repo.get_by_id(job_orm.id)
        assert reloaded is not None
        return job_orm_to_detail(reloaded)
