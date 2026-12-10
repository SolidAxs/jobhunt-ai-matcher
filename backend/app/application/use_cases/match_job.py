"""Caso de uso de Matching de vacantes contra base_cv.yaml (sin PII + VeracityGuard)."""

from __future__ import annotations

from app.core.config import LLMProviderType
from app.core.exceptions import NotFoundError
from app.domain.models.match import JobMatchDetail, JobMatchLLMOutput
from app.domain.services.modality_detector import ModalityDetector
from app.domain.services.pii_sanitizer import PIISanitizer
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.models import JobOfferORM
from app.infrastructure.database.repositories import (
    ConfigRepository,
    JobRepository,
    _match_orm_to_domain,
)
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.llm.prompts import build_match_prompts


class MatchJobUseCase:
    def __init__(
        self,
        *,
        job_repo: JobRepository,
        config_repo: ConfigRepository,
        llm_router: LLMRouter,
    ) -> None:
        self._job_repo = job_repo
        self._config_repo = config_repo
        self._llm_router = llm_router

    async def evaluate_job(
        self,
        job: JobOfferORM,
        *,
        min_match_score: int = 70,
        llm_provider: LLMProviderType | None = None,
        llm_model: str | None = None,
    ) -> JobMatchDetail:
        cv, _raw_yaml, cv_hash = self._config_repo.load_cv()
        heuristics = ModalityDetector.analyze(job.description_full)

        system_prompt, user_prompt = build_match_prompts(
            cv=cv,
            job_title=job.title,
            company=job.company,
            location_raw=job.location_raw,
            description_full=job.description_full,
            heuristics=heuristics,
            min_match_score=min_match_score,
        )

        # Defensa en profundidad: jamás enviar PII al LLM
        leaks = PIISanitizer.find_pii_leaks(system_prompt + "\n" + user_prompt, cv)
        if leaks:
            raise RuntimeError(f"PIISanitizer detectó fuga inesperada antes de llamar al LLM: {leaks}")

        llm_result = await self._llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=JobMatchLLMOutput,
            provider_override=llm_provider,
            model_override=llm_model,
            temperature=0.1,
        )

        # Veracidad estricta sobre skills coincidentes
        guard = VeracityGuard(cv.hard_constraints)
        cleaned_output = llm_result.data.model_copy(deep=True)
        cleaned_output.skills_coincidentes = guard.filter_keywords(cleaned_output.skills_coincidentes)

        # Garantizar consistencia del umbral encaja
        if cleaned_output.match_score < min_match_score:
            cleaned_output.encaja = False

        match_orm = await self._job_repo.upsert_match(
            job_offer_id=job.id,
            cv_config_hash=cv_hash,
            llm_provider=llm_result.provider,
            llm_model=llm_result.model,
            result=cleaned_output,
        )
        return _match_orm_to_domain(match_orm)

    async def rematch_by_id(
        self,
        job_id: str,
        *,
        min_match_score: int = 70,
        llm_provider: LLMProviderType | None = None,
        llm_model: str | None = None,
    ) -> JobMatchDetail:
        job = await self._job_repo.get_by_id(job_id)
        if job is None:
            raise NotFoundError(f"Vacante '{job_id}' no encontrada.")
        return await self.evaluate_job(
            job,
            min_match_score=min_match_score,
            llm_provider=llm_provider,
            llm_model=llm_model,
        )
