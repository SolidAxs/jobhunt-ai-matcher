"""Excepciones tipadas de dominio y aplicación."""

from __future__ import annotations


class JobHuntError(Exception):
    """Base de excepciones controladas de la aplicación."""


class ConfigValidationError(JobHuntError):
    """Error al leer o validar base_cv.yaml o synonyms_map.json."""


class NotFoundError(JobHuntError):
    """Recurso no encontrado en base de datos o almacenamiento."""


class LLMProviderNotConfiguredError(JobHuntError):
    """Proveedor de IA no configurado o credenciales faltantes."""


class LLMRateLimitError(JobHuntError):
    """Error HTTP 429 o límite de cuota del proveedor LLM."""


class LLMGenerationError(JobHuntError):
    """Error al generar o validar salida estructurada de un LLM."""


class LLMTransientError(LLMGenerationError):
    """Error transitorio recuperable del proveedor LLM (500/502/503/504, UNAVAILABLE, timeout o red)."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "TRANSIENT",
        retryable_same_provider: bool = False,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.retryable_same_provider = retryable_same_provider


class VeracityViolationError(JobHuntError):
    """Violación detectada contra hard_constraints de base_cv.yaml."""


class PDFGenerationError(JobHuntError):
    """Error durante el renderizado o post-procesado PDF."""


class URLFetchBlockedError(JobHuntError):
    """La URL manual fue bloqueada por CAPTCHA/Cloudflare o falló la extracción."""


class ScraperError(JobHuntError):
    """Error estructurado en un adaptador de scraping con evidencia opcional en storage/debug."""

    def __init__(
        self,
        message: str,
        *,
        portal: str,
        target_url: str,
        error_type: str,
        screenshot_path: str | None = None,
        html_path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.portal = portal
        self.target_url = target_url
        self.error_type = error_type
        self.screenshot_path = screenshot_path
        self.html_path = html_path
