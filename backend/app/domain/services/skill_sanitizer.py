"""Sanitizador y deduplicador determinista de habilidades técnicas para CVs.

Garantiza antes de renderizar Jinja2/PDF que:
1. No existan paréntesis redundantes con alias tipográficos o sinónimos (keyword stuffing).
2. No se repitan habilidades ni formas canónicas equivalentes dentro o entre categorías.
3. Se descarten tokens/tecnologías inexistentes en base_cv.yaml o prohibidos por hard_constraints.
4. Los títulos de categoría se normalicen estrictamente al idioma del CV (ES o EN).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import (
    AdaptedSkillCategory,
    DocumentLanguage,
    strip_html_and_markdown,
)
from app.domain.services.veracity_guard import VeracityGuard

_PAREN_GROUP_RE = re.compile(r"\(([^()]*)\)")


def _compact_key(text: str) -> str:
    """Normaliza a minúsculas sin acentos, espacios, guiones ni puntuación (preservando # y +)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9#+]+", "", ascii_only)


def _split_top_level_commas(text: str) -> list[str]:
    """Divide por comas de nivel superior sin romper comas dentro de paréntesis."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            segment = "".join(buf).strip()
            if segment:
                parts.append(segment)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _split_base_and_parens(item: str) -> tuple[str, list[str]]:
    """Separa el nombre base y los tokens contenidos dentro de paréntesis."""
    paren_tokens: list[str] = []
    for match in _PAREN_GROUP_RE.finditer(item):
        content = match.group(1).strip()
        if not content:
            continue
        for token in re.split(r"[,;/]", content):
            cleaned = token.strip()
            if cleaned:
                paren_tokens.append(cleaned)
    base = _PAREN_GROUP_RE.sub("", item)
    base = re.sub(r"\s{2,}", " ", base).strip(" \t,;:-–—")
    return base, paren_tokens


@dataclass(frozen=True)
class _AliasFamily:
    """Familia estricta de alias 1-a-1 para una misma tecnología (nunca tecnologías distintas)."""

    canonical_id: str
    aliases: tuple[str, ...]
    localized_es: str | None = None
    localized_en: str | None = None


# Únicamente variantes tipográficas/de idioma del MISMO concepto técnico.
# Nunca agrupa tecnologías distintas (ej. Clean Architecture != SOLID, MySQL != MariaDB,
# Python != Pandas, SQL Server != Azure SQL Database, Git != GitFlow).
_STRICT_ALIAS_FAMILIES: tuple[_AliasFamily, ...] = (
    _AliasFamily("c#", ("c#", "csharp")),
    _AliasFamily(
        "netcore",
        ("netcore", "dotnetcore", "dotnet", "net", "microsoftnet", "net6", "net8", "net10"),
    ),
    _AliasFamily("netframework", ("netframework", "dotnetframework", "net47", "net48")),
    _AliasFamily("netmvc", ("netmvc", "aspnetmvc")),
    _AliasFamily(
        "aspnetcorewebapi",
        ("aspnetcorewebapi", "aspnetwebapi", "aspnetcore", "netwebapi", "webapi"),
    ),
    _AliasFamily("entityframeworkcore", ("entityframeworkcore", "efcore", "entityframework")),
    _AliasFamily("windowsforms", ("windowsforms", "winforms")),
    _AliasFamily("python", ("python", "python3", "python2", "py", "scriptingpython")),
    _AliasFamily("fastapi", ("fastapi",)),
    _AliasFamily("flask", ("flask", "pythonflask")),
    _AliasFamily("typescript", ("typescript", "ts")),
    _AliasFamily("javascript", ("javascript", "js", "ecmascript", "es6")),
    _AliasFamily("reactjs", ("reactjs", "react")),
    _AliasFamily("nextjs", ("nextjs", "next")),
    _AliasFamily(
        "angular",
        ("angular", "angular17", "angular18", "angular19", "angular20", "angular20+"),
    ),
    _AliasFamily("materialui", ("materialui", "mui", "muimaterial")),
    _AliasFamily("tailwindcss", ("tailwindcss", "tailwind")),
    _AliasFamily("flutter", ("flutter",)),
    _AliasFamily("pwa", ("pwa", "progressivewebapps", "progressivewebapp")),
    _AliasFamily("html5", ("html5", "html", "semantichtml")),
    _AliasFamily("css3", ("css3", "css")),
    _AliasFamily("postgresql", ("postgresql", "postgres", "psql")),
    _AliasFamily("sqlserver", ("sqlserver", "mssqlserver", "mssql", "microsoftsqlserver", "tsql")),
    _AliasFamily("azuresqldatabase", ("azuresqldatabase", "azuresql")),
    _AliasFamily("mysql", ("mysql",)),
    _AliasFamily("mariadb", ("mariadb",)),
    _AliasFamily("oracledb", ("oracledb", "oracle", "oracledatabase")),
    _AliasFamily("mongodb", ("mongodb", "mongo")),
    _AliasFamily("sqlite", ("sqlite", "sqlite3")),
    _AliasFamily("microsoftazure", ("microsoftazure", "azure", "azurecloud")),
    _AliasFamily("azurefunctions", ("azurefunctions", "azureserverless")),
    _AliasFamily(
        "microsoftentraid",
        ("microsoftentraid", "azureentraid", "entraid", "azuread", "azureactivedirectory"),
    ),
    _AliasFamily("blobstorage", ("blobstorage", "azureblobstorage")),
    _AliasFamily("aws", ("aws", "amazonwebservices", "awscloud")),
    _AliasFamily("awssqs", ("awssqs", "amazonsqs", "sqs", "sqsfifo", "awssqsfifo", "amazonsqsfifo")),
    _AliasFamily("amazonec2", ("amazonec2", "awsec2", "ec2")),
    _AliasFamily("amazonecs", ("amazonecs", "awsecs", "ecs")),
    _AliasFamily("cloudwatch", ("cloudwatch", "awscloudwatch", "amazoncloudwatch")),
    _AliasFamily("docker", ("docker", "dockercompose", "dockerfiles")),
    _AliasFamily("git", ("git",)),
    _AliasFamily(
        "cicd",
        (
            "cicd",
            "continuousintegration",
            "continuousdeployment",
            "continuousdelivery",
            "integracioncontinua",
            "desplieguecontinuo",
        ),
    ),
    _AliasFamily("cleanarchitecture", ("cleanarchitecture", "arquitecturalimpia")),
    _AliasFamily("solid", ("solid", "principiossolid", "solidprinciples")),
    _AliasFamily(
        "microservices",
        ("microservicios", "microservices"),
        localized_es="Microservicios",
        localized_en="Microservices",
    ),
    _AliasFamily(
        "restapi",
        ("apisrest", "apirest", "restapi", "restapis", "restful", "restfulapi", "restfulapis"),
        localized_es="APIs REST",
        localized_en="REST APIs",
    ),
    _AliasFamily("graphql", ("graphql", "graphqlapi", "graphqlapis")),
    _AliasFamily("webhooks", ("webhooks", "webhook")),
    _AliasFamily("rabbitmq", ("rabbitmq",)),
    _AliasFamily("redis", ("redis", "rediscache")),
    _AliasFamily(
        "backgroundworkers",
        ("backgroundworkers", "backgroundservices", "backgroundservice", "workerservices", "backgroundjobs"),
    ),
    _AliasFamily(
        "eventdrivenarchitecture",
        ("eventdrivenarchitecture", "arquitecturaorientadaaeventos"),
    ),
    _AliasFamily("jwt", ("jwt", "jsonwebtokens", "jsonwebtoken")),
    _AliasFamily("owasp", ("owasp", "owasptop10")),
    _AliasFamily("netsuiteerp", ("netsuiteerp", "netsuite", "oraclenetsuite")),
    _AliasFamily("sendgrid", ("sendgrid", "twiliosendgrid")),
    _AliasFamily("hubspot", ("hubspot", "hubspotapi")),
    _AliasFamily("jira", ("jira",)),
    _AliasFamily("swagger", ("swagger", "openapi")),
    _AliasFamily("postman", ("postman",)),
    _AliasFamily(
        "aiaugmentedcoding",
        (
            "aiaugmentedcoding",
            "aiassisteddevelopment",
            "aipairprogramming",
            "aiaugmentedcodingaipairprogramming",
        ),
        localized_es="AI-Augmented Coding",
        localized_en="AI-Augmented Coding",
    ),
    _AliasFamily(
        "contextengineering",
        ("contextengineering", "contextengineeringruledesign"),
        localized_es="Context Engineering",
        localized_en="Context Engineering",
    ),
    _AliasFamily(
        "specdrivendevelopment",
        ("specdrivendevelopment", "agenticworkflows", "agenticworkflowsspecdrivendevelopment"),
        localized_es="Spec-Driven Development",
        localized_en="Spec-Driven Development",
    ),
    _AliasFamily("promptengineering", ("promptengineering", "promptdesign", "ingenieriadeprompts")),
    _AliasFamily("evaluation", ("evaluation", "evals", "evaluationevals", "llmevals", "aievaluation")),
    _AliasFamily(
        "automatedtesting",
        ("automatedtestingverification", "automatedtesting", "pruebasautomatizadas"),
    ),
    _AliasFamily("cursor", ("cursor", "cursoride")),
    _AliasFamily("googleantigravity", ("googleantigravity", "antigravity", "antigravityide")),
    _AliasFamily("githubcopilot", ("githubcopilot", "copilot")),
    _AliasFamily("claudecode", ("claudecode",)),
    _AliasFamily("openaicodexcli", ("openaicodexcli", "codexcli")),
    _AliasFamily(
        "queryoptimization",
        (
            "optimizaciondeconsultasyclusterizaciondedatos",
            "queryoptimization",
            "queryoptimizationdataclustering",
            "queryoptimizationanddataclustering",
        ),
        localized_es="Optimización de consultas y clusterización de datos",
        localized_en="Query Optimization & Data Clustering",
    ),
)

_ALIAS_TO_FAMILY: dict[str, _AliasFamily] = {
    alias: family for family in _STRICT_ALIAS_FAMILIES for alias in family.aliases
}

# Localizaciones válidas para paréntesis descriptivos reales de base_cv.yaml
_PAREN_LOCALIZATION_EQUIV: dict[str, dict[DocumentLanguage, str]] = {
    "colasfifo": {"es": "colas FIFO", "en": "FIFO queues"},
    "fifoqueues": {"es": "colas FIFO", "en": "FIFO queues"},
    "fifo": {"es": "colas FIFO", "en": "FIFO queues"},
}


@dataclass
class _AllowedSkillEntry:
    canonical_id: str
    display_name: str
    authorized_parens: dict[str, str]  # compact_key -> display token


class _BaseSkillIndex:
    """Índice determinista de skills y paréntesis descriptivos autorizados en base_cv.yaml."""

    def __init__(self, base_cv: BaseCVConfig, language: DocumentLanguage) -> None:
        self._language = language
        self._guard = VeracityGuard(base_cv.hard_constraints)
        self._by_canonical: dict[str, _AllowedSkillEntry] = {}
        self._lookup_to_canonical: dict[str, str] = {}

        # 1. Recolectar en orden de prioridad:
        #    (a) nombres explícitos de skills.*,
        #    (b) tech_stack de experience y featured_projects,
        #    (c) subtecnologías extraídas de notes (para que "AWS SQS" y "Amazon EC2" prevalezcan sobre "SQS"/"EC2").
        raw_sources: list[str] = []
        note_sources: list[str] = []
        for group in (
            base_cv.skills.backend,
            base_cv.skills.frontend,
            base_cv.skills.databases,
            base_cv.skills.cloud_and_devops,
        ):
            for item in group:
                raw_sources.append(item.name)
                if item.notes:
                    note_sources.extend(self._extract_note_items(item.notes))

        raw_sources.extend(base_cv.skills.architecture_and_messaging)
        raw_sources.extend(base_cv.skills.integrations_and_tools)

        for exp in base_cv.experience:
            raw_sources.extend(exp.tech_stack)
        for proj in base_cv.featured_projects:
            raw_sources.extend(proj.tech_stack)

        raw_sources.extend(note_sources)

        for raw in raw_sources:
            self._register_raw_entry(raw)

    @staticmethod
    def _extract_note_items(notes: str) -> list[str]:
        """Extrae subtecnologías explícitas de `notes` preservando paréntesis descriptivos."""
        results: list[str] = []
        for segment in re.split(r"[;]", notes):
            for part in _split_top_level_commas(segment):
                candidate = part.strip()
                if candidate.lower().startswith("certificado "):
                    candidate = candidate[len("certificado ") :].strip()
                if 2 <= len(candidate) <= 50:
                    results.append(candidate)
        return results

    def _register_raw_entry(self, raw: str) -> None:
        cleaned = strip_html_and_markdown(raw).strip()
        if not cleaned or self._guard.find_violations(cleaned, allow_honest_bridges=False):
            return

        base_text, paren_tokens = _split_base_and_parens(cleaned)
        if not base_text:
            return

        self._register_single(base_text, paren_tokens)

        # Registrar mitades separadas por " / " (ej. "AI-Augmented Coding / AI Pair Programming")
        if " / " in base_text:
            for half in base_text.split(" / "):
                half_clean = half.strip()
                if half_clean:
                    self._register_single(half_clean, [])

        # Registrar tokens individuales dentro de paréntesis de categorías agrupadas de base_cv
        # (ej. "AI IDEs & Editors (Cursor, Google Antigravity, GitHub Copilot)")
        if paren_tokens and len(paren_tokens) >= 2 and not self._is_descriptive_phrase(paren_tokens):
            for token in paren_tokens:
                if not self._guard.find_violations(token, allow_honest_bridges=False):
                    self._register_single(token, [])

    @staticmethod
    def _is_descriptive_phrase(tokens: list[str]) -> bool:
        return any(len(t.split()) >= 4 for t in tokens)

    def _register_single(self, base_text: str, paren_tokens: list[str]) -> None:
        key = _compact_key(base_text)
        if not key:
            return

        family = _ALIAS_TO_FAMILY.get(key)
        canonical_id = family.canonical_id if family else key

        if canonical_id not in self._by_canonical:
            display = base_text
            if family is not None:
                localized = family.localized_es if self._language == "es" else family.localized_en
                if localized:
                    display = localized
            self._by_canonical[canonical_id] = _AllowedSkillEntry(
                canonical_id=canonical_id,
                display_name=display,
                authorized_parens={},
            )

        entry = self._by_canonical[canonical_id]
        # Registrar claves de búsqueda exactas y alias estrictos solo para skills confirmadas en base_cv
        self._lookup_to_canonical[key] = canonical_id
        if family is not None:
            for alias in family.aliases:
                self._lookup_to_canonical[alias] = canonical_id

        # Registrar paréntesis descriptivos reales presentes en base_cv.yaml para esta skill
        for token in paren_tokens:
            if self._guard.find_violations(token, allow_honest_bridges=False):
                continue
            tok_key = _compact_key(token)
            if not tok_key or tok_key == key:
                continue
            equiv = _PAREN_LOCALIZATION_EQUIV.get(tok_key)
            if equiv is not None:
                localized_tok = equiv[self._language]
                for eq_key in _PAREN_LOCALIZATION_EQUIV:
                    if _PAREN_LOCALIZATION_EQUIV[eq_key] == equiv:
                        entry.authorized_parens[eq_key] = localized_tok
            else:
                entry.authorized_parens.setdefault(tok_key, token)

    def resolve_canonical(self, text: str) -> _AllowedSkillEntry | None:
        cleaned = strip_html_and_markdown(text).strip()
        if not cleaned:
            return None
        if self._guard.find_violations(cleaned, allow_honest_bridges=False):
            return None
        key = _compact_key(cleaned)
        if not key:
            return None
        canonical_id = self._lookup_to_canonical.get(key)
        if canonical_id is None:
            return None
        return self._by_canonical[canonical_id]

    def resolve_token_canonical_id(self, token: str) -> str | None:
        key = _compact_key(token)
        if not key:
            return None
        if key in self._lookup_to_canonical:
            return self._lookup_to_canonical[key]
        family = _ALIAS_TO_FAMILY.get(key)
        return family.canonical_id if family else None

    def is_forbidden(self, text: str) -> bool:
        return bool(self._guard.find_violations(text, allow_honest_bridges=False))


_ES_LABEL_HINTS_RE = re.compile(
    r"\b(?:bases?\s+de\s+datos|arquitectura|herramientas|integraciones|mensajer[ií]a|"
    r"infraestructura|seguridad|pruebas|habilidades|desarrollo)\b",
    re.IGNORECASE,
)
_EN_LABEL_HINTS_RE = re.compile(
    r"\b(?:databases?|architecture|tools|integrations|messaging|infrastructure|"
    r"security|testing|skills|development)\b",
    re.IGNORECASE,
)

# Pares bilingües separados por "/" (ej. "Bases de Datos / Databases", "Herramientas / Tools")
_BILINGUAL_SLASH_PAIRS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\bbases?\s+de\s+datos\s*/\s*databases?\b", re.IGNORECASE), "Bases de Datos", "Databases"),
    (re.compile(r"\bdatabases?\s*/\s*bases?\s+de\s+datos\b", re.IGNORECASE), "Bases de Datos", "Databases"),
    (re.compile(r"\bherramientas\s*/\s*tools\b", re.IGNORECASE), "Herramientas", "Tools"),
    (re.compile(r"\btools\s*/\s*herramientas\b", re.IGNORECASE), "Herramientas", "Tools"),
    (re.compile(r"\barquitectura\s*/\s*architecture\b", re.IGNORECASE), "Arquitectura", "Architecture"),
    (re.compile(r"\barchitecture\s*/\s*arquitectura\b", re.IGNORECASE), "Arquitectura", "Architecture"),
    (re.compile(r"\bintegraciones\s*/\s*integrations\b", re.IGNORECASE), "Integraciones", "Integrations"),
    (re.compile(r"\bintegrations\s*/\s*integraciones\b", re.IGNORECASE), "Integraciones", "Integrations"),
    (re.compile(r"\bmensajer[ií]a\s*/\s*messaging\b", re.IGNORECASE), "Mensajería", "Messaging"),
    (re.compile(r"\bmessaging\s*/\s*mensajer[ií]a\b", re.IGNORECASE), "Mensajería", "Messaging"),
    (re.compile(r"\binfraestructura\s*/\s*infrastructure\b", re.IGNORECASE), "Infraestructura", "Infrastructure"),
    (re.compile(r"\binfrastructure\s*/\s*infraestructura\b", re.IGNORECASE), "Infraestructura", "Infrastructure"),
    (re.compile(r"\bseguridad\s*/\s*security\b", re.IGNORECASE), "Seguridad", "Security"),
    (re.compile(r"\bsecurity\s*/\s*seguridad\b", re.IGNORECASE), "Seguridad", "Security"),
)

_EN_TO_ES_TERMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdatabases?\b", re.IGNORECASE), "Bases de Datos"),
    (re.compile(r"\barchitecture\b", re.IGNORECASE), "Arquitectura"),
    (re.compile(r"\btools\b", re.IGNORECASE), "Herramientas"),
    (re.compile(r"\bintegrations\b", re.IGNORECASE), "Integraciones"),
    (re.compile(r"\bmessaging\b", re.IGNORECASE), "Mensajería"),
    (re.compile(r"\binfrastructure\b", re.IGNORECASE), "Infraestructura"),
    (re.compile(r"\bsecurity\b", re.IGNORECASE), "Seguridad"),
)

_ES_TO_EN_TERMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bbases?\s+de\s+datos\b", re.IGNORECASE), "Databases"),
    (re.compile(r"\barquitectura\b", re.IGNORECASE), "Architecture"),
    (re.compile(r"\bherramientas\b", re.IGNORECASE), "Tools"),
    (re.compile(r"\bintegraciones\b", re.IGNORECASE), "Integrations"),
    (re.compile(r"\bmensajer[ií]a\b", re.IGNORECASE), "Messaging"),
    (re.compile(r"\binfraestructura\b", re.IGNORECASE), "Infrastructure"),
    (re.compile(r"\bseguridad\b", re.IGNORECASE), "Security"),
)


def _infer_language(categories: list[AdaptedSkillCategory]) -> DocumentLanguage:
    all_labels = " ".join(c.label for c in categories)
    has_es = bool(_ES_LABEL_HINTS_RE.search(all_labels))
    has_en = bool(_EN_LABEL_HINTS_RE.search(all_labels))
    if has_en and not has_es:
        return "en"
    return "es"


def normalize_skill_category_label(label: str, language: DocumentLanguage) -> str:
    """Normaliza un título de categoría estrictamente al idioma del CV (sin mezclar ES/EN)."""
    cleaned = strip_html_and_markdown(label).strip().rstrip(":").strip()
    if not cleaned:
        return ""

    # 1. Resolver pares bilingües explícitos con "/"
    for pattern, es_val, en_val in _BILINGUAL_SLASH_PAIRS:
        cleaned = pattern.sub(es_val if language == "es" else en_val, cleaned)

    # 2. Si aún queda una división "A / B" donde un lado es ES y el otro EN, elegir el del idioma objetivo
    if " / " in cleaned:
        parts = [p.strip() for p in cleaned.split(" / ") if p.strip()]
        if len(parts) == 2:
            left, right = parts
            left_es = bool(_ES_LABEL_HINTS_RE.search(left))
            left_en = bool(_EN_LABEL_HINTS_RE.search(left))
            right_es = bool(_ES_LABEL_HINTS_RE.search(right))
            right_en = bool(_EN_LABEL_HINTS_RE.search(right))
            if (left_es and right_en) or (left_en and right_es):
                if language == "es":
                    cleaned = left if left_es else right
                else:
                    cleaned = left if left_en else right

    # 3. Localizar términos individuales al idioma objetivo
    replacements = _EN_TO_ES_TERMS if language == "es" else _ES_TO_EN_TERMS
    for pattern, replacement in replacements:
        cleaned = pattern.sub(replacement, cleaned)

    # 4. Colapsar duplicados por "/" (ej. "Bases de Datos / Bases de Datos")
    if " / " in cleaned:
        dedup_parts: list[str] = []
        seen_parts: set[str] = set()
        for part in cleaned.split(" / "):
            p = part.strip()
            pk = _compact_key(p)
            if p and pk not in seen_parts:
                seen_parts.add(pk)
                dedup_parts.append(p)
        cleaned = " / ".join(dedup_parts)

    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" \t/:&-–—")
    return cleaned


def sanitize_and_deduplicate_skills(
    skill_categories: list[AdaptedSkillCategory],
    base_cv: BaseCVConfig,
    *,
    language: DocumentLanguage | None = None,
) -> list[AdaptedSkillCategory]:
    """Limpia paréntesis redundantes, deduplica globalmente, bloquea skills fuera de base_cv
    y normaliza títulos de categoría al idioma del CV.
    """
    if not skill_categories:
        return []

    target_lang: DocumentLanguage = language or _infer_language(skill_categories)
    index = _BaseSkillIndex(base_cv, target_lang)

    # Pre-escaneo: recolectar todos los canonical_id base presentes en la lista completa
    # para poder eliminar de paréntesis cualquier token que ya aparezca como ítem independiente.
    all_standalone_canonical_ids: set[str] = set()
    all_standalone_compact: set[str] = set()
    for cat in skill_categories:
        for raw_item in cat.items:
            for piece in _split_top_level_commas(strip_html_and_markdown(raw_item)):
                base_text, _ = _split_base_and_parens(piece)
                entry = index.resolve_canonical(base_text)
                if entry is not None:
                    all_standalone_canonical_ids.add(entry.canonical_id)
                    all_standalone_compact.add(_compact_key(entry.display_name))

    seen_canonical_ids: set[str] = set()
    merged_by_label: dict[str, AdaptedSkillCategory] = {}
    ordered_labels: list[str] = []

    for cat in skill_categories:
        norm_label = normalize_skill_category_label(cat.label, target_lang)
        if not norm_label:
            continue

        cleaned_items: list[str] = []
        for raw_item in cat.items:
            raw_clean = strip_html_and_markdown(raw_item)
            if not raw_clean:
                continue

            for piece in _split_top_level_commas(raw_clean):
                base_text, paren_tokens = _split_base_and_parens(piece)
                if not base_text:
                    continue

                entry = index.resolve_canonical(base_text)
                if entry is None:
                    # Token inexistente en base_cv.yaml o bloqueado por hard_constraints
                    continue

                if entry.canonical_id in seen_canonical_ids:
                    # Deduplicación global entre todas las categorías y dentro de la misma línea
                    continue

                seen_canonical_ids.add(entry.canonical_id)
                base_compact = _compact_key(entry.display_name)

                # Filtrar paréntesis: conservar únicamente paréntesis descriptivos reales
                # autorizados en base_cv.yaml para esta skill, sin sinónimos ni repetidos.
                kept_parens: list[str] = []
                seen_paren_keys: set[str] = set()
                for tok in paren_tokens:
                    if index.is_forbidden(tok):
                        continue
                    tok_compact = _compact_key(tok)
                    if not tok_compact or tok_compact == base_compact:
                        continue

                    # Descartar tokens que ya existen como otra habilidad independiente en la lista
                    tok_canonical = index.resolve_token_canonical_id(tok)
                    if (
                        tok_canonical is not None
                        and tok_canonical != entry.canonical_id
                        and tok_canonical in all_standalone_canonical_ids
                    ):
                        continue
                    if tok_compact in all_standalone_compact and tok_compact != base_compact:
                        continue

                    # Conservar únicamente si es un paréntesis descriptivo real autorizado en base_cv.yaml
                    # (esto descarta automáticamente variantes tipográficas/sinónimos como Python 3, JS,
                    # CICD, Postgres, MS SQL Server, AWS Cloud, Principios SOLID, MariaDB o GitFlow).
                    authorized_display = entry.authorized_parens.get(tok_compact)
                    if authorized_display is None:
                        continue

                    auth_compact = _compact_key(authorized_display)
                    if auth_compact in seen_paren_keys:
                        continue
                    seen_paren_keys.add(auth_compact)
                    kept_parens.append(authorized_display)

                if kept_parens:
                    formatted = f"{entry.display_name} ({', '.join(kept_parens)})"
                else:
                    formatted = entry.display_name

                cleaned_items.append(formatted)

        if not cleaned_items:
            continue

        label_key = _compact_key(norm_label)
        if label_key in merged_by_label:
            merged_by_label[label_key].items.extend(cleaned_items)
        else:
            merged_by_label[label_key] = AdaptedSkillCategory(
                label=norm_label,
                items=cleaned_items,
            )
            ordered_labels.append(label_key)

    return [merged_by_label[key] for key in ordered_labels]
