"""Modelos Pydantic v2 de vacantes, fallback manual y seguimiento."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.config import LLMProviderType
from app.domain.models.document import GeneratedDocumentInfo
from app.domain.models.match import JobMatchDetail

PortalType = Literal["occ", "indeed", "computrabajo", "talenteca", "manual"]
SourceModeType = Literal["scrape", "manual_url", "manual_text"]
TrackingStatus = Literal["pendiente", "postulado", "descartado"]


class ScrapedJob(BaseModel):
    portal: PortalType
    source_mode: SourceModeType = "scrape"
    external_id: str | None = None
    url: str | None = None
    title: str
    company: str = "Confidencial"
    salary_raw: str | None = None
    location_raw: str | None = None
    description_full: str
    published_at_raw: str | None = None


class ManualJobRequest(BaseModel):
    mode: Literal["text", "url"] = "text"
    url: str | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    salary: str | None = None
    raw_text: str | None = None
    min_match_score: int = Field(default=70, ge=0, le=100)
    llm_provider: LLMProviderType | None = None
    llm_model: str | None = None

    @model_validator(mode="after")
    def _validate_mode_fields(self) -> "ManualJobRequest":
        if self.mode == "text" and (not self.raw_text or not self.raw_text.strip()):
            raise ValueError("En modo 'text' debes proporcionar 'raw_text' con la descripción de la vacante.")
        if self.mode == "url" and (not self.url or not self.url.strip()):
            raise ValueError("En modo 'url' debes proporcionar una 'url' válida.")
        return self


class TrackingStatusUpdate(BaseModel):
    tracking_status: TrackingStatus
    user_notes: str | None = None


class JobOfferListItem(BaseModel):
    id: str
    search_run_id: str | None = None
    portal: PortalType
    source_mode: SourceModeType
    url: str | None = None
    title: str
    company: str
    salary_raw: str | None = None
    location_raw: str | None = None
    published_at_raw: str | None = None
    tracking_status: TrackingStatus
    user_notes: str | None = None
    created_at: datetime
    updated_at: datetime
    match: JobMatchDetail | None = None
    documents_count: int = 0


class JobOfferDetail(JobOfferListItem):
    description_full: str
    documents: list[GeneratedDocumentInfo] = Field(default_factory=list)


class JobListResponse(BaseModel):
    items: list[JobOfferListItem]
    total: int
