"""Descarga reproducible de fuentes TrueType offline (.ttf) de Inter (400, 500, 600, 700).

Guarda los archivos en:
    backend/app/infrastructure/pdf/templates/fonts/
        - Inter-Regular.ttf
        - Inter-Medium.ttf
        - Inter-SemiBold.ttf
        - Inter-Bold.ttf

Uso:
    python backend/scripts/download_fonts.py
"""

from __future__ import annotations

import io
import sys
import urllib.request
import zipfile
from pathlib import Path

FONTS_DIR = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "infrastructure"
    / "pdf"
    / "templates"
    / "fonts"
)

REQUIRED_FONTS: dict[str, list[str]] = {
    "Inter-Regular.ttf": [
        "https://github.com/google/fonts/raw/main/ofl/inter/static/Inter_18pt-Regular.ttf",
        "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-Regular.ttf",
    ],
    "Inter-Medium.ttf": [
        "https://github.com/google/fonts/raw/main/ofl/inter/static/Inter_18pt-Medium.ttf",
        "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-Medium.ttf",
    ],
    "Inter-SemiBold.ttf": [
        "https://github.com/google/fonts/raw/main/ofl/inter/static/Inter_18pt-SemiBold.ttf",
        "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-SemiBold.ttf",
    ],
    "Inter-Bold.ttf": [
        "https://github.com/google/fonts/raw/main/ofl/inter/static/Inter_18pt-Bold.ttf",
        "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-Bold.ttf",
    ],
}

# Fallback: release oficial de rsms/inter (ZIP con archivos TTF estáticos en extras/ttf/)
INTER_RELEASE_ZIP_URLS = [
    "https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip",
    "https://github.com/rsms/inter/releases/download/v4.0/Inter-4.0.zip",
]

VALID_TTF_HEADERS = (b"\x00\x01\x00\x00", b"true", b"OTTO")


def _is_valid_ttf(data: bytes) -> bool:
    return len(data) > 10_000 and data[:4] in VALID_TTF_HEADERS


def _download_bytes(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "JobHunt-AI-Matcher-FontDownloader/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _extract_from_release_zip(missing_files: list[str]) -> dict[str, bytes]:
    extracted: dict[str, bytes] = {}
    target_names = set(missing_files)
    # También aceptamos nombres tipo Inter_18pt-Regular.ttf o InterDisplay-Regular.ttf
    alt_map = {
        f"Inter_18pt-{name.split('-', 1)[1]}": name for name in missing_files
    }
    alt_map.update({name: name for name in missing_files})

    for zip_url in INTER_RELEASE_ZIP_URLS:
        try:
            print(f"[INFO] Intentando fallback ZIP oficial: {zip_url}")
            raw_zip = _download_bytes(zip_url, timeout=60)
            with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                for member in zf.namelist():
                    base = Path(member).name
                    if base in alt_map and alt_map[base] in target_names:
                        canonical = alt_map[base]
                        if canonical in extracted:
                            continue
                        data = zf.read(member)
                        if _is_valid_ttf(data):
                            extracted[canonical] = data
                            print(f"[OK] Extraído {canonical} desde {member}")
            if len(extracted) == len(missing_files):
                return extracted
        except Exception as exc:
            print(f"[WARN] Falló fallback ZIP {zip_url}: {exc}")
    return extracted


def download_inter_fonts(force: bool = False) -> bool:
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    missing: list[str] = []

    for filename, urls in REQUIRED_FONTS.items():
        dest = FONTS_DIR / filename
        if dest.exists() and not force and _is_valid_ttf(dest.read_bytes()):
            print(f"[SKIP] {filename} ya existe y es válido ({dest.stat().st_size:,} bytes)")
            continue

        downloaded = False
        for url in urls:
            try:
                print(f"[GET] Descargando {filename} desde {url} ...")
                data = _download_bytes(url)
                if _is_valid_ttf(data):
                    dest.write_bytes(data)
                    print(f"[OK] Guardado {filename} ({len(data):,} bytes)")
                    downloaded = True
                    break
                print(f"[WARN] Archivo descargado desde {url} no tiene cabecera TTF válida.")
            except Exception as exc:
                print(f"[WARN] Error descargando {url}: {exc}")

        if not downloaded:
            missing.append(filename)

    if missing:
        recovered = _extract_from_release_zip(missing)
        for filename, data in recovered.items():
            dest = FONTS_DIR / filename
            dest.write_bytes(data)
            print(f"[OK] Guardado {filename} ({len(data):,} bytes)")

    all_ok = True
    for filename in REQUIRED_FONTS:
        dest = FONTS_DIR / filename
        if not dest.exists() or not _is_valid_ttf(dest.read_bytes()):
            print(f"[ERROR] Falta fuente válida: {dest}")
            all_ok = False
    return all_ok


if __name__ == "__main__":
    force_flag = "--force" in sys.argv
    success = download_inter_fonts(force=force_flag)
    if not success:
        sys.exit(1)
    print(f"[DONE] Todas las fuentes Inter están listas en: {FONTS_DIR}")
