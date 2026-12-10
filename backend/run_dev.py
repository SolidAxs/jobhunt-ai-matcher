"""Script de arranque seguro para Windows + Playwright (WindowsProactorEventLoopPolicy).

Evita el error `NotImplementedError` de `uvicorn --reload` en Windows (que fuerza SelectorEventLoop
e impide que Playwright lance subprocesos de Chromium).

Uso:
    backend\\.venv\\Scripts\\python.exe backend\\run_dev.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import uvicorn

BACKEND_ROOT = Path(__file__).resolve().parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    from app.api.main import app
    from app.core.config import get_settings

    settings = get_settings()
    config = uvicorn.Config(
        app=app,
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
        loop="asyncio",
        log_level="info",
    )
    server = uvicorn.Server(config)
    asyncio.run(server.serve())


if __name__ == "__main__":
    main()
