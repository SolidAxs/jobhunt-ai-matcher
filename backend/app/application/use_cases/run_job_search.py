"""Caso de uso de Orquestación de Búsquedas Multi-Portal con transacciones SQLite cortas."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.core.exceptions import ScraperError
from app.domain.models.job import ScrapedJob
from app.domain.models.match import JobMatchLLMOutput
from app.domain.models.search import (
    SearchLanguageFilter,
    SearchRunAcceptedResponse,
    SearchRunRequest,
    SearchRunStatus,
)
from app.domain.ports.job_scraper import BaseJobScraper
from app.domain.services.modality_detector import ModalityDetector
from app.domain.services.pii_sanitizer import PIISanitizer
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.repositories import ConfigRepository, JobRepository
from app.infrastructure.database.search_repository import (
    DebugArtifactRepository,
    SearchRunRepository,
)
from app.infrastructure.database.session import DatabaseManager
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.llm.prompts import build_match_prompts

logger = logging.getLogger(__name__)


def _matches_language_filter(detected: str, language_filter: SearchLanguageFilter) -> bool:
    if language_filter == "both":
        return True
    if language_filter == "es":
        return detected in ("es", "bilingue")
    if language_filter == "en":
        return detected in ("en", "bilingue")
    return True


def _matches_modality_filter(detected: str, allowed_modalities: list[str]) -> bool:
    if not allowed_modalities:
        return True
    return detected in allowed_modalities


class RunJobSearchUseCase:
    """Orquesta búsquedas asíncronas multi-portal, deduplicación, matching LLM y evidencias."""

    def __init__(
        self,
        *,
        db_manager: DatabaseManager,
        config_repo: ConfigRepository,
        llm_router: LLMRouter,
        scrapers: dict[str, BaseJobScraper],
        max_concurrent_portals: int = 2,
    ) -> None:
        self._db_manager = db_manager
        self._config_repo = config_repo
        self._llm_router = llm_router
        self._scrapers = scrapers
        self._max_concurrent_portals = max(1, max_concurrent_portals)

    async def create_queued_run(self, request: SearchRunRequest) -> SearchRunAcceptedResponse:
        """Persiste y hace commit del registro search_runs en status='queued' antes del background task."""
        async with self._db_manager.session_factory() as session:
            repo = SearchRunRepository(session)
            run_orm = await repo.create_run(request)
            run_id = run_orm.id
        return SearchRunAcceptedResponse(run_id=run_id, status="queued")

    async def execute_run(self, run_id: str, request: SearchRunRequest) -> None:
        """Ejecuta el ciclo queued -> running -> completed|partial_error|failed con sesiones cortas."""
        run_write_lock = asyncio.Lock()
        portal_sem = asyncio.Semaphore(self._max_concurrent_portals)

        try:
            async with run_write_lock:
                async with self._db_manager.session_factory() as session:
                    await SearchRunRepository(session).update_status(run_id, status="running")

            # Cargar CV base en memoria una sola vez para esta corrida (sin abrir DB)
            cv, _raw_yaml, cv_hash = self._config_repo.load_cv()
            veracity_guard = VeracityGuard(cv.hard_constraints)

            async def _run_single_portal(portal: str) -> bool:
                async with portal_sem:
                    return await self._process_portal(
                        run_id=run_id,
                        portal=portal,
                        request=request,
                        cv=cv,
                        cv_hash=cv_hash,
                        veracity_guard=veracity_guard,
                        run_write_lock=run_write_lock,
                    )

            outcomes = await asyncio.gather(
                *(_run_single_portal(portal) for portal in request.portals),
                return_exceptions=False,
            )

            succeeded = sum(1 for ok in outcomes if ok)
            failed = len(outcomes) - succeeded
            final_status: SearchRunStatus
            if failed == 0:
                final_status = "completed"
            elif succeeded > 0:
                final_status = "partial_error"
            else:
                final_status = "failed"

            async with run_write_lock:
                async with self._db_manager.session_factory() as session:
                    await SearchRunRepository(session).update_status(
                        run_id,
                        status=final_status,
                        finished=True,
                    )
        except Exception as exc:
            logger.exception("Error inesperado ejecutando search_run %s: %s", run_id, exc)
            async with run_write_lock:
                async with self._db_manager.session_factory() as session:
                    await SearchRunRepository(session).update_status(
                        run_id,
                        status="failed",
                        finished=True,
                    )

    async def _process_portal(
        self,
        *,
        run_id: str,
        portal: str,
        request: SearchRunRequest,
        cv: Any,
        cv_hash: str,
        veracity_guard: VeracityGuard,
        run_write_lock: asyncio.Lock,
    ) -> bool:
        scraper = self._scrapers.get(portal)
        if scraper is None:
            err_msg = f"No existe un adaptador de scraping registrado para el portal '{portal}'."
            await self._record_portal_failure(
                run_id=run_id,
                portal=portal,
                target_url=f"portal://{portal}",
                error_type="http_error",
                error_message=err_msg,
                screenshot_path=None,
                html_path=None,
                run_write_lock=run_write_lock,
            )
            return False

        async with run_write_lock:
            async with self._db_manager.session_factory() as session:
                await SearchRunRepository(session).update_portal_progress(
                    run_id,
                    portal=portal,
                    portal_update={"status": "running", "error": None, "error_type": None},
                )

        # Paso 1: Scraping con Playwright (SIN sesión SQLite abierta)
        try:
            scraped_jobs: list[ScrapedJob] = await scraper.search(request)
        except ScraperError as exc:
            logger.warning("Fallo de scraping en portal '%s': %s", portal, exc)
            await self._record_portal_failure(
                run_id=run_id,
                portal=portal,
                target_url=exc.target_url,
                error_type=exc.error_type,
                error_message=str(exc),
                screenshot_path=exc.screenshot_path,
                html_path=exc.html_path,
                run_write_lock=run_write_lock,
            )
            return False
        except Exception as exc:
            logger.exception("Error no controlado en scraper '%s': %s", portal, exc)
            await self._record_portal_failure(
                run_id=run_id,
                portal=portal,
                target_url=f"portal://{portal}",
                error_type="http_error",
                error_message=str(exc),
                screenshot_path=None,
                html_path=None,
                run_write_lock=run_write_lock,
            )
            return False

        # Paso 2: Deduplicación + evaluación LLM por vacante con sesiones SQLite cortas
        portal_found = 0
        portal_new = 0
        portal_matched = 0

        try:
            for scraped in scraped_jobs:
                portal_found += 1

                # Transacción corta A: deduplicar/guardar vacante (sin pisar tracking_status, user_notes ni docs)
                async with run_write_lock:
                    async with self._db_manager.session_factory() as session:
                        job_repo = JobRepository(session)
                        job_orm, is_new = await job_repo.upsert_job(scraped, search_run_id=run_id)
                        job_id = job_orm.id
                        job_title = job_orm.title
                        job_company = job_orm.company
                        job_location = job_orm.location_raw
                        job_description = job_orm.description_full

                if is_new:
                    portal_new += 1

                # Evaluación heurística + LLM completamente FUERA de cualquier sesión SQLite
                heuristics = ModalityDetector.analyze(job_description)
                system_prompt, user_prompt = build_match_prompts(
                    cv=cv,
                    job_title=job_title,
                    company=job_company,
                    location_raw=job_location,
                    description_full=job_description,
                    heuristics=heuristics,
                    min_match_score=request.min_match_score,
                )
                leaks = PIISanitizer.find_pii_leaks(system_prompt + "\n" + user_prompt, cv)
                if leaks:
                    raise RuntimeError(f"PIISanitizer detectó fuga inesperada antes de llamar al LLM: {leaks}")

                llm_result = await self._llm_router.generate_structured(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=JobMatchLLMOutput,
                    provider_override=request.llm_provider,
                    model_override=request.llm_model,
                    temperature=0.1,
                )

                cleaned_output = llm_result.data.model_copy(deep=True)
                cleaned_output.skills_coincidentes = veracity_guard.filter_keywords(
                    cleaned_output.skills_coincidentes
                )

                passes_score = cleaned_output.match_score >= request.min_match_score
                passes_language = _matches_language_filter(
                    cleaned_output.idioma_detectado,
                    request.language_filter,
                )
                passes_modality = _matches_modality_filter(
                    cleaned_output.modalidad_detectada,
                    request.modalities,
                )
                qualifies = passes_score and passes_language and passes_modality
                cleaned_output.encaja = bool(cleaned_output.encaja and qualifies)

                delta_matched = 1 if qualifies else 0
                if qualifies:
                    portal_matched += 1

                # Transacción corta B: persistir match y actualizar progreso en vivo del search_run
                async with run_write_lock:
                    async with self._db_manager.session_factory() as session:
                        job_repo = JobRepository(session)
                        await job_repo.upsert_match(
                            job_offer_id=job_id,
                            cv_config_hash=cv_hash,
                            llm_provider=llm_result.provider,
                            llm_model=llm_result.model,
                            result=cleaned_output,
                        )
                        await SearchRunRepository(session).update_portal_progress(
                            run_id,
                            portal=portal,
                            portal_update={
                                "status": "running",
                                "found": portal_found,
                                "new": portal_new,
                                "matched": portal_matched,
                                "error": None,
                                "error_type": None,
                            },
                            delta_found=1,
                            delta_new=1 if is_new else 0,
                            delta_matched=delta_matched,
                        )
        except Exception as exc:
            logger.exception("Error evaluando vacantes del portal '%s': %s", portal, exc)
            async with run_write_lock:
                async with self._db_manager.session_factory() as session:
                    await SearchRunRepository(session).update_portal_progress(
                        run_id,
                        portal=portal,
                        portal_update={
                            "status": "error",
                            "found": portal_found,
                            "new": portal_new,
                            "matched": portal_matched,
                            "error": str(exc),
                            "error_type": "llm_error",
                        },
                    )
            return False

        # Marcar portal como completed
        async with run_write_lock:
            async with self._db_manager.session_factory() as session:
                await SearchRunRepository(session).update_portal_progress(
                    run_id,
                    portal=portal,
                    portal_update={
                        "status": "completed",
                        "found": portal_found,
                        "new": portal_new,
                        "matched": portal_matched,
                        "error": None,
                        "error_type": None,
                    },
                )
        return True

    async def _record_portal_failure(
        self,
        *,
        run_id: str,
        portal: str,
        target_url: str,
        error_type: str,
        error_message: str,
        screenshot_path: str | None,
        html_path: str | None,
        run_write_lock: asyncio.Lock,
    ) -> None:
        async with run_write_lock:
            async with self._db_manager.session_factory() as session:
                await DebugArtifactRepository(session).create_artifact(
                    search_run_id=run_id,
                    portal=portal,
                    target_url=target_url,
                    error_type=error_type,
                    error_message=error_message,
                    screenshot_path=screenshot_path,
                    html_path=html_path,
                )
                await SearchRunRepository(session).update_portal_progress(
                    run_id,
                    portal=portal,
                    portal_update={
                        "status": "error",
                        "error": error_message,
                        "error_type": error_type,
                    },
                )
