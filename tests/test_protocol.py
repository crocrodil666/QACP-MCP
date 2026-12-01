"""Protocol, auth, CORS and persistence tests for the QACP HTTP server."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "pytest-protocol"


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _start(port: int, extra_env: dict[str, str] | None = None):
    env = {**os.environ, "PORT": str(port), "DATA_DIR": str(DATA),
           "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}", "MCP_AUTH_TOKEN": "",
           "MCP_ALLOW_ANONYMOUS": "true", **(extra_env or {})}
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            if httpx.get(base + "/healthz", timeout=2).status_code == 200:
                return proc, base
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError("server did not start")


def _stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="module")
def server():
    port = _port()
    proc, base = _start(port)
    yield base
    _stop(proc)


def rpc(base, method, params=None, rid=1, headers=None):
    return httpx.post(base + "/mcp", json={"jsonrpc": "2.0", "id": rid, "method": method,
                                           "params": params or {}}, headers=headers, timeout=60)


def test_health(server):
    body = httpx.get(server + "/healthz", timeout=10).json()
    assert body["ok"] is True and body["tools"] >= 60 and body["mcp"] == "/mcp"


def test_initialize_and_headers(server):
    r = rpc(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "pytest", "version": "1"}})
    body = r.json()
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert body["result"]["serverInfo"]["name"] == "qacp-mcp"
    assert r.headers["mcp-session-id"]
    assert r.headers["mcp-protocol-version"] == "2025-06-18"


def test_tools_list(server):
    names = [t["name"] for t in rpc(server, "tools/list").json()["result"]["tools"]]
    assert len(names) == 62 and len(set(names)) == 62
    assert "fetch_ieso_demand" in names and "run_matched_benchmark" in names


def test_tool_call_content_shape(server):
    r = rpc(server, "tools/call", {"name": "simulate_teleportation",
                                   "arguments": {"shots": 100}})
    result = r.json()["result"]
    assert result["content"][0]["type"] == "text"
    payload = json.loads(result["content"][0]["text"])
    assert payload["ok"] is True and payload["data"]["output_state_fidelity"] > 0.99


def test_lab_bridge_legacy_tool_aliases(server):
    """The QAC Lab bridge probes ping/getHealth and falls back to askCaptain."""
    ping = json.loads(rpc(server, "tools/call", {"name": "ping", "arguments": {}})
                      .json()["result"]["content"][0]["text"])
    assert ping["ok"] is True and ping["tool"] == "ping" and ping["data"]["tools"] == 62
    health = json.loads(rpc(server, "tools/call", {"name": "getHealth", "arguments": {}})
                        .json()["result"]["content"][0]["text"])
    assert health["ok"] is True and health["tool"] == "get_server_info"
    captain = json.loads(rpc(server, "tools/call", {
        "name": "askCaptain", "arguments": {"message": "status", "entity": "agent:metis"}})
        .json()["result"]["content"][0]["text"])
    assert captain["tool"] == "ask_hermes", captain


def test_unknown_tool_and_method(server):
    payload = json.loads(rpc(server, "tools/call", {"name": "nope", "arguments": {}})
                         .json()["result"]["content"][0]["text"])
    assert payload["ok"] is False
    assert rpc(server, "does/not/exist").json()["error"]["code"] == -32601


def test_notification_returns_202(server):
    r = httpx.post(server + "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r.status_code == 202


def test_parse_error(server):
    r = httpx.post(server + "/mcp", content=b"{not-json",
                    headers={"content-type": "application/json"})
    assert r.status_code == 400


def test_cors_preflight(server):
    r = httpx.options(server + "/mcp", headers={"Origin": "https://qacc-chatbox.onrender.com",
                                                "Access-Control-Request-Method": "POST"})
    assert r.status_code in (200, 204)


def test_sse_stream(server):
    with httpx.stream("GET", server + "/mcp", timeout=10) as r:
        assert r.status_code == 200
        assert "text/event-stream" in r.headers["content-type"]
        assert next(r.iter_lines()).startswith(":")


def test_auth_required_when_anonymous_disabled():
    port = _port()
    proc, base = _start(port, {"MCP_AUTH_TOKEN": "s3cret", "MCP_ALLOW_ANONYMOUS": "false"})
    try:
        assert httpx.get(base + "/healthz").status_code == 200
        assert rpc(base, "tools/list").status_code == 401
        assert rpc(base, "tools/list",
                   headers={"Authorization": "Bearer s3cret"}).status_code == 200
        assert rpc(base, "tools/list",
                   headers={"Authorization": "Bearer wrong"}).status_code == 401
    finally:
        _stop(proc)


def test_discovery_persists_across_restart():
    port = _port()
    proc, base = _start(port)
    try:
        title = f"persistence-check-{time.time_ns()}"
        payload = json.loads(rpc(base, "tools/call", {
            "name": "record_discovery",
            "arguments": {"title": title, "status": "proposed", "tags": ["persistence"]}},
        ).json()["result"]["content"][0]["text"])
        assert payload["ok"] is True
    finally:
        _stop(proc)
    port2 = _port()
    proc2, base2 = _start(port2)
    try:
        payload = json.loads(rpc(base2, "tools/call", {
            "name": "search_discoveries", "arguments": {"query": title}},
        ).json()["result"]["content"][0]["text"])
        assert payload["ok"] is True
        assert any(title == d["title"] for d in payload["data"]["discoveries"])
    finally:
        _stop(proc2)


def test_reproducible_benchmark(server):
    args = {"samples": 60, "qubits": 3, "shots": 128, "seed": 123}
    a = json.loads(rpc(server, "tools/call", {"name": "run_matched_benchmark",
                                              "arguments": args})
                   .json()["result"]["content"][0]["text"])
    b = json.loads(rpc(server, "tools/call", {"name": "run_matched_benchmark",
                                              "arguments": args})
                   .json()["result"]["content"][0]["text"])
    assert a["data"]["input_hash"] == b["data"]["input_hash"]
    assert [round(x["test_mse"], 12) for x in a["data"]["arms"]] == \
           [round(x["test_mse"], 12) for x in b["data"]["arms"]]

