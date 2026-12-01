"""First end-to-end QACP demo.

Ontario IESO demand + NASA POWER solar over one overlapping period, scaled to a
200 MWp solar + 400 MWh / 100 MW storage scenario. Compares solar alone, a
fixed dispatch rule and optimized dispatch, each with fresh and degraded
batteries. Then a seeded Cirq benchmark is run twice to prove reproducibility,
and both results are stored on the Discovery Board.

    python scripts/demo_e2e.py            # in-process
    python scripts/demo_e2e.py --url URL  # against a deployed server
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import energy  # noqa: E402
from app.registry import call_tool  # noqa: E402

try:
    from tests.smoke_all_tools import call as http_call  # noqa: E402
except Exception:  # pragma: no cover
    http_call = None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--start", default="20240701")
    ap.add_argument("--end", default="20240707")
    a = ap.parse_args()

    def call(name, args):
        if a.url:
            return http_call(a.url.rstrip("/") + "/mcp", name, args)
        return call_tool(name, args)

    demand = call("fetch_ieso_demand", {"year": a.year})
    if not demand.get("ok"):
        print("IESO failed:", demand.get("summary"))
        return 1
    power = call("query_nasa_power", {"lat": 43.65, "lon": -79.38,
                                      "start": a.start, "end": a.end})
    if not power.get("ok"):
        print("NASA POWER failed:", power.get("summary"))
        return 1
    stamps = demand["data"]["timestamps"]
    load = demand["data"]["ontario_demand_mw"]
    aligned = energy.align_series(stamps, load, power["data"]["timestamps"],
                                  power["data"]["series"].get("ALLSKY_SFC_SW_DWN", []))
    if not aligned["timestamps"]:
        print("no overlapping hours")
        return 1

    pv_mw, battery_mwh, battery_mw = 600.0, 800.0, 200.0
    scaled_load = [x / 100.0 for x in aligned["load"]]
    pv = [p / 1000.0 for p in energy.pv_power(pv_mw * 1000, aligned["weather"])]
    fresh = dict(battery_mwh=battery_mwh, battery_mw=battery_mw, rte=0.92)
    degraded = dict(battery_mwh=battery_mwh * 0.8, battery_mw=battery_mw * 0.8, rte=0.80)

    arms = {"solar_only": energy.dispatch_greedy(scaled_load, pv, 0.0, 0.0)}
    for label, cfg in (("fixed_rule_fresh", fresh), ("fixed_rule_degraded", degraded)):
        arms[label] = energy.dispatch_greedy(scaled_load, pv, cfg["battery_mwh"],
                                             cfg["battery_mw"], cfg["rte"])
    for label, cfg in (("optimized_fresh", fresh), ("optimized_degraded", degraded)):
        arms[label] = energy.dispatch_peak(scaled_load, pv, cfg["battery_mwh"],
                                           cfg["battery_mw"], cfg["rte"],
                                           peak_penalty=100.0, terminal_soc_frac=0.2)

    chart_rows = []
    for name, d in arms.items():
        deficit = [max(0.0, l - g) for l, g in zip(scaled_load, pv)]
        grid = d.get("grid_import") or [max(0.0, deficit[i] - d["discharge"][i])
                                        for i in range(len(scaled_load))]
        peak = energy.peak_reduction(scaled_load, grid)
        solar_used = sum(min(l, g) for l, g in zip(scaled_load, pv)) + sum(d["discharge"])
        chart_rows.append({
            "arm": name, "peak_reduction_pct": peak["peak_reduction_pct"],
            "net_peak_mw": peak["net_peak"],
            "delivered_mwh": solar_used, "losses_mwh": sum(d["losses"]),
            "grid_supplied_mwh": sum(grid), "unmet_mwh": sum(d["unmet"]),
            "curtailed_mwh": sum(d["curtailed"]), "final_soc_mwh": d["final_soc_mwh"],
        })
    best = max(chart_rows, key=lambda r: r["peak_reduction_pct"])
    from app.charts import chart, series as make_series
    grid_chart = chart(
        "Ontario solar+storage: dispatch arms", [r["arm"] for r in chart_rows],
        [make_series("peak reduction", [r["peak_reduction_pct"] for r in chart_rows], "%", kind="bar"),
         make_series("delivered energy", [r["delivered_mwh"] for r in chart_rows], "MWh"),
         make_series("battery losses", [r["losses_mwh"] for r in chart_rows], "MWh"),
         make_series("grid-supplied demand", [r["grid_supplied_mwh"] for r in chart_rows], "MWh")],
        chart_type="bar", x_label="dispatch arm",
        notes="Measured IESO load and NASA POWER irradiance; PV/storage results are simulations.")

    bench_args = {"samples": 120, "qubits": 3, "shots": 1024, "seed": 42}
    b1 = call("run_matched_benchmark", bench_args)
    b2 = call("run_matched_benchmark", bench_args)
    reproducible = bool(
        b1.get("ok") and b2.get("ok")
        and b1["data"]["input_hash"] == b2["data"]["input_hash"]
        and [round(x["test_mse"], 12) for x in b1["data"]["arms"]]
        == [round(x["test_mse"], 12) for x in b2["data"]["arms"]])

    sources = [p["source_id"] for p in demand.get("provenance", [])]
    sources += [p["source_id"] for p in power.get("provenance", [])]
    disc_grid = call("record_discovery", {
        "title": "Ontario 2024 solar+storage dispatch comparison (fresh vs degraded battery)",
        "hypothesis": "Optimized battery dispatch reduces peak demand more than a fixed rule, and "
                      "degraded capacity/efficiency erodes the benefit.",
        "category": "grid", "status": "observed", "source_ids": sources,
        "model_versions": {"qacp": "1.0.0", "pv_model": "NOCT/PR v1", "dispatch": "LP highs v1"},
        "measured": {
            "ontario_hours": len(stamps), "overlap_hours": aligned["overlap_hours"],
            "pv_capacity_mw": pv_mw, "battery_mwh": battery_mwh, "battery_mw": battery_mw,
            "solar_energy_mwh": sum(pv), "scaled_load_mwh": sum(scaled_load),
            "period": f"{aligned['timestamps'][0]}..{aligned['timestamps'][-1]}",
        },
        "simulated": {"arms": chart_rows, "best_peak_arm": best["arm"]},
        "uncertainty": {"pv_pr": 0.85, "rte_fresh": 0.92, "rte_degraded": 0.80,
                        "load_scale": "Ontario demand / 100"},
        "failed_experiments": [],
        "reproduction_steps": [
            "fetch_ieso_demand year=2024", f"query_nasa_power start={a.start} end={a.end}",
            "align_load_and_weather", "simulate_pv_output / energy.pv_power",
            "optimize_storage_dispatch rte=0.92 then rte=0.80", "record_discovery"],
        "tags": ["ontario", "solar", "storage", "demo"],
    })
    disc_q = call("record_discovery", {
        "title": "Seeded Cirq matched benchmark reproducibility check",
        "hypothesis": "The same seed reproduces identical classical/fusion/Cirq test errors.",
        "category": "quantum", "status": "reproduced" if reproducible else "observed",
        "source_ids": [], "model_versions": {"cirq": "1.7.0", "qacp": "1.0.0"}, "seed": 42,
        "simulated": {"arms": b1["data"]["arms"], "input_hash": b1["data"]["input_hash"]},
        "uncertainty": {"simulator": "statevector kernel; shot diagnostic TVD reported"},
        "failed_experiments": [] if reproducible else ["second run differed from the first"],
        "reproduction_steps": ["run_matched_benchmark samples=120 qubits=3 shots=1024 seed=42",
                               "repeat and compare input_hash and arm MSE"],
        "tags": ["cirq", "benchmark", "reproducibility"],
    })

    result = {
        "period": f"{aligned['timestamps'][0]}..{aligned['timestamps'][-1]}",
        "overlap_hours": aligned["overlap_hours"],
        "scenario": {"pv_mw": pv_mw, "battery_mwh": battery_mwh, "battery_mw": battery_mw},
        "arms": chart_rows, "best_peak_arm": best["arm"], "chart": grid_chart.model_dump(),
        "benchmark": {"reproducible": reproducible, "arms": b1["data"]["arms"],
                      "input_hash": b1["data"]["input_hash"]},
        "discoveries": [disc_grid.get("data", {}).get("discovery", {}).get("id"),
                        disc_q.get("data", {}).get("discovery", {}).get("id")],
    }
    out = ROOT / "artifacts"
    out.mkdir(exist_ok=True)
    (out / "demo_results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("\nDemo complete ->", out / "demo_results.json")
    return 0 if (reproducible and disc_grid.get("ok") and disc_q.get("ok")) else 1


if __name__ == "__main__":
    sys.exit(main())

