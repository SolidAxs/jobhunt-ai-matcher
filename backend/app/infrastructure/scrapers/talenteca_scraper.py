"""Adaptador independiente de scraping para Talenteca (talenteca.com)."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

from playwright.async_api import Page

from app.core.exceptions import ScraperError
from app.domain.models.job import PortalType, ScrapedJob
from app.domain.models.search import SearchRunRequest
from app.infrastructure.scrapers.base_playwright_scraper import (
    BasePlaywrightScraper,
    clean_whitespace,
    normalize_scraped_url,
)

logger = logging.getLogger(__name__)

_EXTRACT_TALENTECA_SPLIT_CARDS_JS = """
() => {
    const favBtns = Array.from(document.querySelectorAll('.tk-tamarin-save-jobad-favorite-action'));
    const cards = [];
    const seen = new Set();

    for (const btn of favBtns) {
        let container = btn.parentElement;
        let depth = 0;
        let h2 = null;
        while (container && depth < 10 && container !== document.body) {
            const foundH2 = container.querySelector('h2');
            if (foundH2 && container.querySelectorAll('h2').length === 1) {
                h2 = foundH2;
                // Subir 1-2 niveles si el padre aún tiene un solo h2 para capturar salario/fecha
                let p = container.parentElement;
                let extra = 0;
                while (p && extra < 3 && p !== document.body && p.querySelectorAll('h2').length === 1) {
                    container = p;
                    p = p.parentElement;
                    extra += 1;
                }
                break;
            }
            container = container.parentElement;
            depth += 1;
        }
        if (!container || !h2 || seen.has(container)) continue;
        seen.add(container);

        const title = (h2.innerText || h2.textContent || '').replace(/\\s+/g, ' ').trim();
        if (!title) continue;

        const img = container.querySelector('img[alt]');
        let company = null;
        if (img) {
            const alt = (img.getAttribute('alt') || '').trim();
            const m = alt.match(/^Logotipo de la empresa\\s+(.+)$/i);
            if (m && m[1]) company = m[1].trim();
        }

        const texts = Array.from(container.querySelectorAll('.s.t'))
            .map((el) => (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim())
            .filter(Boolean);

        // Orden típico en tarjeta Talenteca: [empresa, título, ubicación, salario_o_0, fecha]
        const titleIdx = texts.indexOf(title);
        if (!company && titleIdx > 0) {
            company = texts[0];
        }
        const afterTitle = titleIdx >= 0 ? texts.slice(titleIdx + 1) : [];
        const location_raw = afterTitle[0] || null;
        let salary_raw = afterTitle[1] || null;
        if (salary_raw === '0') salary_raw = null;
        const published_at_raw = afterTitle[2] || null;

        cards.push({
            index: cards.length,
            title,
            company: company || 'Confidencial',
            location_raw,
            salary_raw,
            published_at_raw,
        });
    }
    return cards;
}
"""

_EXTRACT_TALENTECA_PANE_DETAIL_JS = """
() => {
    const descEl = document.querySelector('.job-ad-description')
        || document.querySelector('[data-testid="job-description"]')
        || document.querySelector('#job-description');

    const applyEl = document.querySelector('#job-ad-main-apply-button')
        || document.querySelector('a[href*="/postular?j_id="]')
        || document.querySelector('a[href*="j_id="]');

    let titleEl = null;
    let subtitleEl = null;
    if (descEl && descEl.parentElement) {
        titleEl = descEl.parentElement.querySelector('h1');
        subtitleEl = descEl.parentElement.querySelector('h2');
    }
    if (!titleEl) {
        const h1s = Array.from(document.querySelectorAll('h1'));
        titleEl = h1s.length > 1 ? h1s[h1s.length - 1] : h1s[0] || null;
    }

    const description = descEl
        ? (descEl.innerText || descEl.textContent || '').replace(/\\r/g, '').replace(/\\n{3,}/g, '\\n\\n').trim()
        : null;

    return {
        title: titleEl ? (titleEl.innerText || titleEl.textContent || '').replace(/\\s+/g, ' ').trim() : null,
        subtitle: subtitleEl ? (subtitleEl.innerText || subtitleEl.textContent || '').replace(/\\s+/g, ' ').trim() : null,
        description_full: description,
        apply_href: applyEl ? applyEl.getAttribute('href') : null,
        page_url: window.location.href,
    };
}
"""


class TalentecaScraper(BasePlaywrightScraper):
    portal_name: PortalType = "talenteca"
    base_url = "https://www.talenteca.com"

    ready_selectors = (
        '.tk-tamarin-save-jobad-favorite-action',
        '.job-ad-description',
        'article.job-card',
        'div[data-testid="job-card"]',
    )
    fallback_link_selector = 'a[href*="j_id="]'

    card_selectors = (
        'article.job-card',
        'div[data-testid="job-card"]',
        'div.vacancy-card',
        'li.job-result',
        'div.offer-card',
    )
    title_selectors = (
        '[data-testid="job-title"]',
        'h2 a',
        'h3 a',
        '.job-title',
        'h2',
        'h3',
    )
    link_selectors = (
        'a[href*="j_id="]',
        'a[href*="/empleo/"]',
        'a[href*="/vacante/"]',
        'h2 a',
        'h3 a',
        'a',
    )
    company_selectors = (
        '[data-testid="company-name"]',
        '.company-name',
        'span.company',
        'div.company',
    )
    location_selectors = (
        '[data-testid="job-location"]',
        '.job-location',
        'span.location',
        'div.location',
    )
    salary_selectors = (
        '[data-testid="job-salary"]',
        '.job-salary',
        'span.salary',
        '.salary',
    )
    date_selectors = (
        '[data-testid="job-date"]',
        'time',
        '.published-date',
        '.job-date',
    )
    snippet_selectors = (
        '[data-testid="job-snippet"]',
        '.job-snippet',
        'p.summary',
    )

    detail_title_selectors = (
        'h1[data-testid="job-detail-title"]',
        'h1.job-title',
        'h1',
    )
    detail_company_selectors = (
        '[data-testid="company-name"]',
        '.company-name',
        '.employer-name',
        'span.company',
    )
    detail_location_selectors = (
        '[data-testid="job-location"]',
        '.job-location',
        'span.location',
    )
    detail_salary_selectors = (
        '[data-testid="job-salary"]',
        '.job-salary',
        '.salary',
    )
    detail_date_selectors = (
        '[data-testid="job-date"]',
        'time',
        '.published-date',
    )
    detail_description_selectors = (
        '.job-ad-description',
        '[data-testid="job-description"]',
        '#job-description',
        'div.job-description',
        'section.description',
        'main article',
    )

    def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
        return f"{self.base_url}/empleos?q={quote_plus(keyword.strip())}"

    def extract_external_id(
        self,
        url: str | None,
        card_data: dict[str, Any] | None = None,
    ) -> str | None:
        if url:
            parsed = urlsplit(url)
            qs = parse_qs(parsed.query)
            if "j_id" in qs and qs["j_id"]:
                jid = qs["j_id"][0].strip()
                if jid:
                    return jid[:128]
            m_q = re.search(r"[?&]j_id=([A-Za-z0-9_-]+)", url)
            if m_q:
                return m_q.group(1)[:128]
            clean_path = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
            m = re.search(r"/([a-f0-9]{12,32}|\d{6,})$", clean_path)
            if m:
                return m.group(1)
        return super().extract_external_id(url, card_data)

    def normalize_job_url(
        self,
        raw_url: str | None,
        *,
        external_id: str | None = None,
    ) -> str | None:
        # URL canónica para deduplicación: conservar únicamente j_id (sin q ni utm_*)
        j_id = None
        if raw_url:
            parsed = urlsplit(raw_url)
            qs = parse_qs(parsed.query)
            if "j_id" in qs and qs["j_id"]:
                j_id = qs["j_id"][0].strip()
        if j_id:
            return f"{self.base_url}/empleos?j_id={j_id}"
        if external_id and (not raw_url or "empleos" in raw_url or "postular" in raw_url or "anuncio" in raw_url):
            return f"{self.base_url}/empleos?j_id={external_id}"
        return normalize_scraped_url(raw_url, base_url=self.base_url)

    @staticmethod
    def _parse_company_from_subtitle(subtitle: str | None) -> str | None:
        if not subtitle:
            return None
        match = re.match(r"^(.+?)\s+busca\s+", subtitle.strip(), flags=re.IGNORECASE)
        if match:
            return clean_whitespace(match.group(1))
        return None

    async def _extract_split_pane_detail(
        self,
        page: Page,
        *,
        fallback_card: dict[str, Any],
    ) -> ScrapedJob | None:
        detail = await page.evaluate(_EXTRACT_TALENTECA_PANE_DETAIL_JS)
        description = (detail.get("description_full") or "").strip()
        if not description:
            return None

        raw_href = detail.get("apply_href") or detail.get("page_url")
        j_id = self.extract_external_id(raw_href) or self.extract_external_id(detail.get("page_url"))
        norm_url = self.normalize_job_url(raw_href, external_id=j_id)

        title = clean_whitespace(detail.get("title")) or clean_whitespace(fallback_card.get("title"))
        if not title:
            return None

        company = (
            clean_whitespace(fallback_card.get("company"))
            if fallback_card.get("company") and fallback_card.get("company") != "Confidencial"
            else None
        ) or self._parse_company_from_subtitle(detail.get("subtitle")) or "Confidencial"

        return ScrapedJob(
            portal=self.portal_name,
            source_mode="scrape",
            external_id=j_id,
            url=norm_url,
            title=title,
            company=company,
            salary_raw=clean_whitespace(fallback_card.get("salary_raw")),
            location_raw=clean_whitespace(fallback_card.get("location_raw")),
            description_full=description,
            published_at_raw=clean_whitespace(fallback_card.get("published_at_raw")),
        )

    async def search(self, request: SearchRunRequest) -> list[ScrapedJob]:
        """Busca en Talenteca extrayendo cada oferta desde el panel dividido sin abrir páginas extra."""
        collected: list[ScrapedJob] = []
        seen_ids: set[str] = set()

        async with self._pw.scraper_page(self.portal_name, headless=request.headless) as page:
            for keyword in request.keywords:
                if len(collected) >= request.max_per_portal:
                    break

                search_url = self.build_search_url(keyword, request)
                await self._navigate_and_validate(page, search_url)
                await self._wait_for_any_selector(page, self.ready_selectors)

                split_cards: list[dict[str, Any]] = await page.evaluate(_EXTRACT_TALENTECA_SPLIT_CARDS_JS)
                if not split_cards:
                    body_text = (
                        await page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                    )
                    if self._has_no_results_message(body_text):
                        logger.info("[talenteca] Sin resultados para '%s'.", keyword)
                        continue
                    screenshot_path, html_path = await self._pw.capture_debug_evidence(
                        page,
                        portal=self.portal_name,
                    )
                    raise ScraperError(
                        f"[talenteca] La búsqueda cargó {search_url} pero extrajo 0 tarjetas "
                        "(sin mensaje de 'sin vacantes'; posible cambio de selectores).",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

                keyword_added = 0
                for card in split_cards:
                    if len(collected) >= request.max_per_portal:
                        break

                    idx = card["index"]
                    prev_apply_href = await page.evaluate(
                        """() => {
                            const el = document.querySelector('#job-ad-main-apply-button')
                                || document.querySelector('a[href*="/postular?j_id="]');
                            return el ? el.getAttribute('href') : null;
                        }"""
                    )

                    # Hacer clic en la tarjeta de la columna izquierda (si no es la primera ya cargada)
                    if idx > 0:
                        clicked = await page.evaluate(
                            """(targetIdx) => {
                                const favBtns = Array.from(document.querySelectorAll('.tk-tamarin-save-jobad-favorite-action'));
                                const cards = [];
                                const seen = new Set();
                                for (const btn of favBtns) {
                                    let c = btn.parentElement;
                                    let d = 0;
                                    let h2 = null;
                                    while (c && d < 10 && c !== document.body) {
                                        const fh2 = c.querySelector('h2');
                                        if (fh2 && c.querySelectorAll('h2').length === 1) {
                                            h2 = fh2;
                                            break;
                                        }
                                        c = c.parentElement;
                                        d += 1;
                                    }
                                    if (!c || !h2 || seen.has(c)) continue;
                                    seen.add(c);
                                    cards.push(h2);
                                }
                                if (cards[targetIdx]) {
                                    cards[targetIdx].scrollIntoView({ block: 'center' });
                                    cards[targetIdx].click();
                                    return true;
                                }
                                return false;
                            }""",
                            idx,
                        )
                        if not clicked:
                            continue

                        # Esperar a que el panel derecho actualice el j_id del botón de postulación
                        try:
                            await page.wait_for_function(
                                """(prevHref) => {
                                    const el = document.querySelector('#job-ad-main-apply-button')
                                        || document.querySelector('a[href*="/postular?j_id="]');
                                    const cur = el ? el.getAttribute('href') : null;
                                    return Boolean(cur && cur !== prevHref);
                                }""",
                                arg=prev_apply_href,
                                timeout=self._pw.selector_timeout_ms,
                            )
                        except Exception:
                            # Fallback breve si el panel actualizó el título/descripción sin cambiar botón
                            await page.wait_for_timeout(800)

                        await self._pw.human_jitter(0.4, 1.0)

                    job = await self._extract_split_pane_detail(page, fallback_card=card)
                    if job is None:
                        continue

                    dedup_key = job.external_id or job.url or f"{job.company}|{job.title}".lower()
                    if dedup_key in seen_ids:
                        continue
                    seen_ids.add(dedup_key)

                    collected.append(job)
                    keyword_added += 1

                if keyword_added == 0:
                    screenshot_path, html_path = await self._pw.capture_debug_evidence(
                        page,
                        portal=self.portal_name,
                    )
                    raise ScraperError(
                        f"[talenteca] Se detectaron {len(split_cards)} tarjetas en {search_url} "
                        "pero 0 descripciones válidas pudieron extraerse del panel derecho.",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

        return collected
