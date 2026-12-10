"""Puerto base para generación de PDFs Harvard Moderno."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from app.domain.models.cv import PersonalInfo
from app.domain.models.document import (
    ATSMode,
    AdaptedCVPayload,
    AdaptedCoverLetterPayload,
)


@dataclass(frozen=True)
class RenderedPDFResult:
    file_path: Path
    file_name: str
    file_size_bytes: int
    keywords_injected: list[str]


class BasePDFGenerator(ABC):
    @abstractmethod
    async def render_cv(
        self,
        *,
        personal_info: PersonalInfo,
        payload: AdaptedCVPayload,
        ats_mode: ATSMode,
        ats_keywords: list[str],
        company: str,
        job_title: str,
        output_path: Path,
    ) -> RenderedPDFResult:
        """Renderiza un CV Harvard Moderno ATS-friendly en PDF con metadatos pypdf."""

    @abstractmethod
    async def render_cover_letter(
        self,
        *,
        personal_info: PersonalInfo,
        payload: AdaptedCoverLetterPayload,
        ats_keywords: list[str],
        company: str,
        job_title: str,
        output_path: Path,
    ) -> RenderedPDFResult:
        """Renderiza una Carta de Presentación a juego en PDF con metadatos pypdf."""
