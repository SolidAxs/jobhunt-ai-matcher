"""Modelos Pydantic v2 para generación bilingüe de CV y Carta de Presentación."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Literal
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import LLMProviderType
from app.domain.models.cv import (
    CertificationItem,
    EducationItem,
    FeaturedProject,
    LanguageItem,
)

OutputLanguageMode = Literal["both", "es", "en"]
DocumentLanguage = Literal["es", "en"]
DocumentType = Literal["cv", "cover_letter"]
ATSMode = Literal["invisible_layer", "safe_natural"]


class AdaptedExperienceItem(BaseModel):
    company: str
    role: str
    period: str
    location: str
    highlights_html: list[str] = Field(
        description="Viñetas en texto plano limpio con verbos de acción (sin etiquetas HTML ni Markdown)."
    )


class AdaptedSkillCategory(BaseModel):
    label: str
    items: list[str]


class AdaptedCVPayload(BaseModel):
    language: DocumentLanguage
    target_role_subtitle: str
    professional_summary: str
    experiences: list[AdaptedExperienceItem]
    skill_categories: list[AdaptedSkillCategory]
    featured_projects: list[FeaturedProject] = Field(
        default_factory=list,
        description="Todos los proyectos con always_include=true más los más afines a la vacante (3 a 5 proyectos concisos de 1-2 líneas para mantener el CV en máximo 2 páginas, conservando siempre url no vacía).",
    )
    education: list[EducationItem]
    certifications: list[CertificationItem] = Field(default_factory=list)
    languages: list[LanguageItem]
    llm_suggested_confirmed_synonyms: list[str] = Field(default_factory=list)


class AdaptedCoverLetterPayload(BaseModel):
    language: DocumentLanguage
    target_role_subtitle: str
    date_display: str
    recipient_line: str
    salutation: str
    opening_paragraph: str
    body_paragraph: str
    closing_paragraph: str
    sign_off: str = Field(
        description="ÚNICAMENTE la fórmula de despedida terminada en coma (ej. 'Atentamente,' o 'Sincerely,'). NUNCA incluyas el nombre del candidato ni saltos de línea."
    )


_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_MD_UNDER_RE = re.compile(r"__(.+?)__", re.DOTALL)
_MD_BACKTICK_RE = re.compile(r"`([^`]*)`")
_LEADING_SEP_RE = re.compile(r"^\s*[|•·—–-]+\s*")
_TRAILING_SEP_RE = re.compile(r"\s*[|•·]+\s*$")


def strip_stray_separators(text: str) -> str:
    """Elimina separadores huérfanos al inicio o final (ej. '| 2012-2016' -> '2012-2016')."""
    cleaned = strip_html_and_markdown(text)
    cleaned = _LEADING_SEP_RE.sub("", cleaned)
    cleaned = _TRAILING_SEP_RE.sub("", cleaned)
    return cleaned.strip()


def strip_html_and_markdown(text: str) -> str:
    """Elimina deterministamente etiquetas HTML residuales y marcadores Markdown (**, __, `)."""
    if not text:
        return ""
    cleaned = _HTML_TAG_RE.sub("", text)
    cleaned = _MD_BOLD_RE.sub(r"\1", cleaned)
    cleaned = _MD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _MD_BACKTICK_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def sanitize_cv_text_fields(payload: AdaptedCVPayload) -> AdaptedCVPayload:
    """Limpia HTML y Markdown de todos los campos de texto del CV antes de renderizar Jinja2."""
    cleaned = payload.model_copy(deep=True)
    cleaned.target_role_subtitle = strip_html_and_markdown(cleaned.target_role_subtitle)
    cleaned.professional_summary = strip_html_and_markdown(cleaned.professional_summary)
    for exp in cleaned.experiences:
        exp.company = strip_stray_separators(exp.company)
        exp.role = strip_stray_separators(exp.role)
        exp.period = strip_stray_separators(exp.period)
        exp.location = strip_stray_separators(exp.location)
        exp.highlights_html = [
            item for item in (strip_html_and_markdown(h) for h in exp.highlights_html) if item
        ]
    for cat in cleaned.skill_categories:
        cat.label = strip_html_and_markdown(cat.label)
        cat.items = [
            item for item in (strip_html_and_markdown(i) for i in cat.items) if item
        ]
    for proj in cleaned.featured_projects:
        proj.name = strip_stray_separators(proj.name)
        proj.url = (proj.url or "").strip()
        proj.year = strip_stray_separators(proj.year)
        proj.description = strip_html_and_markdown(proj.description)
        proj.tech_stack = [
            item for item in (strip_html_and_markdown(t) for t in proj.tech_stack) if item
        ]
    for edu in cleaned.education:
        edu.degree = strip_stray_separators(edu.degree)
        edu.institution = strip_stray_separators(edu.institution)
        edu.status = strip_stray_separators(edu.status)
    for cert in cleaned.certifications:
        cert.name = strip_stray_separators(cert.name)
        cert.issuer = strip_stray_separators(cert.issuer)
        cert.url = (cert.url or "").strip()
    for lang_item in cleaned.languages:
        lang_item.language = strip_html_and_markdown(lang_item.language)
        lang_item.level = strip_html_and_markdown(lang_item.level)
    cleaned.llm_suggested_confirmed_synonyms = [
        item
        for item in (strip_html_and_markdown(s) for s in cleaned.llm_suggested_confirmed_synonyms)
        if item
    ]
    return cleaned


_ACCENT_MAP: dict[str, str] = {
    "a": "[aáàäâ]",
    "e": "[eéèëê]",
    "i": "[iíìïî]",
    "o": "[oóòöô]",
    "u": "[uúùüû]",
    "n": "[nñ]",
}
_PLACEHOLDER_NAME_RE = re.compile(
    r"\[(?:tu\s+nombre|nombre\s+del\s+candidato|your\s+name|candidate\s+name)\]",
    re.IGNORECASE,
)
_CLOSING_FORMULA_RE = (
    r"(?:atentamente|cordialmente|saludos(?:\s+cordiales)?|un\s+cordial\s+saludo|"
    r"sincerely|best\s+regards|kind\s+regards|warm\s+regards|regards|respectfully)"
)


def _accent_insensitive_token_pattern(token: str) -> str:
    decomposed = unicodedata.normalize("NFKD", token.strip())
    base = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return "".join(_ACCENT_MAP.get(ch, re.escape(ch)) for ch in base)


def _build_candidate_name_patterns(full_name: str | None) -> list[re.Pattern[str]]:
    if not full_name:
        return []
    tokens = [t for t in re.split(r"\s+", strip_html_and_markdown(full_name)) if t]
    if not tokens:
        return []

    variants: list[list[str]] = []
    if len(tokens) >= 3:
        variants.append(tokens)  # Nombre completo
        variants.append(tokens[:2])  # Primer nombre + primer apellido
        variants.append([tokens[0], tokens[-1]])  # Primer nombre + segundo apellido
        variants.append(tokens[1:])  # Apellidos
    else:
        variants.append(tokens)

    seen: set[tuple[str, ...]] = set()
    patterns: list[re.Pattern[str]] = []
    for variant in variants:
        key = tuple(t.lower() for t in variant)
        if key in seen:
            continue
        seen.add(key)
        joined = r"\s+".join(_accent_insensitive_token_pattern(t) for t in variant)
        patterns.append(re.compile(rf"(?<!\w){joined}(?!\w)", re.IGNORECASE))
    return patterns


def _clean_cover_letter_sign_off(
    sign_off: str,
    full_name: str | None,
    language: DocumentLanguage,
) -> str:
    """Elimina cualquier aparición del nombre del candidato en sign_off y normaliza la despedida."""
    default_sign_off = "Atentamente," if language == "es" else "Sincerely,"
    raw = strip_html_and_markdown(sign_off)
    if not raw:
        return default_sign_off

    name_patterns = _build_candidate_name_patterns(full_name)
    # También incluir el primer nombre solo si aparece tras coma/salto en sign_off (ej. "Atentamente, Alexis")
    first_token_pat: re.Pattern[str] | None = None
    if full_name:
        first_tokens = [t for t in re.split(r"\s+", strip_html_and_markdown(full_name)) if t]
        if first_tokens and len(first_tokens[0]) >= 3:
            first_token_pat = re.compile(
                rf"(?<!\w){_accent_insensitive_token_pattern(first_tokens[0])}(?!\w)",
                re.IGNORECASE,
            )

    kept_lines: list[str] = []
    for line in raw.splitlines():
        segment = _PLACEHOLDER_NAME_RE.sub("", line).strip()
        matched_name_in_line = False
        for pat in name_patterns:
            if pat.search(segment):
                matched_name_in_line = True
                segment = pat.sub("", segment)
        if first_token_pat is not None and first_token_pat.search(segment):
            matched_name_in_line = True
            segment = first_token_pat.sub("", segment)

        segment = re.sub(r"\s{2,}", " ", segment).strip(" \t,;:.—–-|")
        if segment:
            kept_lines.append(segment)
            # Una fórmula de cierre válida siempre es 1 sola línea; cualquier línea posterior es firma/título
            break
        if matched_name_in_line and kept_lines:
            break

    if not kept_lines:
        return default_sign_off

    formula = kept_lines[0].strip(" \t,;:.—–-|")
    if not formula:
        return default_sign_off
    return f"{formula},"


def _strip_trailing_signature_from_paragraph(
    paragraph: str,
    full_name: str | None,
) -> str:
    """Remueve el nombre del candidato (y despedida repetida) si el LLM lo coló al final del último párrafo."""
    cleaned = strip_html_and_markdown(paragraph)
    if not cleaned or not full_name:
        return cleaned

    name_patterns = _build_candidate_name_patterns(full_name)
    for pat in name_patterns:
        trailing_re = re.compile(
            rf"(?:[\n\r]+\s*(?:{_CLOSING_FORMULA_RE}[,.:—–-]?\s*)?|\s+(?:{_CLOSING_FORMULA_RE}[,.:—–-]?\s+)|[,;—–-]\s*)"
            rf"{pat.pattern}[.,\s]*$",
            re.IGNORECASE,
        )
        cleaned = trailing_re.sub("", cleaned).strip()
        bare_line_re = re.compile(rf"[\n\r]+\s*{pat.pattern}[.,\s]*$", re.IGNORECASE)
        cleaned = bare_line_re.sub("", cleaned).strip()
    return cleaned


def sanitize_cover_letter_text_fields(
    payload: AdaptedCoverLetterPayload,
    *,
    full_name: str | None = None,
) -> AdaptedCoverLetterPayload:
    """Limpia HTML, Markdown y firmas duplicadas de todos los campos de la carta de presentación."""
    cleaned = payload.model_copy(deep=True)
    cleaned.target_role_subtitle = strip_html_and_markdown(cleaned.target_role_subtitle)
    cleaned.date_display = strip_html_and_markdown(cleaned.date_display)
    cleaned.recipient_line = strip_html_and_markdown(cleaned.recipient_line)
    cleaned.salutation = strip_html_and_markdown(cleaned.salutation)
    cleaned.opening_paragraph = strip_html_and_markdown(cleaned.opening_paragraph)
    cleaned.body_paragraph = strip_html_and_markdown(cleaned.body_paragraph)
    cleaned.closing_paragraph = _strip_trailing_signature_from_paragraph(
        cleaned.closing_paragraph,
        full_name=full_name,
    )
    cleaned.sign_off = _clean_cover_letter_sign_off(
        cleaned.sign_off,
        full_name=full_name,
        language=cleaned.language,
    )
    return cleaned


def format_cover_letter_plain_text(
    payload: AdaptedCoverLetterPayload,
    full_name: str,
) -> str:
    """Formatea la carta de presentación en texto plano limpio (sin HTML, Markdown ni capa ATS)."""
    safe_payload = sanitize_cover_letter_text_fields(payload, full_name=full_name)

    blocks: list[str] = []
    if safe_payload.salutation:
        blocks.append(safe_payload.salutation)

    for paragraph in (
        safe_payload.opening_paragraph,
        safe_payload.body_paragraph,
        safe_payload.closing_paragraph,
    ):
        if paragraph:
            blocks.append(paragraph)

    closing_lines = [
        line
        for line in (safe_payload.sign_off, strip_html_and_markdown(full_name))
        if line
    ]
    if closing_lines:
        blocks.append("\n".join(closing_lines))

    return "\n\n".join(blocks)


class GenerateDocumentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output_language: OutputLanguageMode = "both"
    ats_mode: ATSMode = "invisible_layer"
    regenerate: bool = False
    llm_provider: LLMProviderType | None = None
    llm_model: str | None = None

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        return value

    @field_validator("llm_model", mode="before")
    @classmethod
    def _normalize_llm_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


class GeneratedDocumentInfo(BaseModel):
    id: str
    job_offer_id: str
    doc_type: DocumentType
    language: DocumentLanguage
    ats_mode: ATSMode
    llm_provider: LLMProviderType
    llm_model: str
    output_dir: str
    file_name: str
    file_path: str
    keywords_injected: list[str]
    plain_text: str | None = None
    file_size_bytes: int
    created_at: datetime


class GenerationBundleResponse(BaseModel):
    job_id: str
    output_dir: str
    documents: list[GeneratedDocumentInfo]
