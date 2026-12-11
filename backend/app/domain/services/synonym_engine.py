"""ATSSynonymEngine: expansión de sinónimos estrictamente acotada a skills confirmadas."""

from __future__ import annotations

import re

from app.domain.models.cv import BaseCVConfig
from app.domain.models.document import AdaptedSkillCategory
from app.domain.services.veracity_guard import VeracityGuard


def _contains_term(haystack_lower: str, term: str) -> bool:
    cleaned = term.strip().lower()
    if not cleaned:
        return False
    # Manejo especial para símbolos como C#, .NET, C++
    if any(ch in cleaned for ch in ("#", ".", "+", "/")):
        pattern = rf"(?<![a-z0-9]){re.escape(cleaned)}(?![a-z0-9])"
    else:
        pattern = rf"\b{re.escape(cleaned)}\b"
    return bool(re.search(pattern, haystack_lower))


class ATSSynonymEngine:
    """Cruza la vacante con base_cv.yaml y synonyms_map.json respetando VeracityGuard."""

    def __init__(
        self,
        cv: BaseCVConfig,
        synonyms_map: dict[str, list[str]],
        veracity_guard: VeracityGuard,
    ) -> None:
        self._cv = cv
        self._synonyms_map = synonyms_map
        self._veracity = veracity_guard
        self._confirmed_skills = cv.extract_confirmed_skills()
        self._confirmed_lower = {s.lower(): s for s in self._confirmed_skills}

        # Contar cuántas claves comparten cada variante para no activar grupos ambiguos (ej. "SQL")
        variant_group_count: dict[str, int] = {}
        for variants in synonyms_map.values():
            for v in {x.strip().lower() for x in variants if x.strip()}:
                variant_group_count[v] = variant_group_count.get(v, 0) + 1

        # Mapa normalizado solo de claves presentes en skills confirmadas del CV (canónica o variante única)
        self._allowed_synonym_groups: dict[str, list[str]] = {}
        self._all_allowed_variants_lower: set[str] = set(self._confirmed_lower.keys())
        for canonical, variants in synonyms_map.items():
            canonical_low = canonical.strip().lower()
            matched_via_unique_variant = any(
                v.strip().lower() in self._confirmed_lower
                and variant_group_count.get(v.strip().lower(), 0) == 1
                for v in variants
            )
            if canonical_low in self._confirmed_lower or matched_via_unique_variant:
                safe_variants = self._veracity.filter_keywords(variants)
                if safe_variants:
                    self._allowed_synonym_groups[canonical] = safe_variants
                    for v in safe_variants:
                        self._all_allowed_variants_lower.add(v.lower())

    def build_keywords(
        self,
        *,
        job_title: str,
        job_description: str,
        matched_skills: list[str] | None = None,
        llm_suggested_synonyms: list[str] | None = None,
        max_keywords: int = 80,
    ) -> list[str]:
        """Genera lista deduplicada de keywords ATS 100% confirmadas y priorizadas por vacante."""
        job_text_lower = f"{job_title}\n{job_description}".lower()
        matched_lower = {s.strip().lower() for s in (matched_skills or []) if s.strip()}

        prioritized: list[str] = []
        secondary: list[str] = []

        # 1. Revisar cada grupo permitido en synonyms_map.json
        for canonical, variants in self._allowed_synonym_groups.items():
            group_relevant = (
                canonical.lower() in matched_lower
                or _contains_term(job_text_lower, canonical)
                or any(_contains_term(job_text_lower, v) for v in variants)
            )
            if group_relevant:
                # Primero los que aparecen literalmente en la vacante, luego el resto del grupo
                for v in variants:
                    if _contains_term(job_text_lower, v):
                        prioritized.append(v)
                    else:
                        secondary.append(v)

        # 2. Skills confirmadas sin entrada explícita en synonyms_map.json (ej. PHP, Delphi, Postman)
        for skill in self._confirmed_skills:
            if skill.lower() in matched_lower or _contains_term(job_text_lower, skill):
                prioritized.append(skill)

        # 3. Sugerencias del LLM: aceptar solo si pasan VeracityGuard y son variantes razonables
        #    (ya sea en el universo permitido o relacionadas por subcadena con una skill confirmada)
        for suggestion in llm_suggested_synonyms or []:
            clean = suggestion.strip()
            if not clean or len(clean) > 50:
                continue
            if self._veracity.find_violations(clean, allow_honest_bridges=False):
                continue
            low = clean.lower()
            if low in self._all_allowed_variants_lower or self._is_anchored_to_confirmed(low):
                if _contains_term(job_text_lower, clean):
                    prioritized.append(clean)
                else:
                    secondary.append(clean)

        # 4. Si la vacante es muy corta y hubo pocos matches, agregar núcleo de skills confirmadas
        if len(prioritized) + len(secondary) < 12:
            for core_skill in self._confirmed_skills[:15]:
                secondary.append(core_skill)

        # 5. Deduplicación insensible a mayúsculas preservando orden y casing preferido
        seen: set[str] = set()
        final: list[str] = []
        for candidate in (*prioritized, *secondary):
            key = candidate.strip().lower()
            if not key or key in seen:
                continue
            if self._veracity.find_violations(candidate, allow_honest_bridges=False):
                continue
            seen.add(key)
            final.append(candidate.strip())
            if len(final) >= max_keywords:
                break
        return final

    def enrich_skill_categories_natural(
        self,
        *,
        categories: list[AdaptedSkillCategory],
        job_title: str,
        job_description: str,
    ) -> list[AdaptedSkillCategory]:
        """Para Modo 2 (ATS Seguro): añade sinónimos naturales visibles junto a skills relevantes."""
        job_text_lower = f"{job_title}\n{job_description}".lower()
        canonical_lookup = {k.lower(): v for k, v in self._allowed_synonym_groups.items()}
        enriched: list[AdaptedSkillCategory] = []

        for cat in categories:
            new_items: list[str] = []
            for item in cat.items:
                base_name = item.split("(", 1)[0].strip()
                variants = canonical_lookup.get(base_name.lower())
                if not variants or "(" in item:
                    new_items.append(item)
                    continue

                # Seleccionar hasta 2 variantes clave (priorizando las mencionadas en la vacante)
                extras = [v for v in variants if v.lower() != base_name.lower()]
                in_job = [v for v in extras if _contains_term(job_text_lower, v)]
                chosen = (in_job + [v for v in extras if v not in in_job])[:2]
                if chosen and (_contains_term(job_text_lower, base_name) or in_job):
                    new_items.append(f"{base_name} ({', '.join(chosen)})")
                else:
                    new_items.append(item)
            enriched.append(AdaptedSkillCategory(label=cat.label, items=new_items))
        return enriched

    def _is_anchored_to_confirmed(self, candidate_lower: str) -> bool:
        for skill_lower in self._confirmed_lower:
            if len(skill_lower) >= 3 and (
                skill_lower in candidate_lower or candidate_lower in skill_lower
            ):
                return True
        return False
