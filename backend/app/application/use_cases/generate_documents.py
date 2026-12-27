"""Caso de uso de Generación Bilingüe (ES + EN) de CV y Carta Harvard Moderno."""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.exceptions import NotFoundError
from app.core.paths import OUTPUTS_DIR, PROJECT_ROOT, sanitize_filename_segment
from app.domain.models.document import (
    AdaptedCVPayload,
    AdaptedCoverLetterPayload,
    DocumentLanguage,
    GenerateDocumentsRequest,
    GeneratedDocumentInfo,
    GenerationBundleResponse,
    format_cover_letter_plain_text,
)
from app.domain.ports.pdf_generator import BasePDFGenerator
from app.domain.services.cv_completeness_guard import CVCompletenessGuard
from app.domain.services.pii_sanitizer import PIISanitizer
from app.domain.services.skill_sanitizer import sanitize_and_deduplicate_skills
from app.domain.services.synonym_engine import ATSSynonymEngine
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.repositories import (
    ConfigRepository,
    JobRepository,
    _doc_orm_to_domain,
    _match_orm_to_domain,
)
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.llm.prompts import (
    build_cover_letter_prompts,
    build_cv_adaptation_prompts,
)

logger = logging.getLogger(__name__)


class GenerateDocumentsUseCase:
    def __init__(
        self,
        *,
        job_repo: JobRepository,
        config_repo: ConfigRepository,
        llm_router: LLMRouter,
        pdf_generator: BasePDFGenerator,
        outputs_root: Path = OUTPUTS_DIR,
    ) -> None:
        self._job_repo = job_repo
        self._config_repo = config_repo
        self._llm_router = llm_router
        self._pdf_generator = pdf_generator
        self._outputs_root = outputs_root

    async def execute(
        self,
        job_id: str,
        request: GenerateDocumentsRequest,
    ) -> GenerationBundleResponse:
        job = await self._job_repo.get_by_id(job_id)
        if job is None:
            raise NotFoundError(f"Vacante '{job_id}' no encontrada.")

        desc_preview = " ".join(job.description_full.split())[:80]
        logger.info(
            "GenerateDocumentsUseCase: job_id=%s title=%r description_length=%d "
            "description_preview_80=%r requested=(%s, %s) output_language=%s ats_mode=%s regenerate=%s",
            job_id,
            job.title,
            len(job.description_full),
            desc_preview,
            request.llm_provider,
            request.llm_model,
            request.output_language,
            request.ats_mode,
            request.regenerate,
        )

        cv, _raw_yaml, _cv_hash = self._config_repo.load_cv()
        synonyms_map = self._config_repo.load_synonyms()
        guard = VeracityGuard(cv.hard_constraints)
        synonym_engine = ATSSynonymEngine(cv, synonyms_map, guard)

        match_detail = _match_orm_to_domain(job.match) if job.match else None
        languages: list[DocumentLanguage] = (
            ["es", "en"] if request.output_language == "both" else [request.output_language]
        )

        company_slug = sanitize_filename_segment(job.company, max_length=35, fallback="Empresa")
        role_slug = sanitize_filename_segment(job.title, max_length=40, fallback="Puesto")
        folder_name = f"{company_slug}_{role_slug}"
        target_dir = self._outputs_root / folder_name
        try:
            rel_output_dir = target_dir.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            rel_output_dir = target_dir.as_posix()

        if await self._job_repo.folder_in_use_by_other_job(rel_output_dir, exclude_job_id=job.id):
            folder_name = f"{company_slug}_{role_slug}_{job.id[:8]}"
            target_dir = self._outputs_root / folder_name
            try:
                rel_output_dir = target_dir.relative_to(PROJECT_ROOT).as_posix()
            except ValueError:
                rel_output_dir = target_dir.as_posix()

        target_dir.mkdir(parents=True, exist_ok=True)

        existing_map = {(d.doc_type, d.language): d for d in job.documents}
        generated_docs: list[GeneratedDocumentInfo] = []

        for lang in languages:
            lang_tag = lang.upper()

            # 1. CV
            existing_cv = existing_map.get(("cv", lang))
            if (
                not request.regenerate
                and existing_cv is not None
                and existing_cv.ats_mode == request.ats_mode
                and Path(existing_cv.file_path).exists()
            ):
                generated_docs.append(_doc_orm_to_domain(existing_cv))
                cv_keywords = _doc_orm_to_domain(existing_cv).keywords_injected
            else:
                cv_result, cv_payload = await self._generate_cv_payload(
                    cv=cv,
                    guard=guard,
                    lang=lang,
                    job_title=job.title,
                    company=job.company,
                    job_description=job.description_full,
                    match_detail=match_detail,
                    request=request,
                )
                cv_keywords = synonym_engine.build_keywords(
                    job_title=job.title,
                    job_description=job.description_full,
                    matched_skills=match_detail.skills_coincidentes if match_detail else [],
                    llm_suggested_synonyms=cv_payload.llm_suggested_confirmed_synonyms,
                )

                # Sanitización determinista de skills antes de renderizar Jinja2/PDF:
                # synonyms_map.json se usa únicamente para cobertura/metadatos ATS (cv_keywords),
                # NUNCA para anexar alias entre paréntesis dentro de skill_categories.
                cv_payload.skill_categories = sanitize_and_deduplicate_skills(
                    cv_payload.skill_categories,
                    cv,
                    language=lang,
                )

                cv_file = target_dir / f"CV_{lang_tag}_{folder_name}.pdf"
                rendered_cv = await self._pdf_generator.render_cv(
                    personal_info=cv.personal_info,
                    payload=cv_payload,
                    ats_mode=request.ats_mode,
                    ats_keywords=cv_keywords,
                    company=job.company,
                    job_title=job.title,
                    output_path=cv_file,
                )
                doc_orm = await self._job_repo.upsert_document(
                    job_offer_id=job.id,
                    doc_type="cv",
                    language=lang,
                    ats_mode=request.ats_mode,
                    llm_provider=cv_result.provider,
                    llm_model=cv_result.model,
                    output_dir=rel_output_dir,
                    file_name=rendered_cv.file_name,
                    file_path=rendered_cv.file_path.as_posix(),
                    keywords_injected=rendered_cv.keywords_injected,
                    adapted_payload_json=cv_payload.model_dump_json(),
                    file_size_bytes=rendered_cv.file_size_bytes,
                )
                generated_docs.append(_doc_orm_to_domain(doc_orm))

            # 2. Carta de Presentación
            existing_letter = existing_map.get(("cover_letter", lang))
            if (
                not request.regenerate
                and existing_letter is not None
                and existing_letter.ats_mode == request.ats_mode
                and Path(existing_letter.file_path).exists()
            ):
                if not existing_letter.plain_text and existing_letter.adapted_payload_json:
                    try:
                        saved_payload = AdaptedCoverLetterPayload.model_validate_json(
                            existing_letter.adapted_payload_json
                        )
                        backfilled_text = format_cover_letter_plain_text(
                            saved_payload,
                            cv.personal_info.full_name,
                        )
                        existing_letter = await self._job_repo.upsert_document(
                            job_offer_id=job.id,
                            doc_type="cover_letter",
                            language=lang,
                            ats_mode=request.ats_mode,
                            llm_provider=existing_letter.llm_provider,
                            llm_model=existing_letter.llm_model,
                            output_dir=existing_letter.output_dir,
                            file_name=existing_letter.file_name,
                            file_path=existing_letter.file_path,
                            keywords_injected=_doc_orm_to_domain(existing_letter).keywords_injected,
                            adapted_payload_json=existing_letter.adapted_payload_json,
                            file_size_bytes=existing_letter.file_size_bytes,
                            plain_text=backfilled_text,
                        )
                    except Exception:
                        pass
                generated_docs.append(_doc_orm_to_domain(existing_letter))
            else:
                letter_result, letter_payload = await self._generate_cover_letter_payload(
                    cv=cv,
                    guard=guard,
                    lang=lang,
                    job_title=job.title,
                    company=job.company,
                    job_description=job.description_full,
                    match_detail=match_detail,
                    request=request,
                )
                letter_file = target_dir / f"Carta_{lang_tag}_{folder_name}.pdf"
                rendered_letter = await self._pdf_generator.render_cover_letter(
                    personal_info=cv.personal_info,
                    payload=letter_payload,
                    ats_keywords=cv_keywords,
                    company=job.company,
                    job_title=job.title,
                    output_path=letter_file,
                )
                letter_plain_text = format_cover_letter_plain_text(
                    letter_payload,
                    cv.personal_info.full_name,
                )
                doc_orm = await self._job_repo.upsert_document(
                    job_offer_id=job.id,
                    doc_type="cover_letter",
                    language=lang,
                    ats_mode=request.ats_mode,
                    llm_provider=letter_result.provider,
                    llm_model=letter_result.model,
                    output_dir=rel_output_dir,
                    file_name=rendered_letter.file_name,
                    file_path=rendered_letter.file_path.as_posix(),
                    keywords_injected=rendered_letter.keywords_injected,
                    adapted_payload_json=letter_payload.model_dump_json(),
                    file_size_bytes=rendered_letter.file_size_bytes,
                    plain_text=letter_plain_text,
                )
                generated_docs.append(_doc_orm_to_domain(doc_orm))

        return GenerationBundleResponse(
            job_id=job.id,
            output_dir=rel_output_dir,
            documents=generated_docs,
        )

    async def _generate_cv_payload(
        self,
        *,
        cv,
        guard: VeracityGuard,
        lang: DocumentLanguage,
        job_title: str,
        company: str,
        job_description: str,
        match_detail,
        request: GenerateDocumentsRequest,
    ):
        system_prompt, user_prompt = build_cv_adaptation_prompts(
            cv=cv,
            language=lang,
            job_title=job_title,
            company=company,
            job_description=job_description,
            match_detail=match_detail,
            ats_mode=request.ats_mode,
        )
        leaks = PIISanitizer.find_pii_leaks(system_prompt + "\n" + user_prompt, cv)
        if leaks:
            raise RuntimeError(f"PIISanitizer detectó fuga en prompt de CV: {leaks}")

        allow_fallback = request.llm_provider is None
        result = await self._llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=AdaptedCVPayload,
            provider_override=request.llm_provider,
            model_override=request.llm_model,
            temperature=0.2,
            allow_fallback=allow_fallback,
        )
        violations = guard.validate_cv_payload(result.data)
        if violations:
            logger.warning("VeracityGuard detectó violaciones en CV (%s): %s. Reintentando...", lang, violations)
            retry_prompt = (
                f"{user_prompt}\n\n"
                f"[CORRECCIÓN VERACIDAD]: Eliminaste o violaste `hard_constraints`: {violations}. "
                "Reescribe el JSON eliminando cualquier mención a esas tecnologías."
            )
            result = await self._llm_router.generate_structured(
                system_prompt=system_prompt,
                user_prompt=retry_prompt,
                response_model=AdaptedCVPayload,
                provider_override=request.llm_provider,
                model_override=request.llm_model,
                temperature=0.1,
                allow_fallback=allow_fallback,
            )

        sanitized_payload = guard.sanitize_cv_payload(result.data)
        sanitized_payload.language = lang
        sanitized_payload = CVCompletenessGuard.enforce(
            sanitized_payload,
            cv,
            job_description=f"{job_title}\n{job_description}",
            veracity_guard=guard,
        )
        sanitized_payload = guard.sanitize_cv_payload(sanitized_payload)
        sanitized_payload.language = lang
        return result, sanitized_payload

    async def _generate_cover_letter_payload(
        self,
        *,
        cv,
        guard: VeracityGuard,
        lang: DocumentLanguage,
        job_title: str,
        company: str,
        job_description: str,
        match_detail,
        request: GenerateDocumentsRequest,
    ):
        system_prompt, user_prompt = build_cover_letter_prompts(
            cv=cv,
            language=lang,
            job_title=job_title,
            company=company,
            job_description=job_description,
            match_detail=match_detail,
        )
        leaks = PIISanitizer.find_pii_leaks(system_prompt + "\n" + user_prompt, cv)
        if leaks:
            raise RuntimeError(f"PIISanitizer detectó fuga en prompt de Carta: {leaks}")

        allow_fallback = request.llm_provider is None
        result = await self._llm_router.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=AdaptedCoverLetterPayload,
            provider_override=request.llm_provider,
            model_override=request.llm_model,
            temperature=0.25,
            allow_fallback=allow_fallback,
        )
        violations = guard.validate_cover_letter(result.data)
        if violations:
            logger.warning("VeracityGuard detectó violaciones en Carta (%s): %s. Reintentando...", lang, violations)
            retry_prompt = (
                f"{user_prompt}\n\n"
                f"[CORRECCIÓN VERACIDAD]: No afirmes experiencia productiva en {violations}. "
                "Usa únicamente puentes transferibles honestos si aplican."
            )
            result = await self._llm_router.generate_structured(
                system_prompt=system_prompt,
                user_prompt=retry_prompt,
                response_model=AdaptedCoverLetterPayload,
                provider_override=request.llm_provider,
                model_override=request.llm_model,
                temperature=0.1,
                allow_fallback=allow_fallback,
            )

        payload = guard.sanitize_cover_letter_payload(
            result.data,
            full_name=cv.personal_info.full_name,
        )
        payload.language = lang
        return result, payload
