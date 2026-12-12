"""Modelos Pydantic v2 de proveedores LLM y corridas de búsqueda."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import LLMProviderType
from app.domain.models.match import ModalityType

SearchLanguageFilter = Literal["es", "en", "both"]
SearchRunStatus = Literal["queued", "running", "completed", "partial_error", "failed"]
ScrapeErrorType = Literal["captcha", "cloudflare", "timeout", "selector_changed", "http_error"]


class LLMProviderStatus(BaseModel):
    provider: LLMProviderType
    label: str
    default_model: str
    configured: bool
    is_local: bool = False


class LLMProvidersResponse(BaseModel):
    default_provider: LLMProviderType
    fallback_order: list[LLMProviderType]
    providers: list[LLMProviderStatus]


class SearchRunRequest(BaseModel):
    keywords: list[str] = Field(min_length=1)
    portals: list[Literal["occ", "indeed", "computrabajo", "talenteca"]] = Field(min_length=1)
    language_filter: SearchLanguageFilter = "both"
    modalities: list[ModalityType] = Field(default_factory=lambda: ["remoto", "hibrido"])
    min_match_score: int = Field(default=70, ge=0, le=100)
    max_per_portal: int = Field(default=15, ge=1, le=50)
    headless: bool = True
    llm_provider: LLMProviderType | None = None
    llm_model: str | None = None


class SearchRunSummary(BaseModel):
    id: str
    keywords: list[str]
    portals: list[str]
    language_filter: SearchLanguageFilter
    modalities_filter: list[str]
    min_match_score: int
    headless: bool
    status: SearchRunStatus
    portal_status: dict[str, dict]
    total_found: int
    total_new: int
    total_matched: int
    started_at: datetime
    finished_at: datetime | None = None


class SearchRunAcceptedResponse(BaseModel):
    run_id: str
    status: Literal["queued"] = "queued"


class DebugArtifactInfo(BaseModel):
    id: str
    search_run_id: str | None = None
    portal: str
    target_url: str
    error_type: ScrapeErrorType
    error_message: str
    screenshot_path: str | None = None
    html_path: str | None = None
    created_at: datetime


class SearchRunDetail(SearchRunSummary):
    debug_artifacts: list[DebugArtifactInfo] = Field(default_factory=list)


class SearchRunListResponse(BaseModel):
    items: list[SearchRunSummary]
    total: int


class DebugArtifactListResponse(BaseModel):
    items: list[DebugArtifactInfo]
    total: int


class IndeedCDPStatusResponse(BaseModel):
    configured: bool
    connected: bool
    cdp_url: str | None = None
    browser: str | None = None
