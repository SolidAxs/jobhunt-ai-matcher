"""Clasificador compartido de errores transitorios/recuperables para proveedores LLM."""

from __future__ import annotations

import asyncio
import re

import httpx
from openai import APIConnectionError, APITimeoutError

from app.core.exceptions import LLMRateLimitError, LLMTransientError

_RATE_LIMIT_MARKERS = (
    "429",
    "resource_exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "too many requests",
)

_UNAVAILABLE_503_MARKERS = (
    "503",
    "unavailable",
    "overloaded",
    "high demand",
    "service unavailable",
    "temporarily unavailable",
)

_TIMEOUT_MARKERS = (
    "timeout",
    "timed out",
    "deadline_exceeded",
    "deadline exceeded",
)

_CONNECTION_MARKERS = (
    "connection error",
    "connection reset",
    "connection refused",
    "connecterror",
    "network error",
    "remoteprotocolerror",
    "broken pipe",
    "eof occurred",
)

_SERVER_ERROR_CODE_RE = re.compile(r"\b(500|502|503|504)\b")


def _extract_status_code(exc: Exception) -> int | None:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.isdigit():
            return int(val)
    return None


def classify_transient_llm_error(exc: Exception) -> tuple[str, str, bool] | None:
    """Clasifica si una excepción LLM es recuperable con fallback.

    Retorna `(kind, reason_code, retryable_same_provider)` o `None` si no es transitoria:
    - `kind`: `"rate_limit"` | `"transient"`
    - `reason_code`: etiqueta breve para logs (ej. `"503 UNAVAILABLE"`, `"TIMEOUT"`, `"429 RESOURCE_EXHAUSTED"`)
    - `retryable_same_provider`: `True` para 503/overloaded/timeout (permite 1 reintento breve antes de cambiar)
    """
    if isinstance(exc, LLMRateLimitError):
        return ("rate_limit", "429 RESOURCE_EXHAUSTED", False)

    if isinstance(exc, LLMTransientError):
        return ("transient", exc.reason_code, exc.retryable_same_provider)

    status_code = _extract_status_code(exc)
    msg_lower = str(exc).lower()

    # 1. Rate-limit / HTTP 429
    if status_code == 429 or any(marker in msg_lower for marker in _RATE_LIMIT_MARKERS):
        return ("rate_limit", "429 RESOURCE_EXHAUSTED", False)

    # 2. HTTP 503 / UNAVAILABLE / overloaded / high demand (reintentable brevemente en mismo proveedor)
    if status_code == 503 or any(marker in msg_lower for marker in _UNAVAILABLE_503_MARKERS):
        return ("transient", "503 UNAVAILABLE", True)

    # 3. Timeouts (reintentable brevemente en mismo proveedor)
    if isinstance(
        exc,
        (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException, APITimeoutError),
    ) or any(marker in msg_lower for marker in _TIMEOUT_MARKERS):
        return ("transient", "TIMEOUT", True)

    # 4. Otros errores 5xx transitorios (500, 502, 504)
    if status_code in (500, 502, 504):
        return ("transient", f"{status_code} SERVER_ERROR", False)

    code_match = _SERVER_ERROR_CODE_RE.search(msg_lower)
    if code_match:
        matched_code = code_match.group(1)
        if matched_code == "503":
            return ("transient", "503 UNAVAILABLE", True)
        return ("transient", f"{matched_code} SERVER_ERROR", False)

    # 5. Errores de conexión / red
    if isinstance(
        exc,
        (ConnectionError, httpx.ConnectError, httpx.NetworkError, httpx.RemoteProtocolError, APIConnectionError),
    ) or any(marker in msg_lower for marker in _CONNECTION_MARKERS):
        return ("transient", "CONNECTION_ERROR", False)

    return None
