"""Configuración tipada mediante Pydantic Settings leyendo backend/.env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import BACKEND_DIR, DB_PATH

LLMProviderType = Literal["gemini", "groq", "openrouter", "openai", "ollama"]
VALID_PROVIDERS: tuple[LLMProviderType, ...] = (
    "gemini",
    "groq",
    "openrouter",
    "openai",
    "ollama",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM Multi-Provider
    default_llm_provider: LLMProviderType = Field(default="gemini")
    llm_fallback_order: str = Field(default="gemini,groq,openrouter")

    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-2.5-flash")

    groq_api_key: str = Field(default="")
    groq_base_url: str = Field(default="https://api.groq.com/openai/v1")
    groq_model: str = Field(default="openai/gpt-oss-120b")

    openrouter_api_key: str = Field(default="")
    openrouter_base_url: str = Field(default="https://openrouter.ai/api/v1")
    openrouter_model: str = Field(default="meta-llama/llama-3.3-70b-instruct:free")

    openai_api_key: str = Field(default="")
    openai_base_url: str = Field(default="https://api.openai.com/v1")
    openai_model: str = Field(default="gpt-4o-mini")

    ollama_enabled: bool = Field(default=False)
    ollama_base_url: str = Field(default="http://localhost:11434/v1")
    ollama_model: str = Field(default="qwen2.5:7b")

    # App & Server
    app_env: str = Field(default="development")
    api_host: str = Field(default="127.0.0.1")
    api_port: int = Field(default=8000)
    cors_origins: str = Field(default="http://localhost:5173")

    # Database
    database_url: str = Field(default=f"sqlite+aiosqlite:///{DB_PATH.as_posix()}")

    # Scraping Defaults
    playwright_scraper_headless: bool = Field(default=True)
    scraper_nav_timeout_ms: int = Field(default=25000)
    scraper_max_results_per_portal: int = Field(default=15)
    indeed_cdp_url: str = Field(
        default="",
        validation_alias=AliasChoices("INDEED_CDP_URL", "indeed_cdp_url"),
    )

    @field_validator("indeed_cdp_url", mode="before")
    @classmethod
    def _normalize_indeed_cdp_url(cls, value: str | None) -> str:
        if value is None:
            return ""
        return str(value).strip().rstrip("/")

    @field_validator("default_llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: str) -> str:
        return str(value).strip().lower()

    @property
    def INDEED_CDP_URL(self) -> str:
        return self.indeed_cdp_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def fallback_provider_list(self) -> list[LLMProviderType]:
        items: list[LLMProviderType] = []
        for raw in self.llm_fallback_order.split(","):
            candidate = raw.strip().lower()
            if candidate in VALID_PROVIDERS and candidate not in items:
                items.append(candidate)  # type: ignore[arg-type]
        return items

    def is_provider_configured(self, provider: LLMProviderType) -> bool:
        if provider == "gemini":
            return bool(self.gemini_api_key.strip())
        if provider == "groq":
            return bool(self.groq_api_key.strip())
        if provider == "openrouter":
            return bool(self.openrouter_api_key.strip())
        if provider == "openai":
            return bool(self.openai_api_key.strip())
        if provider == "ollama":
            return bool(self.ollama_enabled and self.ollama_base_url.strip())
        return False

    def default_model_for(self, provider: LLMProviderType) -> str:
        mapping: dict[LLMProviderType, str] = {
            "gemini": self.gemini_model,
            "groq": self.groq_model,
            "openrouter": self.openrouter_model,
            "openai": self.openai_model,
            "ollama": self.ollama_model,
        }
        return mapping[provider]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
