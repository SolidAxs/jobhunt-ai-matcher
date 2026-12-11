"""Modelos Pydantic v2 para config/base_cv.yaml (única fuente de verdad)."""

from __future__ import annotations

import re
from typing import Optional
from pydantic import BaseModel, Field, field_validator


class PersonalInfo(BaseModel):
    full_name: str
    headline_es: str
    headline_en: str
    email: str
    phone: str
    location: str
    linkedin: str
    github: Optional[str] = ""
    portfolio: str
    years_of_experience: int
    tech_lead_years: str

    @field_validator("github", mode="before")
    @classmethod
    def _normalize_optional_github(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        return str(value).strip()


class JobPreferences(BaseModel):
    target_roles: list[str]
    modalities_preferred: list[str]
    salary_expectation_mxn_gross: str
    salary_expectation_mxn_net: str
    availability: str


class BilingualSummary(BaseModel):
    es: str
    en: str


class DetailedSkill(BaseModel):
    name: str
    level: str
    years: int | None = None
    notes: str | None = None


class SkillsConfig(BaseModel):
    backend: list[DetailedSkill] = Field(default_factory=list)
    frontend: list[DetailedSkill] = Field(default_factory=list)
    databases: list[DetailedSkill] = Field(default_factory=list)
    cloud_and_devops: list[DetailedSkill] = Field(default_factory=list)
    architecture_and_messaging: list[str] = Field(default_factory=list)
    integrations_and_tools: list[str] = Field(default_factory=list)


class ExperienceItem(BaseModel):
    company: str
    role: str
    period: str
    location: str
    highlights: list[str]
    tech_stack: list[str] = Field(default_factory=list)


class FeaturedProject(BaseModel):
    name: str
    url: Optional[str] = ""
    year: str = Field(
        description="Año o rango de fechas del proyecto (ej. '2026' o 'Noviembre 2025 - Marzo 2026')."
    )
    always_include: bool = False
    description: str
    tech_stack: list[str] = Field(default_factory=list)

    @field_validator("url", mode="before")
    @classmethod
    def _normalize_optional_url(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        return str(value).strip()

    @field_validator("year", mode="before")
    @classmethod
    def _normalize_year(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()


class EducationItem(BaseModel):
    degree: str
    institution: str
    status: str


class CertificationItem(BaseModel):
    name: str
    issuer: str
    url: Optional[str] = ""

    @field_validator("url", mode="before")
    @classmethod
    def _normalize_optional_url(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        return str(value).strip()


class LanguageItem(BaseModel):
    language: str
    level: str


class HardConstraints(BaseModel):
    do_not_claim_production_experience: list[str] = Field(default_factory=list)
    transferable_bridges: dict[str, str] = Field(default_factory=dict)


class BaseCVConfig(BaseModel):
    schema_version: str
    last_updated: str
    personal_info: PersonalInfo
    job_preferences: JobPreferences
    summaries: BilingualSummary
    skills: SkillsConfig
    soft_skills: list[str] = Field(default_factory=list)
    experience: list[ExperienceItem]
    featured_projects: list[FeaturedProject] = Field(default_factory=list)
    education: list[EducationItem]
    certifications: list[CertificationItem] = Field(default_factory=list)
    languages: list[LanguageItem]
    hard_constraints: HardConstraints

    def extract_confirmed_skills(self) -> list[str]:
        """Construye el universo deduplicado de skills confirmadas en base_cv.yaml.

        Une skills.* (incluyendo subtecnologías explícitas en notes),
        experience[*].tech_stack y featured_projects[*].tech_stack.
        """
        seen: set[str] = set()
        result: list[str] = []

        def _add(term: str) -> None:
            cleaned = term.strip()
            if not cleaned:
                return
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                result.append(cleaned)

        detailed_groups = (
            self.skills.backend,
            self.skills.frontend,
            self.skills.databases,
            self.skills.cloud_and_devops,
        )
        for group in detailed_groups:
            for item in group:
                _add(item.name)
                if item.notes:
                    # Extrae subtecnologías explícitas separadas por coma, punto y coma o barra
                    note_clean = re.sub(r"\([^)]*\)", "", item.notes)
                    for part in re.split(r"[;,/]", note_clean):
                        candidate = part.strip()
                        if candidate.lower().startswith("certificado "):
                            candidate = candidate[len("certificado ") :].strip()
                        if 2 <= len(candidate) <= 45:
                            _add(candidate)

        for plain_skill in (
            *self.skills.architecture_and_messaging,
            *self.skills.integrations_and_tools,
        ):
            _add(plain_skill)

        for exp in self.experience:
            for tech in exp.tech_stack:
                _add(tech)

        for proj in self.featured_projects:
            for tech in proj.tech_stack:
                _add(tech)

        return result


class CVConfigResponse(BaseModel):
    config: BaseCVConfig
    raw_yaml: str
    hash: str


class CVConfigUpdateRequest(BaseModel):
    raw_yaml: str | None = None
    config: BaseCVConfig | None = None


class SynonymsResponse(BaseModel):
    synonyms: dict[str, list[str]]


class SynonymsUpdateRequest(BaseModel):
    synonyms: dict[str, list[str]]
