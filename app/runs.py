"""Background research runs with durable metadata and cooperative cancellation."""
from __future__ import annotations

import math
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .config import SETTINGS
from .registry import call_tool
from .storage import get_run, insert_run, new_id, now_iso, update_run

_EXECUTOR: ThreadPoolExecutor | None = None
_CANCELLED: set[str] = set()

PIPELINES: dict[str, str] = {
    "grid_study": "IESO demand + NASA POWER solar -> PV, storage dispatch and reliability comparison",
    "battery_study": "NASA cell import -> fade fit -> held-out validation -> second-life estimate",
    "quantum_benchmark": "seeded matched classical / fusion / Cirq benchmark",
    "source_audit": "live lookups across the keyless public connectors",
}


def executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    if _EXECUTOR is None:
        _EXECUTOR = ThreadPoolExecutor(max_workers=max(1, SETTINGS.run_workers),
                                       thread_name_prefix="qacp-run")
    return _EXECUTOR


def _check_cancel(run_id: str) -> None:
    if run_id in _CANCELLED:
        raise RuntimeError("run cancelled by user")


def _grid_study(params: dict[str, Any], run_id: str) -> dict[str, Any]:
    from . import energy

    year = int(params.get("year", 2024))
    demand = call_tool("fetch_ieso_demand", {"year": year})
    if not demand.get("ok"):
        raise RuntimeError(demand.get("summary", "IESO unavailable"))
    d = demand["data"]
    stamps, load = d["timestamps"], d["ontario_demand_mw"]
    start = params.get("start") or stamps[0][:10].replace("-", "")
    end = params.get("end") or stamps[min(len(stamps) - 1, 24 * 7)][:10].replace("-", "")
    power = call_tool("query_nasa_power", {"lat": 43.65, "lon": -79.38, "start": start, "end": end})
    if not power.get("ok"):
        raise RuntimeError(power.get("summary", "NASA POWER unavailable"))
    p = power["data"]
    irr = p["series"].get("ALLSKY_SFC_SW_DWN") or []
    aligned = energy.align_series(stamps, load, p["timestamps"], irr)
    _check_cancel(run_id)
    pv_mw = float(params.get("pv_mw", 200.0))
    ewh = float(params.get("battery_mwh", 400.0))
    pmw = float(params.get("battery_mw", 100.0))
    scaled_load = [x / 100.0 for x in aligned["load"]]
    gen_mw = [g / 1000 for g in energy.pv_power(pv_mw * 1000, aligned["weather"])]
    fresh = energy.dispatch_optimized(scaled_load, gen_mw, ewh, pmw, 0.92)
    degraded = energy.dispatch_optimized(scaled_load, gen_mw, ewh * 0.8, pmw * 0.8, 0.80)
    return {
        "period": f"{aligned['timestamps'][0]} .. {aligned['timestamps'][-1]}",
        "overlap_hours": aligned["overlap_hours"], "pv_mw": pv_mw,
        "battery_mwh": ewh, "battery_mw": pmw,
        "solar_energy_mwh": round(sum(gen_mw), 2), "load_energy_mwh": round(sum(scaled_load), 2),
        "fresh_peak_reduction": energy.peak_reduction(scaled_load, fresh["delivered"]),
        "degraded_peak_reduction": energy.peak_reduction(scaled_load, degraded["delivered"]),
        "fresh_unmet_mwh": round(sum(fresh["unmet"]), 2),
        "degraded_unmet_mwh": round(sum(degraded["unmet"]), 2),
        "sources": [demand["provenance"], power["provenance"]],
    }



def _battery_study(params: dict[str, Any], run_id: str) -> dict[str, Any]:
    from . import energy

    ds, cell = params.get("dataset", "recommissioned"), params.get("cell", "B0005")
    imported = call_tool("import_nasa_battery_dataset", {"dataset": ds, "cell": cell, "extract": True})
    if not imported.get("ok"):
        raise RuntimeError(imported.get("summary", "NASA battery import failed"))
    series = imported["data"].get("series") or []
    _check_cancel(run_id)
    if len(series) < 3:
        return {"dataset": ds, "cell": cell, "series_points": len(series),
                "note": "metadata-only import; no fade fit possible", "source": imported["provenance"]}
    cycles = [s["cycle"] for s in series]
    caps = [s["capacity_ah"] for s in series]
    fit = energy.fit_fade(cycles, caps, params.get("model", "sqrt"))
    holdout = max(3, int(len(series) * 0.25))
    train = energy.fit_fade(cycles[:-holdout], caps[:-holdout], params.get("model", "sqrt"))
    obs = caps[-holdout:]
    pred = train["fit_prediction"][-holdout:]
    err = [p - o for p, o in zip(pred, obs)]
    return {"dataset": ds, "cell": cell, "series_points": len(series),
            "fade": {k: fit[k] for k in ("model", "params", "rmse", "r2", "cycle_life_80pct", "eol_extrapolated")},
            "heldout_rmse_ah": float(math.sqrt(sum(e * e for e in err) / len(err))),
            "heldout_points": holdout, "sources": [imported["provenance"]]}


