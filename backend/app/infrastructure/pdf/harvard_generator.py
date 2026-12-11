"""HarvardPDFGenerator: Jinja2 + fuentes Inter offline Base64 + Playwright + pypdf."""

from __future__ import annotations

from pathlib import Path
import re

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.paths import FONTS_DIR, TEMPLATES_DIR
from app.domain.models.cv import PersonalInfo
from app.domain.models.document import (
    ATSMode,
    AdaptedCVPayload,
    AdaptedCoverLetterPayload,
    DocumentLanguage,
    sanitize_cover_letter_text_fields,
    sanitize_cv_text_fields,
)
from app.domain.ports.pdf_generator import BasePDFGenerator, RenderedPDFResult
from app.infrastructure.pdf.font_loader import build_embedded_font_face_css
from app.infrastructure.pdf.metadata_writer import write_pdf_with_metadata
from app.infrastructure.playwright_manager import PlaywrightManager

LOCALIZED_LABELS: dict[DocumentLanguage, dict[str, str]] = {
    "es": {
        "summary": "PERFIL PROFESIONAL",
        "experience": "EXPERIENCIA PROFESIONAL",
        "skills": "HABILIDADES TÉCNICAS",
        "projects": "PROYECTOS DESTACADOS",
        "education": "EDUCACIÓN Y CERTIFICACIONES",
        "languages": "IDIOMAS",
        "certification_prefix": "Certificación",
        "verify_credential": "Ver credencial",
        "portfolio_link": "Portafolio",
    },
    "en": {
        "summary": "PROFESSIONAL SUMMARY",
        "experience": "PROFESSIONAL EXPERIENCE",
        "skills": "TECHNICAL SKILLS",
        "projects": "FEATURED PROJECTS",
        "education": "EDUCATION & CERTIFICATIONS",
        "languages": "LANGUAGES",
        "certification_prefix": "Certification",
        "verify_credential": "Verify credential",
        "portfolio_link": "Portfolio",
    },
}


_TRAILING_CERT_DATE_RE = re.compile(
    r"^(?P<title>.+?)\s*[—–-]\s*(?P<date>[^—–-]*\b(?:19|20)\d{2}\b[^—–-]*)$"
)


def format_certification_line(name: str, issuer: str) -> str:
    """Separa limpiamente nombre de certificación, emisor y fecha (sin duplicar guiones)."""
    clean_name = name.strip()
    clean_issuer = issuer.strip()
    match = _TRAILING_CERT_DATE_RE.match(clean_name)
    if match:
        title = match.group("title").strip()
        cert_date = match.group("date").strip()
        if clean_issuer and not title.lower().endswith(clean_issuer.lower()):
            return f"{title} — {clean_issuer} ({cert_date})"
        return f"{title} ({cert_date})"
    if clean_issuer and not clean_name.lower().endswith(clean_issuer.lower()):
        return f"{clean_name} — {clean_issuer}"
    return clean_name


class HarvardPDFGenerator(BasePDFGenerator):
    """Genera CVs y Cartas Harvard Moderno 100% ATS-friendly reinyectando personal_info localmente."""

    def __init__(
        self,
        playwright_manager: PlaywrightManager,
        *,
        templates_dir: Path = TEMPLATES_DIR,
        fonts_dir: Path = FONTS_DIR,
    ) -> None:
        self._pw = playwright_manager
        self._templates_dir = templates_dir
        self._fonts_dir = fonts_dir
        self._env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            autoescape=select_autoescape(["html", "xml"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._styles_css = (templates_dir / "styles_harvard.css").read_text(encoding="utf-8")

    def _restore_project_urls(
        self,
        payload: AdaptedCVPayload,
        personal_info: PersonalInfo,
    ) -> AdaptedCVPayload:
        """Restaura la URL real de portafolio solo si PIISanitizer la omitió hacia el LLM.

        Los proyectos sin enlace público (None o cadena vacía) conservan url="" intacto.
        """
        restored = payload.model_copy(deep=True)
        for proj in restored.featured_projects:
            raw_url = (proj.url or "").strip()
            if raw_url == "[PORTFOLIO_URL_OMITTED]":
                proj.url = personal_info.portfolio.strip()
            else:
                proj.url = raw_url
        return restored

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
        fonts_css = build_embedded_font_face_css(self._fonts_dir)
        restored_payload = sanitize_cv_text_fields(
            self._restore_project_urls(payload, personal_info)
        )
        labels = LOCALIZED_LABELS[restored_payload.language]

        doc_title = (
            f"CV - {personal_info.full_name} - {job_title} ({restored_payload.language.upper()})"
        )
        subject = (
            f"Currículum Vitae adaptado para {job_title} en {company}"
            if restored_payload.language == "es"
            else f"Tailored Resume for {job_title} at {company}"
        )

        formatted_certifications = [
            {
                "text": format_certification_line(cert.name, cert.issuer),
                "url": (cert.url or "").strip(),
            }
            for cert in restored_payload.certifications
            if cert.name.strip()
        ]

        template = self._env.get_template("cv_harvard.html")
        rendered_html = template.render(
            doc_title=doc_title,
            embedded_fonts_css=fonts_css,
            styles_css=self._styles_css,
            personal_info=personal_info,
            payload=restored_payload,
            formatted_certifications=formatted_certifications,
            labels=labels,
            ats_mode=ats_mode,
            ats_keywords=ats_keywords,
        )

        raw_pdf = await self._pw.render_html_to_pdf(rendered_html)
        size_bytes = write_pdf_with_metadata(
            pdf_bytes=raw_pdf,
            output_path=output_path,
            title=doc_title,
            author=personal_info.full_name,
            subject=subject,
            keywords=ats_keywords,
        )
        return RenderedPDFResult(
            file_path=output_path,
            file_name=output_path.name,
            file_size_bytes=size_bytes,
            keywords_injected=ats_keywords,
        )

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
        fonts_css = build_embedded_font_face_css(self._fonts_dir)
        clean_payload = sanitize_cover_letter_text_fields(
            payload,
            full_name=personal_info.full_name,
        )
        labels = LOCALIZED_LABELS[clean_payload.language]

        doc_title = (
            f"Carta de Presentación - {personal_info.full_name} - {job_title} (ES)"
            if clean_payload.language == "es"
            else f"Cover Letter - {personal_info.full_name} - {job_title} (EN)"
        )
        subject = (
            f"Carta de presentación para {job_title} en {company}"
            if clean_payload.language == "es"
            else f"Cover letter for {job_title} at {company}"
        )

        template = self._env.get_template("cover_letter_harvard.html")
        rendered_html = template.render(
            doc_title=doc_title,
            embedded_fonts_css=fonts_css,
            styles_css=self._styles_css,
            personal_info=personal_info,
            payload=clean_payload,
            labels=labels,
        )

        raw_pdf = await self._pw.render_html_to_pdf(rendered_html)
        size_bytes = write_pdf_with_metadata(
            pdf_bytes=raw_pdf,
            output_path=output_path,
            title=doc_title,
            author=personal_info.full_name,
            subject=subject,
            keywords=ats_keywords,
        )
        return RenderedPDFResult(
            file_path=output_path,
            file_name=output_path.name,
            file_size_bytes=size_bytes,
            keywords_injected=ats_keywords,
        )
