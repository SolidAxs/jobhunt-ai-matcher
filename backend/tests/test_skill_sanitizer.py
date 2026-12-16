"""Tests de regresión para sanitización, deduplicación y localización de habilidades técnicas."""

from __future__ import annotations

from pathlib import Path

import pdfplumber
import pytest

from app.application.use_cases.generate_documents import GenerateDocumentsUseCase
from app.core.config import Settings
from app.domain.models.cv import DetailedSkill
from app.domain.models.document import (
    AdaptedCVPayload,
    AdaptedSkillCategory,
    GenerateDocumentsRequest,
)
from app.domain.models.job import ScrapedJob
from app.domain.ports.llm_provider import LLMResult
from app.domain.services.skill_sanitizer import sanitize_and_deduplicate_skills
from app.infrastructure.database.repositories import ConfigRepository, JobRepository
from app.infrastructure.database.session import DatabaseManager
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.llm.prompts import build_cv_adaptation_prompts
from app.infrastructure.pdf.harvard_generator import HarvardPDFGenerator
from app.infrastructure.playwright_manager import PlaywrightManager
from tests.conftest import DeterministicMockLLMProvider, build_sample_cv_payload


def _cv_without_mariadb():
    """Devuelve copia de base_cv sin MariaDB para validar bloqueo de tecnologías ausentes."""
    cv, _, _ = ConfigRepository().load_cv()
    filtered_dbs = [db for db in cv.skills.databases if db.name.lower() != "mariadb"]
    return cv.model_copy(
        deep=True,
        update={"skills": cv.skills.model_copy(deep=True, update={"databases": filtered_dbs})},
    )


def test_sanitize_konfio_failed_cases_clean_dedup_and_spanish_labels() -> None:
    """Regresión exacta del caso fallido CV_ES_Confidencial_Acerca_del_empleo_Konfio.pdf."""
    base_cv = _cv_without_mariadb()

    dirty_categories = [
        AdaptedSkillCategory(
            label="Backend & Arquitectura",
            items=[
                "Python (Python 3, Python3)",
                "FastAPI",
                "C#",
                ".NET Core",
                "ASP.NET Core Web API",
                "APIs REST",
                "Clean Architecture (SOLID, Principios SOLID)",
                "SOLID",
                "POO",
            ],
        ),
        AdaptedSkillCategory(
            label="Frontend & Web",
            items=[
                "React JS",
                "JavaScript (JS, Java Script)",
                "TypeScript",
                "Angular",
                "HTML5",
                "CSS3",
                "Tailwind CSS",
                "Flutter (Dart)",
            ],
        ),
        AdaptedSkillCategory(
            label="Bases de Datos / Databases",
            items=[
                "SQL",
                "PostgreSQL (SQL, Postgres)",
                "SQL Server (SQL, MS SQL Server)",
                "Azure SQL Database",
                "MySQL (SQL, MariaDB)",
                "MariaDB",
                "MongoDB",
                "SQLite",
            ],
        ),
        AdaptedSkillCategory(
            label="Cloud & DevOps",
            items=[
                "AWS (Amazon Web Services, AWS Cloud)",
                "AWS SQS (colas FIFO)",
                "Microsoft Azure",
                "Azure Functions",
                "Docker",
                "Git (GitHub, GitFlow)",
                "GitFlow",
                "CI/CD (CICD, CI-CD)",
            ],
        ),
        AdaptedSkillCategory(
            label="AI-Augmented Engineering & Tools",
            items=[
                "AI-Augmented Coding",
                "Context Engineering",
                "Spec-Driven Development",
                "Prompt Engineering",
                "Evaluation (Evals)",
                "Automated Testing & Verification",
                "Cursor",
                "GitHub Copilot",
                "Claude Code",
            ],
        ),
    ]

    cleaned = sanitize_and_deduplicate_skills(dirty_categories, base_cv, language="es")
    by_label = {cat.label: cat.items for cat in cleaned}

    # 1. Títulos de categoría normalizados estrictamente a español
    assert list(by_label.keys()) == [
        "Backend & Arquitectura",
        "Frontend & Web",
        "Bases de Datos",
        "Cloud & DevOps",
        "AI-Augmented Engineering & Herramientas",
    ]
    assert "Bases de Datos / Databases" not in by_label

    # 2. Backend: sin alias tipográficos, Clean Architecture y SOLID exactamente 1 vez, sin POO
    assert by_label["Backend & Arquitectura"] == [
        "Python",
        "FastAPI",
        "C#",
        ".NET Core",
        "ASP.NET Core Web API",
        "APIs REST",
        "Clean Architecture",
        "SOLID",
    ]

    # 3. Frontend: sin alias en JavaScript, preservando paréntesis descriptivo real Flutter (Dart)
    assert by_label["Frontend & Web"] == [
        "React JS",
        "JavaScript",
        "TypeScript",
        "Angular",
        "HTML5",
        "CSS3",
        "Tailwind CSS",
        "Flutter (Dart)",
    ]

    # 4. Bases de Datos: sin SQL repetido, sin paréntesis redundantes y sin MariaDB
    assert by_label["Bases de Datos"] == [
        "PostgreSQL",
        "SQL Server",
        "Azure SQL Database",
        "MySQL",
        "MongoDB",
        "SQLite",
    ]

    # 5. Cloud & DevOps: AWS/Git/CI/CD limpios, sin GitFlow, preservando AWS SQS (colas FIFO)
    assert by_label["Cloud & DevOps"] == [
        "AWS",
        "AWS SQS (colas FIFO)",
        "Microsoft Azure",
        "Azure Functions",
        "Docker",
        "Git",
        "CI/CD",
    ]

    # 6. AI-Augmented Engineering: preserva Evaluation (Evals)
    assert "Evaluation (Evals)" in by_label["AI-Augmented Engineering & Herramientas"]

    # 7. Verificación global de ausencia de alias tipográficos y tecnologías inexistentes
    flat_text = ", ".join(item for cat in cleaned for item in cat.items)
    for forbidden in (
        "Python 3",
        "Python3",
        "Principios SOLID",
        "Java Script",
        "(JS",
        "Postgres)",
        "MS SQL Server",
        "MariaDB",
        "Amazon Web Services",
        "AWS Cloud",
        "GitFlow",
        "CICD",
        "CI-CD",
        "POO",
    ):
        assert forbidden not in flat_text, f"Se filtró token prohibido/redundante '{forbidden}' en: {flat_text}"


