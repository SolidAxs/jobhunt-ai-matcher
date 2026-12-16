"""Adaptador unificado compatible con OpenAI SDK para Groq, OpenRouter, OpenAI y Ollama."""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from app.core.config import LLMProviderType
from app.core.exceptions import (
    LLMGenerationError,
    LLMProviderNotConfiguredError,
    LLMRateLimitError,
    LLMTransientError,
)
from app.domain.ports.llm_provider import BaseLLMProvider, LLMResult
from app.infrastructure.llm.transient import classify_transient_llm_error

T = TypeVar("T", bound=BaseModel)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _extract_json_object(raw: str) -> str:
    cleaned = _JSON_FENCE_RE.sub("", raw.strip()).strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _strip_verbose_schema_keys(node: Any) -> Any:
    """Elimina metadatos verbosos ('title', 'description') del JSON Schema para ahorrar tokens."""
    if isinstance(node, dict):
        return {
            key: _strip_verbose_schema_keys(val)
            for key, val in node.items()
            if key not in ("title", "description")
        }
    if isinstance(node, list):
        return [_strip_verbose_schema_keys(item) for item in node]
    return node


def build_compact_json_schema(response_model: type[BaseModel]) -> str:
    """Serializa el JSON Schema de Pydantic en formato minificado sin claves redundantes."""
    compact = _strip_verbose_schema_keys(response_model.model_json_schema())
    return json.dumps(compact, ensure_ascii=False, separators=(",", ":"))


class OpenAICompatibleProvider(BaseLLMProvider):
    """Un solo adaptador basado en openai.AsyncOpenAI con base_url configurable.

    Soporta Groq, OpenRouter (:free), OpenAI y Ollama local usando JSON mode
    (response_format={"type": "json_object"}) + validación estricta Pydantic v2
    y hasta 1 reintento correctivo para máxima compatibilidad con modelos open-weight.
    """

    def __init__(
        self,
        *,
        provider_name: LLMProviderType,
        api_key: str,
        base_url: str,
        default_model: str,
        require_api_key: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self._api_key = api_key.strip()
        self._base_url = base_url.strip()
        self._default_model = default_model.strip()
        self._require_api_key = require_api_key
        self._extra_headers = extra_headers or {}

    @property
    def default_model(self) -> str:
        return self._default_model

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model: str | None = None,
        temperature: float = 0.2,
    ) -> LLMResult[T]:
        if self._require_api_key and not self._api_key:
            raise LLMProviderNotConfiguredError(
                f"El proveedor '{self.provider_name}' no tiene API key configurada en backend/.env."
            )

        active_model = (model or self._default_model).strip()
        schema_json = build_compact_json_schema(response_model)
        full_system = (
            f"{system_prompt}\n\n"
            "ESQUEMA JSON OBLIGATORIO (responde ÚNICAMENTE con un objeto JSON válido que cumpla este JSON Schema, "
            "sin bloques markdown ni texto adicional):\n"
            f"{schema_json}"
        )

        client = AsyncOpenAI(
            api_key=self._api_key or "ollama-local",
            base_url=self._base_url,
            default_headers=self._extra_headers or None,
            timeout=60.0,
        )

        messages: list[dict[str, str]] = [
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await client.chat.completions.create(
                    model=active_model,
                    messages=messages,  # type: ignore[arg-type]
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )
                content = (response.choices[0].message.content or "").strip()
                if not content:
                    raise ValueError(f"{self.provider_name} devolvió contenido vacío.")
                json_str = _extract_json_object(content)
                parsed = response_model.model_validate_json(json_str)
                return LLMResult(data=parsed, provider=self.provider_name, model=active_model)
            except RateLimitError as exc:
                raise LLMRateLimitError(
                    f"{self.provider_name} HTTP 429 / rate-limit ({active_model}): {exc}"
                ) from exc
            except APITimeoutError as exc:
                raise LLMTransientError(
                    f"{self.provider_name} TIMEOUT ({active_model}): {exc}",
                    reason_code="TIMEOUT",
                    retryable_same_provider=True,
                ) from exc
            except APIStatusError as exc:
                classified = classify_transient_llm_error(exc)
                if classified is not None:
                    kind, reason_code, retryable = classified
                    if kind == "rate_limit":
                        raise LLMRateLimitError(
                            f"{self.provider_name} HTTP 429 ({active_model}): {exc}"
                        ) from exc
                    raise LLMTransientError(
                        f"{self.provider_name} {reason_code} ({active_model}): {exc}",
                        reason_code=reason_code,
                        retryable_same_provider=retryable,
                    ) from exc
                last_error = exc
                break
            except APIConnectionError as exc:
                raise LLMTransientError(
                    f"{self.provider_name} CONNECTION_ERROR ({active_model}): {exc}",
                    reason_code="CONNECTION_ERROR",
                    retryable_same_provider=False,
                ) from exc
            except (ValidationError, json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Tu respuesta JSON anterior no cumplió el esquema Pydantic: {str(exc)[:600]}. "
                                "Corrige todos los campos y devuelve ÚNICAMENTE un objeto JSON válido."
                            ),
                        }
                    )
                    continue
                break
            except Exception as exc:
                classified = classify_transient_llm_error(exc)
                if classified is not None:
                    kind, reason_code, retryable = classified
                    if kind == "rate_limit":
                        raise LLMRateLimitError(
                            f"{self.provider_name} HTTP 429 ({active_model}): {exc}"
                        ) from exc
                    raise LLMTransientError(
                        f"{self.provider_name} {reason_code} ({active_model}): {exc}",
                        reason_code=reason_code,
                        retryable_same_provider=retryable,
                    ) from exc
                last_error = exc
                break

        raise LLMGenerationError(
            f"Error en proveedor '{self.provider_name}' ({active_model}): {last_error}"
        ) from last_error
