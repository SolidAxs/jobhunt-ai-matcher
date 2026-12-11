"""Adaptador independiente de scraping para Indeed México (mx.indeed.com) con soporte de panel dividido."""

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

_EXTRACT_INDEED_RIGHT_PANE_JS = """
() => {
    const paneRoot = document.querySelector('#jobsearch-ViewjobPaneWrapper')
        || document.querySelector('.jobsearch-RightPane')
        || document.querySelector('[data-testid="jobsearch-ViewJobBody"]')
        || document;

    const pickText = (selectors, preserveLines = false) => {
        for (const sel of selectors) {
            try {
                const el = paneRoot.querySelector(sel);
                if (el) {
                    const raw = el.innerText || el.textContent || '';
                    const txt = preserveLines
                        ? raw.replace(/\\r/g, '').replace(/\\n{3,}/g, '\\n\\n').trim()
                        : raw.replace(/\\s+/g, ' ').trim();
                    if (txt) return txt;
                }
            } catch (_) {}
        }
        return null;
    };

    const desc = pickText([
        '[data-testid="viewjob-job-content"]',
        '.simple-job-description-html',
        '#jobDescriptionText',
        'div.jobsearch-jobDescriptionText',
        '[data-testid="job-description"]',
    ], true);

    return {
        title: pickText([
            '[data-testid="desktop-job-header"] h2',
            '[data-testid="desktop-job-header"] h1',
            'h2.jobsearch-JobInfoHeader-title span',
            'h2.jobsearch-JobInfoHeader-title',
            'h1.jobsearch-JobInfoHeader-title',
            'h1[data-testid="jobsearch-JobInfoHeader-title"]',
            '[data-testid="simpler-jobTitle"]',
        ], false),
        company: pickText([
            '[data-testid="inlineHeader-companyName"]',
            'div[data-company-name="true"]',
        ], false),
        location_raw: pickText([
            '[data-testid="inlineHeader-companyLocation"]',
            '[data-testid="job-location"]',
        ], false),
        salary_raw: pickText([
            '#salaryInfoAndJobType span',
            '[data-testid="jobsearch-OtherJobDetailsContainer"]',
        ], false),
        description_full: desc,
        pane_html: paneRoot === document ? '' : (paneRoot.innerHTML || ''),
        page_url: window.location.href,
    };
}
"""


