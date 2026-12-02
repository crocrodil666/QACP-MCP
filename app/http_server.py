"""Streamable HTTP transport for QACP.

POST /mcp  : stateless MCP JSON-RPC 2.0 (initialize, tools/list, tools/call, ping)
GET  /mcp  : SSE compatibility stream with a heartbeat
GET  /healthz : liveness + configuration summary

Optional bearer auth: set MCP_AUTH_TOKEN. If MCP_ALLOW_ANONYMOUS=true (default)
requests without a token are still accepted so the QAC Lab marketplace bridge,
which sends no auth header, can use the public read-only tools.
"""
from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from . import skills, storage
from .config import (LATEST_PROTOCOL, MODEL_INFO, PROTOCOL_VERSIONS, SERVER_NAME,
                     SERVER_TITLE, SERVER_VERSION, SETTINGS)
from .registry import TOOLS, call_tool, list_tools, server_instructions

app = FastAPI(title=SERVER_TITLE, version=SERVER_VERSION,
              description="Quantum Agentic Cybernetic Power MCP server")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"], expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"])

_STARTED = False


@app.on_event("startup")
def _startup() -> None:
    global _STARTED
    SETTINGS.ensure_dirs()
    storage.connect()
    skills.seed_bundled()
    _STARTED = True


def _auth_ok(request: Request) -> tuple[bool, str]:
    token = SETTINGS.mcp_auth_token
    if not token:
        return True, "open (MCP_AUTH_TOKEN not set)"
    supplied = ""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        supplied = auth[7:].strip()
    supplied = supplied or request.query_params.get("token", "")
    if supplied and secrets.compare_digest(supplied, token):
        return True, "bearer"
    if SETTINGS.allow_anonymous:
        return True, "anonymous (allowed for marketplace compatibility)"
    return False, "missing or invalid bearer token"


def _error(rid: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": err}


def _legacy_call(name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Map the QAC Lab bridge's legacy tool names onto this server's catalog.

    The lab's own UI probes `ping` and `getHealth`, and its chat bridge falls
    back to `askCaptain` when its local model is unavailable. Keeping those
    names working means the marketplace bridge can install this plugin without
    a translation layer on the lab side.
    """
    lowered = name.strip().lower()
    if lowered == "ping":
        return "ping", args
    if lowered in {"gethealth", "health", "get_health"}:
        return "get_server_info", args
    if lowered in {"askcaptain", "ask_captain"}:
        question = args.get("question") or args.get("message") or args.get("objective") or ""
        return "ask_hermes", {"question": str(question), "context": str(args.get("context") or "")}
    return name, args


def _handle(req: dict[str, Any]) -> dict[str, Any] | None:
    rid = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}
    if req.get("jsonrpc") != "2.0":
        return _error(rid, -32600, "invalid JSON-RPC 2.0 request")
    if method == "initialize":
        requested = str(params.get("protocolVersion", LATEST_PROTOCOL))
        version = requested if requested in PROTOCOL_VERSIONS else LATEST_PROTOCOL
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": SERVER_VERSION},
            "instructions": server_instructions(),
        }}
    if method in {"notifications/initialized", "initialized"} or rid is None:
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": list_tools()}}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _error(rid, -32602, "arguments must be an object")
        name, args = _legacy_call(str(name), args)
        if name == "ping":
            result = {"ok": True, "tool": "ping", "summary": "pong: qacp-mcp is reachable",
                      "data": {"server": SERVER_NAME, "version": SERVER_VERSION,
                               "tools": len(TOOLS)}, "warnings": [], "provenance": [],
                      "metrics": {}, "chart": None, "next_steps": []}
        else:
            result = call_tool(name, args)
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": json.dumps(result, indent=2, default=str)}],
            "structuredContent": result,
            "isError": not bool(result.get("ok", False)),
        }}
    if method in {"resources/list", "prompts/list"}:
        return {"jsonrpc": "2.0", "id": rid, "result": {method.split("/")[0]: []}}
    return _error(rid, -32601, f"method not found: {method}")


@app.post("/mcp")
async def mcp_post(request: Request) -> JSONResponse:
    ok, reason = _auth_ok(request)
    if not ok:
        return JSONResponse(_error(None, -32001, "unauthorized", reason), status_code=401,
                            headers={"WWW-Authenticate": "Bearer",
                                     "Access-Control-Allow-Origin": "*"})
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(_error(None, -32700, "parse error"), status_code=400,
                            headers={"Access-Control-Allow-Origin": "*"})
    payload = body if isinstance(body, list) else [body]
    out = []
    for item in payload:
        if not isinstance(item, dict):
            out.append(_error(None, -32600, "invalid request"))
            continue
        res = await asyncio.to_thread(_handle, item)
        if res is not None:
            out.append(res)
    headers = {"Mcp-Session-Id": "qacp-stateless", "MCP-Protocol-Version": LATEST_PROTOCOL,
               "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"}
    if not out:
        return JSONResponse(status_code=202, content=None, headers=headers)
    return JSONResponse(out if isinstance(body, list) else out[0], headers=headers)


@app.get("/mcp")
async def mcp_sse(request: Request):
    ok, reason = _auth_ok(request)
    if not ok:
        return JSONResponse(_error(None, -32001, "unauthorized", reason), status_code=401)

    async def stream():
        yield ": qacp-mcp streamable http; POST JSON-RPC to this endpoint\n\n"
        for _ in range(3600):
            if await request.is_disconnected():
                break
            await asyncio.sleep(15)
            yield ": heartbeat\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    st = storage.storage_stats()
    return {
        "ok": True, "service": SERVER_NAME, "title": SERVER_TITLE, "version": SERVER_VERSION,
        "publisher": "OneNess Technologies", "tools": len(TOOLS),
        "model_configured": MODEL_INFO["configured"], "model": SETTINGS.ollama_model,
        "mcp": "/mcp", "public_base_url": SETTINGS.public_base_url,
        "storage": st,
        "auth": "bearer supported; anonymous allowed" if SETTINGS.allow_anonymous else "bearer required",
        "started": _STARTED,
    }


@app.get("/")
def index() -> dict[str, Any]:
    return {"service": SERVER_TITLE, "publisher": "OneNess Technologies",
            "mcp_endpoint": "/mcp", "health": "/healthz", "tools": len(TOOLS),
            "docs": "POST JSON-RPC 2.0 to /mcp; GET /healthz for liveness",
            "install": "publish this /mcp URL in the QAC Lab marketplace"}


def main() -> None:
    import uvicorn
    uvicorn.run("app.http_server:app", host="0.0.0.0", port=SETTINGS.port, workers=1)

