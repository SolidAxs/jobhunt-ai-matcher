"""CVCompletenessGuard: guardrail determinista para evitar sobre-filtrado del LLM en CVs."""

from __future__ import annotations

import logging
import re
import unicodedata

from app.domain.models.cv import BaseCVConfig, CertificationItem, FeaturedProject
from app.domain.models.document import (
    AdaptedCVPayload,
    AdaptedExperienceItem,
    AdaptedSkillCategory,
    DocumentLanguage,
    strip_html_and_markdown,
)
from app.domain.services.skill_sanitizer import sanitize_and_deduplicate_skills
from app.domain.services.veracity_guard import VeracityGuard

logger = logging.getLogger(__name__)

_SPANISH_TO_ENGLISH_MONTHS: tuple[tuple[str, str], ...] = (
    ("Septiembre", "September"),
    ("Noviembre", "November"),
    ("Diciembre", "December"),
    ("Febrero", "February"),
    ("Octubre", "October"),
    ("Agosto", "August"),
    ("Enero", "January"),
    ("Marzo", "March"),
    ("Abril", "April"),
    ("Junio", "June"),
    ("Julio", "July"),
    ("Mayo", "May"),
    ("Presente", "Present"),
)

_LEGAL_SUFFIX_RE = re.compile(r"\b(?:s\.?\s*a\.?\s*de\s*c\.?\s*v\.?|s\.?\s*de\s*r\.?\s*l\.?|inc|llc|ltd)\b", re.IGNORECASE)

_CLOUD_LABEL_RE = re.compile(r"\b(?:cloud|devops|infraestructura|infrastructure|aws|azure)\b", re.IGNORECASE)
_CLOUD_ITEM_HINTS = ("azure", "aws", "docker", "ci/cd", "git", "sqs", "entra id", "cloudwatch")

_AI_LABEL_RE = re.compile(r"\b(?:ai|ia|ai-augmented|agentic|inteligencia\s+artificial|llm)\b", re.IGNORECASE)
_AI_ITEM_HINTS = (
    "ai-augmented",
    "context engineering",
    "spec-driven",
    "prompt engineering",
    "cursor",
    "claude code",
    "github copilot",
    "codex",
    "antigravity",
    "evals",
)

_CANONICAL_AI_SKILLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AI-Augmented Coding", ("ai-augmented coding", "ai pair programming")),
    ("Context Engineering", ("context engineering",)),
    ("Spec-Driven Development", ("spec-driven development", "agentic workflows")),
    ("Prompt Engineering", ("prompt engineering",)),
    ("Automated Testing & Verification", ("automated testing",)),
    ("Cursor", ("cursor",)),
    ("Claude Code", ("claude code",)),
    ("GitHub Copilot", ("github copilot",)),
    ("OpenAI Codex CLI", ("openai codex cli", "codex cli")),
    ("Google Antigravity", ("google antigravity", "antigravity")),
)


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", " ", ascii_only.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _strip_parenthetical(text: str) -> str:
    return re.sub(r"\([^)]*\)", "", text or "").strip()


def _companies_match(base_company: str, generated_company: str) -> bool:
    base_full = _normalize_text(base_company)
    gen_full = _normalize_text(generated_company)
    if not base_full or not gen_full:
        return False

    base_short = _normalize_text(_LEGAL_SUFFIX_RE.sub("", _strip_parenthetical(base_company)))
    gen_short = _normalize_text(_LEGAL_SUFFIX_RE.sub("", _strip_parenthetical(generated_company)))

    if base_full == gen_full or (base_short and base_short == gen_short):
        return True
    if base_short and len(base_short) >= 4 and (base_short in gen_full or gen_short in base_full):
        return True
    if gen_short and len(gen_short) >= 4 and gen_short in base_full:
        return True
    return False


def _projects_match(base_name: str, generated_name: str) -> bool:
    base_full = _normalize_text(base_name)
    gen_full = _normalize_text(generated_name)
    if not base_full or not gen_full:
        return False
    if base_full == gen_full:
        return True

    base_prefix = _normalize_text(re.split(r"[—–-]", base_name, maxsplit=1)[0])
    gen_prefix = _normalize_text(re.split(r"[—–-]", generated_name, maxsplit=1)[0])
    if base_prefix and gen_prefix and (
        base_prefix == gen_prefix
        or (len(base_prefix) >= 5 and base_prefix in gen_full)
        or (len(gen_prefix) >= 5 and gen_prefix in base_full)
    ):
        return True
    return False


