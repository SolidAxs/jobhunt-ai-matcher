"""VeracityGuard: aplica de forma estricta hard_constraints de config/base_cv.yaml."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from app.domain.models.cv import HardConstraints
from app.domain.models.document import AdaptedCVPayload, AdaptedCoverLetterPayload


@dataclass(frozen=True)
class ForbiddenRule:
    label: str
    pattern: re.Pattern[str]
    bridge_key: str | None = None


_BRIDGE_CONTEXT_RE = re.compile(
    r"\b(transferible|transferable|puente|bridge|equivalente|equivalent|comparable|"
    r"similar|aws\s+sqs|rabbitmq|azure\s+functions|standalone\s+components|"
    r"feature[-\s]?based|pruebas\s+unitarias|unit\s+testing|no\s+cuento\s+con|"
    r"aunque|while\s+my\s+production|my\s+hands[-\s]?on\s+production)\b",
    re.IGNORECASE,
)

# Sanitizador estricto: conserva únicamente <strong> y </strong>
_STRONG_OPEN_PLACEHOLDER = "___STRONG_OPEN___"
_STRONG_CLOSE_PLACEHOLDER = "___STRONG_CLOSE___"
_ALLOWED_STRONG_OPEN_RE = re.compile(r"<\s*strong\s*>", re.IGNORECASE)
_ALLOWED_STRONG_CLOSE_RE = re.compile(r"<\s*/\s*strong\s*>", re.IGNORECASE)


def sanitize_highlight_html(text: str) -> str:
    """Escapa cualquier HTML excepto <strong>...</strong> balanceado."""
    temp = _ALLOWED_STRONG_OPEN_RE.sub(_STRONG_OPEN_PLACEHOLDER, text)
    temp = _ALLOWED_STRONG_CLOSE_RE.sub(_STRONG_CLOSE_PLACEHOLDER, temp)
    escaped = html.escape(temp, quote=False)
    restored = escaped.replace(_STRONG_OPEN_PLACEHOLDER, "<strong>").replace(
        _STRONG_CLOSE_PLACEHOLDER, "</strong>"
    )
    # Balancear etiquetas si el LLM dejó un <strong> sin cerrar
    opens = restored.count("<strong>")
    closes = restored.count("</strong>")
    if opens > closes:
        restored += "</strong>" * (opens - closes)
    elif closes > opens:
        restored = restored.replace("</strong>", "", closes - opens)
    return restored


def _build_rules(constraints: HardConstraints) -> list[ForbiddenRule]:
    rules: list[ForbiddenRule] = []
    for raw in constraints.do_not_claim_production_experience:
        low = raw.lower()
        if "kafka" in low:
            rules.append(ForbiddenRule(raw, re.compile(r"\b(?:apache\s+)?kafka\b", re.IGNORECASE), "Kafka"))
        elif "microfrontend" in low or "module federation" in low or "single-spa" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:micro[-\s]?frontends?|module\s+federation|single[-\s]?spa)\b", re.IGNORECASE),
                    "Microfrontends",
                )
            )
        elif "kubernetes" in low or "aks" in low or "eks" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:kubernetes|k8s|azure\s+aks|\baks\b|amazon\s+eks|\beks\b)\b", re.IGNORECASE),
                )
            )
        elif "aws lambda" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:aws\s+lambda|amazon\s+lambda)\b", re.IGNORECASE),
                    "AWS_Lambda",
                )
            )
        elif "playwright" in low or "cypress" in low or "selenium" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:playwright|cypress|selenium)\b", re.IGNORECASE),
                    "E2E_Testing",
                )
            )
        elif "spring boot" in low or "java" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:spring\s+boot|java(?![\s-]*script))\b", re.IGNORECASE),
                )
            )
        elif "golang" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(r"\b(?:golang|go\s+lang)\b", re.IGNORECASE),
                )
            )
        elif "c1" in low or "c2" in low or "nativo" in low:
            rules.append(
                ForbiddenRule(
                    raw,
                    re.compile(
                        r"\b(?:ingl[eé]s[ \t]*(?:c1|c2|nativo|biling[uü]e[ \t]+nativo)|"
                        r"(?:c1|c2|native)[ \t]+english|english[ \t]*\(?(?:c1|c2|native)\)?|"
                        r"ingl[eé]s[ \t]+avanzado[ \t]*\(?c[12]\)?)\b",
                        re.IGNORECASE,
                    ),
                )
            )
        else:
            escaped = re.escape(raw.strip())
            if escaped:
                rules.append(ForbiddenRule(raw, re.compile(rf"\b{escaped}\b", re.IGNORECASE)))
    return rules


class VeracityGuard:
    """Valida y sanea salidas de LLM y keywords ATS contra hard_constraints."""

    def __init__(self, constraints: HardConstraints) -> None:
        self._constraints = constraints
        self._rules = _build_rules(constraints)

    def find_violations(self, text: str, *, allow_honest_bridges: bool = False) -> list[str]:
        if not text:
            return []
        violations: list[str] = []
        for rule in self._rules:
            if rule.pattern.search(text):
                if (
                    allow_honest_bridges
                    and rule.bridge_key
                    and rule.bridge_key in self._constraints.transferable_bridges
                    and _BRIDGE_CONTEXT_RE.search(text)
                ):
                    continue
                violations.append(rule.label)
        return list(dict.fromkeys(violations))

    def filter_keywords(self, keywords: list[str]) -> list[str]:
        safe: list[str] = []
        for kw in keywords:
            if not self.find_violations(kw, allow_honest_bridges=False):
                safe.append(kw)
        return safe

    def validate_cv_payload(self, payload: AdaptedCVPayload) -> list[str]:
        chunks: list[str] = [
            payload.target_role_subtitle,
            payload.professional_summary,
            *payload.llm_suggested_confirmed_synonyms,
        ]
        for exp in payload.experiences:
            chunks.append(exp.role)
            chunks.extend(exp.highlights_html)
        for cat in payload.skill_categories:
            chunks.extend(cat.items)
        for lang in payload.languages:
            chunks.append(f"{lang.language} {lang.level}")

        found: list[str] = []
        for chunk in chunks:
            found.extend(self.find_violations(chunk, allow_honest_bridges=False))
        return list(dict.fromkeys(found))

    def sanitize_cv_payload(self, payload: AdaptedCVPayload) -> AdaptedCVPayload:
        """Aplica sanitización HTML estricta y remueve skills/sinónimos prohibidos."""
        cleaned = payload.model_copy(deep=True)
        for exp in cleaned.experiences:
            exp.highlights_html = [
                sanitize_highlight_html(self._strip_forbidden_inline(h))
                for h in exp.highlights_html
            ]
        for cat in cleaned.skill_categories:
            cat.items = [
                item for item in cat.items if not self.find_violations(item, allow_honest_bridges=False)
            ]
        cleaned.skill_categories = [c for c in cleaned.skill_categories if c.items]
        cleaned.llm_suggested_confirmed_synonyms = self.filter_keywords(
            cleaned.llm_suggested_confirmed_synonyms
        )
        cleaned.target_role_subtitle = self._strip_forbidden_inline(cleaned.target_role_subtitle)
        cleaned.professional_summary = self._strip_forbidden_inline(cleaned.professional_summary)
        return cleaned

    def validate_cover_letter(self, payload: AdaptedCoverLetterPayload) -> list[str]:
        paragraphs = [
            payload.target_role_subtitle,
            payload.opening_paragraph,
            payload.body_paragraph,
            payload.closing_paragraph,
        ]
        found: list[str] = []
        for paragraph in paragraphs:
            found.extend(self.find_violations(paragraph, allow_honest_bridges=True))
        return list(dict.fromkeys(found))

    def _strip_forbidden_inline(self, text: str) -> str:
        result = text
        for rule in self._rules:
            result = rule.pattern.sub("", result)
        return re.sub(r"\s{2,}", " ", result).strip()
