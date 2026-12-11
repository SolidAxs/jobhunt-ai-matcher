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
        "4. Considera también `candidate_profile_sanitized.soft_skills` (liderazgo técnico, comunicación con "
        "stakeholders, ownership end-to-end, mentoría, trabajo remoto/ágil) al evaluar ajuste de seniority y "
        "redactar `razonamiento_breve`, sin compensar ni ocultar brechas técnicas críticas ni violar `hard_constraints`.\n"
        f"5. Marca `encaja=true` si `match_score >= {min_match_score}` y no existe un bloqueo excluyente crítico.\n"
        "6. Responde ÚNICAMENTE con un objeto JSON válido que cumpla el esquema indicado."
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
        "1. VERACIDAD ABSOLUTA: Nunca inventes empresas, proyectos, fechas, métricas ni tecnologías. Nunca reclames "
        "experiencia en ningún elemento de `hard_constraints.do_not_claim_production_experience`. Jamás asignes a "
        "una empresa una tecnología que no exista en el `tech_stack` de esa empresa (o en `base_cv.yaml`).\n"
        "2. PRESERVACIÓN OBLIGATORIA DEL 100% DE `experience` Y ÉNFASIS DINÁMICO: ESTÁ TERMINANTEMENTE PROHIBIDO "
        "omitir cualquier empresa de `candidate_profile_sanitized.experience` (todas las empresas —incluyendo "
        "Fundación MSI, Trinum Solutions, Bahia y Aslogic S.A. de C.V.— deben aparecer SIEMPRE en orden cronológico "
        "inverso, sin crear huecos laborales). Adaptar a la vacante consiste en priorizar y redactar los bullets "
        "(`highlights_html`) de cada empresa cruzando `target_vacancy` contra el `tech_stack` y `highlights` reales "
        "de ese empleo: destaca explícitamente las tecnologías coincidentes (ej. Angular/.NET Core si la oferta pide "
        "Angular, o ASP.NET MVC/Razor solo donde su `tech_stack` lo incluya), y conserva en Fundación MSI y Trinum "
        "Solutions menciones concisas a Cloud (AWS/Azure) y prácticas de AI-Augmented Engineering cuando aporten "
        "valor sin desplazar las keywords clave de la oferta.\n"
        "3. PILARES ESENCIALES EN `skill_categories` Y `professional_summary`: Adaptar significa priorizar y ordenar "
        "primero lo que pide la vacante, NUNCA eliminar diferenciadores Senior. Incluye SIEMPRE 5 categorías claras "
        "en `skill_categories` (reordenando las categorías y sus ítems para colocar primero lo que coincide con la "
        "oferta): (1) Stack principal de la vacante (ej. Backend & Arquitectura / Frontend), (2) Stack complementario "
        "(Frontend / Backend & Arquitectura), (3) Bases de Datos / Databases, (4) Cloud & DevOps (conservando siempre "
        "Microsoft Azure, Azure Functions, AWS, AWS SQS, Docker, Git, CI/CD) y (5) AI-Augmented Engineering & "
        "Herramientas / Tools (conservando siempre AI-Augmented Coding, Context Engineering, Spec-Driven Development, "
        "Prompt Engineering, Automated Testing & Verification, Cursor, Claude Code, GitHub Copilot, OpenAI Codex CLI, "
        "Google Antigravity). Mantén también en `professional_summary` una mención ejecutiva a Cloud y AI-Augmented "
        "Engineering.\n"
        "4. USO INTELIGENTE DE `soft_skills`: Integra de forma natural únicamente las 2 o 3 competencias blandas "
        "de `candidate_profile_sanitized.soft_skills` más relevantes para la vacante dentro de `professional_summary` "
        "(PERFIL PROFESIONAL / PROFESSIONAL SUMMARY) y en el tono ejecutivo de los logros. PROHIBIDO crear una lista "
        "genérica inflada o una categoría de habilidades blandas dentro de `skill_categories` (reserva "
        "`skill_categories` exclusivamente para tecnologías, arquitectura, Cloud y herramientas técnicas/IA).\n"
        "5. SELECCIÓN DINÁMICA DE `featured_projects` (`always_include` + AFINIDAD): `Maka Recompensas` y `Maka Vet` "
        "son DOS plataformas productivas independientes (una B2B/B2C para distribuidores y otra especializada para "
        "red veterinaria) y NUNCA deben fusionarse ni tratarse como duplicados. TODOS los proyectos marcados con "
        "`always_include: true` deben incluirse obligatoriamente, junto con los proyectos más afines a la vacante "
        "(entre 3 y 4 proyectos, o hasta 5 si caben limpiamente en máximo 2 páginas; priorizando `JobHunt AI Matcher` "
        "para Python/FastAPI/IA y `Quaker State Rewards` / `Portafolio Personal de Ingeniería` para Angular). "
        "Mantén cada descripción concisa en 1–2 líneas para respetar el límite de 2 páginas. PROHIBIDO borrar o "
        "vaciar el campo `url` de `featured_projects` o `certifications`: conserva intacta cualquier URL no vacía "
        "(incluido `[PORTFOLIO_URL_OMITTED]`) y deja `\"\"` solo cuando originalmente sea vacía. Respeta `year` "
        "intacto (incluyendo rangos de fechas como 'Noviembre 2025 - Marzo 2026').\n"
        "6. TEXTO PLANO LIMPIO OBLIGATORIO: Todos los campos de texto del JSON (`target_role_subtitle`, "
        "`professional_summary`, `highlights_html`, `skill_categories`, `featured_projects`, `education`, etc.) "
        "DEBEN venir en texto plano limpio, sin prefijos ni separadores huérfanos como `|` antes de fechas. "
        "PROHIBIDO usar etiquetas HTML (`<strong>`, `<b>`, `<i>`, `<em>`, `<br>`, etc.) y PROHIBIDO usar formato "
        "Markdown (`**`, `__`, `` ` ``).\n"
        "7. En `llm_suggested_confirmed_synonyms` sugiere únicamente sinónimos ATS de tecnologías CONFIRMADAS en el perfil.\n"
        "8. Responde ÚNICAMENTE con un objeto JSON válido conforme al esquema solicitado."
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
        "4. USO INTELIGENTE DE `soft_skills`: Selecciona las 2 o 3 competencias blandas de "
        "`candidate_profile_sanitized.soft_skills` más alineadas a la vacante (ej. liderazgo técnico, comunicación "
        "con stakeholders, ownership end-to-end) e intégralas de forma natural en la narrativa de los párrafos "
        "conectándolas con logros concretos, sin crear listas genéricas ni ocupar espacio innecesario.\n"
        "5. No incluyas correo, teléfono ni expectativas salariales (el encabezado de contacto se inyecta localmente).\n"
        "6. DESPEDIDA LIMPIA (`sign_off`): El campo `sign_off` debe contener ÚNICAMENTE la fórmula de cierre "
        "terminada en coma (ej. 'Atentamente,' en español o 'Sincerely,' en inglés). NUNCA incluyas el nombre "
        "del candidato, apellidos ni saltos de línea con firma en `sign_off` ni al final de `closing_paragraph`, "
        "ya que la plantilla añade la firma automáticamente debajo.\n"
        "7. TEXTO PLANO LIMPIO OBLIGATORIO: Todos los campos de texto del JSON DEBEN venir en texto plano limpio. "
        "PROHIBIDO usar etiquetas HTML (`<strong>`, `<b>`, `<i>`, `<em>`, `<br>`, etc.) y PROHIBIDO usar formato "
        "Markdown (`**`, `__`, `` ` ``).\n"
        "8. Responde ÚNICAMENTE con un objeto JSON válido conforme al esquema solicitado."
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
