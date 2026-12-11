"""Run the MCP gateway: `python -m raas_mcp` (port from RAAS_MCP_PORT, default 8090)."""

from __future__ import annotations

import logging
import os

import uvicorn

from raas_core.settings import get_settings
from raas_mcp.app import create_app


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    uvicorn.run(
        create_app(),
        host=os.environ.get("RAAS_MCP_HOST", "0.0.0.0"),  # noqa: S104 - container port
        port=int(os.environ.get("RAAS_MCP_PORT", "8090")),
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
