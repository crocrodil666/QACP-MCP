"""Verify a deployed QACP service end to end.

    python scripts/verify_live.py --url https://qacp-mcp.onrender.com
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from smoke_all_tools import REQUIRED, call, rpc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    a = ap.parse_args()
    base = a.url.rstrip("/")
    if base.endswith("/mcp"):
        base = base[:-4]
    checks: dict[str, object] = {}
    started = time.time()

    health = httpx.get(base + "/healthz", timeout=120)
    checks["healthz"] = {"status": health.status_code, "body": health.json()}

    init = rpc(base + "/mcp", "initialize", {"protocolVersion": "2025-06-18",
                                             "capabilities": {},
                                             "clientInfo": {"name": "verify", "version": "1"}})
    checks["initialize"] = init.get("result", {})

    tools = rpc(base + "/mcp", "tools/list")["result"]["tools"]
    names = [t["name"] for t in tools]
    checks["tools"] = {"count": len(names), "missing": [n for n in REQUIRED if n not in names]}

    bench_args = {"samples": 120, "qubits": 3, "shots": 1024, "seed": 42}
    b1 = call(base + "/mcp", "run_matched_benchmark", bench_args)
    b2 = call(base + "/mcp", "run_matched_benchmark", bench_args)
    checks["benchmark_reproducible"] = bool(
        b1.get("ok") and b2.get("ok")
        and b1["data"]["input_hash"] == b2["data"]["input_hash"]
        and [round(x["test_mse"], 12) for x in b1["data"]["arms"]]
        == [round(x["test_mse"], 12) for x in b2["data"]["arms"]])
    checks["benchmark"] = {"hash": b1["data"].get("input_hash"),
                           "arms": b1["data"].get("arms")}

    marker = f"live-verify-{int(time.time())}"
    rec = call(base + "/mcp", "record_discovery", {"title": marker, "status": "observed",
                                                   "tags": ["live-verify"]})
    checks["record_discovery"] = {"ok": rec.get("ok"),
                                  "id": rec.get("data", {}).get("discovery", {}).get("id")}
    # A second independent search proves the record is readable by a later request.
    again = call(base + "/mcp", "search_discoveries", {"query": marker})
    checks["persistence_readback"] = any(
        d["title"] == marker for d in again.get("data", {}).get("discoveries", []))

    live = call(base + "/mcp", "fetch_ieso_demand", {"year": 2024})
    checks["live_ieso"] = {"ok": live.get("ok"), "summary": live.get("summary")}
    solar = call(base + "/mcp", "query_nasa_power", {"lat": 43.65, "lon": -79.38,
                                                     "start": "20240701", "end": "20240702"})
    checks["live_nasa_power"] = {"ok": solar.get("ok"), "summary": solar.get("summary")}

    with httpx.stream("GET", base + "/mcp", timeout=30) as r:
        checks["sse"] = {"status": r.status_code,
                         "content_type": r.headers.get("content-type", "")}

    checks["elapsed_s"] = round(time.time() - started, 1)
    ok = (checks["healthz"]["status"] == 200
          and not checks["tools"]["missing"]
          and checks["benchmark_reproducible"]
          and checks["record_discovery"]["ok"]
          and checks["persistence_readback"]
          and checks["live_ieso"]["ok"] and checks["live_nasa_power"]["ok"])
    checks["RESULT"] = "PASS" if ok else "FAIL"
    out = ROOT / "artifacts"
    out.mkdir(exist_ok=True)
    (out / "live_verification.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    print(json.dumps(checks, indent=2)[:6000])
    print("\nRESULT:", checks["RESULT"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
