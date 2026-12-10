"""Modelos Pydantic v2 para generación bilingüe de CV y Carta de Presentación."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import LLMProviderType
from app.domain.models.cv import (
    CertificationItem,
    EducationItem,
    FeaturedProject,
    LanguageItem,
)

OutputLanguageMode = Literal["both", "es", "en"]
DocumentLanguage = Literal["es", "en"]
DocumentType = Literal["cv", "cover_letter"]
ATSMode = Literal["invisible_layer", "safe_natural"]


class AdaptedExperienceItem(BaseModel):
    company: str
    role: str
    period: str
    location: str
    highlights_html: list[str] = Field(
        description="Viñetas con verbos de acción; solo permite etiquetas <strong>."
    )


class AdaptedSkillCategory(BaseModel):
    label: str
    items: list[str]


class AdaptedCVPayload(BaseModel):
    language: DocumentLanguage
    target_role_subtitle: str
    professional_summary: str
    experiences: list[AdaptedExperienceItem]
    skill_categories: list[AdaptedSkillCategory]
    featured_projects: list[FeaturedProject] = Field(default_factory=list)
    education: list[EducationItem]
    certifications: list[CertificationItem] = Field(default_factory=list)
    languages: list[LanguageItem]
    llm_suggested_confirmed_synonyms: list[str] = Field(default_factory=list)


class AdaptedCoverLetterPayload(BaseModel):
    language: DocumentLanguage
    target_role_subtitle: str
    date_display: str
    recipient_line: str
    salutation: str
    opening_paragraph: str
    body_paragraph: str
    closing_paragraph: str
    sign_off: str


class GenerateDocumentsRequest(BaseModel):
    output_language: OutputLanguageMode = "both"
    ats_mode: ATSMode = "invisible_layer"
    regenerate: bool = False
    llm_provider: LLMProviderType | None = None
    llm_model: str | None = None


class GeneratedDocumentInfo(BaseModel):
    id: str
    job_offer_id: str
    doc_type: DocumentType
    language: DocumentLanguage
    ats_mode: ATSMode
    llm_provider: LLMProviderType
    llm_model: str
    output_dir: str
    file_name: str
    file_path: str
    keywords_injected: list[str]
    file_size_bytes: int
    created_at: datetime


class GenerationBundleResponse(BaseModel):
    job_id: str
    output_dir: str
    documents: list[GeneratedDocumentInfo]