def _quantum_benchmark(params: dict[str, Any], run_id: str) -> dict[str, Any]:
    res = call_tool("run_matched_benchmark", {
        "seed": int(params.get("seed", 42)), "samples": int(params.get("samples", 120)),
        "qubits": int(params.get("qubits", 3)), "shots": int(params.get("shots", 1024)),
    })
    if not res.get("ok"):
        raise RuntimeError(res.get("summary", "benchmark failed"))
    _check_cancel(run_id)
    return res["data"]


def _source_audit(params: dict[str, Any], run_id: str) -> dict[str, Any]:
    checks = {}
    for name, args in [
        ("fetch_ieso_demand", {"year": int(params.get("year", 2024))}),
        ("query_nasa_power", {"lat": 43.65, "lon": -79.38, "start": "20240701", "end": "20240702"}),
        ("lookup_nist_spectrum", {"element": "Fe", "ion": "I", "kind": "lines", "limit": 5}),
        ("lookup_iaea_isotope", {"nuclide": "u238"}),
        ("import_pris_statistics", {"country": "CA"}),
        ("import_sandia_dataset", {"limit": 5}),
        ("index_ornl_wireless_literature", {"rows": 3}),
    ]:
        _check_cancel(run_id)
        r = call_tool(name, args)
        checks[name] = {"ok": r.get("ok"), "summary": r.get("summary", "")[:300],
                        "cached": [p.get("cached") for p in r.get("provenance", [])]}
    return {"checks": checks, "passed": sum(1 for c in checks.values() if c["ok"]), "total": len(checks)}


_RUNNERS: dict[str, Callable[[dict[str, Any], str], dict[str, Any]]] = {
    "grid_study": _grid_study, "battery_study": _battery_study,
    "quantum_benchmark": _quantum_benchmark, "source_audit": _source_audit,
}


def _execute(run_id: str, name: str, params: dict[str, Any], resources: dict[str, Any]) -> None:
    update_run(run_id, status="running")
    started = time.time()
    try:
        if run_id in _CANCELLED:
            raise RuntimeError("run cancelled by user")
        if name not in _RUNNERS:
            raise ValueError(f"unknown pipeline '{name}'; choose from {sorted(_RUNNERS)}")
        max_seconds = float(resources.get("max_seconds", 600))
        result = _RUNNERS[name](params, run_id)
        elapsed = time.time() - started
        if elapsed > max_seconds:
            result["warning"] = f"run exceeded soft time budget ({elapsed:.0f}s > {max_seconds}s)"
        update_run(run_id, status="succeeded", result=result,
                   resources={**resources, "elapsed_s": round(elapsed, 3)})
    except Exception as exc:
        status = "cancelled" if run_id in _CANCELLED or "cancelled" in str(exc) else "failed"
        update_run(run_id, status=status, error=f"{type(exc).__name__}: {str(exc)[:500]}",
                   resources={**resources, "elapsed_s": round(time.time() - started, 3),
                              "last_line": traceback.format_exc().splitlines()[-1][:300]})
    finally:
        _CANCELLED.discard(run_id)


def submit(name: str, params: dict[str, Any] | None = None, seed: int | None = None,
           parent_run_id: str | None = None, max_seconds: int = 600) -> dict[str, Any]:
    if name not in _RUNNERS:
        raise ValueError(f"unknown pipeline '{name}'; choose from {sorted(_RUNNERS)}")
    run_id = new_id("run_")
    ts = now_iso()
    resources = {"max_seconds": int(max_seconds), "workers": SETTINGS.run_workers,
                 "fixed_seed": seed is not None}
    insert_run({"run_id": run_id, "name": name, "status": "queued", "seed": seed,
                "parent_run_id": parent_run_id, "params": params or {}, "created_at": ts,
                "updated_at": ts, "resources": resources})
    executor().submit(_execute, run_id, name, params or {}, resources)
    return get_run(run_id) or {}


def cancel(run_id: str) -> dict[str, Any]:
    rec = get_run(run_id)
    if not rec:
        raise ValueError(f"unknown run {run_id}")
    if rec["status"] in {"succeeded", "failed", "cancelled"}:
        return rec
    _CANCELLED.add(run_id)
    update_run(run_id, status="cancelled", error="cancelled by user before completion")
    return get_run(run_id) or rec
