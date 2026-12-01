"""SIGMA-8: an invented benchmark with a pinned seed, a scorer and reference outputs.

Task. An agent state is a matrix of 8-byte rows. A hidden transform is applied
to it. A candidate must recover the transformed matrix from the untransformed
one. Nothing about the transform is disclosed to the candidate; only paired
development cases are.

Why the hidden transform is not a single affine byte map: it composes a keyed
substitution table, a row coupling, a rotation and an affine step. The benchmark
checks that claim exhaustively over all 256 byte values, so the blind
single-affine reference is legitimately weaker than the truth - and, crucially,
that reference is a *blind* baseline, not an oracle.

Scoring is a mean byte error in ``[0, 1]`` (0 is exact), plus the fraction of
exactly recovered rows and a tag-collision rate. Lower is better for the first
and third; higher is better for the second.
"""
from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from .interpreter import CELLS, apply_stack

DEV_SEED = 20260101
TEST_SEED = 20260202
FRESH_SEED = 20260303


def _keyed_table(seed: int) -> list[int]:
    rng = np.random.default_rng(seed ^ 0xA5A5)
    return [int(v) for v in rng.permutation(256).tolist()]


def hidden_stack(seed: int) -> list[dict[str, Any]]:
    """The pinned hidden transform. Deterministic in ``seed``."""
    rng = np.random.default_rng(seed)
    perm = [int(p) for p in rng.permutation(CELLS).tolist()]
    return [
        {"kind": "sub_table", "params": {"table": _keyed_table(seed)}},
        {"kind": "xor_prev_row", "params": {"offset": 1}},
        {"kind": "rotl", "params": {"k": 3}},
        {"kind": "affine", "params": {"a": 5, "c": 59}},
        {"kind": "permute", "params": {"perm": perm}},
        {"kind": "xor_const", "params": {"c": 165}},
    ]


def make_cases(seed: int, n_rows: int = 64, cells: int = CELLS) -> dict[str, Any]:
    """Paired cases: an input state and the hidden transform of it."""
    rng = np.random.default_rng(seed)
    raw = rng.integers(0, 256, size=(n_rows, cells), dtype=np.int64)
    rows = [bytes(int(v) & 0xFF for v in raw[i]) for i in range(n_rows)]
    target = apply_stack(rows, hidden_stack(seed))
    return {
        "seed": seed, "rows": n_rows, "cells": cells, "inputs": rows, "targets": target,
        "input_hash": hashlib.sha256(bytes(b for r in rows for b in r)).hexdigest()[:16],
        "target_hash": hashlib.sha256(bytes(b for r in target for b in r)).hexdigest()[:16],
        "stack": hidden_stack(seed),
    }


def collision_rate(rows: list[bytes]) -> float:
    if not rows:
        return 0.0
    distinct = len({bytes(r) for r in rows})
    return round(1.0 - distinct / len(rows), 6)


def score_rows(predicted: list[bytes], target: list[bytes]) -> dict[str, Any]:
    """Mean absolute byte error, exact-row fraction and tag collisions."""
    n = min(len(predicted), len(target))
    if n == 0:
        return {"rows": 0, "mean_byte_error": 1.0, "exact_row_fraction": 0.0,
                "collision_rate": 0.0, "scored_rows": 0}
    total = 0
    exact = 0
    width = len(bytes(target[0]))
    for i in range(n):
        a, b = bytes(predicted[i]), bytes(target[i])
        if len(a) != width:
            raise ValueError("predicted row width does not match the target")
        if a == b:
            exact += 1
        total += sum(abs(int(x) - int(y)) for x, y in zip(a, b))
    return {
        "rows": len(predicted), "scored_rows": n,
        "mean_byte_error": round(total / (n * width * 255), 9),
        "exact_row_fraction": round(exact / n, 6),
        "collision_rate": collision_rate(predicted),
    }


def identity_baseline(inputs: list[bytes]) -> list[bytes]:
    """Baseline 1: the fixed rule - do nothing."""
    return [bytes(r) for r in inputs]


def affine_reference(inputs: list[bytes], targets: list[bytes]) -> dict[str, Any]:
    """Baseline 2: the best blind single affine byte map (least squares, odd a).

    This is a direct reference implementation of the strongest *linear* model. It
    never sees the hidden rule stack, so it is a fair baseline rather than an
    oracle.
    """
    xs = np.array([b for row in inputs for b in row], dtype=np.float64)
    ys = np.array([b for row in targets for b in row], dtype=np.float64)
    if xs.size == 0:
        raise ValueError("affine_reference needs at least one byte")
    design = np.stack([xs, np.ones_like(xs)], axis=1)
    solution, *_ = np.linalg.lstsq(design, ys, rcond=None)
    a_raw = float(solution[0])
    best: tuple[float, int, int] | None = None
    candidates = {int(round(a_raw)) | 1}
    for delta in (-2, 0, 2):
        value = int(round(a_raw)) + delta
        if value % 2 == 0:
            value += 1
        candidates.add(max(1, min(255, value)) | 1)
    for a in sorted(candidates):
        c = int(round(float(np.mean(ys - a * xs)))) % 256
        error = float(np.mean(np.abs(((a * xs + c) % 256) - ys)))
        if best is None or error < best[0]:
            best = (error, a, c)
    assert best is not None
    _, a, c = best
    return {
        "a": a, "c": c, "predicted":
            [bytes(((a * b) + c) & 0xFF for b in row) for row in inputs],
        "note": "single affine byte map fitted on development cases only; not an oracle",
    }


