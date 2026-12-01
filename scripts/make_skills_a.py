"""Generate the eight bundled QACP skills (manifest, code, tests, example)."""
from __future__ import annotations

import json
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "skills"


def write(name: str, man: dict, code: str, tests: str, example: dict) -> None:
    d = ROOT / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    (d / "skill.py").write_text(textwrap.dedent(code).lstrip(), encoding="utf-8")
    (d / "test_skill.py").write_text(textwrap.dedent(tests).lstrip(), encoding="utf-8")
    (d / "example.json").write_text(json.dumps(example, indent=2), encoding="utf-8")
    print("wrote", d)


def manifest(name: str, description: str, category: str, inputs: dict, outputs: dict) -> dict:
    return {"name": name, "slug": name, "version": "1.0.0", "description": description,
            "category": category, "inputs": inputs, "outputs": outputs,
            "license": "proprietary (OneNess Technologies)", "entry": "skill.py",
            "tests": "test_skill.py", "example": "example.json"}


write("grid-analysis", manifest(
    "grid-analysis", "Storage dispatch screen for a load and generation series.", "grid",
    {"load_mw": "list[float]", "generation_mw": "list[float]", "battery_mwh": "float",
     "battery_mw": "float", "rte": "float"},
    {"unmet_mwh": "float", "delivered_mwh": "float", "peak_mw": "float"}), '''
"""Greedy storage dispatch screen (no network, no secrets)."""
import math


def run(payload: dict) -> dict:
    load = [float(x) for x in payload.get("load_mw", [])]
    gen = [float(x) for x in payload.get("generation_mw", [])]
    if not load or len(load) != len(gen):
        raise ValueError("load_mw and generation_mw must be equal-length, non-empty lists")
    cap = float(payload.get("battery_mwh", 0.0))
    power = float(payload.get("battery_mw", 0.0))
    rte = float(payload.get("rte", 0.90))
    eff = math.sqrt(max(0.01, rte))
    soc = cap * 0.5
    unmet, delivered, curtailed = 0.0, 0.0, 0.0
    for l, g in zip(load, gen):
        net = g - l
        hour_unmet = 0.0
        if net >= 0:
            charge = min(net, power, max(0.0, (cap - soc) / eff))
            soc += charge * eff
            curtailed += net - charge
        else:
            need = -net
            discharge = min(need, power, soc * eff)
            soc -= discharge / eff
            hour_unmet = need - discharge
            unmet += hour_unmet
        delivered += l - hour_unmet
    return {"summary": f"{unmet:.2f} MWh unmet, {curtailed:.2f} MWh curtailed",
            "data": {"unmet_mwh": unmet, "delivered_mwh": delivered, "curtailed_mwh": curtailed,
                     "peak_mw": max(load), "final_soc_mwh": soc, "units": "MW / MWh"},
            "assumptions": ["greedy rule", "no forecast", "sqrt round-trip efficiency split"]}
''', '''
from skill import run


def test_dispatch():
    out = run({"load_mw": [1, 2, 3], "generation_mw": [0, 3, 0],
               "battery_mwh": 2, "battery_mw": 1, "rte": 1.0})
    assert out["data"]["units"] == "MW / MWh"
    assert out["data"]["unmet_mwh"] == 1.0


def test_rejects_mismatch():
    try:
        run({"load_mw": [1], "generation_mw": []})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"load_mw": [100, 120, 90, 80], "generation_mw": [0, 60, 140, 20],
      "battery_mwh": 200, "battery_mw": 50, "rte": 0.9})

write("electrochemistry", manifest(
    "electrochemistry", "Fit a sqrt-time capacity fade and estimate 80% cycle life.", "battery",
    {"cycles": "list[float]", "capacity_ah": "list[float]"},
    {"cycle_life_80pct": "float", "rmse": "float"}), '''
"""Sqrt-time capacity fade fit (pure Python, least squares on a grid)."""
import math


def run(payload: dict) -> dict:
    cycles = [float(x) for x in payload.get("cycles", [])]
    caps = [float(x) for x in payload.get("capacity_ah", [])]
    if len(cycles) < 3 or len(cycles) != len(caps):
        raise ValueError("need at least 3 paired points")
    y0 = caps[0]
    ys = [c / y0 for c in caps]
    best = None
    for i in range(1, 2000):
        a = i * 1e-4
        # closed-form intercept for y = 1 - a*sqrt(n) - b
        b = sum(1.0 - a * math.sqrt(n) - y for n, y in zip(cycles, ys)) / len(ys)
        rmse = math.sqrt(sum((1.0 - a * math.sqrt(n) - b - y) ** 2 for n, y in zip(cycles, ys)) / len(ys))
        if best is None or rmse < best[0]:
            best = (rmse, a, b)
    rmse, a, b = best
    eol = ((0.2 - b) / a) ** 2 if a > 0 and 0.2 - b > 0 else None
    return {"summary": f"sqrt fade fit rmse {rmse:.5f}; 80% at {eol} cycles",
            "data": {"a": a, "b": b, "rmse": rmse, "cycle_life_80pct": eol,
                     "initial_capacity_ah": y0},
            "assumptions": ["sqrt-time fade", "single cell history", "extrapolation beyond data"]}
''', '''
from skill import run


def test_fade():
    caps = [2.0 - 0.004 * (i ** 0.5) for i in range(50)]
    out = run({"cycles": list(range(50)), "capacity_ah": caps})
    assert out["data"]["rmse"] < 1e-6
    assert out["data"]["cycle_life_80pct"] > 0


def test_requires_points():
    try:
        run({"cycles": [1], "capacity_ah": [2]})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"cycles": list(range(20)), "capacity_ah": [2.0 - 0.01 * (i ** 0.5) for i in range(20)]})
