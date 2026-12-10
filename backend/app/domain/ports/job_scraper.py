"""Puerto base para adaptadores de scraping (Patrón Adapter / Strategy)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.models.job import PortalType, ScrapedJob
from app.domain.models.search import SearchRunRequest


class BaseJobScraper(ABC):
    portal_name: PortalType

    @abstractmethod
    async def search(self, request: SearchRunRequest) -> list[ScrapedJob]:
        """Busca vacantes en el portal objetivo."""

    @abstractmethod
    async def fetch_job_detail(self, url: str) -> ScrapedJob:
        """Extrae el detalle completo de una vacante desde su URL."""
