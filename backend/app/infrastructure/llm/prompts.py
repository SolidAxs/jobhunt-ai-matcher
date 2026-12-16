"""Construcción de prompts compactos (YAML) y sin PII para matching y generación bilingüe ES/EN."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

import yaml

from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import ATSMode, DocumentLanguage
from app.domain.models.match import JobMatchDetail, ModalityHeuristicResult
from app.domain.services.pii_sanitizer import PIISanitizer

MAX_MATCH_JOB_DESC_CHARS = 3500
MAX_CV_JOB_DESC_CHARS = 3000
MAX_COVER_LETTER_JOB_DESC_CHARS = 2800
MAX_PROJECT_DESC_CHARS = 260

_REPEATED_AI_TOOL_PREFIXES = (
    "ai-augmented coding",
    "context engineering",
    "agentic workflows",
    "prompt engineering",
    "evaluation (evals)",
    "automated testing & verification",
    "cursor",
    "google antigravity",
    "github copilot",
    "claude code",
    "openai codex cli",
)


def _dump_compact_yaml(payload: dict[str, Any]) -> str:
    """Serializa un payload en YAML compacto Unicode (mucho menos tokens que JSON indentado)."""
    return yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=1000,
    ).strip()


def truncate_job_description(description: str, *, max_chars: int) -> str:
    """Normaliza espacios en blanco y recorta descripciones crudas excesivas sin perder contexto inicial."""
    cleaned = re.sub(r"[ \t]+", " ", (description or "").strip())
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if len(cleaned) <= max_chars:
        return cleaned
    marker = "\n[... descripción recortada por longitud]"
    budget = max(200, max_chars - len(marker))
    snippet = cleaned[:budget]
    cut = max(snippet.rfind("\n"), snippet.rfind(". "))
    if cut >= int(budget * 0.65):
        snippet = snippet[: cut + 1]
    else:
        snippet = snippet.rsplit(" ", 1)[0]
    return f"{snippet.rstrip()}{marker}"


def _trim_sentence(text: str, max_chars: int) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    snippet = cleaned[:max_chars]
    last_dot = snippet.rfind(".")
    if last_dot >= int(max_chars * 0.55):
        return snippet[: last_dot + 1].strip()
    return snippet.rsplit(" ", 1)[0].rstrip(",;:") + "."


def _compact_tech_stack(stack: list[str], *, collapse_repeated_ai: bool = True) -> str:
    """Compacta una lista tech_stack en cadena CSV y evita repetir el bloque de 11 herramientas IA."""
    kept: list[str] = []
    has_ai_block = False
    for raw in stack:
        item = raw.strip()
        if not item:
            continue
        low = item.lower()
        if collapse_repeated_ai and any(low.startswith(prefix) for prefix in _REPEATED_AI_TOOL_PREFIXES):
            has_ai_block = True
            continue
        kept.append(item)
    if has_ai_block:
        kept.append("AI-Augmented Engineering")
    return ", ".join(kept)


def _compact_skills(skills_dict: dict[str, Any], *, include_years: bool = False) -> dict[str, str]:
    """Compacta skills detalladas en cadenas legibles por categoría para minimizar tokens."""

    def _fmt_detailed(items: list[dict[str, Any]]) -> str:
        parts: list[str] = []
        for entry in items:
            name = str(entry.get("name", "")).strip()
            if not name:
                continue
            notes = str(entry.get("notes") or "").strip()
            years = entry.get("years")
            if notes:
                parts.append(f"{name} [{notes}]")
            elif include_years and years:
                parts.append(f"{name} ({years}a)")
            else:
                parts.append(name)
        return ", ".join(parts)

    return {
        "backend": _fmt_detailed(skills_dict.get("backend", [])),
        "frontend": _fmt_detailed(skills_dict.get("frontend", [])),
        "databases": _fmt_detailed(skills_dict.get("databases", [])),
        "cloud_and_devops": _fmt_detailed(skills_dict.get("cloud_and_devops", [])),
        "architecture_and_messaging": ", ".join(skills_dict.get("architecture_and_messaging", [])),
        "integrations_and_tools": ", ".join(skills_dict.get("integrations_and_tools", [])),
    }


def _compact_cv_for_prompt(
    cv: BaseCVConfig,
    *,
    purpose: Literal["match", "cv", "cover_letter"],
    language: DocumentLanguage | None = None,
) -> dict[str, Any]:
    """Construye una vista compacta del CV sobre PIISanitizer (cero PII, cero synonyms_map)."""
    sanitized = PIISanitizer.sanitize_cv_for_llm(cv)
    profile = sanitized["candidate_profile"]
    summaries = sanitized["summaries"]

    if language == "en":
        headline = profile["headline_en"]
        summary_text = summaries["en"].strip()
    else:
        headline = profile["headline_es"]
        summary_text = summaries["es"].strip()

    base_profile = {
        "headline": headline,
        "years_of_experience": profile["years_of_experience"],
        "tech_lead_years": profile["tech_lead_years"],
    }

    if purpose == "cover_letter":
        return {
            "candidate_profile": base_profile,
            "summary": summary_text,
            "skills": _compact_skills(sanitized["skills"], include_years=False),
            "soft_skills": sanitized["soft_skills"],
            "experience": [
                {
                    "company": exp["company"],
                    "role": exp["role"],
                    "period": exp["period"],
                    "highlights": exp["highlights"],
                }
                for exp in sanitized["experience"]
            ],
            "featured_projects": [
                {
                    "name": proj["name"],
                    "year": proj["year"],
                    "description": _trim_sentence(proj["description"], 200),
                }
                for proj in sanitized["featured_projects"]
            ],
            "hard_constraints": sanitized["hard_constraints"],
        }

    if purpose == "cv":
        return {
            "candidate_profile": base_profile,
            "summary": summary_text,
            "skills": _compact_skills(sanitized["skills"], include_years=False),
            "soft_skills": sanitized["soft_skills"],
            "experience": [
                {
                    "company": exp["company"],
                    "role": exp["role"],
                    "period": exp["period"],
                    "location": exp["location"],
                    "highlights": exp["highlights"],
                    "tech_stack": _compact_tech_stack(exp["tech_stack"]),
                }
                for exp in sanitized["experience"]
            ],
            "featured_projects": [
                {
                    "name": proj["name"],
                    "url": proj["url"],
                    "year": proj["year"],
                    "always_include": proj["always_include"],
                    "description": _trim_sentence(proj["description"], MAX_PROJECT_DESC_CHARS),
                    "tech_stack": _compact_tech_stack(proj["tech_stack"]),
                }
                for proj in sanitized["featured_projects"]
            ],
            "education": sanitized["education"],
            "certifications": sanitized["certifications"],
            "languages": sanitized["languages"],
            "hard_constraints": {
                "do_not_claim_production_experience": sanitized["hard_constraints"][
                    "do_not_claim_production_experience"
                ]
            },
        }

    # purpose == "match"
    return {
        "candidate_profile": base_profile,
        "job_preferences": sanitized["job_preferences"],
        "summary": summary_text,
        "skills": _compact_skills(sanitized["skills"], include_years=True),
        "soft_skills": sanitized["soft_skills"],
        "experience": [
            {
                "company": exp["company"],
                "role": exp["role"],
                "period": exp["period"],
                "highlights": exp["highlights"],
                "tech_stack": _compact_tech_stack(exp["tech_stack"]),
            }
            for exp in sanitized["experience"]
        ],
        "featured_projects": [
            {
                "name": proj["name"],
                "year": proj["year"],
                "description": _trim_sentence(proj["description"], 200),
                "tech_stack": _compact_tech_stack(proj["tech_stack"]),
            }
            for proj in sanitized["featured_projects"]
        ],
        "languages": sanitized["languages"],
        "hard_constraints": sanitized["hard_constraints"],
    }


def build_match_prompts(
    *,
    cv: BaseCVConfig,
    job_title: str,
    company: str,
    location_raw: str | None,
    description_full: str,
    heuristics: ModalityHeuristicResult,
    min_match_score: int,
) -> tuple[str, str]:
    compact_cv = _compact_cv_for_prompt(cv, purpose="match", language="es")
    trimmed_desc = truncate_job_description(description_full, max_chars=MAX_MATCH_JOB_DESC_CHARS)

    system_prompt = (
        "Eres un Arquitecto de Software Senior y Tech Recruiter en México/LATAM. "
        "Evalúa compatibilidad entre un perfil técnico anonimizado y una vacante con veracidad absoluta.\n"
        "REGLAS:\n"
        "1. Respeta `hard_constraints.do_not_claim_production_experience`: jamás afirmes experiencia productiva en esas tecnologías.\n"
        "2. Si una brecha está en `hard_constraints.transferable_bridges`, regístrala en `brechas_detectadas` y añade el puente en `transferable_bridges_aplicables`.\n"
        "3. Para `modalidad_detectada`, respeta negaciones explícitas ('no remoto', '100% presencial', 'híbrido X días') y cita la frase literal en `evidencia_modalidad`.\n"
        "4. Considera `candidate_profile_sanitized.soft_skills` al evaluar seniority y redactar `razonamiento_breve` sin ocultar brechas técnicas.\n"
        f"5. Marca `encaja=true` solo si `match_score >= {min_match_score}` sin bloqueo excluyente crítico.\n"
        "6. Responde ÚNICAMENTE con un objeto JSON válido que cumpla el esquema."
    )

    user_payload = {
        "candidate_profile_sanitized": compact_cv,
        "vacancy": {
            "title": job_title,
            "company": company,
            "location_declared": location_raw or "No especificada",
            "description_full": trimmed_desc,
        },
        "deterministic_heuristics": heuristics.model_dump(),
        "min_match_score": min_match_score,
    }
    return system_prompt, _dump_compact_yaml(user_payload)


def build_cv_adaptation_prompts(
    *,
    cv: BaseCVConfig,
    language: DocumentLanguage,
    job_title: str,
    company: str,
    job_description: str,
    match_detail: JobMatchDetail | None,
    ats_mode: ATSMode,
) -> tuple[str, str]:
    compact_cv = _compact_cv_for_prompt(cv, purpose="cv", language=language)
    trimmed_desc = truncate_job_description(job_description, max_chars=MAX_CV_JOB_DESC_CHARS)

    lang_instruction = (
        "Redacta todo en ESPAÑOL técnico profesional natural (verbos de impacto: Diseñé, Lideré, Implementé, Optimicé)."
        if language == "es"
        else "Write all content in idiomatic technical ENGLISH (impact verbs: Architected, Led, Engineered, Delivered, Optimized)."
    )

    skill_category_guide = (
        "(1) Stack principal ('Backend & Arquitectura' o 'Frontend'), (2) Stack complementario, "
        "(3) 'Bases de Datos', (4) 'Cloud & DevOps' (conservar Microsoft Azure, Azure Functions, AWS, AWS SQS, Docker, Git, CI/CD) "
        "y (5) 'AI-Augmented Engineering & Herramientas' (conservar AI-Augmented Coding, Context Engineering, Spec-Driven Development, "
        "Prompt Engineering, Automated Testing & Verification, Cursor, Claude Code, GitHub Copilot, OpenAI Codex CLI, Google Antigravity). "
        "Títulos ÚNICAMENTE en español (sin mezclar con '/')."
        if language == "es"
        else "(1) Primary stack ('Backend & Architecture' or 'Frontend'), (2) Complementary stack, "
        "(3) 'Databases', (4) 'Cloud & DevOps' (keep Microsoft Azure, Azure Functions, AWS, AWS SQS, Docker, Git, CI/CD) "
        "and (5) 'AI-Augmented Engineering & Tools' (keep AI-Augmented Coding, Context Engineering, Spec-Driven Development, "
        "Prompt Engineering, Automated Testing & Verification, Cursor, Claude Code, GitHub Copilot, OpenAI Codex CLI, Google Antigravity). "
        "Use category titles ONLY in English (never mix ES/EN with '/')."
    )

    system_prompt = (
        "Eres especialista en CVs ejecutivos formato Harvard Moderno 100% ATS-friendly.\n"
        f"{lang_instruction}\n"
        "REGLAS INQUEBRANTABLES:\n"
        "1. VERACIDAD: Nunca inventes empresas, fechas, métricas ni tecnologías. Respeta `hard_constraints.do_not_claim_production_experience`. "
        "No asignes a una empresa tecnologías fuera de su `tech_stack`.\n"
        "2. EXPERIENCIA COMPLETA: PROHIBIDO omitir cualquier empresa de `candidate_profile_sanitized.experience` (conservar todas en orden cronológico inverso). "
        "Prioriza en `highlights_html` las tecnologías coincidentes con la vacante y conserva menciones concisas a Cloud y AI-Augmented Engineering en Fundación MSI y Trinum Solutions.\n"
        f"3. SKILLS Y RESUMEN: Incluye 5 categorías en `skill_categories` ordenadas según la vacante: {skill_category_guide} "
        "PROHIBIDO repetir habilidades entre o dentro de categorías. "
        "PROHIBIDO listas de alias/sinónimos entre paréntesis (ej. 'Python (Python 3, Python3)') ni tecnologías ausentes del perfil; "
        "solo paréntesis descriptivos reales de `base_cv.yaml` (ej. 'AWS SQS (colas FIFO)', 'Flutter (Dart)'). "
        "Mantén en `professional_summary` mención ejecutiva a Cloud y AI-Augmented Engineering.\n"
        "4. `soft_skills`: Integra 2-3 competencias de `candidate_profile_sanitized.soft_skills` en `professional_summary` y logros; nunca crees categoría de soft skills en `skill_categories`.\n"
        "5. `featured_projects`: `Maka Recompensas` y `Maka Vet` son plataformas distintas y nunca deben fusionarse. "
        "Incluye obligatoriamente todos los proyectos con `always_include: true` más los más afines (3 a 4 proyectos, descripciones de 1-2 líneas para mantener el CV en máximo 2 páginas). "
        "Conserva intactas `url` no vacías (incl. `[PORTFOLIO_URL_OMITTED]`) y `year`.\n"
        "6. TEXTO PLANO LIMPIO: PROHIBIDO HTML (`<strong>`, `<b>`, `<em>`, etc.), Markdown (`**`, `__`, `` ` ``) y separadores `|` huérfanos.\n"
        "7. En `llm_suggested_confirmed_synonyms` sugiere solo sinónimos de skills confirmadas. Responde ÚNICAMENTE con JSON válido."
    )

    user_payload = {
        "target_language": language,
        "ats_mode": ats_mode,
        "candidate_profile_sanitized": compact_cv,
        "target_vacancy": {
            "title": job_title,
            "company": company,
            "description": trimmed_desc,
            "matched_skills": match_detail.skills_coincidentes if match_detail else [],
        },
    }
    return system_prompt, _dump_compact_yaml(user_payload)


def build_cover_letter_prompts(
    *,
    cv: BaseCVConfig,
    language: DocumentLanguage,
    job_title: str,
    company: str,
    job_description: str,
    match_detail: JobMatchDetail | None,
) -> tuple[str, str]:
    compact_cv = _compact_cv_for_prompt(cv, purpose="cover_letter", language=language)
    trimmed_desc = truncate_job_description(job_description, max_chars=MAX_COVER_LETTER_JOB_DESC_CHARS)
    today_iso = date.today().isoformat()

    lang_instruction = (
        "Redacta una carta de presentación ejecutiva en ESPAÑOL profesional natural (3 párrafos concisos)."
        if language == "es"
        else "Write an executive cover letter in idiomatic professional ENGLISH (3 concise paragraphs)."
    )

    system_prompt = (
        "Eres redactor ejecutivo de cartas de presentación técnicas formato Harvard Moderno.\n"
        f"{lang_instruction}\n"
        "REGLAS:\n"
        "1. VERACIDAD: Conecta logros reales del perfil con la vacante. Nunca afirmes experiencia productiva en `hard_constraints.do_not_claim_production_experience`.\n"
        "2. Si una brecha está en `hard_constraints.transferable_bridges`, menciónala honestamente como base transferible.\n"
        "3. `soft_skills`: Integra naturalmente 2-3 competencias de `candidate_profile_sanitized.soft_skills` en la narrativa.\n"
        "4. No incluyas correo, teléfono ni expectativas salariales.\n"
        "5. `sign_off`: ÚNICAMENTE la fórmula de cierre terminada en coma (ej. 'Atentamente,' o 'Sincerely,'), NUNCA el nombre del candidato ni al final de `closing_paragraph`.\n"
        "6. TEXTO PLANO LIMPIO: PROHIBIDO HTML (`<strong>`, `<b>`, etc.) y Markdown (`**`, `__`, `` ` ``). Responde ÚNICAMENTE con JSON válido."
    )

    user_payload = {
        "target_language": language,
        "today_iso": today_iso,
        "candidate_profile_sanitized": compact_cv,
        "target_vacancy": {
            "title": job_title,
            "company": company,
            "description": trimmed_desc,
            "matched_skills": match_detail.skills_coincidentes if match_detail else [],
            "gaps": match_detail.brechas_detectadas if match_detail else [],
            "transferable_bridges": match_detail.transferable_bridges_aplicables if match_detail else [],
        },
    }
    return system_prompt, _dump_compact_yaml(user_payload)
