"""Tests de validación de config/base_cv.yaml, config/synonyms_map.json y PIISanitizer."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest
import yaml

from app.api.main import create_app
from app.core.config import Settings
from app.core.paths import BASE_CV_PATH, SYNONYMS_MAP_PATH
from app.domain.models.cv import FeaturedProject
from app.domain.models.match import ModalityHeuristicResult
from app.domain.services.pii_sanitizer import PIISanitizer
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.llm.prompts import (
    build_cover_letter_prompts,
    build_cv_adaptation_prompts,
    build_match_prompts,
)


def test_real_config_files_validate_strictly() -> None:
    repo = ConfigRepository()
    cv, raw_yaml, cv_hash = repo.load_cv()
    synonyms = repo.load_synonyms()

    assert cv.personal_info.full_name == "Alexis Martínez Juárez"
    assert cv.personal_info.github == "https://github.com/SolidAxs"
    assert len(cv.experience) >= 4
    assert len(cv.soft_skills) >= 5
    assert any("Liderazgo técnico" in skill for skill in cv.soft_skills)
    assert len(cv.featured_projects) == 5
    always_names = [p.name for p in cv.featured_projects if p.always_include]
    assert any("Maka Recompensas" in n for n in always_names)
    assert any("Maka Vet" in n for n in always_names)
    assert any((p.url or "") == "" for p in cv.featured_projects)
    assert any("-" in p.year for p in cv.featured_projects)
    assert len(cv.certifications) >= 1
    assert (cv.certifications[0].url or "").startswith("https://learn.microsoft.com/")
    assert len(cv.hard_constraints.do_not_claim_production_experience) >= 8
    assert len(cv_hash) == 64
    assert "personal_info:" in raw_yaml
    assert "soft_skills:" in raw_yaml

    confirmed = cv.extract_confirmed_skills()
    confirmed_lower = {s.lower() for s in confirmed}
    # Verifica unión de skills detalladas, notes, listas planas y tech_stack
    assert "c#" in confirmed_lower
    assert ".net core" in confirmed_lower
    assert "azure functions" in confirmed_lower
    assert "clean architecture" in confirmed_lower
    assert any("netsuite" in s for s in confirmed_lower)
    assert any("react" in s for s in confirmed_lower)

    assert len(synonyms) >= 40
    assert "ReactJS" in synonyms["React"]
    assert "Java-Script" in synonyms["JavaScript"]


def test_config_atomic_save_roundtrip_on_temp_copy(tmp_path: Path) -> None:
    tmp_cv = tmp_path / "base_cv.yaml"
    tmp_syn = tmp_path / "synonyms_map.json"
    shutil.copyfile(BASE_CV_PATH, tmp_cv)
    shutil.copyfile(SYNONYMS_MAP_PATH, tmp_syn)

    repo = ConfigRepository(cv_path=tmp_cv, synonyms_path=tmp_syn)
    cv, _, old_hash = repo.load_cv()
    cv.job_preferences.availability = "2 semanas"
    cv.soft_skills.append("Negociación técnica con producto")
    cv.featured_projects.append(
        FeaturedProject(
            name="Proyecto Interno Sin URL",
            url=None,
            year="Enero 2025 - Abril 2025",
            description="Proyecto interno sin enlace público.",
            tech_stack=["Python", "FastAPI"],
        )
    )
    saved_cv, saved_yaml, new_hash = repo.save_cv(config=cv)
    assert saved_cv.job_preferences.availability == "2 semanas"
    assert "Negociación técnica con producto" in saved_cv.soft_skills
    assert "soft_skills:" in saved_yaml
    assert new_hash != old_hash

    reloaded_cv, _, _ = repo.load_cv()
    assert "Negociación técnica con producto" in reloaded_cv.soft_skills
    internal_proj = next(p for p in reloaded_cv.featured_projects if p.name == "Proyecto Interno Sin URL")
    assert internal_proj.url in ("", None)
    assert internal_proj.year == "Enero 2025 - Abril 2025"

    # Verifica también FeaturedProject omitiendo url y con año entero
    minimal_proj = FeaturedProject.model_validate(
        {"name": "Proyecto Sin Campo URL", "year": 2026, "description": "Demo"}
    )
    assert minimal_proj.url == ""
    assert minimal_proj.year == "2026"

    syns = repo.load_synonyms()
    syns["Postman"] = ["Postman", "API Testing"]
    saved_syns = repo.save_synonyms(syns)
    assert "Postman" in saved_syns


def test_pii_sanitizer_excludes_sensitive_data_from_all_llm_prompts() -> None:
    cv, _, _ = ConfigRepository().load_cv()
    sanitized = PIISanitizer.sanitize_cv_for_llm(cv)
    serialized = json.dumps(sanitized, ensure_ascii=False)

    leaks = PIISanitizer.find_pii_leaks(serialized, cv)
    assert leaks == [], f"Fugas de PII detectadas en sanitize_cv_for_llm: {leaks}"
    assert "email" not in serialized.lower()
    assert "salary_expectation" not in serialized.lower()
    assert sanitized["soft_skills"] == cv.soft_skills

    # Verificar que proyectos con url="" siguen vacíos y solo el portafolio usa [PORTFOLIO_URL_OMITTED]
    by_name = {p["name"]: p for p in sanitized["featured_projects"]}
    assert by_name["Portafolio Personal de Ingeniería"]["url"] == "[PORTFOLIO_URL_OMITTED]"
    assert by_name["Quaker State Rewards — Portal y Motor de Recompensas"]["url"] == ""
    assert any(p["url"] == "" for p in sanitized["featured_projects"])

    # Probar los 3 constructores de prompts reales
    sys_m, usr_m = build_match_prompts(
        cv=cv,
        job_title="Senior Full-Stack Engineer",
        company="Acme Tech",
        location_raw="Remoto, México",
        description_full="Buscamos ingeniero .NET Core, Python y React 100% remoto.",
        heuristics=ModalityHeuristicResult(modality_hint="remoto", evidence_snippets=["100% remoto"]),
        min_match_score=70,
    )
    assert PIISanitizer.find_pii_leaks(sys_m + "\n" + usr_m, cv) == []
    assert "soft_skills" in sys_m
    assert yaml.safe_load(usr_m)["candidate_profile_sanitized"]["soft_skills"] == cv.soft_skills

    sys_cv, usr_cv = build_cv_adaptation_prompts(
        cv=cv,
        language="en",
        job_title="Senior Full-Stack Engineer",
        company="Acme Tech",
        job_description="We need .NET Core, Python, React, PostgreSQL and Docker.",
        match_detail=None,
        ats_mode="invisible_layer",
    )
    assert PIISanitizer.find_pii_leaks(sys_cv + "\n" + usr_cv, cv) == []
    assert "soft_skills" in sys_cv
    assert "always_include: true" in sys_cv
    assert "Maka Vet" in sys_cv
    assert "Cloud & DevOps" in sys_cv
    assert "AI-Augmented Engineering" in sys_cv
    assert "omitir cualquier empresa" in sys_cv
    assert "máximo 2 páginas" in sys_cv
    usr_cv_payload = yaml.safe_load(usr_cv)["candidate_profile_sanitized"]
    assert usr_cv_payload["soft_skills"] == cv.soft_skills
    assert len(usr_cv_payload["featured_projects"]) == 5

    sys_cl, usr_cl = build_cover_letter_prompts(
        cv=cv,
        language="es",
        job_title="Senior Full-Stack Engineer",
        company="Acme Tech",
        job_description="Buscamos .NET Core, React y AWS SQS.",
        match_detail=None,
    )
    assert PIISanitizer.find_pii_leaks(sys_cl + "\n" + usr_cl, cv) == []
    assert "soft_skills" in sys_cl
    assert "sign_off" in sys_cl
    assert yaml.safe_load(usr_cl)["candidate_profile_sanitized"]["soft_skills"] == cv.soft_skills


@pytest.mark.asyncio
async def test_config_cv_api_get_and_put_persist_soft_skills_and_optional_project_urls(
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    tmp_cv = tmp_path / "base_cv.yaml"
    tmp_syn = tmp_path / "synonyms_map.json"
    shutil.copyfile(BASE_CV_PATH, tmp_cv)
    shutil.copyfile(SYNONYMS_MAP_PATH, tmp_syn)

    repo = ConfigRepository(cv_path=tmp_cv, synonyms_path=tmp_syn)
    app = create_app(
        settings=temp_settings,
        config_repo=repo,
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp_get = await client.get("/api/v1/config/cv")
            assert resp_get.status_code == 200
            body = resp_get.json()
            cfg = body["config"]
            assert len(cfg["soft_skills"]) >= 5
            assert len(cfg["featured_projects"]) == 5
            assert any(p["url"] == "" for p in cfg["featured_projects"])

            cfg["soft_skills"].append("Facilitación de talleres de arquitectura")
            cfg["featured_projects"].append(
                {
                    "name": "Motor Interno de Conciliación",
                    "url": "",
                    "year": "Febrero 2024 - Agosto 2024",
                    "description": "Sistema interno sin URL pública.",
                    "tech_stack": ["C#", ".NET Core"],
                }
            )
            resp_put = await client.put("/api/v1/config/cv", json={"config": cfg})
            assert resp_put.status_code == 200
            updated = resp_put.json()["config"]
            assert "Facilitación de talleres de arquitectura" in updated["soft_skills"]
            added = next(p for p in updated["featured_projects"] if p["name"] == "Motor Interno de Conciliación")
            assert added["url"] == ""
            assert added["year"] == "Febrero 2024 - Agosto 2024"

            # Confirmar persistencia al volver a leer vía GET
            resp_get_again = await client.get("/api/v1/config/cv")
            assert resp_get_again.status_code == 200
            persisted = resp_get_again.json()["config"]
            assert "Facilitación de talleres de arquitectura" in persisted["soft_skills"]
            assert any(
                p["name"] == "Motor Interno de Conciliación"
                and p["url"] == ""
                and p["year"] == "Febrero 2024 - Agosto 2024"
                for p in persisted["featured_projects"]
            )