def _localize_period(period: str, language: DocumentLanguage) -> str:
    if language != "en":
        return period
    localized = period
    for es_word, en_word in _SPANISH_TO_ENGLISH_MONTHS:
        localized = re.sub(rf"\b{es_word}\b", en_word, localized, flags=re.IGNORECASE)
    return localized


def _localize_location(location: str, language: DocumentLanguage) -> str:
    if language != "en":
        return location
    localized = re.sub(r"\bRemoto\b", "Remote", location, flags=re.IGNORECASE)
    localized = re.sub(r"\bM[eé]xico\b", "Mexico", localized, flags=re.IGNORECASE)
    return localized


_CERT_CODE_RE = re.compile(r"\b[a-z]{2,4}[- ]?\d{3,4}\b", re.IGNORECASE)


def _certifications_match(base_cert: CertificationItem, gen_cert: CertificationItem) -> bool:
    base_norm = _normalize_text(base_cert.name)
    gen_norm = _normalize_text(gen_cert.name)
    if not base_norm or not gen_norm:
        return False
    if base_norm == gen_norm:
        return True
    base_prefix = _normalize_text(re.split(r"[—–-]", base_cert.name, maxsplit=1)[0])
    gen_prefix = _normalize_text(re.split(r"[—–-]", gen_cert.name, maxsplit=1)[0])
    if base_prefix and gen_prefix and (
        base_prefix == gen_prefix
        or (len(base_prefix) >= 6 and base_prefix in gen_norm)
        or (len(gen_prefix) >= 6 and gen_prefix in base_norm)
    ):
        return True
    base_codes = {_normalize_text(c) for c in _CERT_CODE_RE.findall(base_cert.name)}
    gen_codes = {_normalize_text(c) for c in _CERT_CODE_RE.findall(gen_cert.name)}
    return bool(base_codes and gen_codes and base_codes & gen_codes)


def _trim_project_description(text: str, max_chars: int = 240) -> str:
    cleaned = strip_html_and_markdown(text)
    if len(cleaned) <= max_chars:
        return cleaned
    # Cortar en fin de oración si existe dentro del límite razonable
    snippet = cleaned[:max_chars]
    last_dot = snippet.rfind(".")
    if last_dot >= int(max_chars * 0.55):
        return snippet[: last_dot + 1].strip()
    return snippet.rsplit(" ", 1)[0].rstrip(",;:") + "."


def _extract_cloud_pillars(cv: BaseCVConfig, veracity_guard: VeracityGuard | None) -> list[str]:
    confirmed_blob = "\n".join(cv.extract_confirmed_skills()).lower()
    raw_cloud: list[str] = []

    def _add_if_confirmed(term: str, probe: str | None = None) -> None:
        check = (probe or term).lower()
        if check in confirmed_blob and all(term.lower() != existing.lower() for existing in raw_cloud):
            raw_cloud.append(term)

    _add_if_confirmed("Microsoft Azure", "azure")
    _add_if_confirmed("Azure Functions")
    _add_if_confirmed("Microsoft Entra ID", "entra id")
    _add_if_confirmed("AWS")
    _add_if_confirmed("AWS SQS", "sqs")
    _add_if_confirmed("Docker")
    _add_if_confirmed("Git")
    _add_if_confirmed("CI/CD")

    for skill in cv.skills.cloud_and_devops:
        if all(skill.name.lower() != existing.lower() for existing in raw_cloud):
            raw_cloud.append(skill.name)

    if veracity_guard is not None:
        raw_cloud = veracity_guard.filter_keywords(raw_cloud)
    return raw_cloud


def _extract_ai_pillars(cv: BaseCVConfig, veracity_guard: VeracityGuard | None) -> list[str]:
    confirmed_blob = "\n".join(cv.extract_confirmed_skills()).lower()
    ai_items: list[str] = []
    for label, probes in _CANONICAL_AI_SKILLS:
        if any(probe in confirmed_blob for probe in probes):
            ai_items.append(label)

    if veracity_guard is not None:
        ai_items = veracity_guard.filter_keywords(ai_items)
    return ai_items


