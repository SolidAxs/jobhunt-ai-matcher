"""Tests de regresión para cargas manuales: sin colisiones sin URL, actualización por URL e integridad de prompts."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.api.main import create_app
from app.core.config import Settings
from app.infrastructure.database.models import JobOfferORM
from app.infrastructure.database.repositories import ConfigRepository, compute_dedup_hash
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.playwright_manager import PlaywrightManager
from tests.conftest import DeterministicMockLLMProvider


def _build_test_app(
    *,
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
):
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)
    mock_gemini = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
    )
    llm_router.register_provider("gemini", mock_gemini)
    app = create_app(
        settings=temp_settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        start_playwright_on_startup=False,
    )
    return app, mock_gemini


@pytest.mark.asyncio
async def test_two_consecutive_manual_uploads_without_url_create_distinct_jobs_and_isolated_prompts(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Dos cargas manuales consecutivas sin URL deben crear dos job_id distintos y prompts aislados."""
    app, mock_gemini = _build_test_app(
        temp_settings=temp_settings,
        tmp_path=tmp_path,
        playwright_manager=playwright_manager,
    )

    desc_a = (
        "Acerca del empleo\n"
        "Oferta Alfa — Plataforma de Logística Marítima Internacional.\n"
        "Buscamos Full Stack Developer con C#, .NET Core, React, PostgreSQL y Docker. "
        "Proyecto exclusivo: Sistema Naviero Alfa-9911 para rastreo de contenedores en puertos. "
        "Modalidad 100% remoto en México. " + ("Detalle adicional de logística marítima. " * 25)
    )
    desc_b = (
        "Acerca del empleo\n"
        "Oferta Beta — Motor de Pagos SPEI en Tiempo Real.\n"
        "Buscamos Backend & Full Stack Engineer con Python, FastAPI, .NET, TypeScript y AWS SQS. "
        "Proyecto exclusivo: Pasarela Interbancaria Beta-7744 para conciliación instantánea. "
        "Modalidad 100% remoto."
    )

    caplog.set_level(logging.INFO, logger="app.application.use_cases.analyze_manual_job")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Oferta A sin URL (string vacío) y sin título/empresa
            resp_a = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": "",
                    "raw_text": desc_a,
                    "min_match_score": 70,
                },
            )
            assert resp_a.status_code == 201
            job_a = resp_a.json()

            # 2. Oferta B sin URL (None) y sin título/empresa, descripción más corta que Oferta A
            resp_b = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": None,
                    "raw_text": desc_b,
                    "min_match_score": 70,
                },
            )
            assert resp_b.status_code == 201
            job_b = resp_b.json()

            # Validar IDs distintos y cero sobrescritura
            assert job_a["id"] != job_b["id"]
            assert job_a["url"] is None
            assert job_b["url"] is None
            assert "Alfa-9911" in job_a["description_full"]
            assert "Beta-7744" not in job_a["description_full"]
            assert "Beta-7744" in job_b["description_full"]
            assert "Alfa-9911" not in job_b["description_full"]

            # Confirmar en SQLite que ambos tienen external_id único manual://<uuid>
            async with app.state.db_manager.session_factory() as session:
                rows = list(
                    (
                        await session.execute(
                            select(JobOfferORM).where(JobOfferORM.id.in_([job_a["id"], job_b["id"]]))
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(rows) == 2
                ext_ids = {r.external_id for r in rows}
                assert len(ext_ids) == 2
                assert all(eid and eid.startswith("manual://") for eid in ext_ids)

            # Confirmar logs estructurados con created_vs_reused, job_id, title, description_length y previews
            manual_logs = [rec.getMessage() for rec in caplog.records if "ManualJobUpsert:" in rec.getMessage()]
            assert len(manual_logs) == 2
            assert f"created_vs_reused=created job_id={job_a['id']}" in manual_logs[0]
            assert f"created_vs_reused=created job_id={job_b['id']}" in manual_logs[1]
            assert "description_length=" in manual_logs[1]
            assert "received_preview_80=" in manual_logs[1]
            assert "saved_preview_80=" in manual_logs[1]

            # 3. Consultar Oferta B y generar CV + Carta -> los prompts deben usar estrictamente Oferta B
            resp_get_b = await client.get(f"/api/v1/jobs/{job_b['id']}")
            assert resp_get_b.status_code == 200
            assert "Beta-7744" in resp_get_b.json()["description_full"]
            assert "Alfa-9911" not in resp_get_b.json()["description_full"]

            calls_before_gen = len(mock_gemini.recorded_calls)
            resp_gen_b = await client.post(
                f"/api/v1/jobs/{job_b['id']}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert resp_gen_b.status_code == 200
            gen_calls_b = mock_gemini.recorded_calls[calls_before_gen:]
            cv_calls = [c for c in gen_calls_b if c["response_model"] == "AdaptedCVPayload"]
            letter_calls = [c for c in gen_calls_b if c["response_model"] == "AdaptedCoverLetterPayload"]
            assert len(cv_calls) >= 1
            assert len(letter_calls) >= 1

            for call in cv_calls + letter_calls:
                assert "Beta-7744" in call["user_prompt"]
                assert "Pasarela Interbancaria" in call["user_prompt"]
                assert "Alfa-9911" not in call["user_prompt"]
                assert "Logística Marítima" not in call["user_prompt"]


@pytest.mark.asyncio
async def test_manual_uploads_same_title_and_company_without_url_do_not_collide_or_overwrite_pdfs(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    """Incluso con mismo título explícito y empresa Confidencial sin URL, ofertas distintas no colisionan ni pisan PDFs."""
    app, mock_gemini = _build_test_app(
        temp_settings=temp_settings,
        tmp_path=tmp_path,
        playwright_manager=playwright_manager,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp_a = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "title": "Full Stack Developer",
                    "company": "Confidencial",
                    "raw_text": (
                        "Oferta A con proyecto único Sentinel-AAA sobre telemetría médica en C# .NET y React. "
                        "Esquema 100% remoto. " + ("Requisitos detallados de telemetría clínica. " * 20)
                    ),
                },
            )
            assert resp_a.status_code == 201
            job_a_id = resp_a.json()["id"]

            resp_b = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "title": "Full Stack Developer",
                    "company": "Confidencial",
                    "raw_text": (
                        "Oferta B con proyecto único Helios-BBB sobre facturación solar en Python, FastAPI y PostgreSQL. "
                        "Esquema 100% remoto."
                    ),
                },
            )
            assert resp_b.status_code == 201
            job_b_id = resp_b.json()["id"]

            assert job_a_id != job_b_id

            gen_a = await client.post(
                f"/api/v1/jobs/{job_a_id}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert gen_a.status_code == 200
            paths_a = {d["file_path"] for d in gen_a.json()["documents"]}

            calls_before_b = len(mock_gemini.recorded_calls)
            gen_b = await client.post(
                f"/api/v1/jobs/{job_b_id}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert gen_b.status_code == 200
            paths_b = {d["file_path"] for d in gen_b.json()["documents"]}

            # Los PDFs en disco de Oferta A y Oferta B no deben sobreescribirse entre sí
            assert paths_a.isdisjoint(paths_b)
            for p in paths_a | paths_b:
                assert Path(p).exists()

            # Prompts de Oferta B deben usar estrictamente Helios-BBB y nunca Sentinel-AAA
            gen_calls_b = mock_gemini.recorded_calls[calls_before_b:]
            assert len(gen_calls_b) >= 2
            for call in gen_calls_b:
                assert "Helios-BBB" in call["user_prompt"]
                assert "Sentinel-AAA" not in call["user_prompt"]


@pytest.mark.asyncio
async def test_manual_upload_existing_url_updates_description_and_invalidates_cached_documents(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reutilizar intencionalmente una URL existente con descripción nueva actualiza campos e invalida PDFs cacheados."""
    app, mock_gemini = _build_test_app(
        temp_settings=temp_settings,
        tmp_path=tmp_path,
        playwright_manager=playwright_manager,
    )
    caplog.set_level(logging.INFO, logger="app.application.use_cases.analyze_manual_job")

    shared_url = "https://careers.example.com/jobs/9001"
    desc_v1 = (
        "Versión 1 larga de la vacante Legacy-V1-Token con mantenimiento de sistemas monolíticos en .NET y SQL Server. "
        "Modalidad remota. " + ("Contexto histórico extenso de la oferta v1. " * 25)
    )
    desc_v2 = (
        "Versión 2 actualizada y más corta Fresh-V2-Token enfocada en microservicios Python FastAPI, React y AWS SQS. "
        "Modalidad 100% remota."
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Crear vacante manual con URL y generar documentos cacheados
            resp_v1 = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": shared_url,
                    "title": "Software Engineer V1",
                    "company": "Acme Old",
                    "raw_text": desc_v1,
                },
            )
            assert resp_v1.status_code == 201
            job_id = resp_v1.json()["id"]

            resp_gen_v1 = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert resp_gen_v1.status_code == 200
            old_paths = [Path(d["file_path"]) for d in resp_gen_v1.json()["documents"]]
            assert len(old_paths) == 2
            assert all(p.exists() for p in old_paths)

            # 2. Re-enviar misma URL (incluso con parámetros utm_*) pero con nueva descripción (más corta), título y empresa
            resp_v2 = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": f"{shared_url}?utm_source=linkedin",
                    "title": "Senior Platform Engineer V2",
                    "company": "Acme Renewed",
                    "raw_text": desc_v2,
                },
            )
            assert resp_v2.status_code == 201
            updated_job = resp_v2.json()

            assert updated_job["id"] == job_id
            assert updated_job["title"] == "Senior Platform Engineer V2"
            assert updated_job["company"] == "Acme Renewed"
            assert "Fresh-V2-Token" in updated_job["description_full"]
            assert "Legacy-V1-Token" not in updated_job["description_full"]
            # Artefactos previos invalidados en BD y disco
            assert updated_job["documents"] == []
            assert all(not p.exists() for p in old_paths)

            # Verificar log reused
            manual_logs = [rec.getMessage() for rec in caplog.records if "ManualJobUpsert:" in rec.getMessage()]
            assert any(f"created_vs_reused=reused job_id={job_id}" in m for m in manual_logs)

            # 3. Generar CV/Carta SIN regenerate=True debe regenerar con Fresh-V2-Token (no devolver caché V1)
            calls_before_v2 = len(mock_gemini.recorded_calls)
            resp_gen_v2 = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural", "regenerate": False},
            )
            assert resp_gen_v2.status_code == 200
            assert len(resp_gen_v2.json()["documents"]) == 2
            gen_calls_v2 = mock_gemini.recorded_calls[calls_before_v2:]
            assert len(gen_calls_v2) >= 2
            for call in gen_calls_v2:
                assert "Fresh-V2-Token" in call["user_prompt"]
                assert "Legacy-V1-Token" not in call["user_prompt"]


@pytest.mark.asyncio
async def test_manual_upload_never_collides_with_legacy_confidencial_dedup_hash_row(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    """Una fila histórica con dedup_hash=sha256('confidencial|acerca del empleo') jamás debe secuestrar cargas nuevas."""
    app, mock_gemini = _build_test_app(
        temp_settings=temp_settings,
        tmp_path=tmp_path,
        playwright_manager=playwright_manager,
    )

    async with app.router.lifespan_context(app):
        # Sembrar fila heredada exactamente como existía en SQLite antes del fix
        legacy_id = "legacy-row-0000-0000-000000000001"
        now = datetime.now(timezone.utc)
        async with app.state.db_manager.session_factory() as session:
            session.add(
                JobOfferORM(
                    id=legacy_id,
                    portal="manual",
                    source_mode="manual_text",
                    external_id=None,
                    url="https://www.linkedin.com/jobs/search-results?currentJobId=4496516123",
                    dedup_hash=compute_dedup_hash("Confidencial", "Acerca del empleo"),
                    title="Acerca del empleo",
                    company="Confidencial",
                    description_full=(
                        "Acerca del empleo\nLegacy Previous Offer Marker-OLD-9999. "
                        + ("Texto largo heredado de la vacante anterior. " * 60)
                    ),
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Caso 1: Nueva carga manual SIN URL con mismo título explícito "Acerca del empleo" y sin empresa
            resp_no_url = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "title": "Acerca del empleo",
                    "raw_text": "Nueva vacante Marker-NEW-NOURL en Python, FastAPI y PostgreSQL. 100% remoto.",
                },
            )
            assert resp_no_url.status_code == 201
            job_no_url = resp_no_url.json()
            assert job_no_url["id"] != legacy_id
            assert "Marker-NEW-NOURL" in job_no_url["description_full"]
            assert "Marker-OLD-9999" not in job_no_url["description_full"]

            # Caso 2: Nueva carga manual CON OTRA URL y mismo título explícito "Acerca del empleo" y sin empresa
            resp_other_url = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": "https://www.linkedin.com/jobs/search-results?currentJobId=9999999999",
                    "title": "Acerca del empleo",
                    "raw_text": "Nueva vacante Marker-NEW-OTHERURL en C#, .NET Core y React. 100% remoto.",
                },
            )
            assert resp_other_url.status_code == 201
            job_other_url = resp_other_url.json()
            assert job_other_url["id"] != legacy_id
            assert job_other_url["id"] != job_no_url["id"]
            assert "Marker-NEW-OTHERURL" in job_other_url["description_full"]

            # Generar CV/Carta para la nueva vacante -> nunca contiene Marker-OLD-9999
            calls_before = len(mock_gemini.recorded_calls)
            resp_gen = await client.post(
                f"/api/v1/jobs/{job_other_url['id']}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert resp_gen.status_code == 200
            for call in mock_gemini.recorded_calls[calls_before:]:
                assert "Marker-NEW-OTHERURL" in call["user_prompt"]
                assert "Marker-OLD-9999" not in call["user_prompt"]
