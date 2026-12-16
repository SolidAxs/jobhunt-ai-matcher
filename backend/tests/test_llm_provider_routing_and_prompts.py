"""Tests de contrato Pydantic, propagación estricta de llm_provider/llm_model, sin fallback silencioso y presupuesto de tokens."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import yaml

from app.api.main import create_app
from app.core.config import Settings
from app.core.exceptions import LLMGenerationError, LLMRateLimitError
from app.domain.models.document import AdaptedCVPayload, AdaptedCoverLetterPayload
from app.domain.models.match import JobMatchLLMOutput
from app.domain.services.modality_detector import ModalityDetector
from app.domain.services.pii_sanitizer import PIISanitizer
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.llm.factory import LLMRouter, estimate_approx_tokens
from app.infrastructure.llm.prompts import (
    MAX_COVER_LETTER_JOB_DESC_CHARS,
    MAX_CV_JOB_DESC_CHARS,
    MAX_MATCH_JOB_DESC_CHARS,
    build_cover_letter_prompts,
    build_cv_adaptation_prompts,
    build_match_prompts,
)
from tests.conftest import DeterministicMockLLMProvider


def _make_groq_default_settings(tmp_path: Path) -> Settings:
    """Configura groq como DEFAULT_LLM_PROVIDER y primero en fallback para probar que nunca se usa cuando hay override."""
    db_file = tmp_path / "routing_test.db"
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        default_llm_provider="groq",
        llm_fallback_order="groq,gemini,openrouter",
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-2.5-flash",
        groq_api_key="test-groq-key",
        groq_model="openai/gpt-oss-120b",
        openrouter_api_key="test-openrouter-key",
        openrouter_model="meta-llama/llama-3.3-70b-instruct:free",
        openai_api_key="",
        ollama_enabled=False,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
    )


async def _create_sample_job(client: httpx.AsyncClient, *, llm_provider: str = "gemini") -> str:
    resp = await client.post(
        "/api/v1/jobs/manual",
        json={
            "mode": "text",
            "title": "Senior Backend & Integrations Engineer",
            "company": "Nube Pagos MX",
            "location": "Remoto, México",
            "raw_text": (
                "Buscamos Senior Backend Engineer con C#, .NET Core, Python, FastAPI, "
                "PostgreSQL, AWS SQS y Docker. Modalidad 100% remoto."
            ),
            "min_match_score": 70,
            "llm_provider": llm_provider,
            "llm_model": None,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_provider", "expected_default_model"),
    [
        ("gemini", "gemini-2.5-flash"),
        ("openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
    ],
)
async def test_generate_documents_exact_payload_uses_only_requested_provider_and_default_model(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    requested_provider: str,
    expected_default_model: str,
) -> None:
    """Envía el payload exacto del frontend y verifica que SOLO se invoca el proveedor pedido con su modelo default."""
    settings = _make_groq_default_settings(tmp_path)
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(settings, transient_retry_delay_s=0.0)

    spy_gemini = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
    )
    spy_openrouter = DeterministicMockLLMProvider(
        provider_name="openrouter",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        cv_config=cv,
    )
    spy_groq = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    llm_router.register_provider("gemini", spy_gemini)
    llm_router.register_provider("openrouter", spy_openrouter)
    llm_router.register_provider("groq", spy_groq)

    spies = {"gemini": spy_gemini, "openrouter": spy_openrouter, "groq": spy_groq}

    app = create_app(
        settings=settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        start_playwright_on_startup=True,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _create_sample_job(client, llm_provider=requested_provider)
            for spy in spies.values():
                spy.recorded_calls.clear()

            exact_payload = {
                "output_language": "es",
                "ats_mode": "safe_natural",
                "regenerate": True,
                "llm_provider": requested_provider,
                "llm_model": None,
            }
            with caplog.at_level("INFO"):
                resp = await client.post(f"/api/v1/jobs/{job_id}/generate", json=exact_payload)

            assert resp.status_code == 200, resp.text
            bundle = resp.json()
            assert len(bundle["documents"]) == 2

            for doc in bundle["documents"]:
                assert doc["llm_provider"] == requested_provider
                assert doc["llm_model"] == expected_default_model

            # Solo se llamó al proveedor solicitado (CV [+ reintento VeracityGuard si aplica] + Carta)
            target_spy = spies[requested_provider]
            assert len(target_spy.recorded_calls) >= 2
            assert {c["response_model"] for c in target_spy.recorded_calls} == {
                "AdaptedCVPayload",
                "AdaptedCoverLetterPayload",
            }
            assert all(c["provider"] == requested_provider for c in target_spy.recorded_calls)
            assert all(c["model"] == expected_default_model for c in target_spy.recorded_calls)

            # Groq y el otro proveedor NUNCA se invocan
            assert len(spy_groq.recorded_calls) == 0
            other = "openrouter" if requested_provider == "gemini" else "gemini"
            assert len(spies[other].recorded_calls) == 0

            # Log estructurado de resolución y tokens aproximados
            expected_log_prefix = (
                f"requested=({requested_provider}, None) -> "
                f"resolved=({requested_provider}, {expected_default_model}) | approx_tokens="
            )
            assert any(expected_log_prefix in rec.message for rec in caplog.records)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_provider", "exc_to_raise", "expected_status", "expected_msg_part"),
    [
        (
            "gemini",
            LLMRateLimitError("Gemini HTTP 429 / cuota agotada (gemini-2.5-flash): quota exceeded"),
            429,
            "Gemini HTTP 429",
        ),
        (
            "openrouter",
            LLMRateLimitError("openrouter HTTP 429 / rate-limit (meta-llama/llama-3.3-70b-instruct:free): rate limited"),
            429,
            "openrouter HTTP 429",
        ),
        (
            "gemini",
            LLMGenerationError("Error en Gemini (gemini-2.5-flash): API key invalid"),
            502,
            "Error en Gemini",
        ),
        (
            "openrouter",
            LLMGenerationError("Error en proveedor 'openrouter' (meta-llama/llama-3.3-70b-instruct:free): upstream 404"),
            502,
            "Error en proveedor 'openrouter'",
        ),
    ],
)
async def test_generate_documents_explicit_provider_failure_propagates_real_error_never_calls_groq(
    tmp_path: Path,
    requested_provider: str,
    exc_to_raise: Exception,
    expected_status: int,
    expected_msg_part: str,
) -> None:
    """Cuando el proveedor explícito falla (429 o 502), NO hace fallback a groq y propaga su error real."""
    settings = _make_groq_default_settings(tmp_path)
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(settings, transient_retry_delay_s=0.0)

    # Primero creamos la vacante con un proveedor OK, luego hacemos fallar al proveedor objetivo
    spy_gemini = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
    )
    spy_openrouter = DeterministicMockLLMProvider(
        provider_name="openrouter",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        cv_config=cv,
    )
    spy_groq = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    llm_router.register_provider("gemini", spy_gemini)
    llm_router.register_provider("openrouter", spy_openrouter)
    llm_router.register_provider("groq", spy_groq)

    spies = {"gemini": spy_gemini, "openrouter": spy_openrouter, "groq": spy_groq}

    app = create_app(
        settings=settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _create_sample_job(client, llm_provider=requested_provider)
            for spy in spies.values():
                spy.recorded_calls.clear()

            # Activar fallo real solo en el proveedor seleccionado
            spies[requested_provider]._fail_with = exc_to_raise

            exact_payload = {
                "output_language": "es",
                "ats_mode": "safe_natural",
                "regenerate": True,
                "llm_provider": requested_provider,
                "llm_model": None,
            }
            resp = await client.post(f"/api/v1/jobs/{job_id}/generate", json=exact_payload)

            assert resp.status_code == expected_status, resp.text
            detail = resp.json()["detail"]
            assert expected_msg_part in detail
            assert "groq" not in detail.lower()
            assert "413" not in detail

            # Solo se llamó al proveedor seleccionado; groq jamás fue tocado
            assert len(spies[requested_provider].recorded_calls) == 1
            assert len(spy_groq.recorded_calls) == 0


@pytest.mark.asyncio
async def test_generate_documents_veracity_retry_keeps_explicit_provider_and_rejects_extra_fields(
    tmp_path: Path,
) -> None:
    """Verifica: (1) extra='forbid' rechaza campos mal nombrados con 422, (2) el reintento de VeracityGuard
    conserva el proveedor y modelo explícitos sin invocar nunca a groq."""
    settings = _make_groq_default_settings(tmp_path)
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(settings, transient_retry_delay_s=0.0)

    class ViolatesOnceProvider(DeterministicMockLLMProvider):
        def __init__(self, **kwargs) -> None:
            super().__init__(**kwargs)
            self._violated_once = False

        async def generate_structured(self, *, system_prompt, user_prompt, response_model, model=None, temperature=0.2):  # type: ignore[override]
            res = await super().generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
                model=model,
                temperature=temperature,
            )
            if response_model is AdaptedCVPayload and not self._violated_once:
                self._violated_once = True
                dirty = res.data.model_copy(deep=True)
                dirty.professional_summary += " Experiencia productiva con Apache Kafka."
                return res.__class__(data=dirty, provider=res.provider, model=res.model)
            return res

    spy_openrouter = ViolatesOnceProvider(
        provider_name="openrouter",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        cv_config=cv,
    )
    spy_groq = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    llm_router.register_provider("openrouter", spy_openrouter)
    llm_router.register_provider("groq", spy_groq)

    app = create_app(
        settings=settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        start_playwright_on_startup=True,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _create_sample_job(client, llm_provider="openrouter")
            spy_openrouter.recorded_calls.clear()
            spy_groq.recorded_calls.clear()

            # 1. Campo no reconocido -> 422 (extra="forbid")
            bad_resp = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={
                    "output_language": "es",
                    "ats_mode": "safe_natural",
                    "regenerate": True,
                    "provider": "openrouter",  # mismatch silencioso prohibido
                },
            )
            assert bad_resp.status_code == 422

            # 2. Generación con reintento de VeracityGuard: 2 llamadas CV + 1 Carta = 3 en openrouter, 0 en groq
            ok_resp = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={
                    "output_language": "es",
                    "ats_mode": "safe_natural",
                    "regenerate": True,
                    "llm_provider": "openrouter",
                    "llm_model": None,
                },
            )
            assert ok_resp.status_code == 200, ok_resp.text
            assert len(spy_openrouter.recorded_calls) == 3
            assert all(
                c["model"] == "meta-llama/llama-3.3-70b-instruct:free"
                for c in spy_openrouter.recorded_calls
            )
            assert len(spy_groq.recorded_calls) == 0


def test_compact_yaml_prompts_stay_below_6000_tokens_even_with_huge_job_description() -> None:
    """Verifica que CV, Carta y Match serializan en YAML compacto, recortan vacantes largas,
    no filtran PII ni synonyms_map.json, y se mantienen debajo de 6,000 tokens totales incluso en Groq."""
    cv, _, _ = ConfigRepository().load_cv()
    huge_desc = (
        "Buscamos Senior Full-Stack & Backend Engineer con experiencia sólida en C#, .NET Core, "
        "ASP.NET Core Web API, Python, FastAPI, React, TypeScript, PostgreSQL, SQL Server, "
        "AWS SQS, Microsoft Azure y Docker. Modalidad 100% remoto en México. "
    ) * 100  # ~21,600 caracteres crudos

    sys_cv, usr_cv = build_cv_adaptation_prompts(
        cv=cv,
        language="es",
        job_title="Senior Backend & Integrations Engineer",
        company="Empresa Grande MX",
        job_description=huge_desc,
        match_detail=None,
        ats_mode="safe_natural",
    )
    sys_cl, usr_cl = build_cover_letter_prompts(
        cv=cv,
        language="es",
        job_title="Senior Backend & Integrations Engineer",
        company="Empresa Grande MX",
        job_description=huge_desc,
        match_detail=None,
    )
    heur = ModalityDetector.analyze(huge_desc)
    sys_m, usr_m = build_match_prompts(
        cv=cv,
        job_title="Senior Backend & Integrations Engineer",
        company="Empresa Grande MX",
        location_raw="Remoto",
        description_full=huge_desc,
        heuristics=heur,
        min_match_score=70,
    )

    cv_tokens = estimate_approx_tokens(sys_cv, usr_cv, AdaptedCVPayload, "groq")
    cl_tokens = estimate_approx_tokens(sys_cl, usr_cl, AdaptedCoverLetterPayload, "groq")
    match_tokens = estimate_approx_tokens(sys_m, usr_m, JobMatchLLMOutput, "groq")

    assert cv_tokens < 6000, f"Prompt CV excede 6000 tokens en Groq: {cv_tokens}"
    assert cl_tokens < 6000, f"Prompt Carta excede 6000 tokens en Groq: {cl_tokens}"
    assert match_tokens < 6000, f"Prompt Match excede 6000 tokens en Groq: {match_tokens}"

    # Verificar que los user_prompts son YAML compacto (no JSON indentado con llaves)
    assert not usr_cv.lstrip().startswith("{")
    assert not usr_cl.lstrip().startswith("{")
    assert not usr_m.lstrip().startswith("{")

    parsed_cv = yaml.safe_load(usr_cv)
    parsed_cl = yaml.safe_load(usr_cl)
    parsed_m = yaml.safe_load(usr_m)

    assert len(parsed_cv["target_vacancy"]["description"]) <= MAX_CV_JOB_DESC_CHARS
    assert len(parsed_cl["target_vacancy"]["description"]) <= MAX_COVER_LETTER_JOB_DESC_CHARS
    assert len(parsed_m["vacancy"]["description_full"]) <= MAX_MATCH_JOB_DESC_CHARS

    # Sin fugas de PII y sin inyectar synonyms_map.json entero
    for combined in (sys_cv + "\n" + usr_cv, sys_cl + "\n" + usr_cl, sys_m + "\n" + usr_m):
        assert PIISanitizer.find_pii_leaks(combined, cv) == []
        assert "Java-Script" not in combined
        assert "DotNet Core" not in combined
