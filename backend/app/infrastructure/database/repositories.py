"""Repositorios SQLite y de configuración local (config/base_cv.yaml y synonyms_map.json)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import yaml
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ConfigValidationError, NotFoundError
from app.core.paths import BASE_CV_PATH, SYNONYMS_MAP_PATH
from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import (
    ATSMode,
    DocumentLanguage,
    DocumentType,
    GeneratedDocumentInfo,
)
from app.domain.models.job import (
    JobOfferDetail,
    JobOfferListItem,
    ScrapedJob,
    TrackingStatus,
)
from app.domain.models.match import JobMatchDetail, JobMatchLLMOutput
from app.infrastructure.database.models import (
    GeneratedDocumentORM,
    JobMatchORM,
    JobOfferORM,
)

_TRACKING_PARAMS_PREFIX = ("utm_", "fbclid", "gclid", "mc_", "ref", "trk")


def normalize_url(url: str | None) -> str | None:
    if not url or not url.strip():
        return None
    parts = urlsplit(url.strip())
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PARAMS_PREFIX)
    ]
    cleaned_query = urlencode(sorted(filtered_qs))
    cleaned_path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), cleaned_path, cleaned_query, ""))


def compute_dedup_hash(company: str, title: str) -> str:
    norm_company = re.sub(r"\s+", " ", company.strip().lower())
    norm_title = re.sub(r"\s+", " ", title.strip().lower())
    raw = f"{norm_company}|{norm_title}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_manual_dedup_hash(
    company: str,
    title: str,
    description: str,
    *,
    url: str | None = None,
) -> str:
    norm_company = re.sub(r"\s+", " ", company.strip().lower())
    norm_title = re.sub(r"\s+", " ", title.strip().lower())
    norm_desc = re.sub(r"\s+", " ", description.strip().lower())
    norm_url = normalize_url(url) or ""
    raw = f"manual|{norm_url}|{norm_company}|{norm_title}|{norm_desc}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


class ConfigRepository:
    """Lee, valida y guarda atómicamente config/base_cv.yaml y config/synonyms_map.json."""

    def __init__(
        self,
        cv_path: Path = BASE_CV_PATH,
        synonyms_path: Path = SYNONYMS_MAP_PATH,
    ) -> None:
        self.cv_path = cv_path
        self.synonyms_path = synonyms_path

    def load_cv(self) -> tuple[BaseCVConfig, str, str]:
        if not self.cv_path.exists():
            raise ConfigValidationError(f"No existe el archivo de CV base: {self.cv_path}")
        raw_yaml = self.cv_path.read_text(encoding="utf-8")
        try:
            parsed = yaml.safe_load(raw_yaml)
            config = BaseCVConfig.model_validate(parsed)
        except Exception as exc:
            raise ConfigValidationError(f"Error validando base_cv.yaml: {exc}") from exc
        config_hash = hashlib.sha256(raw_yaml.encode("utf-8")).hexdigest()
        return config, raw_yaml, config_hash

    def save_cv(
        self,
        *,
        raw_yaml: str | None = None,
        config: BaseCVConfig | None = None,
    ) -> tuple[BaseCVConfig, str, str]:
        if raw_yaml is not None:
            try:
                parsed = yaml.safe_load(raw_yaml)
                validated = BaseCVConfig.model_validate(parsed)
            except Exception as exc:
                raise ConfigValidationError(f"YAML inválido en base_cv.yaml: {exc}") from exc
            final_yaml = raw_yaml
        elif config is not None:
            validated = BaseCVConfig.model_validate(config.model_dump())
            final_yaml = yaml.safe_dump(
                validated.model_dump(exclude_none=True),
                sort_keys=False,
                allow_unicode=True,
                width=110,
            )
        else:
            raise ConfigValidationError("Debes enviar 'raw_yaml' o 'config' para actualizar el CV.")

        _atomic_write_text(self.cv_path, final_yaml)
        config_hash = hashlib.sha256(final_yaml.encode("utf-8")).hexdigest()
        return validated, final_yaml, config_hash

    def load_synonyms(self) -> dict[str, list[str]]:
        if not self.synonyms_path.exists():
            raise ConfigValidationError(f"No existe el archivo de sinónimos: {self.synonyms_path}")
        try:
            data = json.loads(self.synonyms_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("synonyms_map.json debe ser un objeto JSON {clave: [variantes]}.")
            validated: dict[str, list[str]] = {}
            for key, variants in data.items():
                if not isinstance(key, str) or not isinstance(variants, list):
                    raise ValueError(f"Entrada inválida en synonyms_map.json para '{key}'.")
                validated[key.strip()] = [str(v).strip() for v in variants if str(v).strip()]
            return validated
        except ConfigValidationError:
            raise
        except Exception as exc:
            raise ConfigValidationError(f"Error validando synonyms_map.json: {exc}") from exc

    def save_synonyms(self, synonyms: dict[str, list[str]]) -> dict[str, list[str]]:
        cleaned: dict[str, list[str]] = {}
        for key, variants in synonyms.items():
            k = key.strip()
            if not k:
                continue
            dedup = list(dict.fromkeys(v.strip() for v in variants if v.strip()))
            cleaned[k] = dedup
        serialized = json.dumps(cleaned, indent=2, ensure_ascii=False) + "\n"
        _atomic_write_text(self.synonyms_path, serialized)
        return cleaned


def _match_orm_to_domain(orm: JobMatchORM) -> JobMatchDetail:
    return JobMatchDetail(
        id=orm.id,
        job_offer_id=orm.job_offer_id,
        cv_config_hash=orm.cv_config_hash,
        llm_provider=orm.llm_provider,  # type: ignore[arg-type]
        llm_model=orm.llm_model,
        match_score=orm.match_score,
        encaja=orm.encaja,
        modalidad_detectada=orm.modalidad_detectada,  # type: ignore[arg-type]
        evidencia_modalidad=orm.evidencia_modalidad,
        idioma_detectado=orm.idioma_detectado,  # type: ignore[arg-type]
        skills_coincidentes=json.loads(orm.skills_coincidentes_json),
        brechas_detectadas=json.loads(orm.brechas_detectadas_json),
        transferable_bridges_aplicables=json.loads(orm.transferable_bridges_json),
        razonamiento_breve=orm.razonamiento_breve,
        created_at=orm.created_at,
    )


def _doc_orm_to_domain(orm: GeneratedDocumentORM) -> GeneratedDocumentInfo:
    return GeneratedDocumentInfo(
        id=orm.id,
        job_offer_id=orm.job_offer_id,
        doc_type=orm.doc_type,  # type: ignore[arg-type]
        language=orm.language,  # type: ignore[arg-type]
        ats_mode=orm.ats_mode,  # type: ignore[arg-type]
        llm_provider=orm.llm_provider,  # type: ignore[arg-type]
        llm_model=orm.llm_model,
        output_dir=orm.output_dir,
        file_name=orm.file_name,
        file_path=orm.file_path,
        keywords_injected=json.loads(orm.keywords_injected_json),
        plain_text=orm.plain_text,
        file_size_bytes=orm.file_size_bytes,
        created_at=orm.created_at,
    )


def job_orm_to_list_item(orm: JobOfferORM) -> JobOfferListItem:
    return JobOfferListItem(
        id=orm.id,
        search_run_id=orm.search_run_id,
        portal=orm.portal,  # type: ignore[arg-type]
        source_mode=orm.source_mode,  # type: ignore[arg-type]
        url=orm.url,
        title=orm.title,
        company=orm.company,
        salary_raw=orm.salary_raw,
        location_raw=orm.location_raw,
        published_at_raw=orm.published_at_raw,
        tracking_status=orm.tracking_status,  # type: ignore[arg-type]
        user_notes=orm.user_notes,
        created_at=orm.created_at,
        updated_at=orm.updated_at,
        match=_match_orm_to_domain(orm.match) if orm.match else None,
        documents_count=len(orm.documents),
    )


def job_orm_to_detail(orm: JobOfferORM) -> JobOfferDetail:
    base = job_orm_to_list_item(orm)
    return JobOfferDetail(
        **base.model_dump(),
        description_full=orm.description_full,
        documents=[_doc_orm_to_domain(d) for d in sorted(orm.documents, key=lambda x: (x.doc_type, x.language))],
    )


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _dedup_hash_exists(
        self,
        dedup_hash: str,
        *,
        exclude_job_id: str | None = None,
    ) -> bool:
        stmt = select(JobOfferORM.id).where(JobOfferORM.dedup_hash == dedup_hash)
        if exclude_job_id is not None:
            stmt = stmt.where(JobOfferORM.id != exclude_job_id)
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def invalidate_documents(self, job_offer_id: str) -> int:
        """Elimina registros cacheados de CV/Carta para un job_id y borra PDFs no compartidos."""
        stmt = select(GeneratedDocumentORM).where(
            GeneratedDocumentORM.job_offer_id == job_offer_id
        )
        docs = list((await self.session.execute(stmt)).scalars().all())
        if not docs:
            return 0

        for doc in docs:
            other_ref_stmt = (
                select(GeneratedDocumentORM.id)
                .where(
                    GeneratedDocumentORM.file_path == doc.file_path,
                    GeneratedDocumentORM.job_offer_id != job_offer_id,
                )
                .limit(1)
            )
            shared_by_other = (await self.session.execute(other_ref_stmt)).scalar_one_or_none() is not None
            if not shared_by_other and doc.file_path:
                try:
                    pdf_path = Path(doc.file_path)
                    if pdf_path.exists():
                        pdf_path.unlink()
                except OSError:
                    pass
            await self.session.delete(doc)

        await self.session.flush()
        return len(docs)

    async def folder_in_use_by_other_job(
        self,
        output_dir: str,
        *,
        exclude_job_id: str,
    ) -> bool:
        stmt = (
            select(GeneratedDocumentORM.id)
            .where(
                GeneratedDocumentORM.output_dir == output_dir,
                GeneratedDocumentORM.job_offer_id != exclude_job_id,
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def upsert_job(
        self,
        job: ScrapedJob,
        *,
        search_run_id: str | None = None,
    ) -> tuple[JobOfferORM, bool]:
        """Inserta o deduplica una vacante.

        Reglas críticas para cargas manuales (`portal == "manual"` o `source_mode` manual):
        - Sin URL (`None` o `""`): NUNCA deduplica por `url == ""` ni por `hash(company|title)`.
          Usa un hash SHA-256 sobre `company + title + description` y `external_id = manual://<uuid4>`,
          evitando colisiones entre ofertas con títulos genéricos o empresa "Confidencial".
        - Con URL explícita: busca únicamente por `url` normalizada. Si ya existe y cambia
          descripción/título/empresa, actualiza explícitamente los campos e invalida los
          documentos (CV/Carta) cacheados para ese `job_id`.
        """
        norm_url = normalize_url(job.url)
        clean_title = job.title.strip()
        clean_company = job.company.strip() or "Confidencial"
        clean_desc = job.description_full.strip()
        is_manual = job.portal == "manual" or job.source_mode in ("manual_text", "manual_url")
        now = datetime.now(timezone.utc)

        if is_manual:
            if norm_url is None:
                manual_hash = compute_manual_dedup_hash(clean_company, clean_title, clean_desc)
                stmt = (
                    select(JobOfferORM)
                    .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
                    .where(JobOfferORM.dedup_hash == manual_hash)
                )
                existing = (await self.session.execute(stmt)).scalar_one_or_none()
                if existing is not None:
                    existing.updated_at = now
                    if job.salary_raw is not None:
                        existing.salary_raw = job.salary_raw
                    if job.location_raw is not None:
                        existing.location_raw = job.location_raw
                    await self.session.commit()
                    loaded = await self.get_by_id(existing.id)
                    assert loaded is not None
                    return loaded, False

                external_id = (job.external_id or "").strip() or f"manual://{uuid4()}"
                orm = JobOfferORM(
                    search_run_id=search_run_id,
                    portal=job.portal,
                    source_mode=job.source_mode,
                    external_id=external_id,
                    url=None,
                    dedup_hash=manual_hash,
                    title=clean_title,
                    company=clean_company,
                    salary_raw=job.salary_raw,
                    location_raw=job.location_raw,
                    description_full=clean_desc,
                    published_at_raw=job.published_at_raw,
                    created_at=now,
                    updated_at=now,
                )
                self.session.add(orm)
                await self.session.commit()
                loaded = await self.get_by_id(orm.id)
                assert loaded is not None
                return loaded, True

            # Carga manual CON URL: buscar exclusivamente por URL normalizada
            stmt = (
                select(JobOfferORM)
                .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
                .where(JobOfferORM.url == norm_url)
            )
            existing = (await self.session.execute(stmt)).scalar_one_or_none()
            if existing is not None:
                content_changed = (
                    clean_desc != existing.description_full.strip()
                    or clean_title != existing.title.strip()
                    or clean_company != existing.company.strip()
                )
                existing.updated_at = now
                existing.description_full = clean_desc
                existing.title = clean_title
                existing.company = clean_company
                existing.source_mode = job.source_mode
                if job.salary_raw is not None:
                    existing.salary_raw = job.salary_raw
                if job.location_raw is not None:
                    existing.location_raw = job.location_raw

                if content_changed:
                    await self.invalidate_documents(existing.id)
                    base_hash = compute_dedup_hash(clean_company, clean_title)
                    if clean_company.lower() != "confidencial" and not await self._dedup_hash_exists(
                        base_hash,
                        exclude_job_id=existing.id,
                    ):
                        existing.dedup_hash = base_hash
                    else:
                        candidate_manual = compute_manual_dedup_hash(
                            clean_company,
                            clean_title,
                            clean_desc,
                            url=norm_url,
                        )
                        if await self._dedup_hash_exists(
                            candidate_manual,
                            exclude_job_id=existing.id,
                        ):
                            candidate_manual = hashlib.sha256(
                                f"manual|{norm_url}|{uuid4()}".encode("utf-8")
                            ).hexdigest()
                        existing.dedup_hash = candidate_manual

                await self.session.commit()
                loaded = await self.get_by_id(existing.id)
                assert loaded is not None
                return loaded, False

            base_hash = compute_dedup_hash(clean_company, clean_title)
            if clean_company.lower() != "confidencial" and not await self._dedup_hash_exists(base_hash):
                final_hash = base_hash
            else:
                final_hash = compute_manual_dedup_hash(
                    clean_company,
                    clean_title,
                    clean_desc,
                    url=norm_url,
                )
                if await self._dedup_hash_exists(final_hash):
                    final_hash = hashlib.sha256(f"manual|{norm_url}|{uuid4()}".encode("utf-8")).hexdigest()

            external_id = (job.external_id or "").strip() or f"manual://{uuid4()}"
            orm = JobOfferORM(
                search_run_id=search_run_id,
                portal=job.portal,
                source_mode=job.source_mode,
                external_id=external_id,
                url=norm_url,
                dedup_hash=final_hash,
                title=clean_title,
                company=clean_company,
                salary_raw=job.salary_raw,
                location_raw=job.location_raw,
                description_full=clean_desc,
                published_at_raw=job.published_at_raw,
                created_at=now,
                updated_at=now,
            )
            self.session.add(orm)
            await self.session.commit()
            loaded = await self.get_by_id(orm.id)
            assert loaded is not None
            return loaded, True

        # Flujo de scraping: deduplicar primero por URL normalizada y luego por hash(empresa + título)
        dedup_hash = compute_dedup_hash(clean_company, clean_title)
        existing = None
        if norm_url:
            stmt_url = (
                select(JobOfferORM)
                .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
                .where(JobOfferORM.url == norm_url)
            )
            existing = (await self.session.execute(stmt_url)).scalar_one_or_none()
        if existing is None:
            stmt_hash = (
                select(JobOfferORM)
                .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
                .where(JobOfferORM.dedup_hash == dedup_hash)
            )
            existing = (await self.session.execute(stmt_hash)).scalar_one_or_none()

        if existing is not None:
            existing.updated_at = now
            if len(clean_desc) > len(existing.description_full.strip()):
                existing.description_full = clean_desc
            if job.salary_raw and not existing.salary_raw:
                existing.salary_raw = job.salary_raw
            if job.location_raw and not existing.location_raw:
                existing.location_raw = job.location_raw
            if norm_url and not existing.url:
                existing.url = norm_url
            await self.session.commit()
            loaded = await self.get_by_id(existing.id)
            assert loaded is not None
            return loaded, False

        orm = JobOfferORM(
            search_run_id=search_run_id,
            portal=job.portal,
            source_mode=job.source_mode,
            external_id=job.external_id,
            url=norm_url,
            dedup_hash=dedup_hash,
            title=clean_title,
            company=clean_company,
            salary_raw=job.salary_raw,
            location_raw=job.location_raw,
            description_full=clean_desc,
            published_at_raw=job.published_at_raw,
            created_at=now,
            updated_at=now,
        )
        self.session.add(orm)
        await self.session.commit()

        loaded = await self.get_by_id(orm.id)
        assert loaded is not None
        return loaded, True

    async def get_by_id(self, job_id: str) -> JobOfferORM | None:
        stmt = (
            select(JobOfferORM)
            .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
            .where(JobOfferORM.id == job_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_jobs(
        self,
        *,
        min_score: int | None = None,
        modality: str | None = None,
        language: str | None = None,
        portal: str | None = None,
        tracking_status: str | None = None,
        search_run_id: str | None = None,
        q: str | None = None,
        sort_by: str = "match_score",
    ) -> tuple[list[JobOfferORM], int]:
        stmt = (
            select(JobOfferORM)
            .outerjoin(JobMatchORM, JobMatchORM.job_offer_id == JobOfferORM.id)
            .options(selectinload(JobOfferORM.match), selectinload(JobOfferORM.documents))
        )

        if min_score is not None:
            stmt = stmt.where(JobMatchORM.match_score >= min_score)
        if modality:
            stmt = stmt.where(JobMatchORM.modalidad_detectada == modality)
        if language:
            stmt = stmt.where(JobMatchORM.idioma_detectado == language)
        if portal:
            stmt = stmt.where(JobOfferORM.portal == portal)
        if tracking_status:
            stmt = stmt.where(JobOfferORM.tracking_status == tracking_status)
        if search_run_id:
            stmt = stmt.where(JobOfferORM.search_run_id == search_run_id)
        if q and q.strip():
            like_pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(JobOfferORM.title).like(like_pattern),
                    func.lower(JobOfferORM.company).like(like_pattern),
                    func.lower(JobOfferORM.description_full).like(like_pattern),
                )
            )

        if sort_by == "created_at":
            stmt = stmt.order_by(desc(JobOfferORM.created_at))
        else:
            stmt = stmt.order_by(desc(JobMatchORM.match_score), desc(JobOfferORM.created_at))

        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, len(rows)

    async def upsert_match(
        self,
        *,
        job_offer_id: str,
        cv_config_hash: str,
        llm_provider: str,
        llm_model: str,
        result: JobMatchLLMOutput,
    ) -> JobMatchORM:
        stmt = select(JobMatchORM).where(JobMatchORM.job_offer_id == job_offer_id)
        existing = (await self.session.execute(stmt)).scalar_one_or_none()
        now = datetime.now(timezone.utc)

        if existing is not None:
            existing.cv_config_hash = cv_config_hash
            existing.llm_provider = llm_provider
            existing.llm_model = llm_model
            existing.match_score = result.match_score
            existing.encaja = result.encaja
            existing.modalidad_detectada = result.modalidad_detectada
            existing.evidencia_modalidad = result.evidencia_modalidad
            existing.idioma_detectado = result.idioma_detectado
            existing.skills_coincidentes_json = json.dumps(result.skills_coincidentes, ensure_ascii=False)
            existing.brechas_detectadas_json = json.dumps(result.brechas_detectadas, ensure_ascii=False)
            existing.transferable_bridges_json = json.dumps(
                result.transferable_bridges_aplicables, ensure_ascii=False
            )
            existing.razonamiento_breve = result.razonamiento_breve
            existing.created_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return existing

        orm = JobMatchORM(
            job_offer_id=job_offer_id,
            cv_config_hash=cv_config_hash,
            llm_provider=llm_provider,
            llm_model=llm_model,
            match_score=result.match_score,
            encaja=result.encaja,
            modalidad_detectada=result.modalidad_detectada,
            evidencia_modalidad=result.evidencia_modalidad,
            idioma_detectado=result.idioma_detectado,
            skills_coincidentes_json=json.dumps(result.skills_coincidentes, ensure_ascii=False),
            brechas_detectadas_json=json.dumps(result.brechas_detectadas, ensure_ascii=False),
            transferable_bridges_json=json.dumps(
                result.transferable_bridges_aplicables, ensure_ascii=False
            ),
            razonamiento_breve=result.razonamiento_breve,
            created_at=now,
        )
        self.session.add(orm)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm

    async def update_tracking_status(
        self,
        job_id: str,
        *,
        tracking_status: TrackingStatus,
        user_notes: str | None = None,
    ) -> JobOfferORM:
        job = await self.get_by_id(job_id)
        if job is None:
            raise NotFoundError(f"Vacante '{job_id}' no encontrada.")
        job.tracking_status = tracking_status
        if user_notes is not None:
            job.user_notes = user_notes
        job.updated_at = datetime.now(timezone.utc)
        await self.session.commit()
        loaded = await self.get_by_id(job_id)
        assert loaded is not None
        return loaded

    async def delete_job(self, job_id: str) -> None:
        job = await self.get_by_id(job_id)
        if job is None:
            raise NotFoundError(f"Vacante '{job_id}' no encontrada.")
        await self.session.delete(job)
        await self.session.commit()

    async def upsert_document(
        self,
        *,
        job_offer_id: str,
        doc_type: DocumentType,
        language: DocumentLanguage,
        ats_mode: ATSMode,
        llm_provider: str,
        llm_model: str,
        output_dir: str,
        file_name: str,
        file_path: str,
        keywords_injected: list[str],
        adapted_payload_json: str,
        file_size_bytes: int,
        plain_text: str | None = None,
    ) -> GeneratedDocumentORM:
        stmt = select(GeneratedDocumentORM).where(
            GeneratedDocumentORM.job_offer_id == job_offer_id,
            GeneratedDocumentORM.doc_type == doc_type,
            GeneratedDocumentORM.language == language,
        )
        existing = (await self.session.execute(stmt)).scalar_one_or_none()
        now = datetime.now(timezone.utc)

        if existing is not None:
            existing.ats_mode = ats_mode
            existing.llm_provider = llm_provider
            existing.llm_model = llm_model
            existing.output_dir = output_dir
            existing.file_name = file_name
            existing.file_path = file_path
            existing.keywords_injected_json = json.dumps(keywords_injected, ensure_ascii=False)
            existing.adapted_payload_json = adapted_payload_json
            existing.plain_text = plain_text
            existing.file_size_bytes = file_size_bytes
            existing.created_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return existing

        orm = GeneratedDocumentORM(
            job_offer_id=job_offer_id,
            doc_type=doc_type,
            language=language,
            ats_mode=ats_mode,
            llm_provider=llm_provider,
            llm_model=llm_model,
            output_dir=output_dir,
            file_name=file_name,
            file_path=file_path,
            keywords_injected_json=json.dumps(keywords_injected, ensure_ascii=False),
            adapted_payload_json=adapted_payload_json,
            plain_text=plain_text,
            file_size_bytes=file_size_bytes,
            created_at=now,
        )
        self.session.add(orm)
        await self.session.commit()
        await self.session.refresh(orm)
        return orm

    async def get_document(self, job_id: str, doc_id: str) -> GeneratedDocumentORM | None:
        stmt = select(GeneratedDocumentORM).where(
            GeneratedDocumentORM.id == doc_id,
            GeneratedDocumentORM.job_offer_id == job_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
