"""Fixtures compartidos para pytest en Windows (ProactorEventLoop + MockLLMProvider sin tokens)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, TypeVar

import pytest
import pytest_asyncio
import yaml
from pydantic import BaseModel

from app.core.config import LLMProviderType, Settings
from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import (
    AdaptedCVPayload,
    AdaptedCoverLetterPayload,
    AdaptedExperienceItem,
    AdaptedSkillCategory,
)
from app.domain.models.match import JobMatchLLMOutput
from app.domain.ports.llm_provider import BaseLLMProvider, LLMResult
from app.domain.services.modality_detector import ModalityDetector
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.playwright_manager import PlaywrightManager

if sys.platform == "win32" and sys.version_info < (3, 14):
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

T = TypeVar("T", bound=BaseModel)


class DeterministicMockLLMProvider(BaseLLMProvider):
    """Mock determinista de BaseLLMProvider que no consume tokens ni realiza llamadas de red."""

    def __init__(
        self,
        *,
        provider_name: LLMProviderType = "gemini",
        default_model: str = "mock-model-v1",
        cv_config: BaseCVConfig | None = None,
        fail_with: Exception | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.default_model = default_model
        self._cv = cv_config or ConfigRepository().load_cv()[0]
        self._fail_with = fail_with
        self.recorded_calls: list[dict[str, Any]] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model: str | None = None,
        temperature: float = 0.2,
    ) -> LLMResult[T]:
        active_model = model or self.default_model
        self.recorded_calls.append(
            {
                "provider": self.provider_name,
                "model": active_model,
                "response_model": response_model.__name__,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        if self._fail_with is not None:
            raise self._fail_with

        raw_block = user_prompt.split("\n\n[CORRECCIÓN", 1)[0]
        try:
            payload_dict = json.loads(raw_block)
        except json.JSONDecodeError:
            payload_dict = yaml.safe_load(raw_block)

        if response_model is JobMatchLLMOutput:
            vacancy = payload_dict["vacancy"]
            heur = ModalityDetector.analyze(vacancy["description_full"])
            evidence = (
                heur.evidence_snippets[0]
                if heur.evidence_snippets
                else "No especificado en la descripción"
            )
            data: BaseModel = JobMatchLLMOutput(
                match_score=88,
                encaja=True,
                modalidad_detectada=heur.modality_hint,
                evidencia_modalidad=evidence,
                idioma_detectado=heur.language_hint,
                skills_coincidentes=[
                    "C#",
                    ".NET Core",
                    "ASP.NET Core Web API",
                    "Python",
                    "React",
                    "TypeScript",
                    "JavaScript",
                    "PostgreSQL",
                    "SQL Server",
                    "AWS SQS",
                    "Docker",
                ],
                brechas_detectadas=["Apache Kafka (deseable)"],
                transferable_bridges_aplicables=[
                    self._cv.hard_constraints.transferable_bridges["Kafka"]
                ],
                razonamiento_breve=(
                    "Excelente encaje técnico en C#/.NET Core, Python, React/TypeScript, PostgreSQL/SQL Server "
                    "y mensajería asíncrona con AWS SQS/RabbitMQ."
                ),
            )
            return LLMResult(data=data, provider=self.provider_name, model=active_model)  # type: ignore[arg-type]

        if response_model is AdaptedCVPayload:
            lang = payload_dict["target_language"]
            data = build_sample_cv_payload(self._cv, lang)
            return LLMResult(data=data, provider=self.provider_name, model=active_model)  # type: ignore[arg-type]

        if response_model is AdaptedCoverLetterPayload:
            lang = payload_dict["target_language"]
            vacancy = payload_dict["target_vacancy"]
            data = build_sample_cover_letter_payload(
                lang=lang,
                company=vacancy["company"],
                job_title=vacancy["title"],
            )
            return LLMResult(data=data, provider=self.provider_name, model=active_model)  # type: ignore[arg-type]

        raise ValueError(f"Modelo no soportado por DeterministicMockLLMProvider: {response_model}")


def build_sample_cv_payload(cv: BaseCVConfig, lang: str) -> AdaptedCVPayload:
    if lang == "es":
        experiences = [
            AdaptedExperienceItem(
                company="FourITech",
                role="Senior Full-Stack & Integrations Engineer",
                period="Feb 2026 - Presente",
                location="Remoto, México",
                highlights_html=[
                    "Diseñé y construí desde cero un middleware empresarial en <strong>ASP.NET Core (.NET 10)</strong>, Worker Services y <strong>PostgreSQL</strong> bajo <strong>Clean Architecture</strong> para sincronizar <strong>13 clínicas</strong> con NetSuite ERP.",
                    "Implementé desacoplamiento asíncrono con <strong>AWS SQS (colas FIFO)</strong>, respuestas 202 Accepted, concurrencia controlada, auditoría transaccional en PostgreSQL y contenerización con <strong>Docker</strong>.",
                    "Desarrollé y mantuve plataformas web (Maka Vet y Maka Recompensas) con <strong>React</strong>, <strong>Next.js (PWA)</strong>, .NET y <strong>TypeScript</strong>, integrando SendGrid y webhooks de HubSpot.",
                ],
            ),
            AdaptedExperienceItem(
                company="Trinum Solutions",
                role="Backend & Integrations Developer",
                period="Ago 2023 - Ene 2026",
                location="México",
                highlights_html=[
                    "Lideré la migración y automatización operativa de más de <strong>300 complejos Cinemex</strong> hacia POS A1 utilizando <strong>Python (Pandas, SQLAlchemy)</strong> y <strong>.NET</strong>, reduciendo tiempos operativos y errores manuales.",
                    "Construí middleware de pasarelas de pago en <strong>.NET</strong>, PHP y Delphi integrando pinpads MIT y autocobro con mensajería asíncrona (<strong>RabbitMQ</strong> y <strong>AWS SQS</strong>).",
                    "Implementé automatización de reportes masivos serverless mediante <strong>Azure Functions</strong> y Azure Blob Storage.",
                ],
            ),
            AdaptedExperienceItem(
                company="Bahia",
                role="Full-Stack Developer",
                period="Ene 2019 - Jul 2023",
                location="México",
                highlights_html=[
                    "Desarrollé portales transaccionales y APIs REST en <strong>.NET</strong>, <strong>Angular</strong>, <strong>React</strong> y PHP para clientes de alto volumen como TeleVia y Caja Popular Mexicana.",
                    "Optimicé consultas críticas y procedimientos almacenados en <strong>SQL Server</strong> y Oracle con <strong>Entity Framework Core</strong> y <strong>Dapper</strong>.",
                ],
            ),
            AdaptedExperienceItem(
                company="Aslogic S.A. de C.V.",
                role="Full-Stack Developer",
                period="Sep 2016 - Abr 2018",
                location="México",
                highlights_html=[
                    "Desarrollé servicios web en <strong>.NET Core</strong> y ASP.NET MVC para timbrado y procesamiento masivo de CFDIs de nómina.",
                    "Construí interfaces web en <strong>JavaScript</strong> y <strong>React</strong> optimizando consultas sobre <strong>SQL Server</strong>.",
                ],
            ),
        ]
        skill_categories = [
            AdaptedSkillCategory(
                label="Backend",
                items=["C#", ".NET Core", "ASP.NET Core Web API", "Entity Framework Core", "Dapper", "Python", "FastAPI", "Flask", "PHP"],
            ),
            AdaptedSkillCategory(
                label="Frontend",
                items=["React", "Next.js", "Angular", "TypeScript", "JavaScript", "HTML5", "CSS3", "Tailwind CSS"],
            ),
            AdaptedSkillCategory(
                label="Bases de Datos",
                items=["SQL Server", "PostgreSQL", "MySQL", "Oracle", "MongoDB"],
            ),
            AdaptedSkillCategory(
                label="Cloud, Arquitectura & DevOps",
                items=["Microsoft Azure", "Azure Functions", "AWS", "AWS SQS", "RabbitMQ", "Redis", "Docker", "Clean Architecture", "REST API", "CI/CD", "Git"],
            ),
        ]
        return AdaptedCVPayload(
            language="es",
            target_role_subtitle="Ingeniero en Software Senior Full-Stack (.NET, Python, React, Cloud)",
            professional_summary=cv.summaries.es.strip(),
            experiences=experiences,
            skill_categories=skill_categories,
            featured_projects=cv.featured_projects[:3],
            education=cv.education,
            certifications=cv.certifications,
            languages=cv.languages,
            llm_suggested_confirmed_synonyms=["ReactJS", "DotNet Core", "Java-Script"],
        )

    # Versión EN idiomática y natural (no traducción literal)
    experiences_en = [
        AdaptedExperienceItem(
            company="FourITech",
            role="Senior Full-Stack & Integrations Engineer",
            period="Feb 2026 - Present",
            location="Remote, Mexico",
            highlights_html=[
                "Architected and delivered a mission-critical enterprise integration middleware in <strong>ASP.NET Core (.NET 10)</strong>, Worker Services, and <strong>PostgreSQL</strong> using <strong>Clean Architecture</strong> to synchronize <strong>13 clinics</strong> with NetSuite ERP.",
                "Engineered asynchronous decoupling with <strong>AWS SQS (FIFO queues)</strong>, 202 Accepted workflows, controlled concurrency, PostgreSQL transactional auditing, OAuth 1.0 TBA / JWT auth, and <strong>Docker</strong> containerization.",
                "Delivered and maintained customer loyalty platforms (Maka Vet and Maka Recompensas) using <strong>React</strong>, <strong>Next.js (PWA)</strong>, .NET, and <strong>TypeScript</strong>, integrating SendGrid transactional email and HubSpot webhooks.",
            ],
        ),
        AdaptedExperienceItem(
            company="Trinum Solutions",
            role="Backend & Integrations Developer",
            period="Aug 2023 - Jan 2026",
            location="Mexico",
            highlights_html=[
                "Led operational migration and automation across <strong>300+ Cinemex cinema complexes</strong> to POS A1 using <strong>Python (Pandas, SQLAlchemy)</strong> and <strong>.NET</strong>, significantly reducing processing times and manual errors nationwide.",
                "Built and maintained payment gateway middleware in <strong>.NET</strong>, PHP, and Delphi integrating MIT pinpad terminals and cash self-checkout kiosks via <strong>RabbitMQ</strong> and <strong>AWS SQS</strong>.",
                "Implemented serverless reporting pipelines leveraging <strong>Azure Functions</strong> and Azure Blob Storage.",
            ],
        ),
        AdaptedExperienceItem(
            company="Bahia",
            role="Full-Stack Developer",
            period="Jan 2019 - Jul 2023",
            location="Mexico",
            highlights_html=[
                "Built and maintained high-volume transactional portals and REST APIs in <strong>.NET</strong>, <strong>Angular</strong>, <strong>React</strong>, and PHP for enterprise clients including TeleVia and Caja Popular Mexicana.",
                "Optimized mission-critical queries, stored procedures, and data access layers in <strong>SQL Server</strong> and Oracle using <strong>Entity Framework Core</strong> and <strong>Dapper</strong>.",
            ],
        ),
        AdaptedExperienceItem(
            company="Aslogic S.A. de C.V.",
            role="Full-Stack Developer",
            period="Sep 2016 - Apr 2018",
            location="Mexico",
            highlights_html=[
                "Engineered .NET Core and ASP.NET MVC web services for high-volume payroll CFDI stamping and processing.",
                "Built responsive web interfaces with <strong>JavaScript</strong> and <strong>React</strong> while tuning complex <strong>SQL Server</strong> queries.",
            ],
        ),
    ]
    skill_categories_en = [
        AdaptedSkillCategory(
            label="Backend",
            items=["C#", ".NET Core", "ASP.NET Core Web API", "Entity Framework Core", "Dapper", "Python", "FastAPI", "Flask", "PHP"],
        ),
        AdaptedSkillCategory(
            label="Frontend",
            items=["React", "Next.js", "Angular", "TypeScript", "JavaScript", "HTML5", "CSS3", "Tailwind CSS"],
        ),
        AdaptedSkillCategory(
            label="Databases",
            items=["SQL Server", "PostgreSQL", "MySQL", "Oracle", "MongoDB"],
        ),
        AdaptedSkillCategory(
            label="Cloud, Architecture & DevOps",
            items=["Microsoft Azure", "Azure Functions", "AWS", "AWS SQS", "RabbitMQ", "Redis", "Docker", "Clean Architecture", "REST API", "CI/CD", "Git"],
        ),
    ]
    education_en = [
        edu.model_copy(
            update={
                "degree": "B.A. in Economics (In Progress)"
                if "Economía" in edu.degree
                else "B.S. in Software Engineering",
                "status": "In Progress (Expected 2029)"
                if "curso" in edu.status.lower()
                else "Completed / Graduated",
            }
        )
        for edu in cv.education
    ]
    languages_en = [
        lang_item.model_copy(
            update={
                "language": "Spanish" if lang_item.language == "Español" else "English",
                "level": "Native"
                if lang_item.language == "Español"
                else "Intermediate (B1) — Fluent technical reading and writing; spoken fluency in active development",
            }
        )
        for lang_item in cv.languages
    ]
    return AdaptedCVPayload(
        language="en",
        target_role_subtitle="Senior Full-Stack Software Engineer (.NET, Python, React, Cloud)",
        professional_summary=cv.summaries.en.strip(),
        experiences=experiences_en,
        skill_categories=skill_categories_en,
        featured_projects=cv.featured_projects[:3],
        education=education_en,
        certifications=cv.certifications,
        languages=languages_en,
        llm_suggested_confirmed_synonyms=["ReactJS", "DotNet Core", "Java-Script"],
    )


def build_sample_cover_letter_payload(
    *,
    lang: str,
    company: str,
    job_title: str,
) -> AdaptedCoverLetterPayload:
    if lang == "es":
        return AdaptedCoverLetterPayload(
            language="es",
            target_role_subtitle=f"Postulación: {job_title}",
            date_display="9 de diciembre de 2026",
            recipient_line=f"Equipo de Selección de Talento — {company}",
            salutation="Estimado equipo de reclutamiento:",
            opening_paragraph=(
                f"Me dirijo a ustedes con gran entusiasmo para postularme a la posición de {job_title} en {company}. "
                "Cuento con 10 años de experiencia diseñando y llevando a producción soluciones Full-Stack, APIs REST "
                "y middlewares de integración de alto volumen en C#/.NET Core, Python, React/TypeScript, SQL Server y PostgreSQL."
            ),
            body_paragraph=(
                "Recientemente diseñé desde cero un middleware multi-subsidiaria en ASP.NET Core (.NET 10), PostgreSQL y AWS SQS FIFO "
                "para sincronizar 13 clínicas con NetSuite ERP, y previamente lideré la migración operativa de más de 300 complejos Cinemex "
                "con Python y .NET. Si bien no cuento con experiencia productiva directa en Kafka, mi experiencia productiva en AWS SQS FIFO "
                "y RabbitMQ (desacoplamiento, idempotencia y procesamiento asíncrono) ofrece una base transferible sólida para arquitecturas orientadas a eventos."
            ),
            closing_paragraph=(
                f"Agradezco su tiempo y consideración. Me encantaría conversar sobre cómo mi experiencia en integraciones críticas y "
                f"arquitectura limpia puede aportar valor inmediato a los objetivos de ingeniería de {company}."
            ),
            sign_off="Atentamente,",
        )

    return AdaptedCoverLetterPayload(
        language="en",
        target_role_subtitle=f"Application: {job_title}",
        date_display="December 9, 2026",
        recipient_line=f"Hiring Team — {company}",
        salutation="Dear Hiring Team,",
        opening_paragraph=(
            f"I am excited to apply for the {job_title} position at {company}. With 10 years of hands-on experience "
            "architecting and delivering production Full-Stack platforms, REST APIs, and mission-critical integration "
            "middlewares in C#/.NET Core, Python, React/TypeScript, SQL Server, and PostgreSQL, I thrive in high-impact engineering teams."
        ),
        body_paragraph=(
            "Most recently, I architected a Clean Architecture integration middleware in ASP.NET Core (.NET 10), PostgreSQL, "
            "and AWS SQS FIFO synchronizing 13 clinics with NetSuite ERP, and previously led the operational migration of 300+ Cinemex "
            "complexes using Python and .NET. While my production messaging experience is with AWS SQS FIFO and RabbitMQ rather than Kafka, "
            "the underlying asynchronous decoupling and idempotency patterns are directly transferable to event-driven platforms."
        ),
        closing_paragraph=(
            f"Thank you for your time and consideration. I welcome the opportunity to discuss how my background in resilient backend "
            f"systems and modern frontend engineering can immediately support {company}'s roadmap."
        ),
        sign_off="Sincerely,",
    )


@pytest_asyncio.fixture(scope="session")
async def playwright_manager() -> PlaywrightManager:
    manager = PlaywrightManager(max_pdf_concurrency=2)
    await manager.start()
    try:
        yield manager
    finally:
        await manager.stop()


@pytest.fixture
def temp_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test_jobhunt.db"
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        default_llm_provider="gemini",
        llm_fallback_order="gemini,groq,openrouter",
        gemini_api_key="test-secret-gemini-key",
        groq_api_key="test-secret-groq-key",
        openrouter_api_key="test-secret-openrouter-key",
        openai_api_key="",
        ollama_enabled=False,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
    )
