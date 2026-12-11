"""Clase base Playwright para adaptadores de scraping independientes por portal."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.core.exceptions import ScraperError
from app.domain.models.job import PortalType, ScrapedJob
from app.domain.models.search import SearchRunRequest
from app.domain.ports.job_scraper import BaseJobScraper
from app.infrastructure.playwright_manager import PlaywrightManager

logger = logging.getLogger(__name__)

_EXTRA_TRACKING_PREFIXES = (
    "utm_",
    "fbclid",
    "gclid",
    "mc_",
    "ref",
    "trk",
    "tk",
    "bb",
    "vjs",
    "advn",
    "fccid",
    "from",
    "source",
    "campaign",
    "origin",
    "lc",
    "s_cid",
)

_EXTRACT_CARDS_JS = """
(cfg) => {
    const pickText = (root, selectors) => {
        for (const sel of selectors) {
            try {
                const el = root.querySelector(sel);
                if (el) {
                    const txt = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (txt) return txt;
                }
            } catch (_) {}
        }
        return null;
    };

    const pickHref = (root, selectors) => {
        for (const sel of selectors) {
            try {
                const el = root.querySelector(sel);
                if (el) {
                    const href = el.getAttribute('href');
                    if (href && href.trim()) return href.trim();
                }
            } catch (_) {}
        }
        if (root.tagName === 'A' && root.getAttribute('href')) {
            return root.getAttribute('href').trim();
        }
        return null;
    };

    const extractFromRoot = (card) => {
        const linkEl = (() => {
            for (const sel of cfg.linkSelectors) {
                try {
                    const el = card.querySelector(sel);
                    if (el) return el;
                } catch (_) {}
            }
            return card.tagName === 'A' ? card : null;
        })();

        let title = pickText(card, cfg.titleSelectors);
        if (!title && linkEl) {
            title = (linkEl.getAttribute('title') || linkEl.innerText || linkEl.textContent || '')
                .replace(/\\s+/g, ' ')
                .trim() || null;
        }

        return {
            title,
            company: pickText(card, cfg.companySelectors),
            location_raw: pickText(card, cfg.locationSelectors),
            salary_raw: pickText(card, cfg.salarySelectors),
            published_at_raw: pickText(card, cfg.dateSelectors),
            snippet: pickText(card, cfg.snippetSelectors),
            href: pickHref(card, cfg.linkSelectors),
            data_jk: card.getAttribute('data-jk') || (linkEl ? linkEl.getAttribute('data-jk') : null),
            data_id: card.getAttribute('data-id') || card.getAttribute('id') || (linkEl ? linkEl.getAttribute('data-id') : null),
        };
    };

    for (const sel of cfg.cardSelectors) {
        try {
            const found = Array.from(document.querySelectorAll(sel));
            if (found.length > 0) {
                const extracted = found
                    .map(extractFromRoot)
                    .filter((item) => item.title && (item.href || item.data_id || item.data_jk || item.snippet));
                if (extracted.length > 0) {
                    return extracted;
                }
            }
        } catch (_) {}
    }

    // Fallback resiliente anclado a enlaces reales de vacantes (inmune a clases CSS ofuscadas)
    if (cfg.fallbackLinkSelector) {
        try {
            const anchors = Array.from(document.querySelectorAll(cfg.fallbackLinkSelector));
            const seenHrefs = new Set();
            const fallbackItems = [];

            for (const anchor of anchors) {
                const href = (anchor.getAttribute('href') || '').trim();
                if (!href || seenHrefs.has(href)) continue;
                seenHrefs.add(href);

                // Subir al contenedor más cercano que englobe solo esta oferta
                let container = anchor;
                let parent = anchor.parentElement;
                let depth = 0;
                while (parent && depth < 5 && parent !== document.body) {
                    const uniqueHrefsInParent = new Set(
                        Array.from(parent.querySelectorAll(cfg.fallbackLinkSelector))
                            .map((a) => (a.getAttribute('href') || '').trim())
                            .filter(Boolean)
                    );
                    if (uniqueHrefsInParent.size > 1) {
                        break;
                    }
                    container = parent;
                    parent = parent.parentElement;
                    depth += 1;
                }

                const item = extractFromRoot(container);
                if (!item.href) item.href = href;
                if (!item.title) {
                    item.title = (anchor.getAttribute('title') || anchor.innerText || anchor.textContent || '')
                        .replace(/\\s+/g, ' ')
                        .trim() || null;
                }
                if (item.title && item.href) {
                    fallbackItems.push(item);
                }
            }

            if (fallbackItems.length > 0) {
                return fallbackItems;
            }
        } catch (_) {}
    }

    return [];
}
"""

_EXTRACT_DETAIL_JS = """
(cfg) => {
    const pickText = (selectors, preserveLines = false) => {
        for (const sel of selectors) {
            try {
                const el = document.querySelector(sel);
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

    const jsonLdBlocks = Array.from(
        document.querySelectorAll('script[type="application/ld+json"]')
    ).map((el) => el.textContent || '');

    return {
        title: pickText(cfg.titleSelectors, false),
        company: pickText(cfg.companySelectors, false),
        location_raw: pickText(cfg.locationSelectors, false),
        salary_raw: pickText(cfg.salarySelectors, false),
        published_at_raw: pickText(cfg.dateSelectors, false),
        description_full: pickText(cfg.descriptionSelectors, true),
        json_ld: jsonLdBlocks,
    };
}
"""


def clean_whitespace(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned or None


def strip_html_tags(raw_html: str) -> str:
    text = re.sub(r"<(br|p|div|li|h[1-6])[^>]*>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_scraped_url(
    raw_url: str | None,
    *,
    base_url: str,
    keep_query_keys: set[str] | None = None,
) -> str | None:
    """Resuelve URLs relativas y elimina parámetros de tracking (utm_*, fbclid, etc.)."""
    if not raw_url or not raw_url.strip():
        return None
    absolute = urljoin(base_url, raw_url.strip())
    parts = urlsplit(absolute)
    if parts.scheme.lower() not in ("http", "https"):
        return None

    filtered_qs: list[tuple[str, str]] = []
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        kl = k.lower()
        if keep_query_keys is not None:
            if kl in keep_query_keys:
                filtered_qs.append((k, v))
            continue
        if any(kl.startswith(prefix) for prefix in _EXTRA_TRACKING_PREFIXES):
            continue
        filtered_qs.append((k, v))

    cleaned_query = urlencode(sorted(filtered_qs))
    cleaned_path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), cleaned_path, cleaned_query, ""))


def parse_job_posting_json_ld(json_ld_blocks: list[str]) -> dict[str, str | None]:
    """Extrae metadatos estructurados schema.org/JobPosting como fallback resiliente."""
    for block in json_ld_blocks:
        if not block or not block.strip():
            continue
        try:
            parsed = json.loads(block)
        except Exception:
            continue

        candidates = parsed if isinstance(parsed, list) else [parsed]
        expanded: list[dict[str, Any]] = []
        for item in candidates:
            if isinstance(item, dict):
                if "@graph" in item and isinstance(item["@graph"], list):
                    expanded.extend(g for g in item["@graph"] if isinstance(g, dict))
                else:
                    expanded.append(item)

        for raw_obj in expanded:
            obj = {str(k).lower(): v for k, v in raw_obj.items()}
            obj_type = obj.get("@type")
            types = obj_type if isinstance(obj_type, list) else [obj_type]
            if not any(str(t).lower() == "jobposting" for t in types if t):
                continue

            title = clean_whitespace(str(obj.get("title") or ""))
            hiring_org = obj.get("hiringorganization")
            company = None
            if isinstance(hiring_org, dict):
                hiring_ci = {str(k).lower(): v for k, v in hiring_org.items()}
                company = clean_whitespace(str(hiring_ci.get("name") or ""))
            elif isinstance(hiring_org, str):
                company = clean_whitespace(hiring_org)

            location = None
            job_loc = obj.get("joblocation")
            if isinstance(job_loc, list) and job_loc:
                job_loc = job_loc[0]
            if isinstance(job_loc, dict):
                job_loc_ci = {str(k).lower(): v for k, v in job_loc.items()}
                addr = job_loc_ci.get("address")
                if isinstance(addr, dict):
                    addr_ci = {str(k).lower(): v for k, v in addr.items()}
                    parts = [
                        str(addr_ci.get("addresslocality") or "").strip(),
                        str(addr_ci.get("addressregion") or "").strip(),
                        str(addr_ci.get("addresscountry") or "").strip(),
                    ]
                    location = clean_whitespace(", ".join(p for p in parts if p))
                elif isinstance(addr, str):
                    location = clean_whitespace(addr)
            if not location and obj.get("joblocationtype"):
                location = clean_whitespace(str(obj.get("joblocationtype")))

            salary = None
            base_salary = obj.get("basesalary")
            if isinstance(base_salary, dict):
                bs_ci = {str(k).lower(): v for k, v in base_salary.items()}
                currency = str(bs_ci.get("currency") or "").strip()
                val = bs_ci.get("value")
                if isinstance(val, dict):
                    val_ci = {str(k).lower(): v for k, v in val.items()}
                    min_v = val_ci.get("minvalue")
                    max_v = val_ci.get("maxvalue")
                    single_v = val_ci.get("value")
                    if min_v is not None and max_v is not None and (str(min_v) != "0" or str(max_v) != "0"):
                        salary = clean_whitespace(f"{currency} {min_v} - {max_v}")
                    elif single_v is not None and str(single_v) != "0":
                        salary = clean_whitespace(f"{currency} {single_v}")
                elif val is not None and str(val) != "0":
                    salary = clean_whitespace(f"{currency} {val}")

            desc_raw = obj.get("description")
            description = strip_html_tags(str(desc_raw)) if desc_raw else None
            date_posted = clean_whitespace(str(obj.get("dateposted") or ""))

            return {
                "title": title,
                "company": company,
                "location_raw": location,
                "salary_raw": salary,
                "published_at_raw": date_posted,
                "description_full": description,
            }
    return {}


class BasePlaywrightScraper(BaseJobScraper):
    """Base común para adaptadores Playwright con anti-detección, fallbacks y captura de evidencias."""

    portal_name: PortalType = "occ"
    base_url: str = ""

    card_selectors: tuple[str, ...] = ()
    ready_selectors: tuple[str, ...] = ()
    fallback_link_selector: str | None = None
    title_selectors: tuple[str, ...] = ()
    link_selectors: tuple[str, ...] = ()
    company_selectors: tuple[str, ...] = ()
    location_selectors: tuple[str, ...] = ()
    salary_selectors: tuple[str, ...] = ()
    date_selectors: tuple[str, ...] = ()
    snippet_selectors: tuple[str, ...] = ()

    detail_title_selectors: tuple[str, ...] = ()
    detail_company_selectors: tuple[str, ...] = ()
    detail_location_selectors: tuple[str, ...] = ()
    detail_salary_selectors: tuple[str, ...] = ()
    detail_date_selectors: tuple[str, ...] = ()
    detail_description_selectors: tuple[str, ...] = ()

    no_results_markers: tuple[str, ...] = (
        "no encontramos vacantes",
        "no se encontraron resultados",
        "no se encontraron ofertas",
        "0 empleos",
        "0 resultados",
        "no jobs found",
        "did not match any jobs",
    )

    def _has_no_results_message(self, body_text: str) -> bool:
        low_text = body_text.lower()
        for marker in self.no_results_markers:
            # Usar límites de palabra para evitar falsos positivos (ej. "0 empleos" dentro de "250 empleos")
            pattern = r"(?<!\w)" + re.escape(marker.lower()) + r"(?!\w)"
            if re.search(pattern, low_text):
                return True
        return False

    def __init__(self, playwright_manager: PlaywrightManager) -> None:
        self._pw = playwright_manager

    def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
        raise NotImplementedError

    def normalize_job_url(
        self,
        raw_url: str | None,
        *,
        external_id: str | None = None,
    ) -> str | None:
        return normalize_scraped_url(raw_url, base_url=self.base_url)

    def extract_external_id(
        self,
        url: str | None,
        card_data: dict[str, Any] | None = None,
    ) -> str | None:
        if card_data:
            for key in ("data_jk", "data_id"):
                val = clean_whitespace(card_data.get(key))
                if val:
                    return val[:128]
        return None

    async def _check_page_block(
        self,
        page: Page,
        *,
        target_url: str,
        status_code: int,
        headless: bool = True,
    ) -> None:
        html = await page.content()
        body_text = (await page.evaluate("() => document.body ? document.body.innerText : ''") or "").strip()
        block = self._pw.classify_block(status_code, html, body_text)
        if block is not None:
            error_type, reason = block
            screenshot_path, html_path = await self._pw.capture_debug_evidence(
                page,
                portal=self.portal_name,
                html_fallback=html,
            )
            raise ScraperError(
                f"[{self.portal_name}] {reason} URL: {target_url}",
                portal=self.portal_name,
                target_url=target_url,
                error_type=error_type,
                screenshot_path=screenshot_path,
                html_path=html_path,
            )

    async def _navigate_and_validate(
        self,
        page: Page,
        url: str,
        *,
        headless: bool = True,
    ) -> None:
        try:
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self._pw.nav_timeout_ms,
            )
        except PlaywrightTimeoutError as exc:
            screenshot_path, html_path = await self._pw.capture_debug_evidence(
                page,
                portal=self.portal_name,
            )
            raise ScraperError(
                f"[{self.portal_name}] Timeout ({self._pw.nav_timeout_ms}ms) navegando a {url}: {exc}",
                portal=self.portal_name,
                target_url=url,
                error_type="timeout",
                screenshot_path=screenshot_path,
                html_path=html_path,
            ) from exc
        except Exception as exc:
            screenshot_path, html_path = await self._pw.capture_debug_evidence(
                page,
                portal=self.portal_name,
            )
            raise ScraperError(
                f"[{self.portal_name}] Error HTTP/navegación en {url}: {exc}",
                portal=self.portal_name,
                target_url=url,
                error_type="http_error",
                screenshot_path=screenshot_path,
                html_path=html_path,
            ) from exc

        status_code = response.status if response is not None else 0
        await self._pw.human_jitter()
        await self._check_page_block(
            page,
            target_url=url,
            status_code=status_code,
            headless=headless,
        )

    async def _wait_for_any_selector(self, page: Page, selectors: tuple[str, ...]) -> bool:
        if not selectors:
            return False
        combined = ", ".join(selectors)
        try:
            await page.wait_for_selector(combined, timeout=self._pw.selector_timeout_ms)
            return True
        except PlaywrightTimeoutError:
            return False
        except Exception:
            return False

    async def extract_cards_from_page(self, page: Page) -> list[dict[str, Any]]:
        """Extrae tarjetas de resultados del DOM actual aplicando listas de selectores fallback."""
        raw_cards: list[dict[str, Any]] = await page.evaluate(
            _EXTRACT_CARDS_JS,
            {
                "cardSelectors": list(self.card_selectors),
                "fallbackLinkSelector": self.fallback_link_selector,
                "titleSelectors": list(self.title_selectors),
                "linkSelectors": list(self.link_selectors),
                "companySelectors": list(self.company_selectors),
                "locationSelectors": list(self.location_selectors),
                "salarySelectors": list(self.salary_selectors),
                "dateSelectors": list(self.date_selectors),
                "snippetSelectors": list(self.snippet_selectors),
            },
        )
        normalized: list[dict[str, Any]] = []
        for card in raw_cards:
            title = clean_whitespace(card.get("title"))
            if not title:
                continue
            ext_id = self.extract_external_id(card.get("href"), card)
            norm_url = self.normalize_job_url(card.get("href"), external_id=ext_id)
            if not ext_id and norm_url:
                ext_id = self.extract_external_id(norm_url, card)
            normalized.append(
                {
                    "title": title,
                    "company": clean_whitespace(card.get("company")) or "Confidencial",
                    "location_raw": clean_whitespace(card.get("location_raw")),
                    "salary_raw": clean_whitespace(card.get("salary_raw")),
                    "published_at_raw": clean_whitespace(card.get("published_at_raw")),
                    "snippet": clean_whitespace(card.get("snippet")),
                    "url": norm_url,
                    "external_id": ext_id,
                }
            )
        return normalized

    async def extract_detail_from_page(
        self,
        page: Page,
        *,
        url: str,
        fallback_card: dict[str, Any] | None = None,
    ) -> ScrapedJob:
        """Extrae detalle completo desde el DOM de la vacante (+ fallback JSON-LD y tarjeta)."""
        raw_detail: dict[str, Any] = await page.evaluate(
            _EXTRACT_DETAIL_JS,
            {
                "titleSelectors": list(self.detail_title_selectors or self.title_selectors),
                "companySelectors": list(self.detail_company_selectors or self.company_selectors),
                "locationSelectors": list(self.detail_location_selectors or self.location_selectors),
                "salarySelectors": list(self.detail_salary_selectors or self.salary_selectors),
                "dateSelectors": list(self.detail_date_selectors or self.date_selectors),
                "descriptionSelectors": list(self.detail_description_selectors),
            },
        )
        ld = parse_job_posting_json_ld(raw_detail.get("json_ld") or [])
        card = fallback_card or {}

        title = (
            clean_whitespace(raw_detail.get("title"))
            or ld.get("title")
            or clean_whitespace(card.get("title"))
        )
        if not title:
            screenshot_path, html_path = await self._pw.capture_debug_evidence(
                page,
                portal=self.portal_name,
            )
            raise ScraperError(
                f"[{self.portal_name}] No se encontró el título en la vacante {url} (posible cambio de selectores).",
                portal=self.portal_name,
                target_url=url,
                error_type="selector_changed",
                screenshot_path=screenshot_path,
                html_path=html_path,
            )

        description = (
            (raw_detail.get("description_full") or "").strip()
            or (ld.get("description_full") or "").strip()
            or (card.get("snippet") or "").strip()
        )
        if not description:
            screenshot_path, html_path = await self._pw.capture_debug_evidence(
                page,
                portal=self.portal_name,
            )
            raise ScraperError(
                f"[{self.portal_name}] No se encontró la descripción completa en {url} (posible cambio de selectores).",
                portal=self.portal_name,
                target_url=url,
                error_type="selector_changed",
                screenshot_path=screenshot_path,
                html_path=html_path,
            )

        company = (
            clean_whitespace(raw_detail.get("company"))
            or ld.get("company")
            or clean_whitespace(card.get("company"))
            or "Confidencial"
        )
        location_raw = (
            clean_whitespace(raw_detail.get("location_raw"))
            or ld.get("location_raw")
            or clean_whitespace(card.get("location_raw"))
        )
        salary_raw = (
            clean_whitespace(raw_detail.get("salary_raw"))
            or ld.get("salary_raw")
            or clean_whitespace(card.get("salary_raw"))
        )
        published_at_raw = (
            clean_whitespace(raw_detail.get("published_at_raw"))
            or ld.get("published_at_raw")
            or clean_whitespace(card.get("published_at_raw"))
        )

        ext_id = card.get("external_id") or self.extract_external_id(url)
        norm_url = self.normalize_job_url(url, external_id=ext_id) or url

        return ScrapedJob(
            portal=self.portal_name,
            source_mode="scrape",
            external_id=ext_id,
            url=norm_url,
            title=title,
            company=company,
            salary_raw=salary_raw,
            location_raw=location_raw,
            description_full=description,
            published_at_raw=published_at_raw,
        )

    async def search(self, request: SearchRunRequest) -> list[ScrapedJob]:
        """Busca vacantes por keywords respetando max_per_portal y headless configurable."""
        collected: list[ScrapedJob] = []
        seen_urls: set[str] = set()

        async with self._pw.scraper_page(self.portal_name, headless=request.headless) as page:
            for keyword in request.keywords:
                if len(collected) >= request.max_per_portal:
                    break
                search_url = self.build_search_url(keyword, request)
                await self._navigate_and_validate(page, search_url)

                wait_selectors = self.ready_selectors or self.card_selectors
                await self._wait_for_any_selector(page, wait_selectors)
                cards = await self.extract_cards_from_page(page)

                if not cards:
                    body_text = (
                        await page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                    )
                    if self._has_no_results_message(body_text):
                        logger.info("[%s] Sin resultados para '%s'.", self.portal_name, keyword)
                        continue
                    screenshot_path, html_path = await self._pw.capture_debug_evidence(
                        page,
                        portal=self.portal_name,
                    )
                    raise ScraperError(
                        f"[{self.portal_name}] La búsqueda cargó {search_url} pero extrajo 0 resultados "
                        "(sin mensaje de 'sin vacantes'; posible cambio de selectores o render dinámico).",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

                keyword_added = 0
                last_detail_error: ScraperError | None = None

                for card in cards:
                    if len(collected) >= request.max_per_portal:
                        break
                    job_url = card.get("url")
                    if job_url and job_url in seen_urls:
                        continue
                    if job_url:
                        seen_urls.add(job_url)

                    if job_url:
                        try:
                            await self._navigate_and_validate(page, job_url)
                            await self._wait_for_any_selector(page, self.detail_description_selectors)
                            job = await self.extract_detail_from_page(
                                page,
                                url=job_url,
                                fallback_card=card,
                            )
                            collected.append(job)
                            keyword_added += 1
                        except ScraperError as exc:
                            # Si ocurre bloqueo global (Cloudflare/CAPTCHA), propagar para registrar evidencia del portal
                            if exc.error_type in ("cloudflare", "captcha"):
                                raise
                            last_detail_error = exc
                            logger.warning(
                                "[%s] Error en detalle de %s (%s); intentando fallback con snippet.",
                                self.portal_name,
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
                    elif card.get("snippet"):
                        collected.append(
                            ScrapedJob(
                                portal=self.portal_name,
                                source_mode="scrape",
                                external_id=card.get("external_id"),
                                url=None,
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
                        f"[{self.portal_name}] Se detectaron {len(cards)} tarjetas en {search_url} "
                        "pero 0 vacantes válidas pudieron extraerse.",
                        portal=self.portal_name,
                        target_url=search_url,
                        error_type="selector_changed",
                        screenshot_path=screenshot_path,
                        html_path=html_path,
                    )

        return collected

    async def fetch_job_detail(self, url: str, *, headless: bool = True) -> ScrapedJob:
        """Extrae el detalle completo de una vacante directamente desde su URL."""
        async with self._pw.scraper_page(self.portal_name, headless=headless) as page:
            await self._navigate_and_validate(page, url, headless=headless)
            await self._wait_for_any_selector(page, self.detail_description_selectors)
            return await self.extract_detail_from_page(page, url=url)
