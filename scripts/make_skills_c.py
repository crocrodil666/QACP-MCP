"""Generate bundled skills: nuclear evidence, wireless power, Cirq."""
import json
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "skills"


def write(name, man, code, tests, example):
    d = ROOT / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    (d / "skill.py").write_text(textwrap.dedent(code).lstrip(), encoding="utf-8")
    (d / "test_skill.py").write_text(textwrap.dedent(tests).lstrip(), encoding="utf-8")
    (d / "example.json").write_text(json.dumps(example, indent=2), encoding="utf-8")
    print("wrote", d)


def manifest(name, description, category, inputs, outputs):
    return {"name": name, "slug": name, "version": "1.0.0", "description": description,
            "category": category, "inputs": inputs, "outputs": outputs,
            "license": "proprietary (OneNess Technologies)", "entry": "skill.py",
            "tests": "test_skill.py", "example": "example.json"}


write("civilian-nuclear-evidence", manifest(
    "civilian-nuclear-evidence",
    "Capacity factor and thermal energy from published nuclear generation.", "nuclear",
    {"generation_twh": "float", "capacity_gw": "float", "year_hours": "float"},
    {"capacity_factor": "float", "thermal_energy_pj": "float"}), '''
"""Energy accounting for published civilian nuclear generation."""


def run(payload: dict) -> dict:
    gen = float(payload.get("generation_twh", 0.0))
    cap = float(payload.get("capacity_gw", 0.0))
    hours = float(payload.get("year_hours", 8760))
    if cap <= 0:
        raise ValueError("capacity_gw must be positive")
    possible = cap * hours / 1000.0
    cf = gen / possible if possible else 0.0
    thermal_pj = gen * 3.6 * (1.0 / 0.33)
    return {"summary": f"capacity factor {cf:.3f}; ~{thermal_pj:.0f} PJ thermal at 33% efficiency",
            "data": {"capacity_factor": cf, "thermal_energy_pj": thermal_pj,
                     "generation_twh": gen, "possible_twh": possible, "units": "TWh, PJ"},
            "assumptions": ["published net generation is measured/reported",
                            "33% conversion efficiency is an explicit assumption"]}
''', '''
from skill import run


def test_capacity_factor():
    out = run({"generation_twh": 89.0, "capacity_gw": 13.6, "year_hours": 8760})
    assert 0.7 < out["data"]["capacity_factor"] < 0.8


def test_requires_capacity():
    try:
        run({"generation_twh": 10})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"generation_twh": 89.0, "capacity_gw": 13.6, "year_hours": 8760})

write("wireless-power", manifest(
    "wireless-power", "Two-coil inductive link efficiency from an equivalent circuit.", "wireless",
    {"k": "float", "freq_hz": "float", "l_h": "float", "r_ohm": "float", "rload_ohm": "float"},
    {"efficiency": "float", "output_w": "float"}), '''
"""Two-coil inductive link (series R-L, AC steady state)."""
import math


def run(payload: dict) -> dict:
    k = float(payload.get("k", 0.0))
    f = float(payload.get("freq_hz", 85000))
    l = float(payload.get("l_h", 1e-4))
    r = float(payload.get("r_ohm", 0.1))
    rload = float(payload.get("rload_ohm", 10.0))
    v = float(payload.get("v_in", 10.0))
    if not 0 < k <= 1 or f <= 0 or rload <= 0:
        raise ValueError("0 < k <= 1, f > 0, rload > 0 required")
    w = 2 * math.pi * f
    m = k * l
    xm = w * m
    z2 = r + rload
    i1 = v / (r + xm ** 2 / z2)
    i2 = xm * i1 / z2
    p_in = v * i1
    p_out = i2 ** 2 * rload
    return {"summary": f"efficiency {p_out / p_in:.3f} at k={k}",
            "data": {"efficiency": p_out / p_in, "output_w": p_out, "input_w": p_in,
                     "loss_w": p_in - p_out, "units": "W"},
            "assumptions": ["matched coils L1=L2", "coil-terminal boundary",
                            "no inverter/rectifier"]}
''', '''
from skill import run


def test_efficiency():
    out = run({"k": 0.2, "freq_hz": 85000, "l_h": 1e-4, "r_ohm": 0.1, "rload_ohm": 10})
    assert 0 < out["data"]["efficiency"] < 1


def test_bad_k():
    try:
        run({"k": 2})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"k": 0.2, "freq_hz": 85000, "l_h": 0.0001, "r_ohm": 0.1, "rload_ohm": 10.0, "v_in": 10.0})


write("cirq-experiments", manifest(
    "cirq-experiments", "Bell-state simulation with an exact state fidelity.", "quantum",
    {"shots": "int", "seed": "int"}, {"counts": "dict", "state_fidelity": "float"}), '''
"""Cirq Bell-state experiment (simulator only)."""
import math

import cirq
import numpy as np


def run(payload: dict) -> dict:
    shots = int(payload.get("shots", 500))
    seed = int(payload.get("seed", 7))
    if not 10 <= shots <= 100000:
        raise ValueError("shots must be 10..100000")
    q0, q1 = cirq.LineQubit.range(2)
    circuit = cirq.Circuit(cirq.H(q0), cirq.CNOT(q0, q1))
    sim = cirq.Simulator(seed=seed)
    state = sim.simulate(circuit).final_state_vector
    ideal = np.array([1, 0, 0, 1], dtype=complex) / math.sqrt(2)
    fidelity = float(abs(np.vdot(ideal, state)) ** 2)
    counts = sim.run(circuit + cirq.measure(q0, q1, key="m"),
                     repetitions=shots).histogram(key="m")
    return {"summary": f"Bell state fidelity {fidelity:.6f} from {shots} shots",
            "data": {"counts": {str(k): int(v) for k, v in sorted(counts.items())},
                     "state_fidelity": fidelity, "shots": shots, "seed": seed,
                     "backend": "cirq.Simulator", "kind": "simulation"},
            "assumptions": ["simulator, not hardware", "exact fidelity from state vector"]}
''', '''
from skill import run


def test_bell():
    out = run({"shots": 200, "seed": 3})
    assert out["data"]["state_fidelity"] > 0.999
    assert out["data"]["backend"] == "cirq.Simulator"


def test_shot_bounds():
    try:
        run({"shots": 1})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
''', {"shots": 500, "seed": 7})