def _truth_table(seed: int) -> list[int]:
    """Per-value table of the hidden transform for single-value rows."""
    stack = hidden_stack(seed)
    table = []
    for value in range(256):
        row = bytes([value] * CELLS)
        table.append(int(apply_stack([row], stack)[0][0]))
    return table


def reference_outputs(seed: int = DEV_SEED, n_rows: int = 64) -> dict[str, Any]:
    """Round 01: validate the benchmark, the scorer and the reference outputs."""
    cases = make_cases(seed, n_rows=n_rows)
    stack = hidden_stack(seed)
    truth = score_rows(cases["targets"], cases["targets"])
    identity = score_rows(identity_baseline(cases["inputs"]), cases["targets"])
    reference = affine_reference(cases["inputs"], cases["targets"])
    affine = score_rows(reference["predicted"], cases["targets"])
    table = _truth_table(seed)
    affine_fit = None
    for a in range(1, 256, 2):
        c = table[0] % 256
        if all((a * v + c) % 256 == table[v] for v in range(256)):
            affine_fit = {"a": a, "c": c}
            break
    checks = {
        "truth_scores_zero": truth["mean_byte_error"] == 0.0 and truth["exact_row_fraction"] == 1.0,
        "identity_is_worse_than_truth": identity["mean_byte_error"] > truth["mean_byte_error"],
        "blind_affine_is_worse_than_truth": affine["mean_byte_error"] > truth["mean_byte_error"],
        "hidden_is_not_a_single_affine_map": affine_fit is None,
        "scorer_is_bounded": (0.0 <= truth["mean_byte_error"] <= 1.0
                              and 0.0 <= identity["mean_byte_error"] <= 1.0),
        "collision_rate_in_unit_interval": 0.0 <= identity["collision_rate"] <= 1.0,
        "pinned_cases_are_reproducible": (
            make_cases(seed, n_rows=n_rows)["input_hash"] == cases["input_hash"]),
    }
    return {
        "benchmark": "SIGMA-8", "seed": seed, "rows": n_rows, "cells": CELLS,
        "input_hash": cases["input_hash"], "target_hash": cases["target_hash"],
        "scores": {"truth": truth, "identity_baseline": identity,
                   "blind_affine_reference": affine},
        "affine_reference_params": {"a": reference["a"], "c": reference["c"]},
        "hidden_stack": stack, "hidden_stack_kinds": [r["kind"] for r in stack],
        "truth_table_sha256_16": hashlib.sha256(bytes(table)).hexdigest()[:16],
        "checks": checks, "all_checks_pass": all(checks.values()),
        "note": ("The benchmark is invented. The hidden stack is not a single affine map, so the "
                 "blind affine reference is a real baseline and not an oracle."),
    }


def evaluate(stack: list[dict[str, Any]], cases: dict[str, Any]) -> dict[str, Any]:
    """Score any rule stack on a case set (development, test or fresh)."""
    try:
        predicted = apply_stack(cases["inputs"], stack)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "mean_byte_error": 1.0, "exact_row_fraction": 0.0, "collision_rate": 0.0}
    scored = score_rows(predicted, cases["targets"])
    return {"ok": True, **scored, "stack_kinds": [r.get("kind") for r in stack],
            "stack_key": stack_key(stack)}


def stack_key(stack: list[dict[str, Any]]) -> str:
    import json

    raw = json.dumps(stack, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def prompt_for(cases: dict[str, Any], n_examples: int = 6) -> str:
    """The exact text handed to a model pool. Deterministic, no hidden rules."""
    lines = [
        "You are a worker in the QACP campaign. Task: infer a hidden byte transform.",
        f"Each state row is {CELLS} bytes. Development pairs (input -> output), hex:",
    ]
    for i in range(min(n_examples, len(cases["inputs"]))):
        lines.append(f"  {cases['inputs'][i].hex()} -> {cases['targets'][i].hex()}")
    lines += [
        "The transform composes several invertible steps; a single affine byte map "
        "is not enough.",
        "Reply with ONE json object and nothing else, no prose:",
        '{"stack": [{"kind": "<kind>", "params": {...}}, ...], "rationale": "<one sentence>"}',
        "Allowed kinds and params (all invertible):",
        '  affine       {"a": odd 1..255, "c": 0..255}',
        '  rotl         {"k": 1..7}',
        '  nibble_swap  {}',
        '  permute      {"perm": [8 ints, permutation of 0..7]}',
        '  xor_const    {"c": 0..255}',
        '  xor_prev_row {"offset": 1}',
        "Use at most 6 rules. Think it through silently, then output only the json.",
    ]
    return "\n".join(lines)
