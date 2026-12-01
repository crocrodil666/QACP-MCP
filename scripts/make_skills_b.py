"""Generate bundled skills: renewables, thermodynamics, spectroscopy."""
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


write("renewable-generation", manifest(
    "renewable-generation", "PV output from irradiance with a temperature derate.", "renewables",
    {"capacity_kw": "float", "irradiance_wm2": "list[float]", "temp_c": "list[float]"},
    {"energy_mwh": "float", "capacity_factor": "float"}), '''
"""PV output model: P = C * G/1000 * PR * thermal derate."""


def run(payload: dict) -> dict:
    cap = float(payload.get("capacity_kw", 0.0))
    ghi = [float(x) for x in payload.get("irradiance_wm2", [])]
    temp = [float(x) for x in payload.get("temp_c", [20.0] * len(ghi))]
    if cap <= 0 or not ghi:
        raise ValueError("capacity_kw > 0 and irradiance_wm2 are required")
    pr = float(payload.get("performance_ratio", 0.85))
    power = []
    for i, g in enumerate(ghi):
        g = max(0.0, g)
        cell = temp[i] + (45.0 - 20.0) / 800.0 * g
        derate = max(0.0, 1.0 - 0.0035 * (cell - 25.0))
        power.append(cap * g / 1000.0 * pr * derate)
    energy_mwh = sum(power) / 1000.0
    return {"summary": f"{energy_mwh:.2f} MWh from {cap:.0f} kWp",
            "data": {"energy_mwh": energy_mwh,
                     "capacity_factor": sum(power) / cap / len(power),
                     "power_kw": power, "units": "kW / MWh"},
            "assumptions": ["NOCT 45 C", "gamma -0.35%/C", "PR as supplied"]}
''', '''
from skill import run


def test_pv():
    out = run({"capacity_kw": 1000, "irradiance_wm2": [0, 500, 1000], "temp_c": [20, 20, 20]})
    assert out["data"]["power_kw"][0] == 0
    assert 0 < out["data"]["energy_mwh"] < 3


def test_rejects_empty():
    try:
        run({"capacity_kw": 100})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"capacity_kw": 200000, "irradiance_wm2": [0, 300, 800, 950, 400, 0],
      "temp_c": [18, 20, 24, 26, 22, 18]})

write("thermodynamics", manifest(
    "thermodynamics", "Close a steady energy balance and report the residual.", "thermal",
    {"input_w": "float", "output_w": "float", "loss_w": "float", "stored_delta_w": "float"},
    {"residual_w": "float", "closed": "bool"}), '''
"""Energy-balance closure for a thermal/electrical control volume."""


def run(payload: dict) -> dict:
    pin = float(payload.get("input_w", 0.0))
    pout = float(payload.get("output_w", 0.0))
    loss = float(payload.get("loss_w", 0.0))
    stored = float(payload.get("stored_delta_w", 0.0))
    residual = pin - pout - loss - stored
    tol = 0.02 * max(1.0, abs(pin))
    return {"summary": f"residual {residual:.3f} W ({'closed' if abs(residual) <= tol else 'open'})",
            "data": {"residual_w": residual, "closed": abs(residual) <= tol,
                     "efficiency": pout / pin if pin else None, "units": "W"},
            "assumptions": ["steady state", "2% closure tolerance"]}
''', '''
from skill import run


def test_closed():
    out = run({"input_w": 100, "output_w": 40, "loss_w": 60, "stored_delta_w": 0})
    assert out["data"]["closed"] is True


def test_open():
    out = run({"input_w": 100, "output_w": 120, "loss_w": 0, "stored_delta_w": 0})
    assert out["data"]["closed"] is False
''', {"input_w": 1000, "output_w": 300, "loss_w": 680, "stored_delta_w": 20})

write("spectroscopy", manifest(
    "spectroscopy", "Hydrogen transition wavelength from the Rydberg formula.", "atomic",
    {"n_lower": "int", "n_upper": "int"}, {"wavelength_nm": "float", "energy_ev": "float"}), '''
"""Rydberg reference calculation for hydrogen-like transitions."""
RYDBERG_EV = 13.605693122994
HC_EV_NM = 1239.841984


def run(payload: dict) -> dict:
    n1 = int(payload.get("n_lower", 0))
    n2 = int(payload.get("n_upper", 0))
    if n1 < 1 or n2 <= n1:
        raise ValueError("require 1 <= n_lower < n_upper")
    energy = RYDBERG_EV * (1 / n1 ** 2 - 1 / n2 ** 2)
    lam = HC_EV_NM / energy
    series = {1: "Lyman", 2: "Balmer", 3: "Paschen"}.get(n1, "higher")
    return {"summary": f"{series} transition {n1}->{n2}: {lam:.2f} nm",
            "data": {"energy_ev": energy, "wavelength_nm": lam, "series": series,
                     "units": "eV, nm"},
            "assumptions": ["ideal hydrogen", "infinitely heavy nucleus"]}
''', '''
from skill import run


def test_balmer_alpha():
    out = run({"n_lower": 2, "n_upper": 3})
    assert abs(out["data"]["wavelength_nm"] - 656.1) < 1.0


def test_order():
    try:
        run({"n_lower": 3, "n_upper": 2})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"n_lower": 2, "n_upper": 3})