class CVCompletenessGuard:
    """Asegura deterministamente que el LLM no borre empleos, pilares Cloud/IA ni URLs de proyectos."""

    @classmethod
    def enforce(
        cls,
        payload: AdaptedCVPayload,
        cv: BaseCVConfig,
        *,
        job_description: str = "",
        veracity_guard: VeracityGuard | None = None,
    ) -> AdaptedCVPayload:
        updated = payload.model_copy(deep=True)
        updated.experiences = cls._ensure_all_experiences(
            updated.experiences,
            cv,
            language=updated.language,
            veracity_guard=veracity_guard,
        )
        updated.skill_categories = sanitize_and_deduplicate_skills(
            updated.skill_categories,
            cv,
            language=updated.language,
        )
        updated.skill_categories = cls._ensure_essential_skill_categories(
            updated.skill_categories,
            cv,
            language=updated.language,
            veracity_guard=veracity_guard,
        )
        updated.skill_categories = sanitize_and_deduplicate_skills(
            updated.skill_categories,
            cv,
            language=updated.language,
        )
        updated.featured_projects = cls._ensure_featured_projects(
            updated.featured_projects,
            cv,
            job_description=job_description,
            language=updated.language,
            veracity_guard=veracity_guard,
        )
        updated.certifications = cls._ensure_certifications(
            updated.certifications,
            cv,
            language=updated.language,
        )
        return updated

    @staticmethod
    def _ensure_all_experiences(
        generated_experiences: list[AdaptedExperienceItem],
        cv: BaseCVConfig,
        *,
        language: DocumentLanguage,
        veracity_guard: VeracityGuard | None,
    ) -> list[AdaptedExperienceItem]:
        used_indices: set[int] = set()
        ordered_result: list[AdaptedExperienceItem] = []

        for base_exp in cv.experience:
            matched_idx: int | None = None
            for idx, gen_exp in enumerate(generated_experiences):
                if idx in used_indices:
                    continue
                if _companies_match(base_exp.company, gen_exp.company):
                    matched_idx = idx
                    break

            if matched_idx is not None:
                used_indices.add(matched_idx)
                gen_exp = generated_experiences[matched_idx].model_copy(deep=True)
                if not gen_exp.company.strip():
                    gen_exp.company = base_exp.company
                if not gen_exp.role.strip():
                    gen_exp.role = base_exp.role
                if not gen_exp.period.strip():
                    gen_exp.period = _localize_period(base_exp.period, language)
                if not gen_exp.location.strip():
                    gen_exp.location = _localize_location(base_exp.location, language)
                if not gen_exp.highlights_html:
                    gen_exp.highlights_html = [
                        strip_html_and_markdown(h) for h in base_exp.highlights if h.strip()
                    ]
                ordered_result.append(gen_exp)
            else:
                logger.warning(
                    "CVCompletenessGuard: LLM omitió empresa '%s'; re-inyectando desde base_cv.yaml.",
                    base_exp.company,
                )
                highlights = [strip_html_and_markdown(h) for h in base_exp.highlights if h.strip()]
                if veracity_guard is not None:
                    highlights = [
                        h for h in highlights if not veracity_guard.find_violations(h, allow_honest_bridges=False)
                    ]
                ordered_result.append(
                    AdaptedExperienceItem(
                        company=base_exp.company,
                        role=base_exp.role,
                        period=_localize_period(base_exp.period, language),
                        location=_localize_location(base_exp.location, language),
                        highlights_html=highlights,
                    )
                )

        return ordered_result

    @staticmethod
    def _ensure_essential_skill_categories(
        categories: list[AdaptedSkillCategory],
        cv: BaseCVConfig,
        *,
        language: DocumentLanguage,
        veracity_guard: VeracityGuard | None,
    ) -> list[AdaptedSkillCategory]:
        result = [cat.model_copy(deep=True) for cat in categories]

        def _all_items_lower() -> set[str]:
            return {item.strip().lower() for cat in result for item in cat.items if item.strip()}

        def _item_already_present(term: str, existing_lower: set[str]) -> bool:
            low = term.lower()
            if low in existing_lower:
                return True
            # Evitar duplicar "Microsoft Azure" si ya existe "Azure" o viceversa dentro de los items
            for existing in existing_lower:
                if low == "microsoft azure" and existing.startswith("azure") and "functions" not in existing and "sql" not in existing:
                    return True
                if low == "aws sqs" and "sqs" in existing:
                    return True
                if low in existing or (len(existing) >= 4 and existing in low):
                    return True
            return False

        # 1. Garantizar pilar Cloud & DevOps
        cloud_pillars = _extract_cloud_pillars(cv, veracity_guard)
        if cloud_pillars:
            cloud_cat_idx: int | None = None
            for idx, cat in enumerate(result):
                cloud_hits = sum(
                    1 for item in cat.items if any(hint in item.lower() for hint in _CLOUD_ITEM_HINTS)
                )
                if _CLOUD_LABEL_RE.search(cat.label) or cloud_hits >= 3:
                    cloud_cat_idx = idx
                    break

            if cloud_cat_idx is None:
                logger.warning("CVCompletenessGuard: LLM omitió categoría Cloud & DevOps; restaurando desde base_cv.yaml.")
                result.append(AdaptedSkillCategory(label="Cloud & DevOps", items=cloud_pillars))
            else:
                existing_lower = _all_items_lower()
                core_cloud_must_keep = [
                    p
                    for p in cloud_pillars
                    if p.lower() in {"microsoft azure", "azure functions", "aws", "aws sqs", "docker", "git", "ci/cd"}
                ]
                for pillar in core_cloud_must_keep:
                    if not _item_already_present(pillar, existing_lower):
                        result[cloud_cat_idx].items.append(pillar)
                        existing_lower.add(pillar.lower())

        # 2. Garantizar pilar AI-Augmented Engineering & Herramientas
        ai_pillars = _extract_ai_pillars(cv, veracity_guard)
        if ai_pillars:
            ai_cat_idx: int | None = None
            for idx, cat in enumerate(result):
                ai_hits = sum(
                    1 for item in cat.items if any(hint in item.lower() for hint in _AI_ITEM_HINTS)
                )
                if _AI_LABEL_RE.search(cat.label) or ai_hits >= 2:
                    ai_cat_idx = idx
                    break

            if ai_cat_idx is None:
                logger.warning(
                    "CVCompletenessGuard: LLM omitió categoría AI-Augmented Engineering; restaurando desde base_cv.yaml."
                )
                ai_label = (
                    "AI-Augmented Engineering & Herramientas"
                    if language == "es"
                    else "AI-Augmented Engineering & Tools"
                )
                result.append(AdaptedSkillCategory(label=ai_label, items=ai_pillars))
            elif len(result[ai_cat_idx].items) < 4:
                existing_lower = _all_items_lower()
                for pillar in ai_pillars:
                    if not _item_already_present(pillar, existing_lower):
                        result[ai_cat_idx].items.append(pillar)
                        existing_lower.add(pillar.lower())

        return result

    @staticmethod
    def _ensure_featured_projects(
        generated_projects: list[FeaturedProject],
        cv: BaseCVConfig,
        *,
        job_description: str,
        language: DocumentLanguage,
        veracity_guard: VeracityGuard | None,
    ) -> list[FeaturedProject]:
        if not cv.featured_projects:
            return generated_projects

        matched_base_indices: set[int] = set()
        # Almacena tuplas (base_idx | None, project) para poder insertar always_include en orden limpio
        entries: list[tuple[int | None, FeaturedProject]] = []

        for gen_proj in generated_projects:
            proj = gen_proj.model_copy(deep=True)
            matched_base: tuple[int, FeaturedProject] | None = None
            for base_idx, base_proj in enumerate(cv.featured_projects):
                if _projects_match(base_proj.name, proj.name):
                    matched_base = (base_idx, base_proj)
                    break

            if matched_base is not None:
                base_idx, base_proj = matched_base
                if base_idx in matched_base_indices:
                    continue
                matched_base_indices.add(base_idx)
                base_url = (base_proj.url or "").strip()
                # Preservar siempre la URL real no vacía de base_cv.yaml; nunca inventar URL si base es vacía
                proj.url = base_url if base_url else ""
                proj.always_include = base_proj.always_include
                if not proj.year.strip():
                    proj.year = _localize_period(base_proj.year, language)
                if not proj.description.strip():
                    proj.description = _trim_project_description(base_proj.description)
                if not proj.tech_stack:
                    proj.tech_stack = list(base_proj.tech_stack)
                entries.append((base_idx, proj))
            else:
                entries.append((None, proj))

        # 1. Re-inyectar obligatoriamente todo proyecto con always_include=True omitido por el LLM
        for base_idx, base_proj in enumerate(cv.featured_projects):
            if not base_proj.always_include or base_idx in matched_base_indices:
                continue
            logger.warning(
                "CVCompletenessGuard: LLM omitió proyecto obligatorio (always_include=True) '%s'; re-inyectando desde base_cv.yaml.",
                base_proj.name,
            )
            matched_base_indices.add(base_idx)
            tech_stack = list(base_proj.tech_stack)
            if veracity_guard is not None:
                tech_stack = veracity_guard.filter_keywords(tech_stack)
            reinjected = FeaturedProject(
                name=base_proj.name,
                url=(base_proj.url or "").strip(),
                year=_localize_period(base_proj.year, language),
                always_include=True,
                description=_trim_project_description(base_proj.description, max_chars=230),
                tech_stack=tech_stack,
            )
            # Insertar inmediatamente después del último always_include con índice menor (o al inicio)
            insert_pos = 0
            for pos, (existing_idx, existing_proj) in enumerate(entries):
                if existing_proj.always_include and existing_idx is not None and existing_idx < base_idx:
                    insert_pos = pos + 1
            entries.insert(insert_pos, (base_idx, reinjected))

        cleaned_projects = [proj for _, proj in entries]

        # 2. Garantizar al menos 3 proyectos cuando base_cv.yaml tiene >= 3
        target_min = min(3, len(cv.featured_projects))
        if len(cleaned_projects) < target_min:
            job_lower = job_description.lower()
            remaining: list[tuple[int, int, FeaturedProject]] = []
            for base_idx, base_proj in enumerate(cv.featured_projects):
                if base_idx in matched_base_indices:
                    continue
                overlap = sum(
                    1
                    for tech in base_proj.tech_stack
                    if tech.strip() and tech.strip().lower() in job_lower
                )
                remaining.append((-overlap, base_idx, base_proj))

            remaining.sort(key=lambda item: (item[0], item[1]))
            for _neg_overlap, _idx, base_proj in remaining:
                if len(cleaned_projects) >= target_min:
                    break
                desc = _trim_project_description(base_proj.description)
                tech_stack = list(base_proj.tech_stack)
                if veracity_guard is not None:
                    tech_stack = veracity_guard.filter_keywords(tech_stack)
                cleaned_projects.append(
                    FeaturedProject(
                        name=base_proj.name,
                        url=(base_proj.url or "").strip(),
                        year=_localize_period(base_proj.year, language),
                        always_include=base_proj.always_include,
                        description=desc,
                        tech_stack=tech_stack,
                    )
                )

        # 3. Tope de 4-5 proyectos sin expulsar jamás un proyecto con always_include=True
        always_count = sum(1 for p in cleaned_projects if p.always_include)
        max_projects = min(5, max(4, always_count + 2))
        if len(cleaned_projects) <= max_projects:
            return cleaned_projects

        kept_mandatory = [p for p in cleaned_projects if p.always_include]
        kept_optional = [p for p in cleaned_projects if not p.always_include]
        remaining_slots = max(0, max_projects - len(kept_mandatory))
        allowed_optional_ids = {id(p) for p in kept_optional[:remaining_slots]}
        return [p for p in cleaned_projects if p.always_include or id(p) in allowed_optional_ids]

    @staticmethod
    def _ensure_certifications(
        generated_certs: list[CertificationItem],
        cv: BaseCVConfig,
        *,
        language: DocumentLanguage,
    ) -> list[CertificationItem]:
        if not cv.certifications:
            return generated_certs

        used_indices: set[int] = set()
        result: list[CertificationItem] = []

        for base_cert in cv.certifications:
            matched_idx: int | None = None
            for idx, gen_cert in enumerate(generated_certs):
                if idx in used_indices:
                    continue
                if _certifications_match(base_cert, gen_cert):
                    matched_idx = idx
                    break

            base_url = (base_cert.url or "").strip()
            if matched_idx is not None:
                used_indices.add(matched_idx)
                cert = generated_certs[matched_idx].model_copy(deep=True)
                if not cert.issuer.strip():
                    cert.issuer = base_cert.issuer
                if base_url:
                    cert.url = base_url
                result.append(cert)
            else:
                result.append(
                    CertificationItem(
                        name=_localize_period(base_cert.name, language),
                        issuer=base_cert.issuer,
                        url=base_url,
                    )
                )

        return result
