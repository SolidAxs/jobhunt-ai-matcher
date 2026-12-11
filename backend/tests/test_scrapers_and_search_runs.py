"""Tests deterministas de Fase 3: 4 adaptadores, bloqueos/evidencias, deduplicación y API de search runs (0 red, 0 tokens)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.api.main import create_app
from app.core.config import Settings
from app.core.exceptions import LLMRateLimitError, ScraperError
from app.domain.models.job import PortalType, ScrapedJob
from app.domain.models.search import SearchRunRequest
from app.domain.ports.job_scraper import BaseJobScraper
from app.domain.services.pii_sanitizer import PIISanitizer
from app.infrastructure.database.repositories import ConfigRepository
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.playwright_manager import PlaywrightManager
from app.infrastructure.scrapers.computrabajo_scraper import ComputrabajoScraper
from app.infrastructure.scrapers.indeed_scraper import IndeedScraper
from app.infrastructure.scrapers.occ_scraper import OCCScraper
from app.infrastructure.scrapers.talenteca_scraper import TalentecaScraper
from tests.conftest import DeterministicMockLLMProvider


# ---------------------------------------------------------------------------
# Fixtures HTML locales para los 4 portales + bloqueos anti-bot
# ---------------------------------------------------------------------------

OCC_SEARCH_HTML = """
<!doctype html>
<html lang="es">
<body>
  <div id="jobcard-98765432">
    <h2><a href="/empleo/oferta/98765432-senior-dotnet-engineer?utm_source=occ_email&utm_medium=cpc&fbclid=xyz">Senior .NET Core Engineer</a></h2>
    <a href="/empleos/trabajo-en-fintech-azteca">Fintech Azteca</a>
    <p data-testid="job-location">Ciudad de México (Remoto)</p>
    <span data-testid="job-salary">$65,000 - $75,000 MXN</span>
    <time>Hace 2 días</time>
  </div>
  <div id="jobcard-11223344">
    <h2><a href="/empleo/oferta/11223344-backend-python?utm_campaign=boost">Backend Python Developer</a></h2>
    <span class="company-name">Datos MX</span>
  </div>
</body>
</html>
"""

OCC_DETAIL_HTML = """
<!doctype html>
<html lang="es">
<body>
  <h1 data-testid="job-detail-title">Senior .NET Core Engineer</h1>
  <span data-testid="company-name">Fintech Azteca</span>
  <span data-testid="job-location">Ciudad de México</span>
  <span data-testid="job-salary">$65,000 - $75,000 MXN</span>
  <time>Hace 2 días</time>
  <div data-testid="job-description">
    Buscamos Senior .NET Core Engineer con experiencia en C#, ASP.NET Core Web API, PostgreSQL, AWS SQS y Docker.
    Modalidad 100% remoto en todo México.
  </div>
</body>
</html>
"""

INDEED_SEARCH_HTML = """
<!doctype html>
<html lang="es">
<body>
  <div class="job_seen_beacon" data-jk="abc987indeed">
    <h2 class="jobTitle">
      <a class="jcs-JobTitle" data-jk="abc987indeed" href="/rc/clk?jk=abc987indeed&fccid=555&utm_source=indeed&tk=999">
        <span title="Full-Stack Software Engineer">Full-Stack Software Engineer</span>
      </a>
    </h2>
    <span data-testid="company-name">Cloud Retail MX</span>
    <div data-testid="text-location">Remoto en México</div>
    <div class="salary-snippet-container">$60,000 al mes</div>
    <span class="date">Publicado hace 3 días</span>
  </div>
  <article class="job-card">
    <h2><a href="/viewjob?jk=minimal456&utm_medium=organic">Integrations Engineer</a></h2>
    <span class="company-name">Nube Pagos</span>
  </article>
</body>
</html>
"""

INDEED_DETAIL_HTML = """
<!doctype html>
<html lang="es">
<body>
  <h1 class="jobsearch-JobInfoHeader-title">Full-Stack Software Engineer</h1>
  <div data-testid="inlineHeader-companyName">Cloud Retail MX</div>
  <div data-testid="inlineHeader-companyLocation">Remoto en México</div>
  <div id="jobDescriptionText">
    We are hiring a Full-Stack Software Engineer proficient in C#, .NET Core, React, TypeScript, and SQL Server.
    100% remote role across Mexico.
  </div>
</body>
</html>
"""

COMPUTRABAJO_SEARCH_HTML = """
<!doctype html>
<html lang="es">
<body>
  <article class="box_offer" data-id="A1B2C3D4E5F60718">
    <h2>
      <a class="js-o-link" href="/ofertas-de-trabajo/oferta-de-trabajo-de-desarrollador-net-senior-en-cdmx-A1B2C3D4E5F60718?utm_source=ct&ref=home#lc=ListOffers-Score">
        Desarrollador .NET Senior
      </a>
    </h2>
    <p class="fs16"><a class="fc_base" href="/empresas/soluciones-alfa">Soluciones Alfa</a><span class="mr10">Ciudad de México</span></p>
    <div class="fs13"><span class="mr10">$58,000 mensuales</span></div>
    <p class="fs13 fc_aux">Ayer</p>
  </article>
</body>
</html>
"""

COMPUTRABAJO_DETAIL_HTML = """
<!doctype html>
<html lang="es">
<body>
  <h1 class="fwB">Desarrollador .NET Senior</h1>
  <a class="dIB fs16">Soluciones Alfa</a>
  <div div-link="oferta">
    Desarrollo de microservicios en .NET Core, C#, SQL Server, RabbitMQ y React.
    Trabajo remoto (home office) en México con prestaciones superiores.
  </div>
</body>
</html>
"""

TALENTECA_SEARCH_HTML = """
<!doctype html>
<html lang="es">
<body>
  <article class="job-card">
    <h2>
      <a href="/empleo/ciudad-de-mexico/ingeniero-backend-python/67a1b2c3d4e5f6a7b8c9d0e1?utm_campaign=alerts&source=web">
        Ingeniero Backend Python / FastAPI
      </a>
    </h2>
    <span class="company-name">HealthTech México</span>
    <span class="job-location">Monterrey / Remoto</span>
    <span class="job-salary">$55,000 - $68,000 MXN</span>
    <time>Hace 1 día</time>
  </article>
</body>
</html>
"""

TALENTECA_DETAIL_JSONLD_ONLY_HTML = """
<!doctype html>
<html lang="es">
<head>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    "title": "Ingeniero Backend Python / FastAPI",
    "hiringOrganization": { "@type": "Organization", "name": "HealthTech México" },
    "jobLocation": {
      "@type": "Place",
      "address": { "addressLocality": "Ciudad de México", "addressCountry": "MX" }
    },
    "datePosted": "2026-12-08",
    "description": "<p>Buscamos Ingeniero Backend con experiencia en Python, FastAPI, PostgreSQL y Docker. Modalidad 100% remoto.</p>"
  }
  </script>
