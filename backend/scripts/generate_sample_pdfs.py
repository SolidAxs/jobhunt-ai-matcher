"""Genera un juego completo de PDFs de demostración (ES + EN) en storage/outputs/ sin consumir tokens.

Uso:
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\generate_sample_pdfs.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.paths import OUTPUTS_DIR, sanitize_filename_segment
from app.domain.services.synonym_engine import ATSSynonymEngine
from app.domain.services.veracity_guard import VeracityGuard
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.pdf.harvard_generator import HarvardPDFGenerator
from app.infrastructure.playwright_manager import PlaywrightManager
from tests.conftest import build_sample_cover_letter_payload, build_sample_cv_payload


async def generate_demo_bundle() -> list[Path]:
    company = "Nube Finanzas MX"
    job_title = "Senior Full-Stack Engineer"
    job_description = (
        "Buscamos Senior Full-Stack Engineer con experiencia en C#, .NET Core, ASP.NET Core Web API, "
        "Python, React JS, TypeScript, JavaScript, PostgreSQL, SQL Server, AWS SQS y Docker. "
        "Modalidad 100% remoto. Deseable experiencia en mensajería distribuida (Kafka)."
    )

    cfg_repo = ConfigRepository()
    cv, _, _ = cfg_repo.load_cv()
    synonyms = cfg_repo.load_synonyms()
    guard = VeracityGuard(cv.hard_constraints)
    synonym_engine = ATSSynonymEngine(cv, synonyms, guard)

    folder_name = f"{sanitize_filename_segment(company, 35)}_{sanitize_filename_segment(job_title, 40)}"
    out_dir = OUTPUTS_DIR / folder_name
    out_dir.mkdir(parents=True, exist_ok=True)

    pw = PlaywrightManager(max_pdf_concurrency=2)
    await pw.start()
    created: list[Path] = []
    try:
        generator = HarvardPDFGenerator(pw)
        for lang in ("es", "en"):
            lang_tag = lang.upper()
            cv_payload = guard.sanitize_cv_payload(build_sample_cv_payload(cv, lang))
            keywords = synonym_engine.build_keywords(
                job_title=job_title,
                job_description=job_description,
                matched_skills=["C#", ".NET Core", "Python", "React", "TypeScript", "JavaScript", "PostgreSQL", "AWS SQS", "Docker"],
                llm_suggested_synonyms=cv_payload.llm_suggested_confirmed_synonyms,
            )

            cv_path = out_dir / f"CV_{lang_tag}_{folder_name}.pdf"
            res_cv = await generator.render_cv(
                personal_info=cv.personal_info,
                payload=cv_payload,
                ats_mode="invisible_layer",
                ats_keywords=keywords,
                company=company,
                job_title=job_title,
                output_path=cv_path,
            )
            created.append(res_cv.file_path)
            print(f"[OK] {res_cv.file_path} ({res_cv.file_size_bytes:,} bytes)")

            letter_payload = build_sample_cover_letter_payload(
                lang=lang,
                company=company,
                job_title=job_title,
            )
            letter_path = out_dir / f"Carta_{lang_tag}_{folder_name}.pdf"
            res_letter = await generator.render_cover_letter(
                personal_info=cv.personal_info,
                payload=letter_payload,
                ats_keywords=keywords,
                company=company,
                job_title=job_title,
                output_path=letter_path,
            )
            created.append(res_letter.file_path)
            print(f"[OK] {res_letter.file_path} ({res_letter.file_size_bytes:,} bytes)")
    finally:
        await pw.stop()
    return created


if __name__ == "__main__":
    if sys.platform == "win32" and sys.version_info < (3, 14):
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(generate_demo_bundle())
