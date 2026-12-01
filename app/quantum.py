"""Cirq experiments: superposition, entanglement, teleportation and a matched
three-arm benchmark. Everything here is a *simulation* and is labelled as such.
"""
from __future__ import annotations

import math
import time
from typing import Any

import cirq
import numpy as np


def _sim(seed: int):
    return cirq.Simulator(seed=seed)


def superposition(qubits: int = 3, shots: int = 1000, seed: int = 7) -> dict[str, Any]:
    if not 1 <= qubits <= 8:
        raise ValueError("qubits must be 1..8 for this simulator")
    qs = cirq.LineQubit.range(qubits)
    circuit = cirq.Circuit(cirq.H(q) for q in qs)
    circuit.append(cirq.measure(*qs, key="m"))
    started = time.perf_counter()
    result = _sim(seed).run(circuit, repetitions=1000 if shots <= 0 else shots)
    runtime = time.perf_counter() - started
    counts = result.histogram(key="m")
    total = sum(counts.values())
    probs = {k: v / total for k, v in counts.items()}
    uniform = 1.0 / (2 ** qubits)
    tvd = 0.5 * sum(abs(p - uniform) for p in probs.values())
    return {
        "kind": "simulation", "backend": "cirq.Simulator", "seed": seed, "shots": shots,
        "qubits": qubits, "circuit_depth": len(circuit), "gate_count": len(list(circuit.all_operations())),
        "counts": {str(k): int(v) for k, v in sorted(counts.items())},
        "probabilities": {str(k): v for k, v in probs.items()},
        "uniform_probability": uniform, "total_variation_distance": tvd,
        "runtime_s": runtime, "circuit": str(circuit),
        "note": "Hadamard on |0...0>; simulator output, not hardware",
    }


def entanglement(qubits: int = 2, shots: int = 1000, seed: int = 11, ghz: bool = True) -> dict[str, Any]:
    if not 2 <= qubits <= 8:
        raise ValueError("qubits must be 2..8")
    qs = cirq.LineQubit.range(qubits)
    circuit = cirq.Circuit(cirq.H(qs[0]))
    if ghz:
        circuit.append(cirq.CNOT(qs[0], q) for q in qs[1:])
    else:
        circuit.append(cirq.CNOT(qs[0], qs[1]))
    state = _sim(seed).simulate(circuit).final_state_vector
    ideal = np.zeros(2 ** qubits, dtype=complex)
    ideal[0] = 1 / math.sqrt(2)
    ideal[-1] = 1 / math.sqrt(2)
    if not ghz:
        ideal = np.zeros(2 ** qubits, dtype=complex)
        for i in (0, 3):
            ideal[i] = 1 / math.sqrt(2)
    fidelity = float(abs(np.vdot(ideal, state)) ** 2)
    circuit.append(cirq.measure(*qs, key="m"))
    result = _sim(seed).run(circuit, repetitions=shots)
    counts = result.histogram(key="m")
    total = sum(counts.values()) or 1
    expected = {"0" * qubits, "1" * qubits} if ghz else {"00", "11"}
    leakage = sum(v for k, v in counts.items() if format(k, f"0{qubits}b") not in expected) / total
    return {
        "kind": "simulation", "backend": "cirq.Simulator", "seed": seed, "shots": shots,
        "qubits": qubits, "circuit_depth": len(circuit),
        "counts": {str(k): int(v) for k, v in sorted(counts.items())},
        "state_fidelity": fidelity, "leakage_to_non_ideal_basis_states": leakage,
        "circuit": str(circuit),
        "note": "state fidelity from the exact state vector; counts from shots",
    }


def teleportation(theta: float = math.pi / 3, shots: int = 1000, seed: int = 5) -> dict[str, Any]:
    q0, q1, q2 = cirq.LineQubit.range(3)
    circuit = cirq.Circuit()
    circuit.append(cirq.ry(theta)(q0))
    circuit.append([cirq.H(q1), cirq.CNOT(q1, q2)])
    circuit.append([cirq.CNOT(q0, q1), cirq.H(q0)])
    circuit.append(cirq.measure(q0, key="m0"))
    circuit.append(cirq.measure(q1, key="m1"))
    circuit.append(cirq.X(q2).with_classical_controls("m1"))
    circuit.append(cirq.Z(q2).with_classical_controls("m0"))
    started = time.perf_counter()
    result = _sim(seed).simulate(circuit)
    runtime = time.perf_counter() - started
    state = result.final_state_vector
    # reduced density matrix of q2 (q2 is the last axis after reshape)
    psi = state.reshape(2, 2, 2)
    rho2 = np.einsum("abi,abj->ij", psi, psi.conj())
    target = np.array([math.cos(theta / 2), math.sin(theta / 2)], dtype=complex)
    fidelity = float(np.real(np.vdot(target, rho2 @ target)))
    sample_circuit = circuit + cirq.measure(q2, key="out")
    sampled = _sim(seed + 1).run(sample_circuit, repetitions=shots)
    vals = sampled.measurements["out"].ravel()
    p1 = float(np.mean(vals)) if len(vals) else 0.0
    return {
        "kind": "simulation", "backend": "cirq.Simulator", "seed": seed, "shots": shots,
        "qubits": 3, "circuit_depth": len(circuit), "state_prepared_angle_rad": theta,
        "expected_p_one": math.sin(theta / 2) ** 2, "sampled_p_one": p1,
        "output_state_fidelity": fidelity, "runtime_s": runtime, "circuit": str(circuit),
        "note": "teleportation with classical corrections; fidelity of the reduced output state",
    }


