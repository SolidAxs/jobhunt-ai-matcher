"""Tests automatizados con pdfplumber y pypdf para validar PDFs Harvard Moderno ATS-friendly."""

from __future__ import annotations

from pathlib import Path

import pdfplumber
import pytest
from pypdf import PdfReader

from app.domain.services.synonym_engine import ATSSynonymEngine
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.pdf.font_loader import check_fonts_ready
from app.infrastructure.pdf.harvard_generator import HarvardPDFGenerator
from app.infrastructure.playwright_manager import PlaywrightManager
from tests.conftest import build_sample_cover_letter_payload, build_sample_cv_payload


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

    # En Modo 2 NO existe texto oculto de 1px, pero sí sinónimos visibles y metadatos /Keywords
    assert len(tiny_chars) == 0, "En Modo 2 (safe_natural) no debe existir texto blanco de 1px."
    assert "PROFESSIONAL SUMMARY" in en_text
    assert "PROFESSIONAL EXPERIENCE" in en_text
    assert "TECHNICAL SKILLS" in en_text
    assert "React (" in en_text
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
        letter_text = "\n".join((page.extract_text() or "") for page in pdf.pages)

    assert cv.personal_info.full_name in letter_text
    assert cv.personal_info.email in letter_text
    assert "Global FinTech" in letter_text
    assert guard.find_violations(letter_text, allow_honest_bridges=True) == []
