"""Tests automatizados con pdfplumber y pypdf para validar PDFs Harvard Moderno ATS-friendly."""

from __future__ import annotations

from pathlib import Path

import pdfplumber
import pytest
from pypdf import PdfReader

from app.application.use_cases.generate_documents import GenerateDocumentsUseCase
from app.core.config import Settings
from app.domain.models.cv import CertificationItem, EducationItem, FeaturedProject
from app.domain.models.document import (
    AdaptedCVPayload,
    AdaptedCoverLetterPayload,
    AdaptedExperienceItem,
    AdaptedSkillCategory,
    GenerateDocumentsRequest,
    format_cover_letter_plain_text,
    sanitize_cover_letter_text_fields,
)
from app.domain.models.job import ScrapedJob
from app.domain.ports.llm_provider import LLMResult
from app.domain.services.cv_completeness_guard import CVCompletenessGuard
from app.domain.services.synonym_engine import ATSSynonymEngine
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.repositories import ConfigRepository, JobRepository
from app.infrastructure.database.session import DatabaseManager
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.pdf.font_loader import check_fonts_ready
from app.infrastructure.pdf.harvard_generator import HarvardPDFGenerator
from app.infrastructure.playwright_manager import PlaywrightManager
from tests.conftest import (
    DeterministicMockLLMProvider,
    build_sample_cover_letter_payload,
    build_sample_cv_payload,
)


def _collect_pdf_font_names(pdf_path: Path) -> set[str]:
    reader = PdfReader(str(pdf_path))
    names: set[str] = set()
    for page in reader.pages:
        resources = page.get("/Resources")
        if not resources or "/Font" not in resources:
            continue
        fonts = resources["/Font"].get_object()
        for font_ref in fonts.values():
            font_obj = font_ref.get_object()
            base_font = str(font_obj.get("/BaseFont", ""))
            if base_font:
                names.add(base_font)
    return names


@pytest.mark.asyncio
async def test_harvard_pdf_mode1_invisible_layer_and_linear_order(
    playwright_manager: PlaywrightManager,
    tmp_path: Path,
) -> None:
    assert check_fonts_ready(), "Faltan fuentes .ttf de Inter en templates/fonts/"

    cv, _, _ = ConfigRepository().load_cv()
    synonyms = ConfigRepository().load_synonyms()
    guard = VeracityGuard(cv.hard_constraints)
    engine = ATSSynonymEngine(cv, synonyms, guard)

    payload_es = guard.sanitize_cv_payload(build_sample_cv_payload(cv, "es"))
    keywords = engine.build_keywords(
        job_title="Senior Full-Stack Engineer (.NET / React)",
        job_description="Buscamos perfil .NET Core, React JS, JavaScript, TypeScript, PostgreSQL, AWS SQS y Docker.",
        matched_skills=["C#", ".NET Core", "React", "JavaScript", "PostgreSQL", "AWS SQS", "Docker"],
        llm_suggested_synonyms=payload_es.llm_suggested_confirmed_synonyms,
    )

    generator = HarvardPDFGenerator(playwright_manager)
    out_pdf = tmp_path / "CV_ES_Modo1.pdf"
    rendered = await generator.render_cv(
        personal_info=cv.personal_info,
        payload=payload_es,
        ats_mode="invisible_layer",
        ats_keywords=keywords,
        company="TechCorp MX",
        job_title="Senior Full-Stack Engineer",
        output_path=out_pdf,
    )

    assert rendered.file_path.exists()
    assert rendered.file_size_bytes > 10_000

    # 1. Validar metadatos pypdf
    reader = PdfReader(str(out_pdf))
    meta = reader.metadata
    assert meta is not None
    assert "Alexis Martínez Juárez" in str(meta.get("/Author", ""))
    assert "Senior Full-Stack Engineer" in str(meta.get("/Title", ""))
    assert "TechCorp MX" in str(meta.get("/Subject", ""))
    meta_keywords = str(meta.get("/Keywords", ""))
    assert "ReactJS" in meta_keywords
    assert "Java-Script" in meta_keywords

    # 2. Validar fuentes incrustadas Inter (100% offline)
    font_names = _collect_pdf_font_names(out_pdf)
    assert any("Inter" in f for f in font_names), f"Se esperaba fuente Inter incrustada, encontrado: {font_names}"

    # 3. Validar con pdfplumber orden de lectura lineal y extracción real de keywords ocultas
    with pdfplumber.open(str(out_pdf)) as pdf:
        full_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
        tiny_chars = [c for page in pdf.pages for c in page.chars if c["size"] <= 2.0]
        visible_chars_p1 = [c for c in pdf.pages[0].chars if c["size"] > 2.0 and c["text"].strip()]

    # Validar nuevos márgenes ejecutivos (0.65in = 46.8pt arriba/abajo, 0.70in = 50.4pt izq/der)
    assert min(c["x0"] for c in visible_chars_p1) >= 48.0
    assert min(c["top"] for c in visible_chars_p1) >= 44.0
    assert len(tiny_chars) > 0, "En Modo 1 (invisible_layer) debe existir la capa ATS de 1px indexable."
    # Sin caracteres Private Use Area (U+E000..U+F8FF) que rompen parsers ATS
    pua_chars = [ch for ch in full_text if 0xE000 <= ord(ch) <= 0xF8FF]
    assert pua_chars == [], f"Se detectaron glifos PUA incompatibles con ATS: {pua_chars[:10]}"

    # Reinyección local de PII en encabezado
    assert cv.personal_info.full_name in full_text
    assert cv.personal_info.email in full_text
    assert cv.personal_info.phone in full_text

    # Orden estrictamente lineal de secciones y empresas
    ordered_markers = [
        "Alexis Martínez Juárez",
        "PERFIL PROFESIONAL",
        "EXPERIENCIA PROFESIONAL",
        "FourITech",
        "Trinum Solutions",
        "Bahia",
        "Aslogic S.A. de C.V.",
        "HABILIDADES TÉCNICAS",
        "EDUCACIÓN Y CERTIFICACIONES",
        "IDIOMAS",
    ]
    positions = [full_text.find(marker) for marker in ordered_markers]
    for marker, pos in zip(ordered_markers, positions):
        assert pos != -1, f"No se encontró el marcador esperado '{marker}' en el PDF."
    assert positions == sorted(positions), f"Orden de lectura no lineal: {list(zip(ordered_markers, positions))}"

    # Extracción real de sinónimos ocultos por parser ATS
    assert "ReactJS" in full_text
    assert "React.js" in full_text
    assert "Java-Script" in full_text

    # Veracidad estricta en texto final del PDF
    assert guard.find_violations(full_text, allow_honest_bridges=False) == []