</head>
<body>
  <h1>Ingeniero Backend Python / FastAPI</h1>
</body>
</html>
"""

CLOUDFLARE_BLOCK_HTML = """
<!doctype html>
<html>
<head><title>Just a moment...</title></head>
<body>
  <h1>Checking your browser before accessing the site.</h1>
  <div class="cf-turnstile">Please verify you are human</div>
</body>
</html>
"""

CAPTCHA_BLOCK_HTML = """
<!doctype html>
<html>
<head><title>Verificación de seguridad</title></head>
<body>
  <h1>Verify you are human</h1>
  <div class="g-recaptcha">No soy un robot</div>
</body>
</html>
"""


class StubPortalScraper(BaseJobScraper):
    """Adaptador determinista para probar orquestación API y concurrencia sin acceso a red."""

    def __init__(
        self,
        portal_name: PortalType,
        *,
        jobs: list[ScrapedJob] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.portal_name = portal_name
        self._jobs = jobs or []
        self._error = error

    async def search(self, request: SearchRunRequest) -> list[ScrapedJob]:
        await asyncio.sleep(0.02)
        if self._error is not None:
            raise self._error
        return list(self._jobs[: request.max_per_portal])

    async def fetch_job_detail(self, url: str) -> ScrapedJob:
        if self._error is not None:
            raise self._error
        if self._jobs:
            return self._jobs[0]
        raise ScraperError(
            "No jobs configured",
            portal=self.portal_name,
            target_url=url,
            error_type="http_error",
        )


async def _poll_run_until_done(
    client: httpx.AsyncClient,
    run_id: str,
    *,
    timeout_s: float = 10.0,
) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout_s
    last_payload: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/api/v1/search/runs/{run_id}")
        assert resp.status_code == 200
        last_payload = resp.json()
        if last_payload["status"] in ("completed", "partial_error", "failed"):
            return last_payload
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timeout esperando cierre de search_run {run_id}; último estado: {last_payload}")


# ---------------------------------------------------------------------------
# 1. Parsing y normalización de URLs de los 4 adaptadores con fixtures locales
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_four_adapters_parse_html_and_normalize_urls(
    playwright_manager: PlaywrightManager,
) -> None:
    occ = OCCScraper(playwright_manager)
    indeed = IndeedScraper(playwright_manager)
    computrabajo = ComputrabajoScraper(playwright_manager)
    talenteca = TalentecaScraper(playwright_manager)

    async with playwright_manager.scraper_page("test_parse", headless=True) as page:
        # --- OCC ---
        await page.set_content(OCC_SEARCH_HTML)
        occ_cards = await occ.extract_cards_from_page(page)
        assert len(occ_cards) == 2
        assert occ_cards[0]["title"] == "Senior .NET Core Engineer"
        assert occ_cards[0]["company"] == "Fintech Azteca"
        assert occ_cards[0]["salary_raw"] == "$65,000 - $75,000 MXN"
        assert occ_cards[0]["location_raw"] == "Ciudad de México (Remoto)"
        assert occ_cards[0]["published_at_raw"] == "Hace 2 días"
        assert occ_cards[0]["external_id"] == "98765432"
        assert occ_cards[0]["url"] == "https://www.occ.com.mx/empleo/oferta/98765432-senior-dotnet-engineer"
        assert "utm_" not in occ_cards[0]["url"]
        # Campos opcionales ausentes en segunda tarjeta NO abortan la vacante
        assert occ_cards[1]["title"] == "Backend Python Developer"
        assert occ_cards[1]["salary_raw"] is None
        assert occ_cards[1]["location_raw"] is None
        assert occ_cards[1]["published_at_raw"] is None

        await page.set_content(OCC_DETAIL_HTML)
        occ_job = await occ.extract_detail_from_page(page, url=occ_cards[0]["url"], fallback_card=occ_cards[0])
        assert occ_job.portal == "occ"
        assert "ASP.NET Core Web API" in occ_job.description_full
        assert "100% remoto" in occ_job.description_full

        # --- Indeed México ---
        await page.set_content(INDEED_SEARCH_HTML)
        indeed_cards = await indeed.extract_cards_from_page(page)
        assert len(indeed_cards) == 1  # primer selector div.job_seen_beacon
        assert indeed_cards[0]["title"] == "Full-Stack Software Engineer"
        assert indeed_cards[0]["company"] == "Cloud Retail MX"
        assert indeed_cards[0]["external_id"] == "abc987indeed"
        assert indeed_cards[0]["url"] == "https://mx.indeed.com/viewjob?jk=abc987indeed"
        assert "utm_" not in indeed_cards[0]["url"]

        await page.set_content(INDEED_DETAIL_HTML)
        indeed_job = await indeed.extract_detail_from_page(
            page,
            url=indeed_cards[0]["url"],
            fallback_card=indeed_cards[0],
        )
        assert indeed_job.portal == "indeed"
        assert "100% remote role" in indeed_job.description_full
        assert indeed_job.salary_raw == "$60,000 al mes"

        # --- Computrabajo México ---
        await page.set_content(COMPUTRABAJO_SEARCH_HTML)
        ct_cards = await computrabajo.extract_cards_from_page(page)
        assert len(ct_cards) == 1
        assert ct_cards[0]["title"] == "Desarrollador .NET Senior"
        assert ct_cards[0]["company"] == "Soluciones Alfa"
        assert ct_cards[0]["external_id"] == "A1B2C3D4E5F60718"
        assert ct_cards[0]["url"] == (
            "https://mx.computrabajo.com/ofertas-de-trabajo/"
            "oferta-de-trabajo-de-desarrollador-net-senior-en-cdmx-A1B2C3D4E5F60718"
        )
        assert "utm_" not in ct_cards[0]["url"]
        assert "#" not in ct_cards[0]["url"]

        await page.set_content(COMPUTRABAJO_DETAIL_HTML)
        ct_job = await computrabajo.extract_detail_from_page(
            page,
            url=ct_cards[0]["url"],
            fallback_card=ct_cards[0],
        )
        assert ct_job.portal == "computrabajo"
        assert "RabbitMQ" in ct_job.description_full
        assert ct_job.salary_raw == "$58,000 mensuales"

        # --- Talenteca (incluyendo fallback JSON-LD cuando falta contenedor de descripción) ---
        await page.set_content(TALENTECA_SEARCH_HTML)
        tal_cards = await talenteca.extract_cards_from_page(page)
        assert len(tal_cards) == 1
        assert tal_cards[0]["title"] == "Ingeniero Backend Python / FastAPI"
        assert tal_cards[0]["company"] == "HealthTech México"
        assert tal_cards[0]["external_id"] == "67a1b2c3d4e5f6a7b8c9d0e1"
        assert tal_cards[0]["url"] == (
            "https://www.talenteca.com/empleo/ciudad-de-mexico/"
            "ingeniero-backend-python/67a1b2c3d4e5f6a7b8c9d0e1"
        )
        assert "utm_" not in tal_cards[0]["url"]

        await page.set_content(TALENTECA_DETAIL_JSONLD_ONLY_HTML)
        tal_job = await talenteca.extract_detail_from_page(
            page,
            url=tal_cards[0]["url"],
            fallback_card=tal_cards[0],
        )
        assert tal_job.portal == "talenteca"
        assert "FastAPI, PostgreSQL y Docker" in tal_job.description_full
        assert tal_job.published_at_raw == "2026-12-08"


# ---------------------------------------------------------------------------
# 2. Carril aislado scraper_browser vs pdf_browser + anti-detección + evidencias
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scraper_lane_isolation_stealth_and_block_evidence_capture(
    tmp_path: Path,
) -> None:
    debug_dir = tmp_path / "debug_artifacts"
    pw = PlaywrightManager(
        max_pdf_concurrency=2,
        max_concurrent_portals=2,
        nav_timeout_ms=10000,
        selector_timeout_ms=2000,
        jitter_range=(0.0, 0.0),
        debug_dir=debug_dir,
        browser_profiles_dir=tmp_path / "profiles_lane",
        prefer_real_chrome=False,
    )
    await pw.start()
    try:
        # Renderizar PDF en pdf_browser y abrir scraper_page en scraper_browser
        pdf_bytes = await pw.render_html_to_pdf("<html><body><h1>PDF Lane OK</h1></body></html>")
        assert pdf_bytes.startswith(b"%PDF")

        async with pw.scraper_page("occ", headless=True) as page:
            # Verificar aislamiento real de navegadores
            assert pw._pdf_browser is not None
            assert True in pw._scraper_browsers
            assert pw._scraper_browsers[True] is not pw._pdf_browser

            # Verificar anti-detección en navegador real
            await page.set_content("<html><body><p>Stealth check</p></body></html>")
            stealth = await page.evaluate(
                """() => ({
                    webdriver: navigator.webdriver,
                    ua: navigator.userAgent,
                    languages: navigator.languages,
                    width: window.innerWidth,
                    height: window.innerHeight
                })"""
            )
            assert stealth["webdriver"] is None
            assert "Windows NT 10.0" in stealth["ua"]
            assert "Chrome/" in stealth["ua"]
            assert "es-MX" in stealth["languages"]
            assert 1366 <= stealth["width"] <= 1920
            assert 768 <= stealth["height"] <= 1080

        # Probar detección de Cloudflare sobre archivo HTML local (file://, sin red)
        cf_file = tmp_path / "cloudflare_block.html"
        cf_file.write_text(CLOUDFLARE_BLOCK_HTML, encoding="utf-8")
        occ = OCCScraper(pw)

        with pytest.raises(ScraperError) as cf_exc_info:
            await occ.fetch_job_detail(cf_file.as_uri(), headless=True)

        cf_err = cf_exc_info.value
        assert cf_err.error_type == "cloudflare"
        assert cf_err.portal == "occ"
        assert cf_err.screenshot_path is not None
        assert cf_err.html_path is not None
        assert Path(cf_err.screenshot_path).exists()
        assert Path(cf_err.html_path).exists()

        # Probar detección de CAPTCHA sobre archivo HTML local
        cap_file = tmp_path / "captcha_block.html"
        cap_file.write_text(CAPTCHA_BLOCK_HTML, encoding="utf-8")
        indeed = IndeedScraper(pw)

        with pytest.raises(ScraperError) as cap_exc_info:
            await indeed.fetch_job_detail(cap_file.as_uri(), headless=True)

        cap_err = cap_exc_info.value
        assert cap_err.error_type == "captcha"
        assert cap_err.portal == "indeed"
        assert cap_err.screenshot_path is not None and Path(cap_err.screenshot_path).exists()
        assert cap_err.html_path is not None and Path(cap_err.html_path).exists()
    finally:
        await pw.stop()


# ---------------------------------------------------------------------------
# 3. Deduplicación sin sobrescribir tracking_status, user_notes ni documentos
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deduplication_preserves_tracking_notes_and_documents(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)
    llm_router.register_provider(
        "gemini",
        DeterministicMockLLMProvider(provider_name="gemini", default_model="gemini-2.5-flash", cv_config=cv),
    )

    # Scraper que devuelve 2 duplicados del mismo empleo: uno por URL con utm_* y otro por dedup_hash (empresa+título)
    occ_stub = StubPortalScraper(
        "occ",
        jobs=[
            ScrapedJob(
                portal="occ",
                url="https://www.occ.com.mx/empleo/oferta/555111?utm_source=newsletter",
                title="Senior Full-Stack Engineer",
                company="Nube Finanzas MX",
                description_full="Descripción corta inicial remoto C# .NET Core.",
            ),
            ScrapedJob(
                portal="occ",
                url=None,
                title="  senior   full-stack engineer  ",
                company="nube finanzas mx",
                description_full=(
                    "Descripción mucho más detallada para Senior Full-Stack Engineer en Nube Finanzas MX "
                    "con C#, .NET Core, Python, React, TypeScript, PostgreSQL, AWS SQS y Docker. "
                    "Modalidad 100% remoto para México."
                ),
            ),
        ],
    )

    app = create_app(
        settings=temp_settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        scraper_registry={"occ": occ_stub},
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Crear vacante inicial y marcar tracking_status='postulado', user_notes y generar PDF
            resp_manual = await client.post(
                "/api/v1/jobs/manual",
                json={
                    "mode": "text",
                    "url": "https://www.occ.com.mx/empleo/oferta/555111",
                    "title": "Senior Full-Stack Engineer",
                    "company": "Nube Finanzas MX",
                    "raw_text": (
                        "Buscamos Senior Full-Stack Engineer con C#, .NET Core, React, PostgreSQL. "
                        "Esquema 100% remoto."
                    ),
                },
            )
            assert resp_manual.status_code == 201
            job_id = resp_manual.json()["id"]

            resp_patch = await client.patch(
                f"/api/v1/jobs/{job_id}/status",
                json={"tracking_status": "postulado", "user_notes": "Entrevista técnica jueves 11am"},
            )
            assert resp_patch.status_code == 200

            resp_gen = await client.post(
                f"/api/v1/jobs/{job_id}/generate",
                json={"output_language": "es", "ats_mode": "safe_natural"},
            )
            assert resp_gen.status_code == 200
            initial_docs = resp_gen.json()["documents"]
            assert len(initial_docs) == 2

            # 2. Disparar búsqueda que encuentra los duplicados
            resp_run = await client.post(
                "/api/v1/search/runs",
                json={
                    "keywords": [".NET"],
                    "portals": ["occ"],
                    "language_filter": "both",
                    "modalities": ["remoto"],
                    "min_match_score": 70,
                },
            )
            assert resp_run.status_code == 202
            run_id = resp_run.json()["run_id"]
            run_detail = await _poll_run_until_done(client, run_id)

            assert run_detail["status"] == "completed"
            assert run_detail["total_found"] == 2
            assert run_detail["total_new"] == 0

            # 3. Verificar que tracking_status, user_notes y documentos siguen intactos y la descripción se enriqueció
            resp_detail = await client.get(f"/api/v1/jobs/{job_id}")
            assert resp_detail.status_code == 200
            detail = resp_detail.json()
            assert detail["tracking_status"] == "postulado"
            assert detail["user_notes"] == "Entrevista técnica jueves 11am"
            assert len(detail["documents"]) == 2
            assert "mucho más detallada" in detail["description_full"]


# ---------------------------------------------------------------------------
# 4. Flujo completo API: completed + filtros + fallback 429 + PIISanitizer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_runs_api_completed_with_filters_and_429_fallback(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)

    # Gemini falla con 429 -> debe conmutar automáticamente a Groq según LLM_FALLBACK_ORDER
    failing_gemini = DeterministicMockLLMProvider(
        provider_name="gemini",
        default_model="gemini-2.5-flash",
        cv_config=cv,
        fail_with=LLMRateLimitError("429 Quota exceeded"),
    )
    working_groq = DeterministicMockLLMProvider(
        provider_name="groq",
        default_model="openai/gpt-oss-120b",
        cv_config=cv,
    )
    llm_router.register_provider("gemini", failing_gemini)
    llm_router.register_provider("groq", working_groq)

    occ_stub = StubPortalScraper(
        "occ",
        jobs=[
            ScrapedJob(
                portal="occ",
                url="https://www.occ.com.mx/empleo/oferta/1001",
                title="Senior Backend .NET Engineer",
                company="Pagos Digitales MX",
                location_raw="CDMX",
                description_full=(
                    "Buscamos ingeniero senior con C#, .NET Core, PostgreSQL y AWS SQS. "
                    "Modalidad 100% remoto en todo México."
                ),
            ),
            ScrapedJob(
                portal="occ",
                url="https://www.occ.com.mx/empleo/oferta/1002",
                title="Backend Engineer Presencial",
                company="Corporativo Presencial SA",
                location_raw="CDMX",
                description_full=(
                    "Buscamos desarrollador .NET Core y SQL Server. "
                    "Esquema 100% presencial en oficinas de Santa Fe, no remoto."
                ),
            ),
        ],
    )
    indeed_stub = StubPortalScraper(
        "indeed",
        jobs=[
            ScrapedJob(
                portal="indeed",
                url="https://mx.indeed.com/viewjob?jk=engonly999",
                title="Senior Software Engineer (English Only)",
                company="Global Remote Corp",
                location_raw="Remote Mexico",
                description_full=(
                    "We are looking for a Senior Software Engineer with strong experience in C#, .NET Core, "
                    "React, TypeScript and Docker. This is a 100% remote position with global engineering teams."
                ),
            ),
        ],
    )

    app = create_app(
        settings=temp_settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        scraper_registry={"occ": occ_stub, "indeed": indeed_stub},
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp_post = await client.post(
                "/api/v1/search/runs",
                json={
                    "keywords": [".NET", "Backend"],
                    "portals": ["occ", "indeed"],
                    "language_filter": "es",
                    "modalities": ["remoto"],
                    "min_match_score": 70,
                    "max_per_portal": 10,
                    "headless": True,
                },
            )
            assert resp_post.status_code == 202
            accepted = resp_post.json()
            assert accepted["status"] == "queued"
            run_id = accepted["run_id"]

            # Consulta inmediata (garantiza que hubo commit previo al background task)
            resp_immediate = await client.get(f"/api/v1/search/runs/{run_id}")
            assert resp_immediate.status_code == 200

            final_run = await _poll_run_until_done(client, run_id)
            assert final_run["status"] == "completed"
            assert final_run["finished_at"] is not None
            assert final_run["total_found"] == 3
            assert final_run["total_new"] == 3
            # Solo 1 vacante cumple simultáneamente: score>=70, idioma 'es' y modalidad 'remoto'
            assert final_run["total_matched"] == 1
            assert final_run["portal_status"]["occ"]["status"] == "completed"
            assert final_run["portal_status"]["indeed"]["status"] == "completed"
            assert final_run["debug_artifacts"] == []

            # Verificar historial GET /api/v1/search/runs?limit=20
            resp_list = await client.get("/api/v1/search/runs?limit=20")
            assert resp_list.status_code == 200
            assert resp_list.json()["total"] == 1
            assert resp_list.json()["items"][0]["id"] == run_id

            # Verificar que las vacantes quedaron evaluadas por groq (tras fallback 429) y sin fuga de PII
            resp_jobs = await client.get(f"/api/v1/jobs?search_run_id={run_id}")
            assert resp_jobs.status_code == 200
            jobs_list = resp_jobs.json()["items"]
            assert len(jobs_list) == 3
            for item in jobs_list:
                assert item["match"]["llm_provider"] == "groq"

            assert len(working_groq.recorded_calls) == 3
            for call in working_groq.recorded_calls:
                combined_prompt = call["system_prompt"] + "\n" + call["user_prompt"]
                assert PIISanitizer.find_pii_leaks(combined_prompt, cv) == []


# ---------------------------------------------------------------------------
# 5. Flujo API partial_error (1 portal bloqueado + evidencia en DB y disco, otro OK)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_runs_api_partial_error_saves_debug_artifact(
    temp_settings: Settings,
    tmp_path: Path,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)
    llm_router.register_provider(
        "gemini",
        DeterministicMockLLMProvider(provider_name="gemini", default_model="gemini-2.5-flash", cv_config=cv),
    )

    debug_dir = tmp_path / "debug_partial"
    pw = PlaywrightManager(
        nav_timeout_ms=10000,
        selector_timeout_ms=2000,
        jitter_range=(0.0, 0.0),
        debug_dir=debug_dir,
        browser_profiles_dir=tmp_path / "profiles_partial",
        prefer_real_chrome=False,
    )
    await pw.start()

    try:
        # Crear página local de bloqueo Cloudflare y un adaptador Indeed real apuntando a file://
        cf_file = tmp_path / "indeed_cf_block.html"
        cf_file.write_text(CLOUDFLARE_BLOCK_HTML, encoding="utf-8")

        class LocalBlockedIndeedScraper(IndeedScraper):
            def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
                return cf_file.as_uri()

        occ_ok_stub = StubPortalScraper(
            "occ",
            jobs=[
                ScrapedJob(
                    portal="occ",
                    url="https://www.occ.com.mx/empleo/oferta/777777",
                    title="Senior Full-Stack .NET / React",
                    company="Fintech Remota MX",
                    description_full=(
                        "Posición 100% remoto con C#, .NET Core, React, TypeScript, SQL Server y Docker."
                    ),
                )
            ],
        )

        app = create_app(
            settings=temp_settings,
            llm_router=llm_router,
            outputs_root=tmp_path / "outputs",
            debug_dir=debug_dir,
            playwright_manager=pw,
            scraper_registry={
                "occ": occ_ok_stub,
                "indeed": LocalBlockedIndeedScraper(pw),
            },
            start_playwright_on_startup=False,
        )

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                resp_post = await client.post(
                    "/api/v1/search/runs",
                    json={
                        "keywords": [".NET"],
                        "portals": ["occ", "indeed"],
                        "language_filter": "both",
                        "modalities": ["remoto"],
                        "min_match_score": 70,
                        "headless": True,
                    },
                )
                assert resp_post.status_code == 202
                run_id = resp_post.json()["run_id"]

                final_run = await _poll_run_until_done(client, run_id)
                assert final_run["status"] == "partial_error"
                assert final_run["total_found"] == 1
                assert final_run["total_new"] == 1
                assert final_run["total_matched"] == 1
                assert final_run["portal_status"]["occ"]["status"] == "completed"
                assert final_run["portal_status"]["indeed"]["status"] == "error"
                assert final_run["portal_status"]["indeed"]["error_type"] == "cloudflare"

                # Evidencia reflejada en GET /api/v1/search/runs/{run_id}
                assert len(final_run["debug_artifacts"]) == 1
                artifact = final_run["debug_artifacts"][0]
                assert artifact["portal"] == "indeed"
                assert artifact["error_type"] == "cloudflare"
                assert artifact["screenshot_path"] is not None
                assert artifact["html_path"] is not None
                assert Path(artifact["screenshot_path"]).exists()
                assert Path(artifact["html_path"]).exists()

                # Evidencia consultable en GET /api/v1/debug/artifacts?search_run_id=...
                resp_dbg = await client.get(f"/api/v1/debug/artifacts?search_run_id={run_id}")
                assert resp_dbg.status_code == 200
                dbg_payload = resp_dbg.json()
                assert dbg_payload["total"] == 1
                assert dbg_payload["items"][0]["id"] == artifact["id"]
    finally:
        await pw.stop()


# ---------------------------------------------------------------------------
# 6. Flujo API failed cuando todos los portales fallan
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_runs_api_failed_when_all_portals_fail(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    cv, _, _ = ConfigRepository().load_cv()
    llm_router = LLMRouter(temp_settings)
    llm_router.register_provider(
        "gemini",
        DeterministicMockLLMProvider(provider_name="gemini", default_model="gemini-2.5-flash", cv_config=cv),
    )

    failing_ct = StubPortalScraper(
        "computrabajo",
        error=ScraperError(
            "Timeout navegando",
            portal="computrabajo",
            target_url="https://mx.computrabajo.com/trabajo-de-dotnet",
            error_type="timeout",
        ),
    )
    failing_tal = StubPortalScraper(
        "talenteca",
        error=ScraperError(
            "Selectores cambiaron",
            portal="talenteca",
            target_url="https://www.talenteca.com/busqueda-de-empleo?q=dotnet",
            error_type="selector_changed",
        ),
    )

    app = create_app(
        settings=temp_settings,
        llm_router=llm_router,
        outputs_root=tmp_path / "outputs",
        debug_dir=tmp_path / "debug",
        playwright_manager=playwright_manager,
        scraper_registry={"computrabajo": failing_ct, "talenteca": failing_tal},
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp_post = await client.post(
                "/api/v1/search/runs",
                json={
                    "keywords": [".NET"],
                    "portals": ["computrabajo", "talenteca"],
                    "language_filter": "both",
                    "modalities": ["remoto"],
                    "min_match_score": 70,
                },
            )
            assert resp_post.status_code == 202
            run_id = resp_post.json()["run_id"]

            final_run = await _poll_run_until_done(client, run_id)
            assert final_run["status"] == "failed"
            assert len(final_run["debug_artifacts"]) == 2
            error_types = {a["error_type"] for a in final_run["debug_artifacts"]}
            assert error_types == {"timeout", "selector_changed"}


# ---------------------------------------------------------------------------
# 7. OCC URL real (tipo-home-office-remoto), clases ofuscadas y 0 resultados -> evidencia
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_occ_url_format_obfuscated_dom_and_zero_results_debug_artifact(
    tmp_path: Path,
) -> None:
    debug_dir = tmp_path / "debug_occ_zero"
    pw = PlaywrightManager(
        nav_timeout_ms=10000,
        selector_timeout_ms=1500,
        jitter_range=(0.0, 0.0),
        debug_dir=debug_dir,
    )
    await pw.start()
    try:
        occ = OCCScraper(pw)

        # 1. Construcción de URL real de OCC según modalities
        req_remote = SearchRunRequest(
            keywords=["net"],
            portals=["occ"],
            modalities=["remoto"],
        )
        assert (
            occ.build_search_url("net", req_remote)
            == "https://www.occ.com.mx/empleos/de-net/tipo-home-office-remoto"
        )
        assert (
            occ.build_search_url(".NET", req_remote)
            == "https://www.occ.com.mx/empleos/de-net/tipo-home-office-remoto"
        )

        req_multi = SearchRunRequest(
            keywords=["net"],
            portals=["occ"],
            modalities=["remoto", "hibrido"],
        )
        assert occ.build_search_url("net", req_multi) == "https://www.occ.com.mx/empleos/de-net/"

        # 2. Extracción resiliente con clases CSS ofuscadas (solo enlaces a[href*="/empleo/oferta/"])
        obfuscated_occ_html = """
        <!doctype html>
        <html lang="es">
        <body>
          <div class="css-9x8a7b">
            <div class="sc-1a2b3c">
              <a href="/empleo/oferta/20489999-desarrollador-net-remoto?utm_source=search" class="sc-link"></a>
              <h2 class="sc-title">Desarrollador .NET Core Remoto</h2>
              <a href="/empleos/trabajo-en-tech-mx" class="sc-comp">Tech MX</a>
            </div>
            <div class="sc-1a2b3c">
              <a href="/empleo/oferta/20488888-ingeniero-csharp" class="sc-link">Ingeniero C# Backend</a>
            </div>
          </div>
        </body>
        </html>
        """
        async with pw.scraper_page("occ", headless=True) as page:
            await page.set_content(obfuscated_occ_html)
            cards = await occ.extract_cards_from_page(page)
            assert len(cards) == 2
            assert cards[0]["title"] == "Desarrollador .NET Core Remoto"
            assert cards[0]["company"] == "Tech MX"
            assert cards[0]["url"] == "https://www.occ.com.mx/empleo/oferta/20489999-desarrollador-net-remoto"
            assert cards[1]["title"] == "Ingeniero C# Backend"
            assert cards[1]["company"] == "Confidencial"
            assert cards[1]["salary_raw"] is None

        # 3. Tarjetas reales de OCC (<li data-vacancy-card data-id="..."> sin enlace <a> interno)
        real_occ_cards_html = """
        <!doctype html>
        <html lang="es">
        <body>
          <p>150 empleos de net encontrados</p>
          <ul>
            <li class="vacancy-card" id="jobcard-21456246" data-vacancy-card="" data-id="21456246">
              <div class="vacancy-card__body" role="button">
                <p class="vacancy-card__company-text">CONSULTORIA EN INTERNET ERGO SUM</p>
                <h2 class="vacancy-card__title">Senior Software Engineer (.NET / C# / SQL Server)</h2>
                <p class="vacancy-card__salary">$ 70,000 - $ 75,000 Mensual</p>
                <p class="vacancy-card__location"><span>México</span><span>Hace 3 días</span></p>
              </div>
            </li>
          </ul>
          <div id="jobcard-detail"><a href="/">Inicio</a></div>
        </body>
        </html>
        """
        async with pw.scraper_page("occ", headless=True) as page:
            await page.set_content(real_occ_cards_html)
            real_cards = await occ.extract_cards_from_page(page)
            assert len(real_cards) == 1
            assert real_cards[0]["external_id"] == "21456246"
            assert real_cards[0]["title"] == "Senior Software Engineer (.NET / C# / SQL Server)"
            assert real_cards[0]["company"] == "CONSULTORIA EN INTERNET ERGO SUM"
            assert real_cards[0]["salary_raw"] == "$ 70,000 - $ 75,000 Mensual"
            assert real_cards[0]["url"] == "https://www.occ.com.mx/empleo/oferta/21456246"

        # Verificar que "150 empleos" NO activa el falso positivo de "0 empleos"
        assert occ._has_no_results_message("150 empleos de net encontrados") is False
        assert occ._has_no_results_message("0 empleos encontrados") is True

        # 4. Página que carga con 0 resultados (incluso con contenedor vacío) sin mensaje de "sin vacantes"
        #    debe guardar .png y .html en storage/debug y lanzar ScraperError(selector_changed)
        empty_dom_file = tmp_path / "occ_empty_wrapper.html"
        empty_dom_file.write_text(
            """<!doctype html><html><body><div id="jobcard-skeleton"></div><p>250 empleos disponibles</p></body></html>""",
            encoding="utf-8",
        )

        class LocalEmptyOCCScraper(OCCScraper):
            def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
                return empty_dom_file.as_uri()

        empty_occ = LocalEmptyOCCScraper(pw)
        with pytest.raises(ScraperError) as exc_info:
            await empty_occ.search(req_remote)

        err = exc_info.value
        assert err.error_type == "selector_changed"
        assert err.portal == "occ"
        assert err.screenshot_path is not None and Path(err.screenshot_path).exists()
        assert err.html_path is not None and Path(err.html_path).exists()
    finally:
        await pw.stop()


# ---------------------------------------------------------------------------
# 8. Talenteca (/empleos + j_id canónico + panel dividido) e Indeed (panel dividido)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_talenteca_jid_canonical_url_and_indeed_split_pane(
    tmp_path: Path,
) -> None:
    pw = PlaywrightManager(
        nav_timeout_ms=10000,
        selector_timeout_ms=2500,
        jitter_range=(0.0, 0.0),
        debug_dir=tmp_path / "debug_split",
        browser_profiles_dir=tmp_path / "profiles_split",
        prefer_real_chrome=False,
    )
    await pw.start()
    try:
        tal = TalentecaScraper(pw)
        req_tal = SearchRunRequest(
            keywords=["net"],
            portals=["talenteca"],
            modalities=["remoto"],
            max_per_portal=2,
            headless=True,
        )
        assert tal.build_search_url("net", req_tal) == "https://www.talenteca.com/empleos?q=net"

        # Normalización canónica j_id: distintas búsquedas (q=net vs q=dotnet) y utm_* -> misma URL canónica
        canonical = "https://www.talenteca.com/empleos?j_id=6af760718e000068002e94a8"
        assert (
            tal.normalize_job_url(
                "https://www.talenteca.com/empleos?j_id=6af760718e000068002e94a8&q=net&utm_source=email"
            )
            == canonical
        )
        assert (
            tal.normalize_job_url(
                "https://www.talenteca.com/postular?j_id=6af760718e000068002e94a8&q=dotnet"
            )
            == canonical
        )
        assert (
            tal.normalize_job_url(
                "https://www.talenteca.com/anuncio?j_id=6af760718e000068002e94a8&source=talenteca&r=xyz"
            )
            == canonical
        )

        # Fixture local interactivo del panel dividido de Talenteca
        tal_split_html = """
        <!doctype html>
        <html lang="es">
        <head><meta charset="utf-8" /></head>
        <body>
          <div id="left-col">
            <div class="card-wrap">
              <div class="card-inner">
                <img alt="Logotipo de la empresa NAPS México" />
                <div class="s t">NAPS México</div>
                <div class="tk-tamarin-save-jobad-favorite-action"></div>
                <h2 onclick="selectJob('6af760718e000068002e94a8', 'Full-Stack Engineer (.NET)', 'Buscamos Full-Stack Engineer con .NET Core, C#, React y AWS. 100% remoto.')">
                  <div class="s t">Full-Stack Engineer (.NET)</div>
                </h2>
                <div class="s t">Remoto (Home Office)</div>
                <div class="s t">0</div>
                <div class="s t">hace 1 semana</div>
              </div>
            </div>
            <div class="card-wrap">
              <div class="card-inner">
                <div class="s t">PROHIRING</div>
                <div class="tk-tamarin-save-jobad-favorite-action"></div>
                <h2 onclick="selectJob('6aeb7c3d3100005500586a73', 'Full Stack Developer C# / .NET', 'Desarrollador Full Stack C# .NET Core, SQL Server y TypeScript. Modalidad remota.')">
                  <div class="s t">Full Stack Developer C# / .NET</div>
                </h2>
                <div class="s t">Remoto (Home Office)</div>
                <div class="s t">30,000 a 33,000</div>
                <div class="s t">hace 2 días</div>
              </div>
            </div>
          </div>
          <div id="right-pane">
            <h1 id="pane-title">Full-Stack Engineer (.NET)</h1>
            <div class="job-ad-description" id="pane-desc">
              Buscamos Full-Stack Engineer con .NET Core, C#, React y AWS. 100% remoto.
            </div>
            <a id="job-ad-main-apply-button" href="https://www.talenteca.com/postular?j_id=6af760718e000068002e94a8&q=net">Me interesa</a>
          </div>
          <script>
            function selectJob(jid, title, desc) {
              document.getElementById('pane-title').innerText = title;
              document.getElementById('pane-desc').innerText = desc;
              document.getElementById('job-ad-main-apply-button').setAttribute(
                'href',
                'https://www.talenteca.com/postular?j_id=' + jid + '&q=net'
              );
            }
          </script>
        </body>
        </html>
        """
        tal_file = tmp_path / "talenteca_split.html"
        tal_file.write_text(tal_split_html, encoding="utf-8")

        class LocalTalentecaSplitScraper(TalentecaScraper):
            def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
                return tal_file.as_uri()

        tal_jobs = await LocalTalentecaSplitScraper(pw).search(req_tal)
        assert len(tal_jobs) == 2
        assert tal_jobs[0].external_id == "6af760718e000068002e94a8"
        assert tal_jobs[0].url == "https://www.talenteca.com/empleos?j_id=6af760718e000068002e94a8"
        assert tal_jobs[0].company == "NAPS México"
        assert tal_jobs[0].salary_raw is None
        assert tal_jobs[1].external_id == "6aeb7c3d3100005500586a73"
        assert tal_jobs[1].url == "https://www.talenteca.com/empleos?j_id=6aeb7c3d3100005500586a73"
        assert tal_jobs[1].company == "PROHIRING"
        assert tal_jobs[1].salary_raw == "30,000 a 33,000"
        assert "SQL Server y TypeScript" in tal_jobs[1].description_full

        # Fixture local interactivo del panel dividido de Indeed (sin navegar a /viewjob)
        indeed_split_html = """
        <!doctype html>
        <html lang="es">
        <head><meta charset="utf-8" /></head>
        <body>
          <div id="left-results">
            <div class="job_seen_beacon" data-jk="jk111aaa">
              <h2 class="jobTitle">
                <a class="jcs-JobTitle" data-jk="jk111aaa" href="#jk111aaa"
                   onclick="event.preventDefault(); showPane('jk111aaa', 'Desarrollador .NET', 'Empresa Alfa', 'Buscamos Desarrollador .NET Core con C#, SQL Server y Docker. Home Office 100% remoto en México.')">
                  <span title="Desarrollador .NET">Desarrollador .NET</span>
                </a>
              </h2>
              <span data-testid="company-name">Empresa Alfa</span>
              <div data-testid="text-location">Home Office en CDMX</div>
              <div class="salary-snippet-container">$55,000 al mes</div>
            </div>
            <div class="job_seen_beacon" data-jk="jk222bbb">
              <h2 class="jobTitle">
                <a class="jcs-JobTitle" data-jk="jk222bbb" href="#jk222bbb"
                   onclick="event.preventDefault(); showPane('jk222bbb', 'Senior .NET & React Engineer', 'Empresa Beta', 'We are looking for a Senior .NET & React Engineer with PostgreSQL and AWS SQS. 100% remote in Mexico.')">
                  <span title="Senior .NET & React Engineer">Senior .NET & React Engineer</span>
                </a>
              </h2>
              <span data-testid="company-name">Empresa Beta</span>
              <div data-testid="text-location">Remoto en México</div>
            </div>
          </div>
          <div id="jobsearch-ViewjobPaneWrapper">
            <div data-testid="desktop-job-header"><h2 id="rp-title">Desarrollador .NET</h2></div>
            <div data-testid="viewjob-job-content" id="rp-desc">
              Buscamos Desarrollador .NET Core con C#, SQL Server y Docker. Home Office 100% remoto en México.
            </div>
          </div>
          <script>
            function showPane(jk, title, company, desc) {
              document.getElementById('rp-title').innerText = title;
              document.getElementById('rp-desc').innerText = desc;
            }
          </script>
        </body>
        </html>
        """
        indeed_file = tmp_path / "indeed_split.html"
        indeed_file.write_text(indeed_split_html, encoding="utf-8")

        class LocalIndeedSplitScraper(IndeedScraper):
            def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
                return indeed_file.as_uri()

        req_indeed = SearchRunRequest(
            keywords=["net"],
            portals=["indeed"],
            modalities=["remoto"],
            max_per_portal=2,
            headless=True,
        )
        indeed_jobs = await LocalIndeedSplitScraper(pw).search(req_indeed)
        assert len(indeed_jobs) == 2
        assert indeed_jobs[0].external_id == "jk111aaa"
        assert indeed_jobs[0].company == "Empresa Alfa"
        assert indeed_jobs[0].salary_raw == "$55,000 al mes"
        assert indeed_jobs[0].url == "https://mx.indeed.com/viewjob?jk=jk111aaa"
        assert "SQL Server y Docker" in indeed_jobs[0].description_full
        assert indeed_jobs[1].external_id == "jk222bbb"
        assert indeed_jobs[1].company == "Empresa Beta"
        assert indeed_jobs[1].salary_raw is None
        assert indeed_jobs[1].url == "https://mx.indeed.com/viewjob?jk=jk222bbb"
        assert "PostgreSQL and AWS SQS" in indeed_jobs[1].description_full
    finally:
        await pw.stop()


# ---------------------------------------------------------------------------
# 9. Vista previa segura de capturas en GET /api/v1/debug/artifacts/{id}/screenshot
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_debug_artifact_screenshot_endpoint_security_and_404(
    temp_settings: Settings,
    tmp_path: Path,
    playwright_manager: PlaywrightManager,
) -> None:
    from app.infrastructure.database.search_repository import DebugArtifactRepository

    debug_dir = tmp_path / "debug_safe"
    debug_dir.mkdir(parents=True, exist_ok=True)

    # PNG mínimo válido dentro de debug_dir
    valid_png = debug_dir / "indeed_20261210.png"
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    valid_png.write_bytes(png_bytes)

    # Archivo fuera de debug_dir (simula path traversal)
    outside_png = tmp_path / "outside_secret.png"
    outside_png.write_bytes(png_bytes)

    app = create_app(
        settings=temp_settings,
        outputs_root=tmp_path / "outputs",
        debug_dir=debug_dir,
        playwright_manager=playwright_manager,
        start_playwright_on_startup=False,
    )

    async with app.router.lifespan_context(app):
        async with app.state.db_manager.session_factory() as session:
            repo = DebugArtifactRepository(session)
            art_ok = await repo.create_artifact(
                search_run_id=None,
                portal="indeed",
                target_url="https://mx.indeed.com/jobs?q=net",
                error_type="cloudflare",
                error_message="Bloqueo Cloudflare",
                screenshot_path=str(valid_png),
            )
            art_outside = await repo.create_artifact(
                search_run_id=None,
                portal="occ",
                target_url="https://www.occ.com.mx/empleos",
                error_type="timeout",
                error_message="Ruta fuera de debug_dir",
                screenshot_path=str(outside_png),
            )
            art_missing = await repo.create_artifact(
                search_run_id=None,
                portal="talenteca",
                target_url="https://www.talenteca.com/empleos",
                error_type="selector_changed",
                error_message="Archivo borrado",
                screenshot_path=str(debug_dir / "does_not_exist.png"),
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Captura válida dentro de debug_dir -> 200 image/png
            resp_ok = await client.get(f"/api/v1/debug/artifacts/{art_ok.id}/screenshot")
            assert resp_ok.status_code == 200
            assert resp_ok.headers["content-type"] == "image/png"
            assert resp_ok.content == png_bytes

            # 2. Ruta fuera de debug_dir -> 404
            resp_outside = await client.get(f"/api/v1/debug/artifacts/{art_outside.id}/screenshot")
            assert resp_outside.status_code == 404

            # 3. Archivo inexistente en disco -> 404
            resp_missing = await client.get(f"/api/v1/debug/artifacts/{art_missing.id}/screenshot")
            assert resp_missing.status_code == 404

            # 4. ID inexistente -> 404
            resp_unknown = await client.get("/api/v1/debug/artifacts/nonexistent-id/screenshot")
            assert resp_unknown.status_code == 404


# ---------------------------------------------------------------------------
# 10. Perfil persistente y espera cooperativa Cloudflare en Indeed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_indeed_persistent_profile_and_cloudflare_cooperative_wait(
    tmp_path: Path,
) -> None:
    debug_dir = tmp_path / "debug_cf_wait"
    profiles_dir = tmp_path / "browser_profiles"
    pw = PlaywrightManager(
        nav_timeout_ms=10000,
        selector_timeout_ms=2000,
        jitter_range=(0.0, 0.0),
        debug_dir=debug_dir,
        browser_profiles_dir=profiles_dir,
        prefer_real_chrome=False,
    )
    await pw.start()
    try:
        # 1. Página que simula cf-turnstile -> pantalla en blanco intermedia (150ms) -> contenido real (350ms)
        #    Verifica que NO salga prematuramente cuando desaparece cf-turnstile hasta que aparezca #jobDescriptionText
        cf_auto_resolve_html = """
        <!doctype html>
        <html lang="es">
        <head><title>Just a moment...</title></head>
        <body>
          <div id="gate" class="cf-turnstile">Please verify you are human</div>
          <script>
            setTimeout(() => {
              document.title = 'Cargando...';
              document.body.innerHTML = '<div></div>';
            }, 150);
            setTimeout(() => {
              document.title = 'Vacante Indeed';
              document.body.innerHTML = `
                <h1 class="jobsearch-JobInfoHeader-title">Senior .NET Engineer</h1>
                <div data-testid="inlineHeader-companyName">Tech Remoto MX</div>
                <div id="jobDescriptionText">
                  Buscamos Senior .NET Engineer con C#, ASP.NET Core y PostgreSQL. 100% remoto.
                </div>
              `;
            }, 350);
          </script>
        </body>
        </html>
        """
        resolve_file = tmp_path / "indeed_cf_resolve.html"
        resolve_file.write_text(cf_auto_resolve_html, encoding="utf-8")

        indeed_coop = IndeedScraper(
            pw,
            cf_wait_timeout_s=4.0,
            cf_poll_interval_s=0.1,
            cf_stabilize_delay_s=0.1,
        )
        # Usar headless=True para no abrir ventana en CI, probando _navigate_and_validate(..., headless=False)
        async with pw.scraper_page("indeed", headless=True, persistent_profile=True) as page:
            await indeed_coop._navigate_and_validate(page, resolve_file.as_uri(), headless=False)
            job = await indeed_coop.extract_detail_from_page(page, url=resolve_file.as_uri())

        assert (profiles_dir / "indeed").is_dir()
        assert indeed_coop._cf_encountered_in_run is True
        assert job.title == "Senior .NET Engineer"
        assert job.company == "Tech Remoto MX"
        assert "ASP.NET Core" in job.description_full

        # 2. Página Cloudflare que NO se resuelve dentro del timeout -> guarda evidencia y aborta keywords restantes
        cf_stuck_file = tmp_path / "indeed_cf_stuck.html"
        cf_stuck_file.write_text(CLOUDFLARE_BLOCK_HTML, encoding="utf-8")

        visited_keywords: list[str] = []

        class LocalMultiKeywordBlockedIndeed(IndeedScraper):
            def build_search_url(self, keyword: str, request: SearchRunRequest) -> str:
                visited_keywords.append(keyword)
                return cf_stuck_file.as_uri()

        indeed_multi = LocalMultiKeywordBlockedIndeed(
            pw,
            cf_wait_timeout_s=0.3,
            cf_poll_interval_s=0.1,
            cf_stabilize_delay_s=0.05,
        )
        req_multi_kw = SearchRunRequest(
            keywords=[".NET", "Python", "Backend"],
            portals=["indeed"],
            modalities=["remoto"],
            headless=True,
        )
        with pytest.raises(ScraperError) as exc_info:
            await indeed_multi.search(req_multi_kw)

        err = exc_info.value
        assert err.error_type == "cloudflare"
        assert err.screenshot_path is not None and Path(err.screenshot_path).exists()
        assert err.html_path is not None and Path(err.html_path).exists()
        # Abortó inmediatamente en la primera keyword sin saltar a 'Python' ni 'Backend'
        assert visited_keywords == [".NET"]
    finally:
        await pw.stop()