def _encode_features(x: np.ndarray, qubits: int, reps: int = 2) -> cirq.Circuit:
    qs = cirq.LineQubit.range(qubits)
    circuit = cirq.Circuit()
    for r in range(reps):
        for i, q in enumerate(qs):
            circuit.append(cirq.ry(float(x[i % len(x)]) + 0.37 * r)(q))
        for i in range(qubits - 1):
            circuit.append(cirq.CNOT(qs[i], qs[i + 1]))
        for i, q in enumerate(qs):
            circuit.append(cirq.rz(float(x[(i + 1) % len(x)]) * 1.3)(q))
    return circuit


def matched_benchmark(samples: int = 120, qubits: int = 3, shots: int = 1024,
                      seed: int = 42, train_fraction: float = 0.7) -> dict[str, Any]:
    """Classical baseline vs classical agent fusion vs Cirq agent fusion.

    Task: predict a scalar "energy state" score from an abstract encoded state.
    Matched inputs, matched train/test split, identical scoring (test MSE).
    """
    if not 2 <= qubits <= 5:
        raise ValueError("qubits must be 2..5")
    if not 40 <= samples <= 600:
        raise ValueError("samples must be 40..600")
    rng = np.random.default_rng(seed)
    dim = 2 ** qubits
    X = rng.normal(size=(samples, dim))
    X /= np.linalg.norm(X, axis=1, keepdims=True)
    w = rng.normal(size=(dim, dim))
    w = (w + w.T) / 2
    y = np.einsum("ni,ij,nj->n", X, w, X) / 2 + 0.05 * rng.normal(size=samples)
    n_train = int(samples * train_fraction)
    idx = rng.permutation(samples)
    tr, te = idx[:n_train], idx[n_train:]
    Xtr, Xte, ytr, yte = X[tr], X[te], y[tr], y[te]

    def ridge(Xa: np.ndarray, ya: np.ndarray, Xb: np.ndarray, lam: float = 1e-3) -> np.ndarray:
        A = Xa.T @ Xa + lam * np.eye(Xa.shape[1])
        beta = np.linalg.solve(A, Xa.T @ ya)
        return Xb @ beta

    def mse(pred: np.ndarray) -> float:
        return float(np.mean((pred - yte) ** 2))

    t0 = time.perf_counter()
    base_pred = ridge(Xtr, ytr, Xte)
    t_base = time.perf_counter() - t0

    t0 = time.perf_counter()
    preds = []
    for _ in range(3):
        boot = rng.choice(len(tr), size=len(tr), replace=True)
        preds.append(ridge(Xtr[boot], ytr[boot], Xte))
    fusion_pred = np.mean(preds, axis=0)
    t_fusion = time.perf_counter() - t0

    t0 = time.perf_counter()
    qrng = np.random.default_rng(seed)
    angles = qrng.uniform(0, math.pi, size=(samples, qubits))
    circuits = [_encode_features(angles[i], qubits) for i in range(samples)]
    sim = cirq.Simulator(seed=seed)
    states = [sim.simulate(c).final_state_vector for c in circuits]
    K = np.zeros((samples, samples))
    for i in range(samples):
        for j in range(i, samples):
            v = float(abs(np.vdot(states[i], states[j])) ** 2)
            K[i, j] = K[j, i] = v
    encode_decode = time.perf_counter() - t0
    Ktr, Kte = K[np.ix_(tr, tr)], K[np.ix_(te, tr)]
    lam = 1e-3
    alpha = np.linalg.solve(Ktr + lam * np.eye(len(tr)), ytr)
    q_pred = Kte @ alpha
    t_quantum = time.perf_counter() - t0

    circuit = circuits[0]
    depth = len(circuit)
    ops = len(list(circuit.all_operations()))
    diag = circuit + cirq.measure(*cirq.LineQubit.range(qubits), key="m")
    res = sim.run(diag, repetitions=shots)
    counts = res.histogram(key="m")
    total = sum(counts.values()) or 1
    exact = np.abs(states[0]) ** 2
    sampled = np.zeros(dim)
    for k, v in counts.items():
        sampled[int(k)] = v / total
    tvd = float(0.5 * np.sum(np.abs(sampled - exact)))

    arms = [
        {"arm": "classical_baseline", "test_mse": mse(base_pred), "runtime_s": t_base,
         "qubits": 0, "circuit_depth": 0, "shots": 0, "encoding_decoding_s": 0.0},
        {"arm": "classical_agent_fusion", "test_mse": mse(fusion_pred), "runtime_s": t_fusion,
         "qubits": 0, "circuit_depth": 0, "shots": 0, "encoding_decoding_s": 0.0},
        {"arm": "agent_fusion_cirq", "test_mse": mse(q_pred), "runtime_s": t_quantum,
         "qubits": qubits, "circuit_depth": depth, "shots": shots,
         "encoding_decoding_s": encode_decode, "kernel_sampling_tvd": tvd},
    ]
    best = min(arms, key=lambda a: a["test_mse"])
    return {
        "kind": "simulation", "backend": "cirq.Simulator + numpy ridge",
        "seed": seed, "samples": samples, "qubits": qubits, "shots": shots,
        "train_size": int(len(tr)), "test_size": int(len(te)),
        "metric": "test mean squared error (matched split and inputs)",
        "arms": arms, "best_arm": best["arm"], "advantage_claimed": False,
        "note": ("Differences are reported only for these conditions. A simulator result is not "
                 "quantum advantage; encoding and decoding time is included in the runtime."),
        "circuit_depth": depth, "gate_count": ops,
        "input_hash": __import__("hashlib").sha256(np.round(angles, 12).tobytes()).hexdigest()[:16],
    }