def test_sanitize_deduplicates_globally_across_categories_and_caps_sql_when_present() -> None:
    """Verifica deduplicación global entre categorías, variantes tipográficas y tope de SQL=1."""
    base_cv = _cv_without_mariadb()
    # Simular un base_cv que SÍ incluyera explícitamente "SQL" para verificar máximo 1 aparición
    base_cv_with_sql = base_cv.model_copy(
        deep=True,
        update={
            "skills": base_cv.skills.model_copy(
                deep=True,
                update={
                    "databases": [
                        DetailedSkill(name="SQL", level="Experto", years=10),
                        *base_cv.skills.databases,
                    ]
                },
            )
        },
    )

    categories = [
        AdaptedSkillCategory(
            label="Backend & Architecture",
            items=[
                "Python (Python3, Python 3)",
                "Python3",
                "Clean Architecture (SOLID, Principios SOLID), SOLID",
                "SOLID",
                "JS",
                "PostgreSQL (SQL, Postgres)",
            ],
        ),
        AdaptedSkillCategory(
            label="Frontend",
            items=["JavaScript (JS, Java-Script)", "React", "React JS", "ReactJS"],
        ),
        AdaptedSkillCategory(
            label="Bases de Datos / Databases",
            items=[
                "SQL",
                "SQL",
                "Postgres",
                "SQL Server (SQL, MS SQL Server)",
                "MySQL (SQL, MariaDB)",
            ],
        ),
        AdaptedSkillCategory(
            label="Cloud & DevOps",
            items=["CI/CD (CICD, CI-CD)", "CICD", "CI-CD", "Azure", "Microsoft Azure", "AWS SQS (FIFO queues)"],
        ),
    ]

    cleaned_en = sanitize_and_deduplicate_skills(categories, base_cv_with_sql, language="en")
    by_label = {cat.label: cat.items for cat in cleaned_en}

    assert list(by_label.keys()) == [
        "Backend & Architecture",
        "Frontend",
        "Databases",
        "Cloud & DevOps",
    ]
    assert by_label["Backend & Architecture"] == [
        "Python",
        "Clean Architecture",
        "SOLID",
        "JavaScript",
        "PostgreSQL",
    ]
    # JavaScript ya apareció en Backend -> no se repite en Frontend; React/React JS/ReactJS -> una sola vez
    assert by_label["Frontend"] == ["React JS"]
    # SQL aparece máximo 1 vez, PostgreSQL no se repite, MariaDB y MS SQL Server eliminados
    assert by_label["Databases"] == ["SQL", "SQL Server", "MySQL"]
    # CI/CD, CICD, CI-CD -> una vez; Azure y Microsoft Azure -> una vez; AWS SQS (FIFO queues) en EN
    assert by_label["Cloud & DevOps"] == ["CI/CD", "Microsoft Azure", "AWS SQS (FIFO queues)"]


