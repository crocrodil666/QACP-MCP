"""Agent state, fusion, mutation, worker reproduction and Cirq research (10)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

from .. import quantum, storage
from ..charts import chart, series
from ..config import SERVER_VERSION
from ..registry import tool
from .common import env

STATE_KINDS = {"particle", "atomic_transition", "battery_cell", "grid_component", "energy_hypothesis"}
TRANSFORMS = {"age_cycles": "v1", "scale_power": "v1", "shift_transition": "v1",
              "decay": "v1", "relabel": "v1"}


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


@tool("encode_agent_state", "Encode a typed agent state (particle, transition, cell, grid, hypothesis).",
      ("agent", "state"))
def encode_agent_state(kind: str = "grid_component", payload: dict[str, Any] | None = None,
                       version: str = "1.0.0") -> dict[str, Any]:
    if kind not in STATE_KINDS:
        raise ValueError(f"kind must be one of {sorted(STATE_KINDS)}")
    body = payload or {}
    state = {"kind": kind, "version": version, "payload": body,
             "state_id": f"st_{_hash({'kind': kind, 'payload': body, 'version': version})}",
             "server_version": SERVER_VERSION}
    return env(f"Encoded {kind} agent state {state['state_id']} (v{version}).",
               data={"state": state, "kinds": sorted(STATE_KINDS)},
               metrics={"payload_keys": len(body)})


@tool("transform_agent_state", "Apply a versioned transformation to a typed agent state.",
      ("agent", "transform"))
def transform_agent_state(state: dict[str, Any], transform: str = "age_cycles",
                          params: dict[str, Any] | None = None) -> dict[str, Any]:
    if state.get("kind") not in STATE_KINDS:
        raise ValueError("state must come from encode_agent_state")
    if transform not in TRANSFORMS:
        raise ValueError(f"transform must be one of {sorted(TRANSFORMS)}")
    p = params or {}
    body = json.loads(json.dumps(state.get("payload", {})))
    out_version = TRANSFORMS[transform]
    if transform == "age_cycles":
        cycles = float(p.get("cycles", 100))
        body["cycles"] = float(body.get("cycles", 0)) + cycles
        body["soh"] = max(0.0, float(body.get("soh", 1.0)) -
                          float(p.get("fade_per_cycle", 0.0001)) * cycles)
    elif transform == "scale_power":
        body["power_mw"] = float(body.get("power_mw", 1.0)) * float(p.get("factor", 1.0))
    elif transform == "shift_transition":
        body["n_upper"] = int(body.get("n_upper", 2)) + int(p.get("delta_n", 1))
    elif transform == "decay":
        import math
        hl = float(p.get("half_life_s", 1.0))
        t = float(p.get("elapsed_s", 0.0))
        body["activity_bq"] = float(body.get("activity_bq", 1.0)) * math.exp(-math.log(2) * t / hl)
    elif transform == "relabel":
        body["label"] = str(p.get("label", body.get("label", "relabelled")))
    new = {"kind": state["kind"], "version": out_version, "payload": body,
           "parent_state_id": state.get("state_id"), "transform": transform, "params": p,
           "state_id": f"st_{_hash({'kind': state['kind'], 'payload': body, 'v': out_version})}"}
    return env(f"Applied {transform} ({out_version}) -> {new['state_id']}.",
               data={"state": new}, metrics={"transform_version": out_version})


@tool("fuse_agent_states", "Fuse agent states with an explicit operator and report dispersion.",
      ("agent", "fusion"))
def fuse_agent_states(states: list[dict[str, Any]], operator: str = "weighted_mean",
                      weights: list[float] | None = None) -> dict[str, Any]:
    if len(states) < 2:
        raise ValueError("provide at least two states")
    if operator not in {"weighted_mean", "max", "min", "consensus"}:
        raise ValueError("operator must be weighted_mean, max, min or consensus")
    kinds = {s.get("kind") for s in states}
    if len(kinds) != 1:
        raise ValueError("fused states must share one kind")
    w = np.asarray(weights or [1.0] * len(states), dtype=float)
    w = w / w.sum()
    keys: dict[str, list[float]] = {}
    for s in states:
        for k, v in (s.get("payload") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                keys.setdefault(k, []).append(float(v))
    fused, dispersion = {}, {}
    for k, vals in keys.items():
        arr = np.asarray(vals)
        if len(arr) != len(states):
            continue
        if operator == "weighted_mean":
            fused[k] = float(np.dot(arr, w[:len(arr)]))
        elif operator == "max":
            fused[k] = float(arr.max())
        elif operator == "min":
            fused[k] = float(arr.min())
        else:
            fused[k] = float(np.median(arr))
        dispersion[k] = float(np.sqrt(np.average((arr - fused[k]) ** 2, weights=w[:len(arr)])))
    out = {"kind": states[0]["kind"], "operator": operator, "payload": fused,
           "dispersion": dispersion, "parents": [s.get("state_id") for s in states],
           "weights": w.tolist(),
           "state_id": f"st_{_hash({'fused': fused, 'op': operator})}"}
    return env(f"Fused {len(states)} {out['kind']} states with {operator}; {len(fused)} numeric fields, "
               f"mean dispersion {np.mean(list(dispersion.values())) if dispersion else 0:.4g}.",
               data={"state": out},
               chart=chart("Fused fields", list(fused)[:20],
                           [series("fused", [fused[k] for k in list(fused)[:20]], "native units"),
                            series("dispersion", [dispersion.get(k, 0) for k in list(fused)[:20]],
                                   "native units")]),
               warnings=["fusion averages only numeric fields; categorical evidence must be reviewed manually"])


@tool("mutate_candidate", "Mutate a computational candidate within declared bounds (seeded).",
      ("agent", "mutation"))
def mutate_candidate(candidate: dict[str, Any], bounds: dict[str, list[float]],
                     rate: float = 0.1, seed: int = 7, mutations: int = 1) -> dict[str, Any]:
    if not candidate:
        raise ValueError("candidate must not be empty")
    if not bounds:
        raise ValueError("declare numeric bounds, e.g. {'x': [0, 1]}")
    if not 0 < rate <= 1:
        raise ValueError("rate must be in (0,1]")
    rng = np.random.default_rng(seed)
    out = dict(candidate)
    changes = {}
    for _ in range(max(1, mutations)):
        key = str(rng.choice(list(bounds)))
        lo, hi = bounds[key]
        base = float(out.get(key, (float(lo) + float(hi)) / 2))
        span = float(hi) - float(lo)
        new = float(np.clip(base + rng.normal(0, rate * span), lo, hi))
        out[key] = new
        changes[key] = {"from": base, "to": new, "bounds": [lo, hi]}
    out["_mutation"] = {"seed": seed, "rate": rate, "changes": changes}
    return env(f"Mutated {list(changes)} within declared bounds (seed {seed}).",
               data={"candidate": out, "changes": changes, "seed": seed},
               warnings=["mutation is a computational variation, not evidence of physical feasibility"])


@tool("spawn_worker", "Spawn a Hermes worker from a versioned manifest with limits and a fixed seed.",
      ("agent", "worker", "hermes"))
def spawn_worker(manifest: dict[str, Any], parent_run_id: str = "", seed: int = 42,
                 max_seconds: int = 120, max_workers: int = 1) -> dict[str, Any]:
    if not manifest.get("name") or not manifest.get("version"):
        raise ValueError("manifest must declare name and version")
    if max_workers > 4:
        raise ValueError("max_workers is capped at 4")
    worker_id = storage.new_id("worker_")
    record = {"worker_id": worker_id, "manifest": manifest, "manifest_hash": _hash(manifest),
              "parent_run_id": parent_run_id or None, "seed": seed,
              "resources": {"max_seconds": max_seconds, "max_workers": max_workers},
              "server_version": SERVER_VERSION}
    storage.kv_set(f"worker:{worker_id}", json.dumps(record))
    submitted = None
    pipeline = manifest.get("pipeline")
    if pipeline:
        from .. import runs
        try:
            submitted = runs.submit(pipeline, manifest.get("params", {}), seed=seed,
                                    parent_run_id=parent_run_id or None, max_seconds=max_seconds)
        except ValueError as exc:
            submitted = {"error": str(exc)}
    return env(f"Spawned worker {worker_id} from {manifest['name']} v{manifest['version']} "
               f"(seed {seed}, hash {record['manifest_hash']}).",
               data={"worker": record, "run": submitted},
               warnings=["workers inherit fixed seeds and resource limits; no production secrets are passed"])


@tool("reproduce_worker", "Reproduce a previously spawned worker from its versioned manifest.",
      ("agent", "worker", "reproducibility"))
def reproduce_worker(worker_id: str, seed: int | None = None) -> dict[str, Any]:
    raw = storage.kv_get(f"worker:{worker_id}")
    if not raw:
        raise ValueError(f"unknown worker_id {worker_id}")
    rec = json.loads(raw)
    new_seed = rec["seed"] if seed is None else seed
    new_id = storage.new_id("worker_")
    copy = {**rec, "worker_id": new_id, "parent_worker_id": worker_id, "seed": new_seed}
    storage.kv_set(f"worker:{new_id}", json.dumps(copy))
    identical = _hash(rec["manifest"]) == _hash(copy["manifest"]) and new_seed == rec["seed"]
    return env(f"Reproduced worker {worker_id} as {new_id}; manifest identical: {identical}, "
               f"seed {new_seed}.", data={"original": rec, "reproduction": copy,
                                          "manifest_identical": identical},
               warnings=[] if identical else ["seed or manifest differs from the original run"])


@tool("simulate_superposition", "Cirq simulation of a uniform superposition with shot statistics.",
      ("quantum", "cirq", "simulation"))
def simulate_superposition(qubits: int = 3, shots: int = 1000, seed: int = 7) -> dict[str, Any]:
    r = quantum.superposition(qubits, shots, seed)
    return env(f"Cirq H^{qubits} with {shots} shots: TVD from uniform {r['total_variation_distance']:.4f}.",
               data=r, chart=chart("Superposition counts", list(r["counts"]),
                                   [series("counts", list(r["counts"].values()), "shots", kind="bar")],
                                   chart_type="bar"),
               warnings=["simulator output, not hardware"])



@tool("simulate_entanglement", "Cirq simulation of a Bell/GHZ state with state fidelity.",
      ("quantum", "cirq", "simulation"))
def simulate_entanglement(qubits: int = 2, shots: int = 1000, seed: int = 11,
                          ghz: bool = True) -> dict[str, Any]:
    r = quantum.entanglement(qubits, shots, seed, ghz)
    return env(f"{'GHZ' if ghz else 'Bell'} state ({qubits} qubits): state fidelity "
               f"{r['state_fidelity']:.6f}, leakage {r['leakage_to_non_ideal_basis_states']:.4f}.",
               data=r, chart=chart("Entanglement counts", list(r["counts"]),
                                   [series("counts", list(r["counts"].values()), "shots", kind="bar")],
                                   chart_type="bar"),
               warnings=["simulator output; state fidelity is exact, counts are sampled"])


@tool("simulate_teleportation", "Cirq teleportation experiment with output-state fidelity.",
      ("quantum", "cirq", "simulation"))
def simulate_teleportation(theta: float = 1.0471975511965976, shots: int = 1000,
                           seed: int = 5) -> dict[str, Any]:
    r = quantum.teleportation(theta, shots, seed)
    return env(f"Teleportation fidelity {r['output_state_fidelity']:.6f} "
               f"(prepared angle {theta:.4f} rad, {shots} shots).",
               data=r, chart=chart("Teleported state", ["expected P(1)", "sampled P(1)"],
                                   [series("probability", [r["expected_p_one"], r["sampled_p_one"]],
                                           "probability", kind="bar")], chart_type="bar"),
               warnings=["simulator output, not hardware"])


@tool("run_matched_benchmark", "Matched 3-arm benchmark: classical, classical fusion and Cirq fusion.",
      ("quantum", "benchmark", "simulation"))
def run_matched_benchmark(samples: int = 120, qubits: int = 3, shots: int = 1024,
                          seed: int = 42) -> dict[str, Any]:
    r = quantum.matched_benchmark(samples, qubits, shots, seed)
    arms = r["arms"]
    return env(f"Matched benchmark (seed {seed}): best arm {r['best_arm']} with test MSE "
               f"{min(a['test_mse'] for a in arms):.5f}; no quantum advantage is claimed.",
               data=r, chart=chart("Matched benchmark test MSE", [a["arm"] for a in arms],
                                   [series("test MSE", [a["test_mse"] for a in arms], "MSE", kind="bar")],
                                   chart_type="bar"),
               warnings=["simulator-only result; conditions and encoding/decoding cost are reported"])
