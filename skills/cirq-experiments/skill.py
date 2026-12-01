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
