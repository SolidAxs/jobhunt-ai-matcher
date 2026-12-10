"""Adaptador Google Gemini usando google-genai SDK con Structured Outputs."""

from __future__ import annotations

import json
import re
from typing import TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.core.exceptions import (
    LLMGenerationError,
    LLMProviderNotConfiguredError,
    LLMRateLimitError,
)
from app.domain.ports.llm_provider import BaseLLMProvider, LLMResult

T = TypeVar("T", bound=BaseModel)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _strip_json_fences(raw: str) -> str:
    return _JSON_FENCE_RE.sub("", raw.strip()).strip()


def _is_rate_limit_exception(exc: Exception) -> bool:
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code == 429:
        return True
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "rate limit" in msg or "quota" in msg


class GeminiProvider(BaseLLMProvider):
    provider_name = "gemini"

    def __init__(self, *, api_key: str, default_model: str) -> None:
        self._api_key = api_key.strip()
        self._default_model = default_model.strip()

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model: str | None = None,
        temperature: float = 0.2,
    ) -> LLMResult[T]:
        if not self._api_key:
            raise LLMProviderNotConfiguredError("GEMINI_API_KEY no está configurada en backend/.env.")

        active_model = (model or self._default_model).strip()
        client = genai.Client(api_key=self._api_key)

        last_error: Exception | None = None
        prompt_to_send = user_prompt

        for attempt in range(2):
            try:
                config = types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                    response_mime_type="application/json",
                    response_schema=response_model,
                )
                response = await client.aio.models.generate_content(
                    model=active_model,
                    contents=prompt_to_send,
                    config=config,
                )
                raw_text = (response.text or "").strip()
                if not raw_text:
                    raise ValueError("Gemini devolvió una respuesta vacía.")
                cleaned = _strip_json_fences(raw_text)
                parsed = response_model.model_validate_json(cleaned)
                return LLMResult(data=parsed, provider="gemini", model=active_model)
            except Exception as exc:
                if _is_rate_limit_exception(exc):
                    raise LLMRateLimitError(f"Gemini HTTP 429 / cuota agotada ({active_model}): {exc}") from exc
                last_error = exc
                if attempt == 0 and isinstance(exc, (ValidationError, json.JSONDecodeError, ValueError)):
                    prompt_to_send = (
                        f"{user_prompt}\n\n"
                        f"[CORRECCIÓN OBLIGATORIA]: Tu JSON previo falló la validación Pydantic: {exc}. "
                        "Devuelve únicamente el objeto JSON válido completo."
                    )
                    continue
                break

        raise LLMGenerationError(f"Error en Gemini ({active_model}): {last_error}") from last_error
