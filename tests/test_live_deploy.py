"""Live deployment checks for the published QACP MCP plugin.

These tests talk to the deployed Render service instead of a local subprocess,
so they are skipped unless QACP_LIVE_URL points at a running deployment:

    $env:QACP_LIVE_URL = "https://qacp-mcp.onrender.com"
    python -m pytest tests/test_live_deploy.py -q

They are the acceptance test that the marketplace entry in
plugin/manifest.json matches what the deployment actually serves.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
LIVE = os.environ.get("QACP_LIVE_URL", "").rstrip("/")

pytestmark = pytest.mark.skipif(not LIVE, reason="set QACP_LIVE_URL to test a live deployment")


def manifest() -> dict:
    return json.loads((ROOT / "plugin" / "manifest.json").read_text(encoding="utf-8"))


def rpc(method: str, params: dict | None = None, rid: int = 1, headers: dict | None = None) -> dict:
    r = httpx.post(LIVE + "/mcp", timeout=120, headers=headers,
                   json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
    r.raise_for_status()
    return r.json()


def call(name: str, arguments: dict | None = None) -> dict:
    result = rpc("tools/call", {"name": name, "arguments": arguments or {}})["result"]
    return json.loads(result["content"][0]["text"])


def test_healthz_serves_full_catalog():
    body = httpx.get(LIVE + "/healthz", timeout=90).json()
    assert body["ok"] is True
    assert body["service"] == "qacp-mcp"
    assert body["tools"] == 62, "the container must register every tool module"
    assert body["mcp"] == "/mcp"


def test_tools_list_matches_manifest():
    names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
    assert len(names) == len(set(names)) == manifest()["tools"]
    assert {"fetch_ieso_demand", "run_matched_benchmark", "record_discovery"} <= set(names)


def test_manifest_points_at_this_deployment():
    m = manifest()
    assert m["base_url"] == LIVE
    assert m["mcp_endpoint"] == LIVE + "/mcp"
    assert m["health_endpoint"] == LIVE + "/healthz"
    assert m["public"] is True and m["transport"] == "streamable-http"


def test_initialize_without_token_for_marketplace_bridge():
    result = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "pytest-live", "version": "1"}})["result"]
    assert result["serverInfo"]["name"] == "qacp-mcp"
    assert result["protocolVersion"] == "2025-06-18"


def test_public_tool_call_returns_envelope():
    payload = call("get_server_info")
    assert payload["ok"] is True
    assert payload["tool"] == "get_server_info"
    assert len(payload["data"]["tools"]) == manifest()["tools"]
    assert payload["data"]["server"]["name"] == "qacp-mcp"


def test_repeated_read_only_call_is_byte_stable():
    first = call("search_discoveries", {"query": "reproducibility"})
    second = call("search_discoveries", {"query": "reproducibility"})
    assert first["ok"] is True and second["ok"] is True
    assert first["data"] == second["data"]


def test_lab_bridge_legacy_names_resolve():
    """The QAC Lab UI probes `ping` and `getHealth` on whatever MCP_URL it has."""
    assert call("ping")["ok"] is True
    health = call("getHealth")
    assert health["ok"] is True and health["tool"] == "get_server_info"
