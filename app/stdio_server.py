"""Local stdio transport using the official MCP Python SDK."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from . import skills, storage
from .config import SERVER_NAME, SERVER_TITLE, SERVER_VERSION
from .registry import call_tool, list_tools, server_instructions

server = Server(SERVER_NAME)


@server.list_tools()
async def _list_tools() -> list[types.Tool]:
    return [types.Tool(name=t["name"], description=t["description"],
                       inputSchema=t["inputSchema"]) for t in list_tools()]


@server.call_tool()
async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[types.TextContent]:
    result = await asyncio.to_thread(call_tool, name, arguments or {})
    return [types.TextContent(type="text", text=json.dumps(result, indent=2, default=str))]


async def _run() -> None:
    storage.connect()
    skills.seed_bundled()
    options = server.create_initialization_options()
    options.server_name = SERVER_NAME  # type: ignore[attr-defined]
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, options)


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