def test_sanitize_strips_mariadb_from_mysql_parenthetical_even_on_real_base_cv() -> None:
    """Incluso con el base_cv.yaml real, MySQL (SQL, MariaDB) debe quedar limpio como MySQL."""
    real_cv, _, _ = ConfigRepository().load_cv()
    categories = [
        AdaptedSkillCategory(
            label="Bases de Datos / Databases",
            items=[
                "SQL",
                "PostgreSQL (SQL, Postgres)",
                "SQL Server (SQL, MS SQL Server)",
                "MySQL (SQL, MariaDB)",
            ],
        ),
        AdaptedSkillCategory(
            label="Cloud & DevOps",
            items=["Git (GitHub, GitFlow)", "CI/CD (CICD, CI-CD)"],
        ),
    ]

    cleaned = sanitize_and_deduplicate_skills(categories, real_cv)
    assert cleaned == [
        AdaptedSkillCategory(
            label="Bases de Datos",
            items=["PostgreSQL", "SQL Server", "MySQL"],
        ),
        AdaptedSkillCategory(
            label="Cloud & DevOps",
            items=["Git", "CI/CD"],
        ),
    ]


def test_cv_adaptation_prompts_forbid_parenthetical_aliases_and_mixed_language_labels() -> None:
    """Verifica que los prompts ES/EN prohíben alias entre paréntesis, duplicados y etiquetas mezcladas."""
    cv, _, _ = ConfigRepository().load_cv()

    sys_es, _ = build_cv_adaptation_prompts(
        cv=cv,
        language="es",
        job_title="Senior Backend Engineer",
        company="Konfio",
        job_description="Python, FastAPI, PostgreSQL, AWS, CI/CD",
        match_detail=None,
        ats_mode="safe_natural",
    )
    assert "PROHIBIDO repetir habilidades" in sys_es
    assert "Python (Python 3, Python3)" in sys_es
    assert "AWS SQS (colas FIFO)" in sys_es
    assert "Flutter (Dart)" in sys_es
    assert "'Bases de Datos'" in sys_es
    assert "'AI-Augmented Engineering & Herramientas'" in sys_es

    sys_en, _ = build_cv_adaptation_prompts(
        cv=cv,
        language="en",
        job_title="Senior Backend Engineer",
        company="Konfio",
        job_description="Python, FastAPI, PostgreSQL, AWS, CI/CD",
        match_detail=None,
        ats_mode="safe_natural",
    )
    assert "'Databases'" in sys_en
    assert "'AI-Augmented Engineering & Tools'" in sys_en
    assert "ONLY in English" in sys_en


