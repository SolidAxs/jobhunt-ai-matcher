"""Tests de ModalityDetector, VeracityGuard, ATSSynonymEngine y LLMRouter fallback 429."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.exceptions import LLMRateLimitError, LLMTransientError
from app.domain.models.match import JobMatchLLMOutput
from app.domain.services.modality_detector import ModalityDetector
from app.domain.services.synonym_engine import ATSSynonymEngine
from app.domain.services.veracity_guard import VeracityGuard, sanitize_highlight_html
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.llm.factory import LLMRouter
from tests.conftest import (
    DeterministicMockLLMProvider,
    build_sample_cover_letter_payload,
    build_sample_cv_payload,
)


def test_modality_detector_positives_negations_and_language() -> None:
    remote_es = ModalityDetector.analyze(
        "Buscamos desarrollador .NET con experiencia en SQL Server. Ofrecemos empleo a distancia y trabajo remoto."
    )
    assert remote_es.modality_hint == "remoto"
    assert remote_es.negation_detected is False
    assert remote_es.language_hint == "es"
    assert len(remote_es.evidence_snippets) >= 1

    negated_onsite = ModalityDetector.analyze(
        "Requisitos: experiencia en React y Python. Esta vacante es 100% presencial en CDMX, no remoto y sin home office."
    )
    assert negated_onsite.modality_hint == "presencial"
    assert negated_onsite.negation_detected is True

    hybrid = ModalityDetector.analyze(
        "Position: Senior Software Engineer. Requirements: strong experience in C# and React. Hybrid: 2 days in office."
    )
    assert hybrid.modality_hint == "hibrido"
    assert hybrid.language_hint == "en"

    bilingual = ModalityDetector.analyze(
        "Requisitos y experiencia en desarrollo de software. We are looking for a strong software engineer with requirements and benefits for our team."
    )
    assert bilingual.language_hint == "bilingue"


def test_veracity_guard_blocks_hard_constraints_without_false_positives() -> None:
    cv, _, _ = ConfigRepository().load_cv()
    guard = VeracityGuard(cv.hard_constraints)

    # Debe bloquear cada tecnología prohibida
    assert guard.find_violations("Experiencia productiva en Apache Kafka y Kubernetes") != []
    assert guard.find_violations("Microfrontends con Module Federation y Single-SPA") != []
    assert guard.find_violations("Serverless con AWS Lambda y Golang") != []
    assert guard.find_violations("Pruebas E2E en producción con Cypress y Selenium") != []
    assert guard.find_violations("Backend en Java con Spring Boot") != []
    assert guard.find_violations("Nivel de inglés C1 avanzado") != []
    assert guard.find_violations("Desarrollo productivo en PHP") != []

    # No debe marcar falsos positivos sobre skills reales (incluyendo Playwright para automatización/PDF)
    assert guard.find_violations("JavaScript, Java-Script, Java Script, TypeScript y ReactJS") == []
    assert guard.find_violations("Docker, AWS SQS FIFO, Amazon EC2, Azure Functions, RabbitMQ") == []
    assert guard.find_violations("Renderizado programático HTML/CSS a PDF con Jinja2 y Playwright") == []
    assert guard.find_violations("Inglés Intermedio (B1) con lectura técnica fluida") == []

    # Sanitización estricta: elimina TODA etiqueta HTML (incluido <strong>) y Markdown (**, __, `)
    cleaned_html = sanitize_highlight_html(
        "Diseñé <strong>ASP.NET Core</strong> con **Angular**, <b>C#</b>, <em>TypeScript</em>, "
        "__PostgreSQL__ y `Docker` <script>alert(1)</script> y <div>ok</div>"
    )
    assert "ASP.NET Core" in cleaned_html
    assert "Angular" in cleaned_html
    assert "PostgreSQL" in cleaned_html
    assert "Docker" in cleaned_html
    for forbidden_markup in ("<strong", "</strong>", "<b>", "<em>", "<script>", "<div>", "**", "__", "`"):
        assert forbidden_markup not in cleaned_html

    # En carta de presentación permite puente honesto para Kafka pero bloquea reclamo directo
    honest_letter = build_sample_cover_letter_payload(lang="es", company="Acme", job_title="Backend")
    assert guard.validate_cover_letter(honest_letter) == []

    dishonest_letter = honest_letter.model_copy(
        update={"body_paragraph": "Tengo 5 años liderando clústeres de Kubernetes y Spring Boot en producción."}
    )
    assert len(guard.validate_cover_letter(dishonest_letter)) >= 2


def test_ats_synonym_engine_expands_confirmed_and_blocks_forbidden() -> None:
    cv, _, _ = ConfigRepository().load_cv()
    synonyms = ConfigRepository().load_synonyms()
    guard = VeracityGuard(cv.hard_constraints)
    engine = ATSSynonymEngine(cv, synonyms, guard)

    keywords = engine.build_keywords(
        job_title="Senior Full-Stack Engineer (.NET + React + JavaScript)",
        job_description="Buscamos perfil experto en React JS, JavaScript, .NET Core, PostgreSQL, SQL Server y AWS SQS. Deseable Kafka y Kubernetes.",
        matched_skills=["React", "JavaScript", ".NET Core", "PostgreSQL", "AWS SQS"],
        llm_suggested_synonyms=["React.JS", "Apache Kafka", "Kubernetes", "DotNet"],
    )

    assert "ReactJS" in keywords
    assert "React.js" in keywords
    assert "Java-Script" in keywords
    assert "SQS FIFO" in keywords
    # Sin duplicados case-insensitive ("SQL" aparece en SQL Server y PostgreSQL)
    lower_list = [k.lower() for k in keywords]
    assert len(lower_list) == len(set(lower_list))
    # Jamás debe inyectar tecnologías prohibidas
    assert all("kafka" not in k.lower() for k in keywords)
    assert all("kubernetes" not in k.lower() for k in keywords)

    # Modo 2: desacoplado de synonyms_map.json (sin keyword stuffing entre paréntesis)
    cv_payload = build_sample_cv_payload(cv, "es")
    enriched = engine.enrich_skill_categories_natural(
        categories=cv_payload.skill_categories,
        job_title="Senior Full-Stack Engineer",
        job_description="React JS, JavaScript, TypeScript, .NET Core",
    )
    frontend_cat = next(c for c in enriched if c.label == "Frontend")
    assert "React JS" in frontend_cat.items
    assert "JavaScript" in frontend_cat.items
    assert all("(" not in item for item in frontend_cat.items)


@pytest.mark.asyncio
async def test_llm_router_fallback_on_429_and_hides_api_keys(temp_settings: Settings) -> None:
    router = LLMRouter(temp_settings)
    providers_resp = router.list_providers()
    serialized = providers_resp.model_dump_json()

    # Nunca debe exponer ninguna API key
    assert "test-secret-gemini-key" not in serialized
    assert "test-secret-groq-key" not in serialized
    assert "test-secret-openrouter-key" not in serialized
    assert providers_resp.default_provider == "gemini"
    assert len(providers_resp.providers) == 5

    # Simular HTTP 429 en gemini -> debe conmutar automáticamente a groq según LLM_FALLBACK_ORDER
    cv, _, _ = ConfigRepository().load_cv()
    router.register_provider(
        "gemini",
        DeterministicMockLLMProvider(
            provider_name="gemini",
            default_model="gemini-2.5-flash",
            cv_config=cv,
            fail_with=LLMRateLimitError("HTTP 429 quota exceeded"),
        ),
    )
    router.register_provider(
        "groq",
        DeterministicMockLLMProvider(
            provider_name="groq",
            default_model="openai/gpt-oss-120b",
            cv_config=cv,
        ),
    )

    result = await router.generate_structured(
        system_prompt="test",
        user_prompt='{"vacancy": {"title": "Dev", "company": "Co", "description_full": "Trabajo 100% remoto en .NET"}}',
        response_model=JobMatchLLMOutput,
    )
    assert result.provider == "groq"
    assert result.model == "openai/gpt-oss-120b"
    assert result.data.match_score == 88


@pytest.mark.asyncio
async def test_llm_router_retry_and_fallback_on_503_and_transient_errors(
    temp_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    sample_prompt = '{"vacancy": {"title": "Dev", "company": "Co", "description_full": "Trabajo 100% remoto en .NET"}}'

    # 1. Proveedor primario falla siempre con 503 UNAVAILABLE -> hace 1 reintento breve y cae a groq
    router = LLMRouter(temp_settings, transient_retry_delay_s=0.01)
    gemini_503 = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
        fail_with=LLMTransientError(
            "503 UNAVAILABLE: This model is currently experiencing high demand.",
            reason_code="503 UNAVAILABLE",
            retryable_same_provider=True,
        ),
    )
    groq_ok = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    router.register_provider("gemini", gemini_503)
    router.register_provider("groq", groq_ok)

    with caplog.at_level("WARNING"):
        result = await router.generate_structured(
            system_prompt="test",
            user_prompt=sample_prompt,
            response_model=JobMatchLLMOutput,
        )

    assert result.provider == "groq"
    assert result.model == "openai/gpt-oss-120b"
    assert len(gemini_503.recorded_calls) == 2  # 1 intento inicial + 1 reintento breve por 503
    assert len(groq_ok.recorded_calls) == 1
    assert any("gemini (503 UNAVAILABLE) -> fallback a groq" in rec.message for rec in caplog.records)

    # 2. Proveedor primario falla 1 vez con 503/timeout y se recupera en el reintento -> no cambia de proveedor
    class FlakyOnceProvider(DeterministicMockLLMProvider):
        def __init__(self, **kwargs) -> None:
            super().__init__(**kwargs)
            self._failed_once = False

        async def generate_structured(self, **kwargs):  # type: ignore[override]
            if not self._failed_once:
                self._failed_once = True
                self.recorded_calls.append(kwargs)
                raise TimeoutError("Read timed out while contacting Gemini")
            return await super().generate_structured(**kwargs)

    router_retry_ok = LLMRouter(temp_settings, transient_retry_delay_s=0.01)
    flaky_gemini = FlakyOnceProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
    )
    router_retry_ok.register_provider("gemini", flaky_gemini)
    router_retry_ok.register_provider("groq", groq_ok)

    retry_res = await router_retry_ok.generate_structured(
        system_prompt="test",
        user_prompt=sample_prompt,
        response_model=JobMatchLLMOutput,
    )
    assert retry_res.provider == "gemini"
    assert len(flaky_gemini.recorded_calls) == 2

    # 3. Error 502 en gemini y error de conexión en groq -> cae al tercero (openrouter)
    router_chain = LLMRouter(temp_settings, transient_retry_delay_s=0.01)
    router_chain.register_provider(
        "gemini",
        DeterministicMockLLMProvider(
            provider_name="gemini",
            default_model="gemini-2.5-flash",
            cv_config=cv,
            fail_with=RuntimeError("HTTP 502 Bad Gateway"),
        ),
    )
    router_chain.register_provider(
        "groq",
        DeterministicMockLLMProvider(
            provider_name="groq",
            default_model="openai/gpt-oss-120b",
            cv_config=cv,
            fail_with=ConnectionError("Connection reset by peer"),
        ),
    )
    router_chain.register_provider(
        "openrouter",
        DeterministicMockLLMProvider(
            provider_name="openrouter",
            default_model="meta-llama/llama-3.3-70b-instruct:free",
            cv_config=cv,
        ),
    )
    chain_res = await router_chain.generate_structured(
        system_prompt="test",
        user_prompt=sample_prompt,
        response_model=JobMatchLLMOutput,
    )
    assert chain_res.provider == "openrouter"
