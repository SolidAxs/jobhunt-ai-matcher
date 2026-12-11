"""Adaptador independiente de scraping para OCCMundial (occ.com.mx)."""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import quote

from app.domain.models.job import PortalType
from app.domain.models.search import SearchRunRequest
from app.infrastructure.scrapers.base_playwright_scraper import (
    BasePlaywrightScraper,
    normalize_scraped_url,
)


def _slugify_occ(keyword: str) -> str:
    normalized = unicodedata.normalize("NFKD", keyword.strip().lower())
    ascii_str = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_str).strip("-")
    return quote(slug or "desarrollador")


class OCCScraper(BasePlaywrightScraper):
    portal_name: PortalType = "occ"
    base_url = "https://www.occ.com.mx"

    ready_selectors = (
        'li[data-vacancy-card]',
        'li.vacancy-card[data-id]',
        '[data-offers-grid-offer-item-container]',
        'a[href*="/empleo/oferta/"]',
        'div[id^="jobcard-"]:not([id*="detail"]):not([id*="drag"]) h2',
    )
    fallback_link_selector = 'a[href*="/empleo/oferta/"]'

    card_selectors = (
        'li[data-vacancy-card]',
        'li.vacancy-card[data-id]',
        '[data-offers-grid-offer-item-container]',
        'div[id^="jobcard-"]:not([id*="detail"]):not([id*="drag"])',
        '[data-testid="job-card"]',
        'article[data-job-id]',
        'article:has(a[href*="/empleo/oferta/"])',
    )
    title_selectors = (
        'h2.vacancy-card__title',
        '[data-testid="job-title"]',
        'h2',
        'h3',
        'a[href*="/empleo/oferta/"]',
    )
    link_selectors = (
        'a[href*="/empleo/oferta/"]',
        'a[data-testid="job-link"]',
        'h2 a',
    )
    company_selectors = (
        'p.vacancy-card__company-text',
        '.vacancy-card__company-name',
        '[data-testid="company-name"]',
        'a[href*="/empleos/trabajo-en-"]',
        'a[href*="/empleos-de-"]',
        '.company-name',
        'span[class*="company"]',
    )
    location_selectors = (
        'p.vacancy-card__location span:first-of-type',
        'p.vacancy-card__location',
        '[data-testid="job-location"]',
        'a[href*="/empleos/en-"]',
        '.job-location',
        'p[class*="location"]',
        'span[class*="location"]',
    )
    salary_selectors = (
        'p.vacancy-card__salary',
        '[data-testid="job-salary"]',
        '.salary',
        'span[class*="salary"]',
        'p[class*="salary"]',
    )
    date_selectors = (
        'p.vacancy-card__location span:last-of-type',
        '[data-testid="job-date"]',
        'time',
        '.published-date',
        'span[class*="date"]',
    )
    snippet_selectors = (
        '[data-testid="job-snippet"]',
        '.job-snippet',
        'p[class*="description"]',
    )

    detail_title_selectors = (
        'h1[data-testid="job-detail-title"]',
        '[data-testid="job-title"]',
        'h1',
    )
    detail_company_selectors = (
        '[data-testid="company-name"]',
        'p.vacancy-card__company-text',
        '.company-name',
    )
    detail_location_selectors = (
        '[data-testid="job-location"]',
        'a[href*="/empleos/en-"]',
        '.job-location',
        'span[class*="location"]',
    )
    detail_salary_selectors = (
        '[data-testid="job-salary"]',
        '.job-salary',
        'span[class*="salary"]',
    )
    detail_date_selectors = (
        '[data-testid="job-date"]',
        'time',
        '.published-date',
    )
    detail_description_selectors = (
        'div.rich-text',
        '.rich-text',
        '[data-testid="job-description"]',
        '#job-description',
        '[id*="job-description"]',
        '[id*="description"]',
        'div[class*="jobDescription"]',
        'div[class*="description"]',
        'section[class*="description"]',
        'main article',
    )

    def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
        slug = _slugify_occ(keyword)
        modalities = [m.strip().lower() for m in (request.modalities or []) if m and m.strip()]
        if modalities == ["remoto"]:
            return f"{self.base_url}/empleos/de-{slug}/tipo-home-office-remoto"
        if modalities == ["hibrido"]:
            return f"{self.base_url}/empleos/de-{slug}/tipo-home-office-mixto"
        if modalities == ["presencial"]:
            return f"{self.base_url}/empleos/de-{slug}/tipo-en-oficina"
        return f"{self.base_url}/empleos/de-{slug}/"

    def extract_external_id(
        self,
        url: str | None,
        card_data: dict[str, Any] | None = None,
    ) -> str | None:
        if url:
            match = re.search(r"/empleo/oferta/(\d+)", url)
            if match:
                return match.group(1)
        if card_data and card_data.get("data_id"):
            m2 = re.search(r"(\d{5,})", str(card_data["data_id"]))
            if m2:
                return m2.group(1)
        return None

    def normalize_job_url(
        self,
        raw_url: str | None,
        *,
        external_id: str | None = None,
    ) -> str | None:
        if raw_url and "/empleo/oferta/" in raw_url:
            return normalize_scraped_url(raw_url, base_url=self.base_url)
        if external_id and re.fullmatch(r"\d+", external_id):
            return f"{self.base_url}/empleo/oferta/{external_id}"
        return normalize_scraped_url(raw_url, base_url=self.base_url)
