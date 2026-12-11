"""Registro modular de adaptadores de scraping independientes por portal."""

from __future__ import annotations

from app.domain.ports.job_scraper import BaseJobScraper
from app.infrastructure.playwright_manager import PlaywrightManager
from app.infrastructure.scrapers.computrabajo_scraper import ComputrabajoScraper
from app.infrastructure.scrapers.indeed_scraper import IndeedScraper
from app.infrastructure.scrapers.occ_scraper import OCCScraper
from app.infrastructure.scrapers.talenteca_scraper import TalentecaScraper


def build_default_scraper_registry(
    playwright_manager: PlaywrightManager,
) -> dict[str, BaseJobScraper]:
    """Construye el mapa portal -> adaptador independiente compartiendo PlaywrightManager."""
    return {
        "occ": OCCScraper(playwright_manager),
        "indeed": IndeedScraper(playwright_manager),
        "computrabajo": ComputrabajoScraper(playwright_manager),
        "talenteca": TalentecaScraper(playwright_manager),
    }


__all__ = [
    "OCCScraper",
    "IndeedScraper",
    "ComputrabajoScraper",
    "TalentecaScraper",
    "build_default_scraper_registry",
]