class IndeedScraper(BasePlaywrightScraper):
    portal_name: PortalType = "indeed"
    base_url = "https://mx.indeed.com"

    ready_selectors = (
        'div.job_seen_beacon',
        'a.jcs-JobTitle',
        'a[data-jk]',
        'div[data-testid="slider_item"]',
    )
    fallback_link_selector = 'a[data-jk], a[href*="/rc/clk"], a[href*="/viewjob"]'

    card_selectors = (
        'div.job_seen_beacon',
        'div[data-testid="slider_item"]',
        'li.css-1ac2h1w',
        'td.resultContent',
        'article.job-card',
    )
    title_selectors = (
        'h2.jobTitle span[title]',
        'h2.jobTitle a span',
        'a.jcs-JobTitle',
        '[data-testid="job-title"]',
        'h2.jobTitle',
        'h2',
    )
    link_selectors = (
        'a.jcs-JobTitle',
        'h2.jobTitle a',
        'a[data-jk]',
        'a[href*="/rc/clk"]',
        'a[href*="/viewjob"]',
        'a',
    )
    company_selectors = (
        '[data-testid="company-name"]',
        'span.companyName',
        'span[class*="companyName"]',
        '.company-name',
    )
    location_selectors = (
        '[data-testid="text-location"]',
        'div.companyLocation',
        '.job-location',
    )
    salary_selectors = (
        'div.salary-snippet-container',
        '[data-testid="attribute_snippet_testid"]',
        'div.metadata.salary-snippet-container',
        '.salary',
    )
    date_selectors = (
        'span.date',
        '[data-testid="myJobsStateDate"]',
        'time',
        '.published-date',
    )
    snippet_selectors = (
        'div.job-snippet',
        '[data-testid="jobsnippet_footer"]',
        '.job-snippet',
    )

    detail_title_selectors = (
        'h1.jobsearch-JobInfoHeader-title',
        'h1[data-testid="jobsearch-JobInfoHeader-title"]',
        'h2.jobsearch-JobInfoHeader-title',
        'h1',
    )
    detail_company_selectors = (
        '[data-testid="inlineHeader-companyName"]',
        'div[data-company-name="true"]',
        '[data-testid="company-name"]',
        '.company-name',
    )
    detail_location_selectors = (
        '[data-testid="inlineHeader-companyLocation"]',
        '[data-testid="job-location"]',
        '.job-location',
    )
    detail_salary_selectors = (
        '#salaryInfoAndJobType span',
        '[data-testid="job-salary"]',
        '.salary',
    )
    detail_date_selectors = (
        'span.date',
        '[data-testid="job-date"]',
        'time',
    )
    detail_description_selectors = (
        '[data-testid="viewjob-job-content"]',
        '.simple-job-description-html',
        '#jobDescriptionText',
        'div.jobsearch-jobDescriptionText',
        '[data-testid="job-description"]',
        'main article',
    )

    def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
        return f"{self.base_url}/jobs?q={quote_plus(keyword.strip())}&l=M%C3%A9xico"

    def extract_external_id(
        self,
        url: str | None,
        card_data: dict[str, Any] | None = None,
    ) -> str | None:
        if card_data and card_data.get("data_jk"):
            jk = str(card_data["data_jk"]).strip()
            if jk:
                return jk[:128]
        if url:
            parsed = urlsplit(url)
            qs = parse_qs(parsed.query)
            for key in ("jk", "vjk"):
                if key in qs and qs[key]:
                    return qs[key][0].strip()[:128]
            m = re.search(r"[?&](?:v?jk)=([A-Za-z0-9_-]+)", url)
            if m:
                return m.group(1)[:128]
        return super().extract_external_id(url, card_data)

    def normalize_job_url(
        self,
        raw_url: str | None,
        *,
        external_id: str | None = None,
    ) -> str | None:
        jk = external_id or self.extract_external_id(raw_url)
        if jk:
            return f"{self.base_url}/viewjob?jk={jk}"
        return normalize_scraped_url(
            raw_url,
            base_url=self.base_url,
            keep_query_keys={"jk"},
        )

    async def _try_extract_from_split_pane(
        self,
        page: Page,
        *,
        card: dict[str, Any],
        card_index: int,
    ) -> ScrapedJob | None:
        """Hace clic en la tarjeta izquierda y extrae el detalle desde el panel derecho sin abrir /viewjob."""
        jk = card.get("external_id")
        prev_desc = await page.evaluate(
            """() => {
                const el = document.querySelector('[data-testid="viewjob-job-content"]')
                    || document.querySelector('.simple-job-description-html')
                    || document.querySelector('#jobDescriptionText')
                    || document.querySelector('div.jobsearch-jobDescriptionText');
                return el ? (el.innerText || '').trim() : '';
            }"""
        )

        # Intentar ubicar el enlace/tarjeta correspondiente en la columna izquierda
        clicked = False
        click_candidates: list[str] = []
        if jk:
            safe_jk = jk.replace('"', '\\"')
            click_candidates.extend(
                [
                    f'a.jcs-JobTitle[data-jk="{safe_jk}"]',
                    f'a[data-jk="{safe_jk}"]',
                    f'[data-jk="{safe_jk}"] h2 a',
                    f'[data-jk="{safe_jk}"]',
                ]
            )

        for selector in click_candidates:
            locator = page.locator(selector).first
            try:
                if await locator.count() > 0:
                    await locator.scroll_into_view_if_needed(timeout=3000)
                    await locator.click(timeout=5000)
                    clicked = True
                    break
            except Exception:
                continue

        if not clicked:
            # Fallback por índice de tarjeta
            for card_sel in self.card_selectors:
                loc = page.locator(card_sel)
                try:
                    if await loc.count() > card_index:
                        target = loc.nth(card_index)
                        link = target.locator('a.jcs-JobTitle, h2 a, a[data-jk]').first
                        clickable = link if await link.count() > 0 else target
                        await clickable.scroll_into_view_if_needed(timeout=3000)
                        await clickable.click(timeout=5000)
                        clicked = True
                        break
                except Exception:
                    continue

        if not clicked:
            return None

        # Esperar a que cargue o se actualice la descripción en el panel derecho
        try:
            await page.wait_for_function(
                """([expectedJk, previousDesc, idx]) => {
                    const descEl = document.querySelector('[data-testid="viewjob-job-content"]')
                        || document.querySelector('.simple-job-description-html')
                        || document.querySelector('#jobDescriptionText')
                        || document.querySelector('div.jobsearch-jobDescriptionText')
                        || document.querySelector('[data-testid="job-description"]');
                    const txt = descEl ? (descEl.innerText || '').trim() : '';
                    if (txt.length < 40) return false;
                    if (idx === 0) return true;
                    const curUrl = window.location.href || '';
                    if (expectedJk && curUrl.includes(expectedJk) && txt !== previousDesc) return true;
                    return txt !== previousDesc;
                }""",
                arg=[jk or "", prev_desc or "", card_index],
                timeout=self._pw.selector_timeout_ms,
            )
        except Exception:
            await page.wait_for_timeout(800)

        # Verificar si saltó Cloudflare/CAPTCHA dentro del panel o página
        await self._check_page_block(page, target_url=page.url, status_code=200)

        pane = await page.evaluate(_EXTRACT_INDEED_RIGHT_PANE_JS)
        pane_html = pane.get("pane_html") or ""
        if pane_html:
            block = self._pw.classify_block(200, pane_html, pane.get("description_full") or "")
            if block is not None:
                error_type, reason = block
                screenshot_path, html_path = await self._pw.capture_debug_evidence(
                    page,
                    portal=self.portal_name,
                )
                raise ScraperError(
                    f"[indeed] {reason} URL: {page.url}",
                    portal=self.portal_name,
                    target_url=page.url,
                    error_type=error_type,
                    screenshot_path=screenshot_path,
                    html_path=html_path,
                )

        description = (pane.get("description_full") or "").strip()
        if not description:
            return None

        title = clean_whitespace(card.get("title")) or clean_whitespace(pane.get("title"))
        if not title:
            return None

        card_company = clean_whitespace(card.get("company"))
        company = (
            card_company
            if card_company and card_company != "Confidencial"
            else clean_whitespace(pane.get("company"))
        ) or "Confidencial"
        location_raw = clean_whitespace(card.get("location_raw")) or clean_whitespace(pane.get("location_raw"))
        salary_raw = clean_whitespace(card.get("salary_raw")) or clean_whitespace(pane.get("salary_raw"))
        published_at_raw = clean_whitespace(card.get("published_at_raw"))
        norm_url = self.normalize_job_url(card.get("url") or pane.get("page_url"), external_id=jk)

        return ScrapedJob(
            portal=self.portal_name,
            source_mode="scrape",
            external_id=jk,
            url=norm_url,
            title=title,
            company=company,
            salary_raw=salary_raw,
            location_raw=location_raw,
            description_full=description,
            published_at_raw=published_at_raw,
        )

    async def _fetch_detail_fallback_tab(
        self,
        page: Page,
        *,
        job_url: str,
        card: dict[str, Any],
    ) -> ScrapedJob:
        """Fallback a /viewjob?jk=... en pestaña auxiliar solo si el panel lateral no cargó."""
        detail_page = await page.context.new_page()
        detail_page.set_default_navigation_timeout(self._pw.nav_timeout_ms)
        detail_page.set_default_timeout(self._pw.selector_timeout_ms)
        try:
            await self._navigate_and_validate(detail_page, job_url)
            await self._wait_for_any_selector(detail_page, self.detail_description_selectors)
            return await self.extract_detail_from_page(
                detail_page,
                url=job_url,
                fallback_card=card,
            )
        finally:
            try:
                await detail_page.close()
            except Exception:
                pass

    async def search(self, request: SearchRunRequest) -> list[ScrapedJob]:
        """Busca en Indeed México priorizando panel dividido para evitar saltos innecesarios a /viewjob."""
        collected: list[ScrapedJob] = []
        seen_urls: set[str] = set()

        async with self._pw.scraper_page(self.portal_name, headless=request.headless) as page:
            for keyword in request.keywords:
                if len(collected) >= request.max_per_portal:
                    break

                search_url = self.build_search_url(keyword, request)
                await self._navigate_and_validate(page, search_url)
                await self._wait_for_any_selector(page, self.ready_selectors)

                cards = await self.extract_cards_from_page(page)
                if not cards:
                    body_text = (
                        await page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                    )
                    if self._has_no_results_message(body_text):
                        logger.info("[indeed] Sin resultados para '%s'.", keyword)
                        continue
                    screenshot_path, html_path = await self._pw.capture_debug_evidence(
                        page,
                        portal=self.portal_name,
                    )
                    raise ScraperError(
                        f"[indeed] La búsqueda cargó {search_url} pero extrajo 0 resultados "
                        "(sin mensaje de 'sin vacantes'; posible cambio de selectores).",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

                keyword_added = 0
                last_detail_error: ScraperError | None = None

                for idx, card in enumerate(cards):
                    if len(collected) >= request.max_per_portal:
                        break

                    job_url = card.get("url")
                    if job_url and job_url in seen_urls:
                        continue
                    if job_url:
                        seen_urls.add(job_url)

                    # 1. Intentar extracción directa en panel dividido (sin navegar a /viewjob)
                    job = await self._try_extract_from_split_pane(
                        page,
                        card=card,
                        card_index=idx,
                    )
                    if job is not None:
                        collected.append(job)
                        keyword_added += 1
                        await self._pw.human_jitter(0.6, 1.4)
                        continue

                    # 2. Fallback a /viewjob?jk=... solo si el panel lateral no cargó
                    if job_url:
                        try:
                            fallback_job = await self._fetch_detail_fallback_tab(
                                page,
                                job_url=job_url,
                                card=card,
                            )
                            collected.append(fallback_job)
                            keyword_added += 1
                        except ScraperError as exc:
                            if exc.error_type in ("cloudflare", "captcha"):
                                raise
                            last_detail_error = exc
                            logger.warning(
                                "[indeed] Fallo en detalle fallback %s (%s); intentando snippet.",
                                job_url,
                                exc.error_type,
                            )
                            if card.get("snippet"):
                                collected.append(
                                    ScrapedJob(
                                        portal=self.portal_name,
                                        source_mode="scrape",
                                        external_id=card.get("external_id"),
                                        url=job_url,
                                        title=card["title"],
                                        company=card["company"],
                                        salary_raw=card.get("salary_raw"),
                                        location_raw=card.get("location_raw"),
                                        description_full=card["snippet"],
                                        published_at_raw=card.get("published_at_raw"),
                                    )
                                )
                                keyword_added += 1

                if keyword_added == 0:
                    if last_detail_error is not None:
                        raise last_detail_error
                    screenshot_path, html_path = await self._pw.capture_debug_evidence(
                        page,
                        portal=self.portal_name,
                    )
                    raise ScraperError(
                        f"[indeed] Se detectaron {len(cards)} tarjetas en {search_url} "
                        "pero 0 vacantes válidas pudieron extraerse.",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

        return collected
