"""Construcción de prompts sin PII para matching y generación bilingüe ES/EN."""

from __future__ import annotations

import json
from datetime import date

from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import ATSMode, DocumentLanguage
from app.domain.models.match import JobMatchDetail, ModalityHeuristicResult
from app.domain.services.pii_sanitizer import PIISanitizer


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
    sanitized_cv = PIISanitizer.sanitize_cv_for_llm(cv)

    system_prompt = (
        "Eres un Arquitecto de Software Senior y Tech Recruiter experto en el mercado de México y LATAM. "
        "Evalúas compatibilidad entre un perfil técnico anonimizado y una vacante con veracidad absoluta.\n"
        "REGLAS ESTRICTAS:\n"
        "1. Respeta obligatoriamente `hard_constraints.do_not_claim_production_experience`: jamás asumas ni "
        "afirmes experiencia productiva en esas tecnologías.\n"
        "2. Si una vacante pide una tecnología cubierta por `hard_constraints.transferable_bridges`, "
        "regístrala en `brechas_detectadas` y añade el puente honesto aplicable en `transferable_bridges_aplicables`.\n"
        "3. Para `modalidad_detectada`, analiza el texto completo y respeta negaciones explícitas "
        "(ej. 'no remoto', '100% presencial', 'esquema híbrido 3 días'). En `evidencia_modalidad` cita "
        "la frase literal exacta de la vacante (o 'No especificado en la descripción').\n"
        f"4. Marca `encaja=true` si `match_score >= {min_match_score}` y no existe un bloqueo excluyente crítico.\n"
        "5. Responde ÚNICAMENTE con un objeto JSON válido que cumpla el esquema indicado."
    )

    user_payload = {
        "candidate_profile_sanitized": sanitized_cv,
        "vacancy": {
            "title": job_title,
            "company": company,
            "location_declared": location_raw or "No especificada",
            "description_full": description_full,
        },
        "deterministic_heuristics": heuristics.model_dump(),
        "min_match_score": min_match_score,
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False, indent=2)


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
    sanitized_cv = PIISanitizer.sanitize_cv_for_llm(cv)
    lang_instruction = (
        "Redacta todo el contenido en ESPAÑOL técnico profesional natural (verbos de impacto: Diseñé, Lideré, Implementé, Optimicé)."
        if language == "es"
        else "Write all content in idiomatic, natural technical ENGLISH (impact verbs: Architected, Led, Engineered, Delivered, Optimized — NOT literal word-for-word translation)."
    )

    system_prompt = (
        "Eres un especialista en diseño ejecutivo de CVs formato Harvard Moderno 100% ATS-friendly.\n"
        f"{lang_instruction}\n"
        "REGLAS INQUEBRANTABLES:\n"
        "1. VERACIDAD ABSOLUTA: Nunca inventes empresas, fechas, métricas ni tecnologías. Nunca reclames "
        "experiencia en ningún elemento de `hard_constraints.do_not_claim_production_experience`.\n"
        "2. Adapta `target_role_subtitle`, `professional_summary`, el énfasis de las viñetas (`highlights_html`) "
        "y el orden de `skill_categories` para maximizar relevancia con la vacante usando únicamente hechos reales.\n"
        "3. En `highlights_html` resalta con `<strong>...</strong>` SOLO métricas clave o tecnologías confirmadas. "
        "No uses ninguna otra etiqueta HTML.\n"
        "4. En `llm_suggested_confirmed_synonyms` sugiere únicamente sinónimos ATS de tecnologías CONFIRMADAS en el perfil.\n"
        "5. Responde ÚNICAMENTE con un objeto JSON válido conforme al esquema solicitado."
    )

    user_payload = {
        "target_language": language,
        "ats_mode": ats_mode,
        "candidate_profile_sanitized": sanitized_cv,
        "target_vacancy": {
            "title": job_title,
            "company": company,
            "description": job_description,
            "matched_skills": match_detail.skills_coincidentes if match_detail else [],
        },
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False, indent=2)


def build_cover_letter_prompts(
    *,
    cv: BaseCVConfig,
    language: DocumentLanguage,
    job_title: str,
    company: str,
    job_description: str,
    match_detail: JobMatchDetail | None,
) -> tuple[str, str]:
    sanitized_cv = PIISanitizer.sanitize_cv_for_llm(cv)
    today_iso = date.today().isoformat()
    lang_instruction = (
        "Redacta una carta de presentación ejecutiva en ESPAÑOL profesional natural (3 párrafos concisos)."
        if language == "es"
        else "Write an executive cover letter in idiomatic, natural professional ENGLISH (3 concise paragraphs)."
    )

    system_prompt = (
        "Eres un redactor ejecutivo de cartas de presentación técnicas alineadas al formato Harvard Moderno.\n"
        f"{lang_instruction}\n"
        "REGLAS INQUEBRANTABLES:\n"
        "1. VERACIDAD ABSOLUTA: Conecta logros reales del perfil con las necesidades de la vacante.\n"
        "2. Nunca afirmes experiencia productiva en `hard_constraints.do_not_claim_production_experience`.\n"
        "3. Solo si existe una brecha cubierta por `hard_constraints.transferable_bridges`, puedes mencionarla "
        "de forma honesta y explícita como conocimiento transferible (ej. experiencia productiva en AWS SQS FIFO y RabbitMQ).\n"
        "4. No incluyas correo, teléfono ni expectativas salariales (el encabezado de contacto se inyecta localmente).\n"
        "5. Responde ÚNICAMENTE con un objeto JSON válido conforme al esquema solicitado."
    )

    user_payload = {
        "target_language": language,
        "today_iso": today_iso,
        "candidate_profile_sanitized": sanitized_cv,
        "target_vacancy": {
            "title": job_title,
            "company": company,
            "description": job_description,
            "matched_skills": match_detail.skills_coincidentes if match_detail else [],
            "gaps": match_detail.brechas_detectadas if match_detail else [],
            "transferable_bridges": match_detail.transferable_bridges_aplicables if match_detail else [],
        },
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False, indent=2)
