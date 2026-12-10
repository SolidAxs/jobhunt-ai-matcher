"""Post-procesador pypdf para inyectar metadatos estándar ATS (/Title, /Author, /Subject, /Keywords)."""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter


def write_pdf_with_metadata(
    *,
    pdf_bytes: bytes,
    output_path: Path,
    title: str,
    author: str,
    subject: str,
    keywords: list[str],
    creator: str = "JobHunt AI Matcher & ATS Generator",
) -> int:
    """Escribe el PDF final en disco inyectando metadatos estándar y retorna el tamaño en bytes."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    writer.append(reader)

    clean_keywords = ", ".join(dict.fromkeys(k.strip() for k in keywords if k.strip()))
    writer.add_metadata(
        {
            "/Title": title,
            "/Author": author,
            "/Subject": subject,
            "/Keywords": clean_keywords,
            "/Creator": creator,
            "/Producer": "JobHunt AI Matcher (Playwright + pypdf)",
        }
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as handle:
        writer.write(handle)

    return output_path.stat().st_size
