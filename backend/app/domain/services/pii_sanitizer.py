"""PIISanitizer: excluye datos personales y expectativas salariales antes de enviar prompts a LLMs."""

from __future__ import annotations

from typing import Any

from app.domain.models.cv import BaseCVConfig


class PIISanitizer:
    """Construye una vista profesional anonimizada de BaseCVConfig para APIs LLM externas."""

    @staticmethod
    def sanitize_cv_for_llm(cv: BaseCVConfig) -> dict[str, Any]:
        portfolio_clean = cv.personal_info.portfolio.strip().rstrip("/").lower()

        sanitized_projects: list[dict[str, Any]] = []
        for proj in cv.featured_projects:
            proj_dict = proj.model_dump()
            proj_url = (proj.url or "").strip().rstrip("/").lower()
            if portfolio_clean and proj_url == portfolio_clean:
                proj_dict["url"] = "[PORTFOLIO_URL_OMITTED]"
            elif not proj_url:
                proj_dict["url"] = ""
            sanitized_projects.append(proj_dict)

        return {
            "candidate_profile": {
                "headline_es": cv.personal_info.headline_es,
                "headline_en": cv.personal_info.headline_en,
                "years_of_experience": cv.personal_info.years_of_experience,
                "tech_lead_years": cv.personal_info.tech_lead_years,
            },
            "job_preferences": {
                "target_roles": list(cv.job_preferences.target_roles),
                "modalities_preferred": list(cv.job_preferences.modalities_preferred),
                "availability": cv.job_preferences.availability,
            },
            "summaries": cv.summaries.model_dump(),
            "skills": cv.skills.model_dump(),
            "soft_skills": list(cv.soft_skills),
            "experience": [exp.model_dump() for exp in cv.experience],
            "featured_projects": sanitized_projects,
            "education": [edu.model_dump() for edu in cv.education],
            "certifications": [cert.model_dump() for cert in cv.certifications],
            "languages": [lang.model_dump() for lang in cv.languages],
            "hard_constraints": cv.hard_constraints.model_dump(),
        }

    @staticmethod
    def sensitive_values(cv: BaseCVConfig) -> dict[str, str]:
        """Devuelve el mapa de valores PII/salarios que nunca deben filtrarse al LLM."""
        return {
            "email": cv.personal_info.email,
            "phone": cv.personal_info.phone,
            "location": cv.personal_info.location,
            "linkedin": cv.personal_info.linkedin,
            "github": (cv.personal_info.github or "").strip(),
            "portfolio": cv.personal_info.portfolio,
            "salary_expectation_mxn_gross": cv.job_preferences.salary_expectation_mxn_gross,
            "salary_expectation_mxn_net": cv.job_preferences.salary_expectation_mxn_net,
        }

    @classmethod
    def find_pii_leaks(cls, prompt_text: str, cv: BaseCVConfig) -> list[str]:
        """Verifica que ningún dato sensible aparezca en el texto enviado al LLM."""
        lower_prompt = prompt_text.lower()
        leaks: list[str] = []
        for field_name, value in cls.sensitive_values(cv).items():
            cleaned = value.strip().lower()
            if cleaned and cleaned in lower_prompt:
                leaks.append(field_name)
        return leaks