@pytest.mark.asyncio
async def test_generate_documents_safe_natural_pdf_has_no_keyword_stuffing_or_duplicates(
    playwright_manager: PlaywrightManager,
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    """Test end-to-end (GenerateDocumentsUseCase + pdfplumber): aun si el LLM devuelve skills sucias
    y se usa ats_mode='safe_natural', el PDF final sale limpio, deduplicado y sin alias entre paréntesis.
    """
    cv = _cv_without_mariadb()

    class DirtySkillsMockLLMProvider(DeterministicMockLLMProvider):
        async def generate_structured(
            self,
            *,
            system_prompt,
            user_prompt,
            response_model,
            model=None,
            temperature=0.2,
        ):  # type: ignore[override]
            if response_model is AdaptedCVPayload:
                dirty = build_sample_cv_payload(cv, "es").model_copy(deep=True)
                dirty.skill_categories = [
                    AdaptedSkillCategory(
                        label="Backend & Arquitectura",
                        items=[
                            "Python (Python 3, Python3)",
                            "FastAPI",
                            "C#",
                            ".NET Core",
                            "ASP.NET Core Web API",
                            "APIs REST",
                            "Clean Architecture (SOLID, Principios SOLID)",
                            "SOLID",
                            "POO",
                        ],
                    ),
                    AdaptedSkillCategory(
                        label="Frontend & Web",
                        items=["React JS", "JavaScript (JS, Java Script)", "TypeScript", "Angular"],
                    ),
                    AdaptedSkillCategory(
                        label="Bases de Datos / Databases",
                        items=[
                            "SQL",
                            "PostgreSQL (SQL, Postgres)",
                            "SQL Server (SQL, MS SQL Server)",
                            "Azure SQL Database",
                            "MySQL (SQL, MariaDB)",
                            "MongoDB",
                            "SQLite",
                        ],
                    ),
                    AdaptedSkillCategory(
                        label="Cloud & DevOps",
                        items=[
                            "AWS (Amazon Web Services, AWS Cloud)",
                            "AWS SQS (colas FIFO)",
                            "Microsoft Azure",
                            "Azure Functions",
                            "Docker",
                            "Git (GitHub, GitFlow)",
                            "CI/CD (CICD, CI-CD)",
                        ],
                    ),
                    AdaptedSkillCategory(
                        label="AI-Augmented Engineering & Tools",
                        items=[
                            "AI-Augmented Coding",
                            "Context Engineering",
                            "Spec-Driven Development",
                            "Prompt Engineering",
                            "Automated Testing & Verification",
                            "Cursor",
                            "GitHub Copilot",
                            "Claude Code",
                        ],
                    ),
                ]
                return LLMResult(data=dirty, provider=self.provider_name, model=model or self.default_model)
            return await super().generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
                model=model,
                temperature=temperature,
            )

    class CustomConfigRepo(ConfigRepository):
        def load_cv(self):  # type: ignore[override]
            _, raw_yaml, cv_hash = super().load_cv()
            return cv, raw_yaml, cv_hash

    db_manager = DatabaseManager(temp_settings.database_url)
    await db_manager.init_db()
    try:
        llm_router = LLMRouter(temp_settings)
        llm_router.register_provider(
            "gemini",
            DirtySkillsMockLLMProvider(
                provider_name="gemini",
                default_model="gemini-2.5-flash",
                cv_config=cv,
            ),
        )
        pdf_gen = HarvardPDFGenerator(playwright_manager)
        outputs_root = tmp_path / "outputs"

        async with db_manager.session_factory() as session:
            job_repo = JobRepository(session)
            job_orm, _ = await job_repo.upsert_job(
                ScrapedJob(
                    portal="manual",
                    source_mode="manual_text",
                    title="Senior Backend Engineer",
                    company="Konfio",
                    description_full=(
                        "Buscamos Senior Backend Engineer con Python, Python3, FastAPI, JavaScript, "
                        "SQL, PostgreSQL, SQL Server, MySQL, AWS, Git, CI/CD, Clean Architecture y SOLID."
                    ),
                )
            )
            uc = GenerateDocumentsUseCase(
                job_repo=job_repo,
                config_repo=CustomConfigRepo(),
                llm_router=llm_router,
                pdf_generator=pdf_gen,
                outputs_root=outputs_root,
            )
            bundle = await uc.execute(
                job_orm.id,
                GenerateDocumentsRequest(
                    output_language="es",
                    ats_mode="safe_natural",
                    llm_provider="gemini",
                ),
            )

        cv_doc = next(d for d in bundle.documents if d.doc_type == "cv" and d.language == "es")
        with pdfplumber.open(str(Path(cv_doc.file_path))) as pdf:
            full_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

        skills_start = full_text.find("HABILIDADES TÉCNICAS")
        projects_start = full_text.find("PROYECTOS DESTACADOS")
        assert skills_start != -1 and projects_start != -1
        skills_block = full_text[skills_start:projects_start]
        skills_flat = " ".join(skills_block.split())

        assert "Bases de Datos:" in skills_flat
        assert "Bases de Datos / Databases" not in skills_flat
        assert "AI-Augmented Engineering & Herramientas:" in skills_flat
        assert "AI-Augmented Engineering & Tools:" not in skills_flat
        assert "AWS SQS (colas FIFO)" in skills_flat
        assert "Clean Architecture, SOLID" in skills_flat
        assert "PostgreSQL, SQL Server, Azure SQL Database, MySQL, MongoDB, SQLite" in skills_flat
        assert skills_flat.count("SOLID") == 1
        assert skills_flat.count("Clean Architecture") == 1

        for forbidden in (
            "(Python 3",
            "Python3",
            "(SOLID,",
            "Principios SOLID",
            "(JS,",
            "Java Script",
            "(SQL,",
            "MS SQL Server",
            "MariaDB",
            "(Amazon Web Services",
            "AWS Cloud",
            "(GitHub,",
            "GitFlow",
            "(CICD,",
            "CI-CD",
            "POO",
        ):
            assert forbidden not in skills_block, f"Apareció '{forbidden}' en HABILIDADES TÉCNICAS:\n{skills_block}"
    finally:
        await db_manager.close()
