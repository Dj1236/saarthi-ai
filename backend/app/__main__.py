"""Run the API: ``uv run python -m app``."""

from __future__ import annotations

import ipaddress
import logging

import uvicorn

from app.config import Settings
from app.logging import configure_logging


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    if not _is_loopback(settings.host):
        logging.getLogger("saarthi").warning(
            "binding_non_loopback",
            extra={"host": settings.host, "note": "V1 has no authentication; see SECURITY.md"},
        )
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
