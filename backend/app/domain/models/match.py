"""Modelos Pydantic v2 de matching y detección de modalidad/idioma."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import LLMProviderType

ModalityType = Literal["remoto", "hibrido", "presencial", "no_especificado"]
JobLanguageType = Literal["es", "en", "bilingue"]


class ModalityHeuristicResult(BaseModel):
    modality_hint: ModalityType
    evidence_snippets: list[str] = Field(default_factory=list)
    negation_detected: bool = False
    language_hint: JobLanguageType = "es"


class JobMatchLLMOutput(BaseModel):
    match_score: int = Field(ge=0, le=100)
    encaja: bool
    modalidad_detectada: ModalityType
    evidencia_modalidad: str
    idioma_detectado: JobLanguageType
    skills_coincidentes: list[str] = Field(default_factory=list)
    brechas_detectadas: list[str] = Field(default_factory=list)
    transferable_bridges_aplicables: list[str] = Field(default_factory=list)
    razonamiento_breve: str


class JobMatchDetail(BaseModel):
    id: str
    job_offer_id: str
    cv_config_hash: str
    llm_provider: LLMProviderType
    llm_model: str
    match_score: int
    encaja: bool
    modalidad_detectada: ModalityType
    evidencia_modalidad: str
    idioma_detectado: JobLanguageType
    skills_coincidentes: list[str]
    brechas_detectadas: list[str]
    transferable_bridges_aplicables: list[str]
    razonamiento_breve: str
    created_at: datetime


class RematchRequest(BaseModel):
    min_match_score: int = Field(default=70, ge=0, le=100)
    llm_provider: LLMProviderType | None = None
    llm_model: str | None = None
