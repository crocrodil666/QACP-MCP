"""Smoke-test all 60 required tools through the live HTTP /mcp endpoint.

Usage:
    python tests/smoke_all_tools.py                 # starts its own server
    python tests/smoke_all_tools.py --url https://...  # test a deployed server
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = [
    "fetch_ieso_demand", "fetch_eia_bulk", "query_eia_api", "query_nasa_power",
    "import_sandia_dataset", "import_nasa_battery_dataset", "lookup_iaea_isotope",
    "import_pris_statistics", "lookup_nist_spectrum", "get_data_provenance",
    "normalize_timeseries", "align_load_and_weather", "forecast_demand", "simulate_pv_output",
    "estimate_wind_output", "simulate_microgrid", "optimize_storage_dispatch",
    "compare_generation_mix", "estimate_peak_reduction", "score_supply_reliability",
    "summarize_test_cycles", "estimate_capacity_fade", "fit_degradation_model",
    "validate_on_heldout_cells", "estimate_roundtrip_efficiency", "estimate_cycle_life",
    "compare_battery_chemistries", "evaluate_second_life", "rank_battery_candidates",
    "report_battery_uncertainty",
    "compare_civilian_nuclear_statistics", "review_nuclear_battery_evidence",
    "simulate_decay_curve", "analyze_atomic_transitions", "review_wireless_evidence",
    "simulate_inductive_coupling", "simulate_resonant_transfer", "estimate_wireless_losses",
    "audit_energy_balance", "evaluate_speculative_hypothesis",
    "encode_agent_state", "transform_agent_state", "fuse_agent_states", "mutate_candidate",
    "spawn_worker", "reproduce_worker", "simulate_superposition", "simulate_entanglement",
    "simulate_teleportation", "run_matched_benchmark",
    "submit_run", "get_run_status", "cancel_run", "get_run_results", "draft_skill",
    "validate_skill", "install_approved_skill", "rollback_skill", "record_discovery",
    "search_discoveries",
]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def rpc(url: str, method: str, params: dict[str, Any] | None = None, rid: int = 1) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
    r = httpx.post(url, json=body, timeout=180)
    r.raise_for_status()
    return r.json()


def call(url: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    body = rpc(url, "tools/call", {"name": name, "arguments": args})
    if "error" in body:
        return {"ok": False, "summary": body["error"].get("message", "rpc error")}
    return json.loads(body["result"]["content"][0]["text"])


def base_args() -> dict[str, dict[str, Any]]:
    caps = [1.85 - 0.004 * i ** 0.5 for i in range(60)]
    return {
        "fetch_ieso_demand": {"year": 2024},
        "fetch_eia_bulk": {"max_bytes": 4096},
        "query_eia_api": {"route": "electricity/rto/region-data/data/", "length": 2},
        "query_nasa_power": {"lat": 43.65, "lon": -79.38, "start": "20240701", "end": "20240702"},
        "import_sandia_dataset": {"limit": 3},
        "import_nasa_battery_dataset": {"dataset": "recommissioned", "cell": "B0005", "extract": False},
        "lookup_iaea_isotope": {"nuclide": "u238"},
        "import_pris_statistics": {"country": "CA"},
        "lookup_nist_spectrum": {"element": "Fe", "ion": "I", "kind": "lines", "limit": 3},
        "get_data_provenance": {"limit": 5},
        "normalize_timeseries": {"values": [100, 120, 90, 130]},
        "align_load_and_weather": {"load": [100, 110],
                                   "load_timestamps": ["2024-07-01T00:00Z", "2024-07-01T01:00Z"],
                                   "irradiance": [0, 300],
                                   "weather_timestamps": ["2024-07-01T00:00Z", "2024-07-01T01:00Z"]},
        "forecast_demand": {"history": [100 + (i % 24) * 2 for i in range(200)], "horizon_hours": 24},
        "simulate_pv_output": {"capacity_kw": 1000, "irradiance_wm2": [0, 400, 900, 200],
                               "temp_c": [20, 22, 25, 21]},
        "estimate_wind_output": {"capacity_kw": 1000, "wind_speeds_ms": [4, 8, 12, 20, 30]},
        "simulate_microgrid": {"load_kw": [100, 120, 90, 80], "pv_kw": [0, 60, 140, 20],
                               "battery_mwh": 0.2, "battery_mw": 0.05},
        "optimize_storage_dispatch": {"load": [1, 2, 1.5, 1], "generation": [0, 3, 1, 0],
                                      "battery_mwh": 2, "battery_mw": 1},
        "compare_generation_mix": {"scenarios": [
            {"name": "solar", "energy_mwh": 100, "capacity_mw": 50},
            {"name": "wind", "energy_mwh": 120, "capacity_mw": 40}]},
        "estimate_peak_reduction": {"baseline": [1, 2, 3], "net": [1, 1.5, 2]},
        "score_supply_reliability": {"load": [1, 2, 3], "supply": [1, 2, 2]},
        "summarize_test_cycles": {"capacities": caps},
        "estimate_capacity_fade": {"capacities": caps},
        "fit_degradation_model": {"cycles": list(range(1, 61)), "capacities": caps},
        "validate_on_heldout_cells": {"cycles": list(range(1, 61)), "capacities": caps,
                                      "holdout": 10},
        "estimate_roundtrip_efficiency": {"charge_energy": [100, 90], "discharge_energy": [90, 80]},
        "estimate_cycle_life": {"cycles": list(range(1, 61)), "capacities": caps},
        "compare_battery_chemistries": {"chemistries": ["LFP", "NMC"]},
        "evaluate_second_life": {"initial_soh": 0.8, "first_life_cycles": 2000,
                                 "second_life_cycles": 500},
        "rank_battery_candidates": {"candidates": [
            {"name": "LFP", "energy_density_wh_kg": 160, "cycle_life": 4000,
             "cost_usd_kwh": 130, "thermal_stability_c": 270, "rte": 0.95},
            {"name": "NMC", "energy_density_wh_kg": 240, "cycle_life": 2500,
             "cost_usd_kwh": 150, "thermal_stability_c": 210, "rte": 0.94}]},
        "report_battery_uncertainty": {"cycles": list(range(1, 61)), "capacities": caps,
                                       "bootstrap": 30},
        "compare_civilian_nuclear_statistics": {"countries": ["CA", "US", "FR"]},
        "review_nuclear_battery_evidence": {},
        "simulate_decay_curve": {"isotope": "Cs-137", "days": 365},
        "analyze_atomic_transitions": {"n_lower": 2, "n_upper": 3},
        "review_wireless_evidence": {"rows": 3},
        "simulate_inductive_coupling": {"k": 0.2, "freq_hz": 85000},
        "simulate_resonant_transfer": {"k": 0.05},
        "estimate_wireless_losses": {"ptx_w": 100, "distance_m": 1},
        "audit_energy_balance": {"p_in": 100, "p_out": 80, "conversion_loss_j": 20, "duration_s": 1},
        "evaluate_speculative_hypothesis": {"reservoir": "vacuum"},
        "encode_agent_state": {"kind": "battery_cell", "payload": {"soh": 0.9, "cycles": 100}},
        "transform_agent_state": {"state": {"kind": "battery_cell", "state_id": "st_x",
                                            "payload": {"soh": 0.9, "cycles": 100}},
                                  "transform": "age_cycles", "params": {"cycles": 50}},
        "fuse_agent_states": {"states": [
            {"kind": "grid_component", "state_id": "a", "payload": {"power_mw": 10}},
            {"kind": "grid_component", "state_id": "b", "payload": {"power_mw": 12}}]},
        "mutate_candidate": {"candidate": {"x": 0.5}, "bounds": {"x": [0, 1]}, "seed": 3},
        "spawn_worker": {"manifest": {"name": "w", "version": "1.0.0"}, "seed": 42},
        "reproduce_worker": {"worker_id": ""},
        "simulate_superposition": {"qubits": 2, "shots": 200},
        "simulate_entanglement": {"qubits": 2, "shots": 200},
        "simulate_teleportation": {"shots": 200},
        "run_matched_benchmark": {"samples": 60, "qubits": 3, "shots": 256, "seed": 42},
        "submit_run": {"name": "quantum_benchmark",
                       "params": {"samples": 60, "qubits": 3, "shots": 256}, "seed": 42},
        "get_run_status": {"run_id": ""},
        "cancel_run": {"run_id": ""},
        "get_run_results": {"run_id": ""},
        "draft_skill": {"name": "grid-analysis",
                        "description": "Draft a next version of the grid dispatch screen."},
        "validate_skill": {"name": "grid-analysis"},
        "install_approved_skill": {"name": "grid-analysis"},
        "rollback_skill": {"name": "grid-analysis"},
        "record_discovery": {"title": "smoke discovery", "status": "observed", "tags": ["smoke"]},
        "search_discoveries": {"query": "smoke"},
    }



def run(url: str) -> int:
    init = rpc(url, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "smoke", "version": "1"}})
    print("initialize:", init.get("result", {}).get("serverInfo"))
    tools = rpc(url, "tools/list")["result"]["tools"]
    names = [t["name"] for t in tools]
    print(f"tools/list: {len(names)} tools")
    missing = [n for n in REQUIRED if n not in names]
    print("missing:", missing, "extra:", [n for n in names if n not in REQUIRED])
    if missing:
        return 1

    args = base_args()
    sub = call(url, "submit_run", args["submit_run"])
    run_id = (sub.get("data", {}).get("run", {}) or {}).get("run_id", "")
    for key in ("get_run_status", "get_run_results", "cancel_run"):
        args[key]["run_id"] = run_id
    worker = call(url, "spawn_worker", args["spawn_worker"])
    args["reproduce_worker"]["worker_id"] = (
        worker.get("data", {}).get("worker", {}) or {}).get("worker_id", "")

    failures: list[str] = []
    for name in REQUIRED:
        res = call(url, name, args[name])
        ok = bool(res.get("ok"))
        print(("PASS " if ok else "FAIL ") + name + " :: " + (res.get("summary") or "")[:110])
        if not ok:
            failures.append(f"{name}: {res.get('summary')}")
    passed = len(REQUIRED) - len(failures)
    print(f"\nRESULT: {passed}/{len(REQUIRED)} PASS")
    for f in failures:
        print("  FAILED", f)
    return 0 if not failures else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    proc = None
    url = a.url
    if not url:
        port = a.port or free_port()
        env = {**os.environ, "PORT": str(port), "DATA_DIR": str(ROOT / "data" / "smoke"),
               "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}"}
        proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env)
        url = f"http://127.0.0.1:{port}/mcp"
        for _ in range(60):
            try:
                if httpx.get(url.replace("/mcp", "/healthz"), timeout=2).status_code == 200:
                    break
            except Exception:
                time.sleep(1)
        else:
            print("server did not become healthy")
            if proc:
                proc.kill()
            return 1
    try:
        return run(url)
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())

