"""LLMRouter: registro multi-proveedor, selección dinámica por request y fallback ante HTTP 429."""

from __future__ import annotations

import logging
from typing import TypeVar

from pydantic import BaseModel

from app.core.config import LLMProviderType, Settings, VALID_PROVIDERS
from app.core.exceptions import (
    LLMGenerationError,
    LLMProviderNotConfiguredError,
    LLMRateLimitError,
)
from app.domain.models.search import LLMProvidersResponse, LLMProviderStatus
from app.domain.ports.llm_provider import BaseLLMProvider, LLMResult
from app.infrastructure.llm.gemini_provider import GeminiProvider
from app.infrastructure.llm.openai_compatible_provider import OpenAICompatibleProvider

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

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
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
        rate_limit_errors: list[str] = []

        for idx, provider_name in enumerate(chain):
            adapter = self.get_provider(provider_name)
            # Solo aplicar model_override al proveedor principal; los fallbacks usan su modelo por defecto
            selected_model = model_override if idx == 0 else None
            try:
                return await adapter.generate_structured(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=response_model,
                    model=selected_model,
                    temperature=temperature,
                )
            except LLMRateLimitError as exc:
                logger.warning(
                    "Rate limit / HTTP 429 en proveedor '%s': %s. Intentando fallback...",
                    provider_name,
                    exc,
                )
                rate_limit_errors.append(f"{provider_name}: {exc}")
                continue

        raise LLMRateLimitError(
            "Todos los proveedores LLM configurados agotaron cuota (HTTP 429): "
            + " | ".join(rate_limit_errors)
        )
