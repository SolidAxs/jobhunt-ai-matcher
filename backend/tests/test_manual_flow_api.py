"""Tests end-to-end del API FastAPI (flujo manual -> match -> 4 PDFs ES/EN -> ZIP -> tracking) sin gastar tokens."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import httpx
import pytest

from app.api.main import create_app
from app.core.config import Settings
from app.domain.services.pii_sanitizer import PIISanitizer
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.llm.factory import LLMRouter
from tests.conftest import DeterministicMockLLMProvider


@pytest.mark.asyncio
async def test_manual_job_end_to_end_flow_zero_tokens(
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)

    mock_gemini = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
    )
    mock_groq = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    mock_openrouter = DeterministicMockLLMProvider(
        provider_name="openrouter",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        cv_config=cv,
    )
    llm_router.register_provider("gemini", mock_gemini)
    llm_router.register_provider("groq", mock_groq)
    llm_router.register_provider("openrouter", mock_openrouter)

    outputs_dir = tmp_path / "outputs"
    app = create_app(
        settings=temp_settings,
        llm_router=llm_router,
        outputs_root=outputs_dir,
        start_playwright_on_startup=True,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Health
            resp_health = await client.get("/api/v1/health")
            assert resp_health.status_code == 200
            health = resp_health.json()
            assert health["status"] == "ok"
            assert health["db_ok"] is True
            assert health["fonts_ready"] is True

            # 2. Catálogo de proveedores LLM (nunca exponer API keys)
            resp_llm = await client.get("/api/v1/llm/providers")
            assert resp_llm.status_code == 200
            llm_info = resp_llm.json()
            assert llm_info["default_provider"] == "gemini"
            assert len(llm_info["providers"]) == 5
            assert "test-secret" not in resp_llm.text

            # 3. Config CV y Sinónimos
            assert (await client.get("/api/v1/config/cv")).status_code == 200
            assert (await client.get("/api/v1/config/synonyms")).status_code == 200

            # 4. Flujo manual con override de proveedor (groq)
            manual_payload = {
                "mode": "text",
                "title": "Senior Full-Stack Engineer (.NET & React)",
                "company": "Nube Finanzas MX",
                "location": "Ciudad de México",
                "salary": "$60,000 MXN",
                "raw_text": (
                    "Buscamos Senior Full-Stack Engineer con experiencia en C#, .NET Core, "
                    "Python, React JS, TypeScript, PostgreSQL, SQL Server, AWS SQS y Docker. "
                    "Esquema 100% remoto para todo México. Deseable experiencia con Kafka."
                ),
                "min_match_score": 70,
                "llm_provider": "groq",
            }
            resp_create = await client.post("/api/v1/jobs/manual", json=manual_payload)
            assert resp_create.status_code == 201
            job = resp_create.json()
            job_id = job["id"]
            assert job["match"]["match_score"] == 88
            assert job["match"]["modalidad_detectada"] == "remoto"
            assert job["match"]["llm_provider"] == "groq"
            assert job["match"]["llm_model"] == "openai/gpt-oss-120b"

            # Verificar que ningún prompt recibido por groq contenía PII
            for call in mock_groq.recorded_calls:
                combined = call["system_prompt"] + "\n" + call["user_prompt"]
                assert PIISanitizer.find_pii_leaks(combined, cv) == []

            # 5. Deduplicación: reenviar misma empresa + título preserva ID
            resp_dup = await client.post("/api/v1/jobs/manual", json=manual_payload)
            assert resp_dup.status_code == 201
            assert resp_dup.json()["id"] == job_id

            # 6. Rematch con OpenRouter
            resp_rematch = await client.post(
                f"/api/v1/jobs/{job_id}/rematch",
                json={"min_match_score": 75, "llm_provider": "openrouter"},
            )
            assert resp_rematch.status_code == 200
            assert resp_rematch.json()["llm_provider"] == "openrouter"

            # 7. Tracking status
            resp_status = await client.patch(
                f"/api/v1/jobs/{job_id}/status",
                json={"tracking_status": "postulado", "user_notes": "CV enviado por portal"},
            )
            assert resp_status.status_code == 200
            assert resp_status.json()["tracking_status"] == "postulado"

            # 8. Listado filtrado
            resp_list = await client.get(
                "/api/v1/jobs",
                params={"min_score": 80, "modality": "remoto", "tracking_status": "postulado"},
            )
            assert resp_list.status_code == 200
            assert resp_list.json()["total"] == 1

            # 9. Generación de los 4 PDFs ES + EN (Modo 1) registrando llm_provider/llm_model
            resp_gen = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={
                    "output_language": "both",
                    "ats_mode": "invisible_layer",
                    "llm_provider": "groq",
                },
            )
            assert resp_gen.status_code == 200
            bundle = resp_gen.json()
            assert len(bundle["documents"]) == 4
            doc_names = {d["file_name"] for d in bundle["documents"]}
            assert any(name.startswith("CV_ES_") for name in doc_names)
            assert any(name.startswith("CV_EN_") for name in doc_names)
            assert any(name.startswith("Carta_ES_") for name in doc_names)
            assert any(name.startswith("Carta_EN_") for name in doc_names)
            for doc in bundle["documents"]:
                assert doc["llm_provider"] == "groq"
                assert doc["llm_model"] == "openai/gpt-oss-120b"
                assert doc["file_size_bytes"] > 5000
                if doc["doc_type"] == "cover_letter":
                    assert doc["plain_text"] is not None
                    assert len(doc["plain_text"]) > 100
                    assert "<" not in doc["plain_text"] and ">" not in doc["plain_text"]
                    assert "Java-Script" not in doc["plain_text"]
                    assert cv.personal_info.full_name in doc["plain_text"]
                else:
                    assert doc["plain_text"] is None

            # Verificar que GET /api/v1/jobs/{job_id} persiste y devuelve plain_text sin regenerar
            resp_detail = await client.get(f"/api/v1/jobs/{job_id}")
            assert resp_detail.status_code == 200
            detail_docs = resp_detail.json()["documents"]
            cover_letters = [d for d in detail_docs if d["doc_type"] == "cover_letter"]
            assert len(cover_letters) == 2
            for cl in cover_letters:
                assert cl["plain_text"] is not None
                assert cv.personal_info.full_name in cl["plain_text"]

            # 10. Descarga individual PDF
            first_doc_id = bundle["documents"][0]["id"]
            resp_dl = await client.get(f"/api/v1/jobs/{job_id}/documents/{first_doc_id}/download")
            assert resp_dl.status_code == 200
            assert resp_dl.headers["content-type"] == "application/pdf"
            assert resp_dl.content.startswith(b"%PDF-")

            # 11. Descarga ZIP con los 4 PDFs
            resp_zip = await client.get(f"/api/v1/jobs/{job_id}/documents/zip")
            assert resp_zip.status_code == 200
            assert resp_zip.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(resp_zip.content)) as zf:
                assert len(zf.namelist()) == 4

            # 12. Eliminación
            resp_del = await client.delete(f"/api/v1/jobs/{job_id}")
            assert resp_del.status_code == 204
            assert (await client.get(f"/api/v1/jobs/{job_id}")).status_code == 404


@pytest.mark.asyncio
async def test_sqlite_migration_adds_plain_text_column_safely(tmp_path: Path) -> None:
    """Verifica migración idempotente ALTER TABLE en una SQLite existente sin columna plain_text."""
    import sqlite3
    from sqlalchemy import text
    from app.infrastructure.database.session import DatabaseManager

    legacy_db = tmp_path / "legacy_jobhunt.db"
    conn = sqlite3.connect(legacy_db)
    try:
        conn.execute(
            """
            CREATE TABLE job_offers (
                id VARCHAR(36) PRIMARY KEY,
                search_run_id VARCHAR(36),
                portal VARCHAR(32) NOT NULL,
                source_mode VARCHAR(32) NOT NULL,
                external_id VARCHAR(128),
                url TEXT UNIQUE,
                dedup_hash VARCHAR(64) NOT NULL UNIQUE,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                salary_raw TEXT,
                location_raw TEXT,
                description_full TEXT NOT NULL,
                published_at_raw TEXT,
                tracking_status VARCHAR(32) NOT NULL,
                user_notes TEXT,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE generated_documents (
                id VARCHAR(36) PRIMARY KEY,
                job_offer_id VARCHAR(36) NOT NULL,
                doc_type VARCHAR(32) NOT NULL,
                language VARCHAR(8) NOT NULL,
                ats_mode VARCHAR(32) NOT NULL,
                llm_provider VARCHAR(32) NOT NULL,
                llm_model VARCHAR(128) NOT NULL,
                output_dir TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                keywords_injected_json TEXT NOT NULL,
                adapted_payload_json TEXT NOT NULL,
                file_size_bytes INTEGER NOT NULL,
                created_at DATETIME NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO generated_documents VALUES (
                'doc-legacy-1', 'job-1', 'cover_letter', 'es', 'invisible_layer',
                'gemini', 'gemini-2.5-flash', 'storage/outputs/x', 'Carta_ES.pdf',
                'storage/outputs/x/Carta_ES.pdf', '[]', '{}', 12345, '2026-12-09 00:00:00'
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    db_manager = DatabaseManager(f"sqlite+aiosqlite:///{legacy_db.as_posix()}")
    try:
        await db_manager.init_db()
        # Ejecutar una segunda vez para confirmar idempotencia
        await db_manager.init_db()

        async with db_manager.session_factory() as session:
            cols_res = await session.execute(text("PRAGMA table_info(generated_documents)"))
            col_names = {row[1] for row in cols_res.fetchall()}
            assert "plain_text" in col_names

            row_res = await session.execute(
                text("SELECT id, plain_text FROM generated_documents WHERE id = 'doc-legacy-1'")
            )
            row = row_res.fetchone()
            assert row is not None
            assert row[0] == "doc-legacy-1"
            assert row[1] is None
    finally:
        await db_manager.close()