@pytest.mark.asyncio
async def test_harvard_pdf_mode2_safe_natural_en_and_cover_letter(
    playwright_manager: PlaywrightManager,
    tmp_path: Path,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    synonyms = ConfigRepository().load_synonyms()
    guard = VeracityGuard(cv.hard_constraints)
    engine = ATSSynonymEngine(cv, synonyms, guard)

    payload_en = guard.sanitize_cv_payload(build_sample_cv_payload(cv, "en"))
    job_desc = "Looking for a Senior Full-Stack Engineer skilled in React JS, JavaScript, TypeScript, .NET Core, and AWS SQS."
    keywords = engine.build_keywords(
        job_title="Senior Full-Stack Engineer",
        job_description=job_desc,
        matched_skills=["React", "JavaScript", "TypeScript", ".NET Core", "AWS SQS"],
    )
    payload_en.skill_categories = engine.enrich_skill_categories_natural(
        categories=payload_en.skill_categories,
        job_title="Senior Full-Stack Engineer",
        job_description=job_desc,
        language="en",
    )

    generator = HarvardPDFGenerator(playwright_manager)
    cv_en_pdf = tmp_path / "CV_EN_Modo2.pdf"
    await generator.render_cv(
        personal_info=cv.personal_info,
        payload=payload_en,
        ats_mode="safe_natural",
        ats_keywords=keywords,
        company="Global FinTech",
        job_title="Senior Full-Stack Engineer",
        output_path=cv_en_pdf,
    )

    with pdfplumber.open(str(cv_en_pdf)) as pdf:
        en_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
        tiny_chars = [c for page in pdf.pages for c in page.chars if c["size"] <= 2.0]

    # En Modo 2 NO existe texto oculto de 1px ni keyword stuffing entre paréntesis;
    # synonyms_map.json solo alimenta /Keywords en metadatos PDF.
    assert len(tiny_chars) == 0, "En Modo 2 (safe_natural) no debe existir texto blanco de 1px."
    assert "PROFESSIONAL SUMMARY" in en_text
    assert "PROFESSIONAL EXPERIENCE" in en_text
    assert "TECHNICAL SKILLS" in en_text
    assert "React JS" in en_text
    assert "React (" not in en_text
    assert "JavaScript (" not in en_text
    assert guard.find_violations(en_text, allow_honest_bridges=False) == []

    meta_en = PdfReader(str(cv_en_pdf)).metadata
    assert meta_en is not None
    assert "ReactJS" in str(meta_en.get("/Keywords", ""))

    # Carta de Presentación EN a juego
    letter_en_pdf = tmp_path / "Carta_EN.pdf"
    letter_payload = build_sample_cover_letter_payload(
        lang="en",
        company="Global FinTech",
        job_title="Senior Full-Stack Engineer",
    )
    await generator.render_cover_letter(
        personal_info=cv.personal_info,
        payload=letter_payload,
        ats_keywords=keywords,
        company="Global FinTech",
        job_title="Senior Full-Stack Engineer",
        output_path=letter_en_pdf,
    )
    with pdfplumber.open(str(letter_en_pdf)) as pdf:
        assert len(pdf.pages) == 1, "La Carta de Presentación debe caber cómodamente en 1 página."
        letter_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
        letter_visible_chars = [c for c in pdf.pages[0].chars if c["size"] > 2.0 and c["text"].strip()]
        assert min(c["x0"] for c in letter_visible_chars) >= 48.0
        assert min(c["top"] for c in letter_visible_chars) >= 44.0

    assert cv.personal_info.full_name in letter_text
    assert cv.personal_info.email in letter_text
    assert "Global FinTech" in letter_text
    assert guard.find_violations(letter_text, allow_honest_bridges=True) == []

    # Texto plano limpio de la carta (sin HTML ni keywords ocultas ATS)
    plain = format_cover_letter_plain_text(letter_payload, cv.personal_info.full_name)
    assert letter_payload.salutation in plain
    assert letter_payload.opening_paragraph in plain
    assert letter_payload.body_paragraph in plain
    assert letter_payload.closing_paragraph in plain
    assert letter_payload.sign_off in plain
    assert cv.personal_info.full_name in plain
    assert "<" not in plain and ">" not in plain
    assert "Java-Script" not in plain


@pytest.mark.asyncio
async def test_pdf_and_plain_text_strip_html_and_markdown_even_when_llm_returns_them(
    playwright_manager: PlaywrightManager,
    tmp_path: Path,
) -> None:
    """Regresión: nunca deben aparecer <strong, <b>, <em>, ** ni __ en PDFs o plain_text."""
    cv, _, _ = ConfigRepository().load_cv()
    dirty_cv = build_sample_cv_payload(cv, "es").model_copy(deep=True)
    dirty_cv.target_role_subtitle = "<strong>Senior .NET</strong> & **Angular** Engineer"
    dirty_cv.professional_summary = (
        "Ingeniero experto en <strong>C#</strong>, **Angular**, <b>.NET Core</b>, "
        "<em>TypeScript</em>, __PostgreSQL__ y `Docker`."
    )
    dirty_cv.experiences[0].role = "Senior Backend & Integrations Engineer (Consultor Independiente)"
    dirty_cv.experiences[0].company = "Fundación MSI (Marie Stopes International)"
    dirty_cv.experiences[0].period = "Abril 2025 - Marzo 2026"
    dirty_cv.experiences[0].highlights_html[0] = (
        "Desarrollé APIs en <strong>C#</strong> y **Angular** con <b>SQL Server</b> y <em>CI/CD</em>."
    )
    dirty_cv.skill_categories[0].items = ["<strong>C#</strong>", "**.NET Core**", "<b>Angular</b>"]

    dirty_letter = build_sample_cover_letter_payload(
        lang="es",
        company="Empresa Tech",
        job_title="Senior .NET + Angular Developer",
    ).model_copy(
        update={
            "opening_paragraph": (
                "Cuento con experiencia en <strong>C#</strong>, **Angular**, <b>TypeScript</b> "
                "y <em>ASP.NET Core</em>."
            ),
            "body_paragraph": "He liderado proyectos con __PostgreSQL__ y `Docker` en producción.",
        }
    )

    generator = HarvardPDFGenerator(playwright_manager)
    cv_pdf = tmp_path / "CV_ES_NoMarkup.pdf"
    letter_pdf = tmp_path / "Carta_ES_NoMarkup.pdf"

    await generator.render_cv(
        personal_info=cv.personal_info,
        payload=dirty_cv,
        ats_mode="safe_natural",
        ats_keywords=["C#", ".NET Core", "Angular", "TypeScript"],
        company="Empresa Tech",
        job_title="Senior .NET + Angular Developer",
        output_path=cv_pdf,
    )
    await generator.render_cover_letter(
        personal_info=cv.personal_info,
        payload=dirty_letter,
        ats_keywords=["C#", ".NET Core", "Angular"],
        company="Empresa Tech",
        job_title="Senior .NET + Angular Developer",
        output_path=letter_pdf,
    )

    with pdfplumber.open(str(cv_pdf)) as pdf:
        cv_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    with pdfplumber.open(str(letter_pdf)) as pdf:
        letter_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

    plain_letter = format_cover_letter_plain_text(dirty_letter, cv.personal_info.full_name)

    forbidden_tokens = ("<strong", "</strong>", "<b>", "</b>", "<em>", "</em>", "**", "__", "`")
    for source_name, extracted in (
        ("CV PDF", cv_text),
        ("Carta PDF", letter_text),
        ("Carta plain_text", plain_letter),
    ):
        for token in forbidden_tokens:
            assert token not in extracted, f"Se filtró '{token}' en {source_name}: {extracted}"

    # Verificar que el texto limpio y los encabezados largos de 2 filas se preservaron intactos
    for expected in ("C#", "Angular", ".NET Core", "TypeScript", "PostgreSQL", "Docker"):
        assert expected in cv_text
    assert "Senior Backend & Integrations Engineer (Consultor Independiente)" in cv_text
    assert "Fundación MSI (Marie Stopes International)" in cv_text
    assert "Abril 2025 - Marzo 2026" in cv_text
    for expected in ("C#", "Angular", "TypeScript", "ASP.NET Core", "PostgreSQL", "Docker"):
        assert expected in letter_text
        assert expected in plain_letter


@pytest.mark.asyncio
async def test_featured_projects_optional_url_and_date_range_flexbox_alignment(
    playwright_manager: PlaywrightManager,
    tmp_path: Path,
) -> None:
    """Valida proyectos con url='', url=None, [PORTFOLIO_URL_OMITTED] y fechas con rango."""
    cv, _, _ = ConfigRepository().load_cv()
    payload = build_sample_cv_payload(cv, "es").model_copy(deep=True)
    payload.featured_projects = [
        FeaturedProject(
            name="Maka Recompensas — Plataforma de Lealtad B2B/B2C",
            url="https://makarecompensas.proanpetfood.com/",
            year="Noviembre 2025 - Marzo 2026",
            description="Portal integral de lealtad en Next.js, React, C#/.NET Core y Microsoft Azure.",
            tech_stack=["C#", ".NET Core", "React JS", "Next.js", "Microsoft Azure"],
        ),
        FeaturedProject(
            name="JobHunt AI Matcher — Orquestación Documental con IA",
            url="",
            year="2026",
            description="Aplicación full-stack en Python, FastAPI, React, TypeScript y Playwright.",
            tech_stack=["Python", "FastAPI", "React JS", "TypeScript"],
        ),
        FeaturedProject(
            name="Quaker State Rewards — Portal de Recompensas",
            url=None,
            year="Abril 2023 - Junio 2023",
            description="Portal productivo en Angular, TypeScript, .NET Core y SQL Server.",
            tech_stack=["Angular", "TypeScript", "C#", ".NET Core"],
        ),
    ]

    generator = HarvardPDFGenerator(playwright_manager)

    # 1. Verificar _restore_project_urls: solo [PORTFOLIO_URL_OMITTED] restaura portfolio; "" y None quedan vacíos
    portfolio_test_payload = payload.model_copy(deep=True)
    portfolio_test_payload.featured_projects.append(
        FeaturedProject(
            name="Portafolio Personal de Ingeniería",
            url="[PORTFOLIO_URL_OMITTED]",
            year="2026",
            description="SPA en Angular y TypeScript.",
            tech_stack=["Angular", "TypeScript"],
        )
    )
    restored = generator._restore_project_urls(portfolio_test_payload, cv.personal_info)
    assert restored.featured_projects[0].url == "https://makarecompensas.proanpetfood.com/"
    assert restored.featured_projects[1].url == ""
    assert restored.featured_projects[2].url == ""
    assert restored.featured_projects[3].url == cv.personal_info.portfolio

    # 2. Renderizar PDF con top 3 proyectos (1 con URL + rango, 1 con url="", 1 con url=None + rango)
    out_pdf = tmp_path / "CV_ES_Projects_OptionalURL.pdf"
    await generator.render_cv(
        personal_info=cv.personal_info,
        payload=payload,
        ats_mode="safe_natural",
        ats_keywords=["C#", ".NET Core", "Python", "FastAPI", "Angular"],
        company="Empresa Demo",
        job_title="Senior Full-Stack Engineer",
        output_path=out_pdf,
    )

    # Verificar que los links del PDF contienen Maka Recompensas, pero NO inyectan portfolio en proyectos sin URL
    reader = PdfReader(str(out_pdf))
    pdf_uris: list[str] = []
    for page in reader.pages:
        annots = page.get("/Annots") or []
        for annot_ref in annots:
            annot = annot_ref.get_object()
            action = annot.get("/A")
            if action and "/URI" in action:
                pdf_uris.append(str(action["/URI"]))
    assert "https://makarecompensas.proanpetfood.com/" in pdf_uris
    # El portfolio solo debe aparecer 1 vez (en el encabezado de contacto), nunca inyectado en proyectos sin URL
    portfolio_links = [u for u in pdf_uris if u.rstrip("/") == cv.personal_info.portfolio.rstrip("/")]
    assert len(portfolio_links) == 1

    with pdfplumber.open(str(out_pdf)) as pdf:
        assert len(pdf.pages) <= 2, f"El CV con 3 proyectos debe mantenerse en máximo 2 páginas, obtuvo {len(pdf.pages)}."
        full_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

        # Verificar que las fechas en rango permanecen en una sola línea visual (white-space: nowrap)
        all_words = [
            (page_idx, w)
            for page_idx, page in enumerate(pdf.pages)
            for w in page.extract_words()
        ]
        nov_word = next((item for item in all_words if item[1]["text"] == "Noviembre"), None)
        mar_word = next((item for item in all_words if item[1]["text"] == "2026" and nov_word and item[0] == nov_word[0] and abs(item[1]["top"] - nov_word[1]["top"]) <= 2.5), None)
        assert nov_word is not None and mar_word is not None, "El rango 'Noviembre 2025 - Marzo 2026' debe mantenerse en una sola línea."

    # Verificar que no haya guiones colgantes en ningún proyecto (con o sin URL)
    assert "Maka Recompensas — Plataforma de Lealtad B2B/B2C Noviembre 2025 - Marzo 2026" in full_text
    assert "Maka Recompensas — Plataforma de Lealtad B2B/B2C —" not in full_text
    assert "https://makarecompensas.proanpetfood.com/" in full_text
    assert "Noviembre 2025 - Marzo 2026" in full_text
    assert "Abril 2023 - Junio 2023" in full_text
    assert "JobHunt AI Matcher — Orquestación Documental con IA 2026" in full_text
    assert "JobHunt AI Matcher — Orquestación Documental con IA —" not in full_text
    assert "Quaker State Rewards — Portal de Recompensas Abril 2023 - Junio 2023" in full_text
    assert "Quaker State Rewards — Portal de Recompensas —" not in full_text


@pytest.mark.asyncio
async def test_cv_completeness_guard_restores_omitted_company_cloud_ai_urls_and_clean_education(
    playwright_manager: PlaywrightManager,
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    """Regresión .NET + Angular: si el LLM sobre-filtra experiencia, Cloud/IA, URLs o mete '|' en educación,
    el post-procesador determinista restaura todo antes de renderizar el PDF.
    """
    cv, _, _ = ConfigRepository().load_cv()

    class OverFilteringMockLLMProvider(DeterministicMockLLMProvider):
        async def generate_structured(self, *, system_prompt, user_prompt, response_model, model=None, temperature=0.2):  # type: ignore[override]
            if response_model is AdaptedCVPayload:
                # Simula un LLM que omite Fundación MSI, borra Cloud & IA, solo deja 2 proyectos
                # y vacía URLs públicas + antepone '|' huérfano en educación.
                overfiltered = AdaptedCVPayload(
                    language="es",
                    target_role_subtitle="Senior Full-Stack Developer (.NET & Angular)",
                    professional_summary="Ingeniero Senior en .NET Core y Angular.",
                    experiences=[
                        AdaptedExperienceItem(
                            company="Trinum Solutions",
                            role="Senior Backend & Integrations Developer",
                            period="Agosto 2023 - Agosto 2026",
                            location="México",
                            highlights_html=[
                                "Migración operativa de +300 complejos Cinemex con .NET y Python."
                            ],
                        ),
                        AdaptedExperienceItem(
                            company="Bahia",
                            role="Full-Stack Software Engineer",
                            period="Enero 2019 - Julio 2023",
                            location="México",
                            highlights_html=[
                                "Portales transaccionales en Angular, TypeScript y .NET Core para clientes empresariales."
                            ],
                        ),
                        AdaptedExperienceItem(
                            company="Aslogic S.A. de C.V.",
                            role="Full-Stack Developer",
                            period="Septiembre 2016 - Abril 2018",
                            location="México",
                            highlights_html=[
                                "Servicios web de CFDIs de nómina en .NET Core y SQL Server."
                            ],
                        ),
                    ],
                    skill_categories=[
                        AdaptedSkillCategory(label="Backend", items=["C#", ".NET Core", "ASP.NET Core Web API"]),
                        AdaptedSkillCategory(label="Frontend", items=["Angular", "TypeScript", "JavaScript"]),
                        AdaptedSkillCategory(label="Bases de Datos", items=["SQL Server", "PostgreSQL"]),
                    ],
                    featured_projects=[
                        FeaturedProject(
                            name="Quaker State Rewards — Portal y Motor de Recompensas",
                            url="",
                            year="Abril 2023 - Junio 2023",
                            description="Portal productivo de recompensas en Angular y .NET Core.",
                            tech_stack=["Angular", "TypeScript", "C#", ".NET Core"],
                        ),
                        FeaturedProject(
                            name="Portafolio Personal de Ingeniería",
                            url="",  # LLM borró accidentalmente la URL real del portafolio
                            year="2026",
                            description="Aplicación SPA desarrollada con Angular moderno y TypeScript.",
                            tech_stack=["Angular", "TypeScript"],
                        ),
                    ],
                    education=[
                        EducationItem(
                            degree="Licenciatura en Economía (En curso)",
                            institution="Universidad Nacional Autónoma de México (UNAM)",
                            status=" | Enero 2022 - Presente",
                        ),
                        EducationItem(
                            degree="Ingeniería en Software (Titulado - Céd. Prof. 10962894)",
                            institution="Universidad Politécnica de Tecámac",
                            status=" | 2012 - 2016",
                        ),
                    ],
                    certifications=[
                        CertificationItem(
                            name="Microsoft Certified: Azure Fundamentals (AZ-900) — Agosto 2026",
                            issuer="Microsoft",
                            url="",  # LLM omitió accidentalmente la URL de credencial AZ-900
                        )
                    ],
                    languages=cv.languages,
                    llm_suggested_confirmed_synonyms=["DotNet Core", "Angular"],
                )
                return LLMResult(data=overfiltered, provider=self.provider_name, model=model or self.default_model)
            return await super().generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
                model=model,
                temperature=temperature,
            )

    db_manager = DatabaseManager(temp_settings.database_url)
    await db_manager.init_db()
    try:
        llm_router = LLMRouter(temp_settings)
        llm_router.register_provider(
            "gemini",
            OverFilteringMockLLMProvider(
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
                    title="Senior Full-Stack Developer (.NET + Angular)",
                    company="Fintech MX",
                    description_full=(
                        "Buscamos desarrollador Senior .NET Core, C#, Angular, TypeScript, "
                        "SQL Server y Microsoft Azure para plataformas empresariales."
                    ),
                )
            )
            uc = GenerateDocumentsUseCase(
                job_repo=job_repo,
                config_repo=ConfigRepository(),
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
        cv_pdf_path = Path(cv_doc.file_path)
        assert cv_pdf_path.exists()

        # 1. Extraer texto con pdfplumber y enlaces con pypdf
        with pdfplumber.open(str(cv_pdf_path)) as pdf:
            assert len(pdf.pages) <= 2, f"El CV debe mantenerse en <= 2 páginas, obtuvo {len(pdf.pages)}."
            full_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

        reader = PdfReader(str(cv_pdf_path))
        pdf_uris: list[str] = []
        for page in reader.pages:
            for annot_ref in page.get("/Annots") or []:
                action = annot_ref.get_object().get("/A")
                if action and "/URI" in action:
                    pdf_uris.append(str(action["/URI"]))

        # 2. Preservación del 100% de experience (Fundación MSI restaurada en primer lugar cronológico)
        exp_markers = [
            "Fundación MSI (Marie Stopes International)",
            "Trinum Solutions",
            "Bahia",
            "Aslogic S.A. de C.V.",
        ]
        exp_positions = [full_text.find(m) for m in exp_markers]
        for marker, pos in zip(exp_markers, exp_positions):
            assert pos != -1, f"Falta la empresa obligatoria '{marker}' en el PDF."
        assert exp_positions == sorted(exp_positions), (
            f"Las empresas deben conservar orden cronológico inverso: {list(zip(exp_markers, exp_positions))}"
        )

        # 3. Pilares esenciales Cloud & DevOps y AI-Augmented Engineering restaurados
        assert "Cloud & DevOps:" in full_text
        for cloud_skill in ("Microsoft Azure", "Azure Functions", "AWS", "AWS SQS", "Docker", "Git", "CI/CD"):
            assert cloud_skill in full_text, f"Falta skill esencial de Cloud '{cloud_skill}' en el PDF."

        assert "AI-Augmented Engineering & Herramientas:" in full_text
        for ai_skill in (
            "AI-Augmented Coding",
            "Context Engineering",
            "Spec-Driven Development",
            "Prompt Engineering",
            "Cursor",
            "Claude Code",
            "GitHub Copilot",
        ):
            assert ai_skill in full_text, f"Falta skill esencial de IA '{ai_skill}' en el PDF."

        # 4. Proyectos destacados: restaurados Maka Recompensas + Maka Vet (always_include=True) y URLs no vacías
        assert "Maka Recompensas" in full_text
        assert "Maka Vet" in full_text
        assert "https://makarecompensas.proanpetfood.com/" in full_text
        assert "https://makarecompensas.proanpetfood.com/" in pdf_uris
        assert "https://recompensas.somosmaka.com/" in full_text
        assert "https://recompensas.somosmaka.com/" in pdf_uris
        assert cv.personal_info.portfolio in full_text
        # Portfolio debe existir en encabezado + en el proyecto Portafolio Personal de Ingeniería (>=2 links)
        portfolio_links = [u for u in pdf_uris if u.rstrip("/") == cv.personal_info.portfolio.rstrip("/")]
        assert len(portfolio_links) >= 2
        # Proyecto sin URL no debe tener guion colgante
        assert "Quaker State Rewards — Portal y Motor de Recompensas —" not in full_text

        # 5. Encabezado incluye GitHub clickeable en CV y Carta de Presentación
        assert "GitHub" in full_text
        assert cv.personal_info.github in pdf_uris

        # 6. Educación sin separadores '|' huérfanos y certificación AZ-900 clickeable sin imprimir URL larga
        edu_section_start = full_text.find("EDUCACIÓN Y CERTIFICACIONES")
        lang_section_start = full_text.find("IDIOMAS")
        assert edu_section_start != -1 and lang_section_start != -1
        edu_block = full_text[edu_section_start:lang_section_start]
        assert "|" not in edu_block, f"No debe existir '|' huérfano en EDUCACIÓN: {edu_block}"
        for line in edu_block.splitlines():
            assert not line.lstrip().startswith("|"), f"Línea con '|' huérfano: {line}"
        assert "Enero 2022 - Presente" in edu_block
        assert "2012 - 2016" in edu_block
        assert "Microsoft Certified: Azure Fundamentals (AZ-900) — Microsoft (Agosto 2026)" in edu_block
        assert "Ver credencial" in edu_block
        expected_cert_url = (cv.certifications[0].url or "").strip()
        assert expected_cert_url in pdf_uris
        assert "learn.microsoft.com/api/credentials" not in edu_block

        # Confirmar también que la Carta de Presentación incluye GitHub en el encabezado
        letter_doc = next(d for d in bundle.documents if d.doc_type == "cover_letter" and d.language == "es")
        letter_reader = PdfReader(str(Path(letter_doc.file_path)))
        letter_uris = [
            str(annot_ref.get_object().get("/A")["/URI"])
            for page in letter_reader.pages
            for annot_ref in (page.get("/Annots") or [])
            if annot_ref.get_object().get("/A") and "/URI" in annot_ref.get_object().get("/A")
        ]
        assert cv.personal_info.github in letter_uris
        with pdfplumber.open(str(Path(letter_doc.file_path))) as pdf:
            letter_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
            assert "GitHub" in letter_text
    finally:
        await db_manager.close()


@pytest.mark.asyncio
async def test_github_hidden_when_empty_and_maka_vet_reinjected_alongside_maka_recompensas(
    playwright_manager: PlaywrightManager,
    tmp_path: Path,
) -> None:
    """Verifica que si github está vacío no se renderiza, y que si el LLM omite Maka Vet
    (dejando solo Maka Recompensas), CVCompletenessGuard re-inyecta Maka Vet con su URL exacta."""
    cv, _, _ = ConfigRepository().load_cv()
    guard = VeracityGuard(cv.hard_constraints)

    # Simular que el LLM incluyó Maka Recompensas + Portafolio + Quaker State pero omitió Maka Vet
    partial_payload = build_sample_cv_payload(cv, "en").model_copy(deep=True)
    partial_payload.featured_projects = [
        cv.featured_projects[0].model_copy(deep=True),  # Maka Recompensas
        cv.featured_projects[3].model_copy(deep=True),  # Portafolio Personal
        cv.featured_projects[4].model_copy(deep=True),  # Quaker State Rewards
    ]
    partial_payload.certifications = [
        CertificationItem(
            name="Microsoft Certified: Azure Fundamentals (AZ-900) — August 2026",
            issuer="Microsoft",
            url="",
        )
    ]

    enforced = CVCompletenessGuard.enforce(
        partial_payload,
        cv,
        job_description="Senior Full-Stack .NET + Angular + Azure Engineer",
        veracity_guard=guard,
    )

    project_names = [p.name for p in enforced.featured_projects]
    assert any("Maka Recompensas" in n for n in project_names)
    assert any("Maka Vet" in n for n in project_names)
    maka_vet = next(p for p in enforced.featured_projects if "Maka Vet" in p.name)
    assert maka_vet.url == "https://recompensas.somosmaka.com/"
    assert maka_vet.year == "April 2025 - October 2025"
    assert enforced.certifications[0].url == cv.certifications[0].url

    # Renderizar CV EN sin github -> no debe aparecer "GitHub" en el encabezado, sí "Verify credential"
    personal_no_github = cv.personal_info.model_copy(update={"github": ""})
    out_pdf = tmp_path / "CV_EN_NoGitHub_WithMakaVet.pdf"
    generator = HarvardPDFGenerator(playwright_manager)
    await generator.render_cv(
        personal_info=personal_no_github,
        payload=enforced,
        ats_mode="safe_natural",
        ats_keywords=["C#", ".NET Core", "Angular", "Microsoft Azure"],
        company="Global Tech",
        job_title="Senior Full-Stack Engineer",
        output_path=out_pdf,
    )

    with pdfplumber.open(str(out_pdf)) as pdf:
        assert len(pdf.pages) <= 2, f"CV con 4 proyectos debe caber en <=2 páginas, obtuvo {len(pdf.pages)}."
        en_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

    header_block = en_text[: en_text.find("PROFESSIONAL SUMMARY")]
    assert "GitHub" not in header_block
    assert "LinkedIn" in header_block and "Portfolio" in header_block
    assert "|" not in header_block
    assert "Maka Recompensas" in en_text
    assert "Maka Vet" in en_text
    assert "https://recompensas.somosmaka.com/" in en_text
    assert "Verify credential" in en_text
    assert "learn.microsoft.com/api/credentials" not in en_text

    reader = PdfReader(str(out_pdf))
    en_uris = [
        str(annot_ref.get_object().get("/A")["/URI"])
        for page in reader.pages
        for annot_ref in (page.get("/Annots") or [])
        if annot_ref.get_object().get("/A") and "/URI" in annot_ref.get_object().get("/A")
    ]
    assert "https://recompensas.somosmaka.com/" in en_uris
    assert (cv.certifications[0].url or "").strip() in en_uris
    assert all("github.com" not in u for u in en_uris)


@pytest.mark.asyncio
async def test_cover_letter_deduplicates_signature_in_pdf_and_plain_text_and_clean_header(
    playwright_manager: PlaywrightManager,
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    """Regresión: si el LLM incluye el nombre del candidato en sign_off (ES y EN) o al cierre del último párrafo,
    el PDF (pdfplumber) y plain_text muestran la firma una sola vez y el encabezado no deja '|' huérfano."""
    cv, _, _ = ConfigRepository().load_cv()

    class DuplicateSignatureMockLLMProvider(DeterministicMockLLMProvider):
        async def generate_structured(self, *, system_prompt, user_prompt, response_model, model=None, temperature=0.2):  # type: ignore[override]
            res = await super().generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
                model=model,
                temperature=temperature,
            )
            if response_model is AdaptedCoverLetterPayload:
                letter = res.data
                if letter.language == "es":
                    dirty = letter.model_copy(
                        update={
                            "closing_paragraph": letter.closing_paragraph + "\nAlexis Martinez",
                            "sign_off": "Atentamente, Alexis Martínez",
                        }
                    )
                else:
                    dirty = letter.model_copy(
                        update={
                            "closing_paragraph": letter.closing_paragraph + "\nSincerely, Alexis Martínez Juárez",
                            "sign_off": "Sincerely, Alexis Martínez Juárez",
                        }
                    )
                return LLMResult(data=dirty, provider=res.provider, model=res.model)
            return res

    # También probar casos borde del sanitizador unitariamente (solo nombre, sin acento, sin coma)
    only_name_es = build_sample_cover_letter_payload(lang="es", company="Acme", job_title="Dev").model_copy(
        update={"sign_off": "Alexis Martinez Juarez"}
    )
    assert sanitize_cover_letter_text_fields(only_name_es, full_name=cv.personal_info.full_name).sign_off == "Atentamente,"

    no_comma_en = build_sample_cover_letter_payload(lang="en", company="Acme", job_title="Dev").model_copy(
        update={"sign_off": "Best regards\nAlexis Martinez"}
    )
    assert sanitize_cover_letter_text_fields(no_comma_en, full_name=cv.personal_info.full_name).sign_off == "Best regards,"

    db_manager = DatabaseManager(temp_settings.database_url)
    await db_manager.init_db()
    try:
        llm_router = LLMRouter(temp_settings)
        llm_router.register_provider(
            "gemini",
            DuplicateSignatureMockLLMProvider(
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
                    title="Senior Full-Stack Engineer",
                    company="Empresa Demo",
                    description_full="Buscamos Senior .NET Core, Angular y Microsoft Azure 100% remoto.",
                )
            )
            uc = GenerateDocumentsUseCase(
                job_repo=job_repo,
                config_repo=ConfigRepository(),
                llm_router=llm_router,
                pdf_generator=pdf_gen,
                outputs_root=outputs_root,
            )
            bundle = await uc.execute(
                job_orm.id,
                GenerateDocumentsRequest(
                    output_language="both",
                    ats_mode="safe_natural",
                    llm_provider="gemini",
                ),
            )

        for lang, expected_sign_off, expected_portfolio_label in (
            ("es", "Atentamente,", "Portafolio"),
            ("en", "Sincerely,", "Portfolio"),
        ):
            letter_doc = next(
                d for d in bundle.documents if d.doc_type == "cover_letter" and d.language == lang
            )
            plain = letter_doc.plain_text or ""
            assert plain.endswith(f"{expected_sign_off}\n{cv.personal_info.full_name}"), (
                f"Firma incorrecta en plain_text ({lang}): {plain!r}"
            )
            assert plain.lower().count("alexis") == 1, (
                f"El nombre del candidato apareció más de una vez en plain_text ({lang}): {plain!r}"
            )

            with pdfplumber.open(str(Path(letter_doc.file_path))) as pdf:
                assert len(pdf.pages) == 1
                pdf_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
                words = pdf.pages[0].extract_words()

            # 1 vez en el encabezado <h1> + 1 vez en la firma final = 2 exactas (jamás 3)
            assert pdf_text.lower().count("alexis mart") == 2, (
                f"Firma duplicada detectada en PDF ({lang}): {pdf_text!r}"
            )
            body_after_header = pdf_text.split(expected_portfolio_label, 1)[1]
            assert body_after_header.lower().count("alexis") == 1, (
                f"Nombre duplicado en el cuerpo de la carta ({lang}): {body_after_header!r}"
            )
            assert f"{expected_sign_off}\n{cv.personal_info.full_name}" in pdf_text
            assert f"{expected_sign_off} Alexis" not in pdf_text

            # Barra de contacto sin '|' huérfano y en una sola línea limpia incluyendo GitHub y Portafolio
            assert "|" not in pdf_text
            linkedin_w = next(w for w in words if w["text"] == "LinkedIn")
            github_w = next(w for w in words if w["text"] == "GitHub")
            portfolio_w = next(w for w in words if w["text"] == expected_portfolio_label)
            assert abs(linkedin_w["top"] - github_w["top"]) <= 2.0
            assert abs(linkedin_w["top"] - portfolio_w["top"]) <= 2.0
    finally:
        await db_manager.close()


def test_cv_completeness_guard_en_localizes_reinjected_experience_and_ai_label() -> None:
    """Verifica localización EN al re-inyectar empresas omitidas y categoría AI-Augmented Engineering."""
    cv, _, _ = ConfigRepository().load_cv()
    guard = VeracityGuard(cv.hard_constraints)
    incomplete_en = AdaptedCVPayload(
        language="en",
        target_role_subtitle="Senior Full-Stack Engineer",
        professional_summary="Senior engineer.",
        experiences=[],
        skill_categories=[
            AdaptedSkillCategory(label="Backend", items=["C#", ".NET Core"]),
        ],
        featured_projects=[],
        education=cv.education,
        certifications=cv.certifications,
        languages=cv.languages,
    )
    enforced = CVCompletenessGuard.enforce(
        incomplete_en,
        cv,
        job_description="Senior .NET Core, Angular, Azure and AI engineer",
        veracity_guard=guard,
    )
    assert len(enforced.experiences) == len(cv.experience)
    assert enforced.experiences[0].company == cv.experience[0].company
    assert "September 2026 - November 2026" == enforced.experiences[0].period
    assert "Remote, Mexico" == enforced.experiences[0].location
    labels = [c.label for c in enforced.skill_categories]
    assert "Cloud & DevOps" in labels
    assert "AI-Augmented Engineering & Tools" in labels
    assert 3 <= len(enforced.featured_projects) <= 4
