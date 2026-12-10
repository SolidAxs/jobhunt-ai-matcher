"""Tests de validación de config/base_cv.yaml, config/synonyms_map.json y PIISanitizer."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from app.core.paths import BASE_CV_PATH, SYNONYMS_MAP_PATH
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
    assert len(cv.experience) == 4
    assert len(cv.hard_constraints.do_not_claim_production_experience) >= 8
    assert len(cv_hash) == 64
    assert "personal_info:" in raw_yaml

    confirmed = cv.extract_confirmed_skills()
    confirmed_lower = {s.lower() for s in confirmed}
    # Verifica unión de skills detalladas, notes, listas planas y tech_stack
    assert "c#" in confirmed_lower
    assert ".net core" in confirmed_lower
    assert "azure functions" in confirmed_lower
    assert "clean architecture" in confirmed_lower
    assert "netsuite" in confirmed_lower
    assert "react" in confirmed_lower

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
    saved_cv, _, new_hash = repo.save_cv(config=cv)
    assert saved_cv.job_preferences.availability == "2 semanas"
    assert new_hash != old_hash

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

    sys_cl, usr_cl = build_cover_letter_prompts(
        cv=cv,
        language="es",
        job_title="Senior Full-Stack Engineer",
        company="Acme Tech",
        job_description="Buscamos .NET Core, React y AWS SQS.",
        match_detail=None,
    )
    assert PIISanitizer.find_pii_leaks(sys_cl + "\n" + usr_cl, cv) == []
