#!/usr/bin/env python3
"""QACP entrypoint.

    python server.py          # HTTP on 0.0.0.0:$PORT (Render) with /mcp and /healthz
    python server.py --stdio  # local stdio transport for MCP clients

Set PUBLIC_BASE_URL to the public origin and DEEPSEEK_API_KEY for Hermes.
"""
from __future__ import annotations

import argparse
import sys

from app.config import SERVER_NAME, SERVER_TITLE, SERVER_VERSION, SETTINGS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{SERVER_TITLE} ({SERVER_NAME})")
    parser.add_argument("--stdio", action="store_true", help="run the local stdio transport")
    parser.add_argument("--port", type=int, default=SETTINGS.port, help="HTTP port")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{SERVER_NAME} {SERVER_VERSION}")
        return 0
    if args.stdio:
        from app.stdio_server import main as stdio_main
        stdio_main()
        return 0
    import uvicorn
    from app import http_server  # noqa: F401  (import registers the app)
    from app.registry import TOOLS
    print(f"{SERVER_TITLE} v{SERVER_VERSION}: {len(TOOLS)} tools on port {SETTINGS.port}", flush=True)
    uvicorn.run("app.http_server:app", host="0.0.0.0", port=args.port, workers=1, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
