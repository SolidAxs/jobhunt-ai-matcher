"""Resolución segura de rutas del monorepo y sanitización de nombres en Windows."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = PROJECT_ROOT / "backend"
CONFIG_DIR = PROJECT_ROOT / "config"
BASE_CV_PATH = CONFIG_DIR / "base_cv.yaml"
SYNONYMS_MAP_PATH = CONFIG_DIR / "synonyms_map.json"

STORAGE_DIR = PROJECT_ROOT / "storage"
DB_DIR = STORAGE_DIR / "db"
DB_PATH = DB_DIR / "jobhunt.db"
DEBUG_DIR = STORAGE_DIR / "debug"
OUTPUTS_DIR = STORAGE_DIR / "outputs"
BROWSER_PROFILES_DIR = STORAGE_DIR / "browser_profiles"

TEMPLATES_DIR = BACKEND_DIR / "app" / "infrastructure" / "pdf" / "templates"
FONTS_DIR = TEMPLATES_DIR / "fonts"

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def ensure_storage_dirs() -> None:
    """Crea los directorios de almacenamiento si no existen."""
    for directory in (DB_DIR, DEBUG_DIR, OUTPUTS_DIR, BROWSER_PROFILES_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def sanitize_filename_segment(value: str, max_length: int = 40, fallback: str = "Oferta") -> str:
    """Sanitiza texto para carpetas y archivos seguros en Windows."""
    if not value or not value.strip():
        return fallback
    normalized = unicodedata.normalize("NFKD", value)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", ascii_only)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", cleaned).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        return fallback
    cleaned = cleaned[:max_length].rstrip("_")
    if cleaned.upper() in _WINDOWS_RESERVED:
        cleaned = f"{cleaned}_doc"
    return cleaned or fallback
