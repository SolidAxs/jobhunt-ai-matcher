"""LLMRouter: registro multi-proveedor, selección dinámica, reintento breve y fallback ante errores transitorios."""

from __future__ import annotations

import asyncio
import logging
import math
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
from app.infrastructure.llm.openai_compatible_provider import (
    OpenAICompatibleProvider,
    build_compact_json_schema,
)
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


def estimate_approx_tokens(
    system_prompt: str,
    user_prompt: str,
    response_model: type[BaseModel] | None = None,
    provider: LLMProviderType | None = None,
) -> int:
    """Estima tokens aproximados de entrada (~3.5 chars/token, conservador para ES/EN + YAML/JSON)."""
    total_chars = len(system_prompt) + len(user_prompt)
    if response_model is not None and provider != "gemini":
        total_chars += len(build_compact_json_schema(response_model))
    return max(1, math.ceil(total_chars / 3.5))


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

    def resolve_model(
        self,
        provider: LLMProviderType,
        model_override: str | None = None,
    ) -> str:
        """Resuelve el modelo efectivo para `provider`: override explícito o default de ESE proveedor."""
        if model_override and model_override.strip():
            return model_override.strip()
        adapter = self.get_provider(provider)
        adapter_default = getattr(adapter, "default_model", None) or getattr(adapter, "_default_model", None)
        if isinstance(adapter_default, str) and adapter_default.strip():
            return adapter_default.strip()
        return self._settings.default_model_for(provider).strip()

    def _build_execution_chain(
        self,
        requested_provider: LLMProviderType | None,
        *,
        allow_fallback: bool,
    ) -> list[LLMProviderType]:
        primary: LLMProviderType = requested_provider or self._settings.default_llm_provider
        if not self.is_configured(primary):
            # Si el usuario pidió explícitamente uno no configurado o sin fallback, fallamos claro.
            if requested_provider is not None or not allow_fallback:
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

        if not allow_fallback:
            return [primary]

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
        allow_fallback: bool | None = None,
    ) -> LLMResult[T]:
        requested_provider: LLMProviderType | None = None
        if isinstance(provider_override, str) and provider_override.strip():
            requested_provider = provider_override.strip().lower()  # type: ignore[assignment]
        requested_model: str | None = (
            model_override.strip() if isinstance(model_override, str) and model_override.strip() else None
        )

        # Cuando el usuario especifica explícitamente `llm_provider`, desactivamos el fallback
        # silencioso a otros proveedores (ej. groq) para propagar siempre el error real elegido.
        effective_allow_fallback = (
            (requested_provider is None) if allow_fallback is None else allow_fallback
        )
        chain = self._build_execution_chain(
            requested_provider,
            allow_fallback=effective_allow_fallback,
        )
        recoverable_errors: list[tuple[str, str]] = []

        for idx, provider_name in enumerate(chain):
            adapter = self.get_provider(provider_name)
            # Solo aplicar model_override al proveedor principal; los fallbacks usan su modelo por defecto
            resolved_model = self.resolve_model(
                provider_name,
                requested_model if idx == 0 else None,
            )
            approx_tokens = estimate_approx_tokens(
                system_prompt,
                user_prompt,
                response_model=response_model,
                provider=provider_name,
            )
            logger.info(
                "requested=(%s, %s) -> resolved=(%s, %s) | approx_tokens=%d | response_model=%s | allow_fallback=%s",
                requested_provider,
                requested_model,
                provider_name,
                resolved_model,
                approx_tokens,
                response_model.__name__,
                effective_allow_fallback,
            )
            next_provider = chain[idx + 1] if idx + 1 < len(chain) else None

            try:
                return await adapter.generate_structured(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=response_model,
                    model=resolved_model,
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
                            model=resolved_model,
                            temperature=temperature,
                        )
                    except Exception as retry_exc:
                        retry_classified = classify_transient_llm_error(retry_exc)
                        if retry_classified is None:
                            raise
                        kind, reason_code, _ = retry_classified
                        final_exc = retry_exc

                if not effective_allow_fallback:
                    logger.error(
                        "[LLM Explicit Error] %s (%s) falló sin fallback: %s",
                        provider_name,
                        resolved_model,
                        final_exc,
                    )
                    raise final_exc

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
