"""Detección heurística determinista de modalidad laboral e idioma (ES/EN) con manejo de negaciones."""

from __future__ import annotations

import re

from app.domain.models.match import JobLanguageType, ModalityHeuristicResult, ModalityType

_REMOTE_NEGATION_PATTERNS = [
    re.compile(r"\bno\s+(?:es\s+)?(?:trabajo\s+)?remoto\b", re.IGNORECASE),
    re.compile(r"\b(?:sin|no)\s+home\s*office\b", re.IGNORECASE),
    re.compile(r"\bnot\s+remote\b", re.IGNORECASE),
    re.compile(r"\bno\s+remote\b", re.IGNORECASE),
    re.compile(r"\b100%\s*presencial\b", re.IGNORECASE),
    re.compile(r"\bpresencial\s*100%\b", re.IGNORECASE),
    re.compile(r"\b(?:on[-\s]?site|in[-\s]?office)\s+only\b", re.IGNORECASE),
    re.compile(r"\bexclusivamente\s+presencial\b", re.IGNORECASE),
]

_HYBRID_PATTERNS = [
    re.compile(r"\besquema\s+h[ií]brido(?:\s+[^\n.;,]{0,40})?", re.IGNORECASE),
    re.compile(r"\bmodalidad\s+h[ií]brida(?:\s+[^\n.;,]{0,40})?", re.IGNORECASE),
    re.compile(r"\bh[ií]brido\b(?:\s*[:\-]?\s*\d+\s*d[ií]as[^\n.;,]{0,30})?", re.IGNORECASE),
    re.compile(r"\bhybrid\b(?:\s*[:\-]?\s*\d+\s*days[^\n.;,]{0,30})?", re.IGNORECASE),
    re.compile(r"\bsemi[-\s]?presencial\b", re.IGNORECASE),
    re.compile(r"\b\d+\s*(?:d[ií]as|days)\s+(?:en\s+oficina|presencial(?:es)?|in[-\s]?office|on[-\s]?site)\b", re.IGNORECASE),
]

_REMOTE_PATTERNS = [
    re.compile(r"\b100%\s*remoto\b", re.IGNORECASE),
    re.compile(r"\bremoto\s*100%\b", re.IGNORECASE),
    re.compile(r"\btrabajo\s+remoto\b", re.IGNORECASE),
    re.compile(r"\bempleo\s+a\s+distancia\b", re.IGNORECASE),
    re.compile(r"\btrabajo\s+a\s+distancia\b", re.IGNORECASE),
    re.compile(r"\bhome\s*office\b", re.IGNORECASE),
    re.compile(r"\bteletrabajo\b", re.IGNORECASE),
    re.compile(r"\bfully\s+remote\b", re.IGNORECASE),
    re.compile(r"\b100%\s*remote\b", re.IGNORECASE),
    re.compile(r"\bwork\s+from\s+home\b", re.IGNORECASE),
    re.compile(r"\bwfh\b", re.IGNORECASE),
    re.compile(r"\bremoto\b", re.IGNORECASE),
    re.compile(r"\bremote\b", re.IGNORECASE),
]

_ONSITE_PATTERNS = [
    re.compile(r"\bmodalidad\s+presencial\b", re.IGNORECASE),
    re.compile(r"\btrabajo\s+presencial\b", re.IGNORECASE),
    re.compile(r"\bpresencial\b", re.IGNORECASE),
    re.compile(r"\ben\s+sitio\b", re.IGNORECASE),
    re.compile(r"\bon[-\s]?site\b", re.IGNORECASE),
    re.compile(r"\bin[-\s]?office\b", re.IGNORECASE),
]

_ES_MARKERS = re.compile(
    r"\b(requisitos|experiencia|conocimientos|ofrecemos|prestaciones|vacante|puesto|"
    r"desarrollo|desarrollador|ingeniero|buscamos|habilidades|responsabilidades|"
    r"trabajo|sueldo|salario|empresa|equipo|proyecto|proyectos|anos|años)\b",
    re.IGNORECASE,
)

_EN_MARKERS = re.compile(
    r"\b(requirements|experience|qualifications|responsibilities|benefits|salary|"
    r"position|role|developer|engineer|software|looking|skills|team|projects|"
    r"working|strong|knowledge|must|preferred|degree|company)\b",
    re.IGNORECASE,
)


def _extract_snippet(text: str, start: int, end: int, pad: int = 35) -> str:
    left = max(0, start - pad)
    right = min(len(text), end + pad)
    snippet = re.sub(r"\s+", " ", text[left:right]).strip()
    return snippet


class ModalityDetector:
    """Analiza texto completo de vacantes para modalidad laboral e idioma real."""

    @classmethod
    def analyze(cls, text: str) -> ModalityHeuristicResult:
        if not text or not text.strip():
            return ModalityHeuristicResult(
                modality_hint="no_especificado",
                evidence_snippets=[],
                negation_detected=False,
                language_hint="es",
            )

        negation_hits = cls._collect_hits(text, _REMOTE_NEGATION_PATTERNS)
        hybrid_hits = cls._collect_hits(text, _HYBRID_PATTERNS)
        remote_hits = cls._collect_hits(text, _REMOTE_PATTERNS)
        onsite_hits = cls._collect_hits(text, _ONSITE_PATTERNS)

        modality: ModalityType = "no_especificado"
        snippets: list[str] = []
        negation_detected = bool(negation_hits)

        if negation_hits:
            if hybrid_hits:
                modality = "hibrido"
                snippets = [*negation_hits, *hybrid_hits]
            else:
                modality = "presencial"
                snippets = [*negation_hits, *onsite_hits]
        elif hybrid_hits:
            modality = "hibrido"
            snippets = hybrid_hits
        elif remote_hits and not onsite_hits:
            modality = "remoto"
            snippets = remote_hits
        elif remote_hits and onsite_hits:
            # Si menciona ambos sin negación explícita, suele ser híbrido salvo "100% remoto"
            if any(re.search(r"100%\s*remot|fully\s+remote", s, re.IGNORECASE) for s in remote_hits):
                modality = "remoto"
                snippets = remote_hits
            else:
                modality = "hibrido"
                snippets = [*remote_hits[:2], *onsite_hits[:2]]
        elif onsite_hits:
            modality = "presencial"
            snippets = onsite_hits

        dedup_snippets = list(dict.fromkeys(snippets))[:4]
        language = cls.detect_language(text)

        return ModalityHeuristicResult(
            modality_hint=modality,
            evidence_snippets=dedup_snippets,
            negation_detected=negation_detected,
            language_hint=language,
        )

    @staticmethod
    def _collect_hits(text: str, patterns: list[re.Pattern[str]]) -> list[str]:
        hits: list[str] = []
        for pattern in patterns:
            for match in pattern.finditer(text):
                hits.append(_extract_snippet(text, match.start(), match.end()))
                if len(hits) >= 4:
                    return hits
        return hits

    @staticmethod
    def detect_language(text: str) -> JobLanguageType:
        es_count = len(_ES_MARKERS.findall(text))
        en_count = len(_EN_MARKERS.findall(text))
        total = es_count + en_count
        if total == 0:
            return "es"
        es_ratio = es_count / total
        en_ratio = en_count / total
        if es_count >= 3 and en_count >= 3 and 0.25 <= es_ratio <= 0.75:
            return "bilingue"
        return "en" if en_ratio > es_ratio else "es"
