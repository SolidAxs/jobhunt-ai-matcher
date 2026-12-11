"""LLMRouter: registro multi-proveedor, selección dinámica, reintento breve y fallback ante errores transitorios."""

from __future__ import annotations

import asyncio
import logging
from typing import TypeVar

from pydantic import BaseModel

from app.core.config import LLMProviderType, Settings, VALID_PROVIDERS
from app.core.exceptions import (
    LLMProviderNotConfiguredError,
    LLMRateLimitError,
    LLMTransientError,
)
from app.domain.models.search import LLMProvidersResponse, LLMProviderStatus
from app.domain.ports.llm_provider import BaseLLMProvider, LLMResult
from app.infrastructure.llm.gemini_provider import GeminiProvider
from app.infrastructure.llm.openai_compatible_provider import OpenAICompatibleProvider
from app.infrastructure.llm.transient import classify_transient_llm_error

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_PROVIDER_LABELS: dict[LLMProviderType, str] = {
    "gemini": "Google Gemini",
    "groq": "Groq (OpenAI-Compatible)",
    "openrouter": "OpenRouter (:free / OpenAI-Compatible)",
    "openai": "OpenAI",
    "ollama": "Ollama (Local)",
}


class LLMRouter:
    """Gestiona los 5 proveedores LLM, oculta API keys y aplica fallback automático ante HTTP 429."""

    def __init__(
        self,
        settings: Settings,
        *,
        transient_retry_delay_s: float = 1.75,
    ) -> None:
        self._settings = settings
        self._transient_retry_delay_s = max(0.0, transient_retry_delay_s)
        self._overrides: dict[LLMProviderType, BaseLLMProvider] = {}
        self._adapters: dict[LLMProviderType, BaseLLMProvider] = {
            "gemini": GeminiProvider(
                api_key=settings.gemini_api_key,
                default_model=settings.gemini_model,
            ),
            "groq": OpenAICompatibleProvider(
                provider_name="groq",
                api_key=settings.groq_api_key,
                base_url=settings.groq_base_url,
                default_model=settings.groq_model,
                require_api_key=True,
            ),
            "openrouter": OpenAICompatibleProvider(
                provider_name="openrouter",
                api_key=settings.openrouter_api_key,
                base_url=settings.openrouter_base_url,
                default_model=settings.openrouter_model,
                require_api_key=True,
                extra_headers={
                    "HTTP-Referer": "http://localhost:5173",
                    "X-Title": "JobHunt AI Matcher",
                },
            ),
            "openai": OpenAICompatibleProvider(
                provider_name="openai",
                api_key=settings.openai_api_key,
                base_url=settings.openai_base_url,
                default_model=settings.openai_model,
                require_api_key=True,
            ),
            "ollama": OpenAICompatibleProvider(
                provider_name="ollama",
                api_key="ollama-local",
                base_url=settings.ollama_base_url,
                default_model=settings.ollama_model,
                require_api_key=False,
            ),
        }

    def register_provider(self, provider: LLMProviderType, adapter: BaseLLMProvider) -> None:
        """Permite inyectar mocks deterministas en tests sin consumir tokens."""
        self._overrides[provider] = adapter

    def is_configured(self, provider: LLMProviderType) -> bool:
        if provider in self._overrides:
            return True
        return self._settings.is_provider_configured(provider)

    def get_provider(self, provider: LLMProviderType) -> BaseLLMProvider:
        if provider in self._overrides:
            return self._overrides[provider]
        return self._adapters[provider]

    def list_providers(self) -> LLMProvidersResponse:
        statuses = [
            LLMProviderStatus(
                provider=prov,
                label=_PROVIDER_LABELS[prov],
                default_model=self._settings.default_model_for(prov),
                configured=self.is_configured(prov),
                is_local=(prov == "ollama"),
            )
            for prov in VALID_PROVIDERS
        ]
        return LLMProvidersResponse(
            default_provider=self._settings.default_llm_provider,
            fallback_order=self._settings.fallback_provider_list,
            providers=statuses,
        )

    def _build_execution_chain(
        self,
        requested_provider: LLMProviderType | None,
    ) -> list[LLMProviderType]:
        primary: LLMProviderType = requested_provider or self._settings.default_llm_provider
        if not self.is_configured(primary):
            # Si el usuario pidió explícitamente uno no configurado, fallamos claro.
            if requested_provider is not None:
                raise LLMProviderNotConfiguredError(
                    f"El proveedor '{primary}' no está configurado en backend/.env."
                )
            # Si el default no está configurado, intentamos con el orden de fallback configurado
            configured_fallbacks = [
                p for p in self._settings.fallback_provider_list if self.is_configured(p)
            ]
            if not configured_fallbacks:
                raise LLMProviderNotConfiguredError(
                    "Ningún proveedor LLM está configurado en backend/.env. "
                    "Configura al menos una API key (Gemini, Groq, OpenRouter, OpenAI) o activa OLLAMA_ENABLED=true."
                )
            return configured_fallbacks

        chain: list[LLMProviderType] = [primary]
        for candidate in self._settings.fallback_provider_list:
            if candidate not in chain and self.is_configured(candidate):
                chain.append(candidate)
        return chain

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        provider_override: LLMProviderType | None = None,
        model_override: str | None = None,
        temperature: float = 0.2,
    ) -> LLMResult[T]:
        chain = self._build_execution_chain(provider_override)
        recoverable_errors: list[tuple[str, str]] = []

        for idx, provider_name in enumerate(chain):
            adapter = self.get_provider(provider_name)
            # Solo aplicar model_override al proveedor principal; los fallbacks usan su modelo por defecto
            selected_model = model_override if idx == 0 else None
            next_provider = chain[idx + 1] if idx + 1 < len(chain) else None

            try:
                return await adapter.generate_structured(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=response_model,
                    model=selected_model,
                    temperature=temperature,
                )
            except Exception as exc:
                classified = classify_transient_llm_error(exc)
                if classified is None:
                    raise

                kind, reason_code, retryable = classified
                final_exc: Exception = exc

                # 1 reintento breve (1.5s-2s) sobre el mismo proveedor si es 503/timeout
                if retryable:
                    retry_msg = (
                        f"[LLM Retry] {provider_name} ({reason_code}) -> "
                        f"reintentando mismo proveedor en {self._transient_retry_delay_s:.2f}s"
                    )
                    logger.warning("%s | detalle: %s", retry_msg, exc)
                    if self._transient_retry_delay_s > 0:
                        await asyncio.sleep(self._transient_retry_delay_s)
                    try:
                        return await adapter.generate_structured(
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            response_model=response_model,
                            model=selected_model,
                            temperature=temperature,
                        )
                    except Exception as retry_exc:
                        retry_classified = classify_transient_llm_error(retry_exc)
                        if retry_classified is None:
                            raise
                        kind, reason_code, _ = retry_classified
                        final_exc = retry_exc

                if next_provider is not None:
                    fb_msg = f"[LLM Fallback] {provider_name} ({reason_code}) -> fallback a {next_provider}"
                    logger.warning("%s | detalle: %s", fb_msg, final_exc)
                    print(fb_msg, flush=True)
                else:
                    end_msg = (
                        f"[LLM Fallback] {provider_name} ({reason_code}) sin más proveedores en LLM_FALLBACK_ORDER"
                    )
                    logger.warning("%s | detalle: %s", end_msg, final_exc)
                    print(end_msg, flush=True)

                recoverable_errors.append((kind, f"{provider_name} ({reason_code}): {final_exc}"))
                continue

        summary = " | ".join(msg for _kind, msg in recoverable_errors)
        if recoverable_errors and all(kind == "rate_limit" for kind, _msg in recoverable_errors):
            raise LLMRateLimitError(
                f"Todos los proveedores LLM configurados agotaron cuota (HTTP 429): {summary}"
            )
        raise LLMTransientError(
            f"Todos los proveedores LLM configurados fallaron por errores transitorios: {summary}",
            reason_code="ALL_PROVIDERS_FAILED",
            retryable_same_provider=False,
        )
