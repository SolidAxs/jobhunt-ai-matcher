"""Adaptador independiente de scraping para Computrabajo México (mx.computrabajo.com)."""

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


def _slugify_computrabajo(keyword: str) -> str:
    normalized = unicodedata.normalize("NFKD", keyword.strip().lower())
    ascii_str = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_str).strip("-")
    return quote(slug or "desarrollador")


class ComputrabajoScraper(BasePlaywrightScraper):
    portal_name: PortalType = "computrabajo"
    base_url = "https://mx.computrabajo.com"

    card_selectors = (
        'article.box_offer',
        'div.box_offer',
        'article[data-id]',
        'div.bRS',
    )
    title_selectors = (
        'h2 a.js-o-link',
        'a.js-o-link',
        'h2.fs18 a',
        'h2',
        'h3',
    )
    link_selectors = (
        'a.js-o-link',
        'h2 a[href*="/ofertas-de-trabajo/"]',
        'a[href*="/ofertas-de-trabajo/"]',
        'a',
    )
    company_selectors = (
        'p.fs16 a.fc_base',
        'a[offer-grid-article-company-url]',
        'p.dIB a',
        '.company-name',
    )
    location_selectors = (
        'p.fs16 span.mr10',
        'p.fc_aux span.mr10',
        '.job-location',
        'span[class*="location"]',
    )
    salary_selectors = (
        'div.fs13 span.mr10',
        'span.salary',
        '.job-salary',
        '.salary',
    )
    date_selectors = (
        'p.fs13.fc_aux',
        'time',
        '.published-date',
    )
    snippet_selectors = (
        'p.fc_aux.mt5',
        '.job-snippet',
    )

    detail_title_selectors = (
        'h1.fwB',
        'h1[class*="title"]',
        'h1',
    )
    detail_company_selectors = (
        'a.dIB.fs16',
        '.box_detail .fs16 a',
        '.company-name',
        'p.fs16 a',
    )
    detail_location_selectors = (
        '.box_detail p.fs16',
        '.job-location',
        'span[class*="location"]',
    )
    detail_salary_selectors = (
        '.box_detail span.tag.base',
        '.job-salary',
        '.salary',
    )
    detail_date_selectors = (
        '.box_detail p.fc_aux',
        'time',
        '.published-date',
    )
    detail_description_selectors = (
        'div[div-link="oferta"]',
        'div.box_detail div.fs16',
        'div.box_detail',
        'section.box_detail',
        '.job-description',
    )

    def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
        slug = _slugify_computrabajo(keyword)
        return f"{self.base_url}/trabajo-de-{slug}"

    def extract_external_id(
        self,
        url: str | None,
        card_data: dict[str, Any] | None = None,
    ) -> str | None:
        if card_data and card_data.get("data_id"):
            val = str(card_data["data_id"]).strip()
            if val:
                return val[:128]
        if url:
            clean_path = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
            m = re.search(r"-([A-Fa-f0-9]{16,32})$", clean_path)
            if m:
                return m.group(1)
        return super().extract_external_id(url, card_data)

    def normalize_job_url(
        self,
        raw_url: str | None,
        *,
        external_id: str | None = None,
    ) -> str | None:
        return normalize_scraped_url(raw_url, base_url=self.base_url)
