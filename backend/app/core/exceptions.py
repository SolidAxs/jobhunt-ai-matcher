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


class VeracityViolationError(JobHuntError):
    """Violación detectada contra hard_constraints de base_cv.yaml."""


class PDFGenerationError(JobHuntError):
    """Error durante el renderizado o post-procesado PDF."""


class URLFetchBlockedError(JobHuntError):
    """La URL manual fue bloqueada por CAPTCHA/Cloudflare o falló la extracción."""
