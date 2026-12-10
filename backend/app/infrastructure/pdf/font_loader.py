"""Cargador offline de fuentes Inter (.ttf) a data URIs Base64 cacheados en memoria."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from app.core.exceptions import PDFGenerationError
from app.core.paths import FONTS_DIR

FONT_SPECS: tuple[tuple[str, int], ...] = (
    ("Inter-Regular.ttf", 400),
    ("Inter-Medium.ttf", 500),
    ("Inter-SemiBold.ttf", 600),
    ("Inter-Bold.ttf", 700),
)

_VALID_TTF_HEADERS = (b"\x00\x01\x00\x00", b"true", b"OTTO")


def check_fonts_ready(fonts_dir: Path = FONTS_DIR) -> bool:
    for filename, _weight in FONT_SPECS:
        path = fonts_dir / filename
        if not path.exists():
            return False
        head = path.read_bytes()[:4]
        if head not in _VALID_TTF_HEADERS:
            return False
    return True


@lru_cache(maxsize=2)
def build_embedded_font_face_css(fonts_dir: Path = FONTS_DIR) -> str:
    """Genera bloques @font-face embebidos como data:font/ttf;base64 para operar 100% offline."""
    blocks: list[str] = []
    for filename, weight in FONT_SPECS:
        path = fonts_dir / filename
        if not path.exists():
            raise PDFGenerationError(
                f"Falta la fuente offline requerida: {path}. "
                "Ejecuta `python backend/scripts/download_fonts.py`."
            )
        raw = path.read_bytes()
        if raw[:4] not in _VALID_TTF_HEADERS:
            raise PDFGenerationError(f"La fuente {path} no es un archivo TrueType/OpenType válido.")
        encoded = base64.b64encode(raw).decode("ascii")
        blocks.append(
            "@font-face {\n"
            "  font-family: 'Inter';\n"
            f"  src: url('data:font/ttf;base64,{encoded}') format('truetype');\n"
            f"  font-weight: {weight};\n"
            "  font-style: normal;\n"
            "  font-display: block;\n"
            "}"
        )
    return "\n\n".join(blocks)
