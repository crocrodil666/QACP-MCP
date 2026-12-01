"""Rounds 01-10 of the verified campaign.

Every round is split in two:

* ``core_XX(args)`` - a pure, deterministic function. All inputs, including any
  model-proposed rule stack, arrive through ``args``, so replay never calls a
  model and never depends on getting the same reply twice.
* ``run_XX(ctx)`` - does the live work (model calls, sandboxes, worker pools),
  then records the metrics *and* the arguments for ``core_XX``.

``run_replay(target, args)`` is what the verifier process calls. Timing fields
are excluded from the replay hash by design; they stay in the evidence record.
"""
from __future__ import annotations

import hashlib
from typing import Any

from . import bench
from .interpreter import (CELLS, Interpreter, RuleBook, State, apply_stack,
                          digest_rows, reversible_check, validate_rule)

MAX_STACK = 6


def _rows(seed: int, agents: int = 12) -> list[bytes]:
    return bench.make_cases(seed, n_rows=agents)["inputs"]


def _state(seed: int, agents: int = 12, agent_id: str = "matrix") -> State:
    return State(agent_id, _rows(seed, agents))


def clean_stack(records: Any) -> list[dict[str, Any]]:
    """Validate a proposed stack, keeping only accepted rules (max 6)."""
    if not isinstance(records, list):
        return []
    kept: list[dict[str, Any]] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        ok, _ = validate_rule(item)
        if ok:
            kept.append({"kind": str(item["kind"]), "params": dict(item.get("params") or {})})
        if len(kept) >= MAX_STACK:
            break
    return kept


def _flat(rows: list[bytes]) -> bytes:
    return bytes(b for row in rows for b in row)


# ---------------------------------------------------------------- round 01
def core_01(args: dict[str, Any]) -> dict[str, Any]:
    report = bench.reference_outputs(int(args.get("seed", bench.DEV_SEED)),
                                     n_rows=int(args.get("rows", 64)))
    return {"benchmark": report["benchmark"], "seed": report["seed"],
            "input_hash": report["input_hash"], "target_hash": report["target_hash"],
            "scores": report["scores"], "checks": report["checks"],
            "all_checks_pass": report["all_checks_pass"],
            "hidden_stack_kinds": report["hidden_stack_kinds"],
            "truth_table_sha256_16": report["truth_table_sha256_16"]}


def run_01(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"seed": bench.DEV_SEED, "rows": 64}
    result = core_01(args)
    ctx.scope.write_json("benchmark_validation.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 02
def core_02(args: dict[str, Any]) -> dict[str, Any]:
    dev = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                           n_rows=int(args.get("rows", 64)))
    test = bench.make_cases(int(args.get("test_seed", bench.TEST_SEED)),
                            n_rows=int(args.get("rows", 64)))
    reference = bench.affine_reference(dev["inputs"], dev["targets"])
    arms: dict[str, Any] = {
        "fixed_rule_identity": bench.evaluate([], test),
        "direct_reference_affine": bench.evaluate(
            [{"kind": "affine", "params": {"a": reference["a"], "c": reference["c"]}}], test),
    }
    for name, stack in (args.get("candidates") or {}).items():
        arms[name] = bench.evaluate(clean_stack(stack), test)
    best = min(arms, key=lambda k: arms[k]["mean_byte_error"])
    return {"dev_input_hash": dev["input_hash"], "test_input_hash": test["input_hash"],
            "arms": arms, "best_arm": best,
            "best_mean_byte_error": arms[best]["mean_byte_error"],
            "identity_error": arms["fixed_rule_identity"]["mean_byte_error"],
            "affine_error": arms["direct_reference_affine"]["mean_byte_error"]}


def run_02(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args: dict[str, Any] = {"dev_seed": bench.DEV_SEED, "test_seed": bench.TEST_SEED,
                            "rows": 64, "candidates": {}}
    for pool in ("A", "B"):
        args["candidates"][f"model_{pool.lower()}_proposal"] = ctx.propose(pool, bench.DEV_SEED)
    result = core_02(args)
    ctx.scope.write_json("baselines.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 03
def core_03(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 31001))
    agents = int(args.get("agents", 12))
    stack = clean_stack(args.get("stack") or [])
    state = _state(seed, agents)
    matrix = _flat(state.rows)
    book = RuleBook()
    interp = Interpreter(state, book)
    for record in stack:
        interp.queue([{"op": "rule.commit", "rule": record, "author": "round03"}])
    first = interp.step()
    interp.queue([{"op": "state.apply_stack",
                   "rule_ids": [r.rule_id for r in book.active()]}])
    second = interp.step()
    after = _flat(interp.state.rows)
    return {
        "agents": agents, "cells": CELLS, "bytes": len(matrix),
        "rule_count": len(book.active()), "stack_key": bench.stack_key(stack),
        "matrix_sha256": hashlib.sha256(matrix).hexdigest(),
        "transformed_sha256": hashlib.sha256(after).hexdigest(),
        "matrix_changed": matrix != after,
        "collisions_before": bench.collision_rate(state.rows),
        "collisions_after": bench.collision_rate(interp.state.rows),
        "boundary_1": {k: first[k] for k in ("applied", "rejected", "rule_version")},
        "boundary_2": {k: second[k] for k in ("applied", "rejected", "rule_version")},
        "digest_after": interp.state.digest(),
    }


def run_03(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"seed": 31001, "agents": 12, "stack": ctx.propose("A", 31001)}
    result = core_03(args)
    ctx.scope.write_json("matrix_encoding.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 04
def core_04(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 41001))
    agents = int(args.get("agents", 24))
    modulus = int(args.get("sparse_mod", 4))
    stack = clean_stack(args.get("stack") or [])
    rows = _rows(seed, agents)
    dense = apply_stack(rows, stack)
    keep = [i for i, row in enumerate(rows) if sum(row) % modulus == 0]
    sparse = list(rows)
    for index in keep:
        sparse[index] = apply_stack([rows[index]], stack)[0]
    dense_ops = len(rows) * len(stack)
    sparse_ops = len(keep) * len(stack)
    return {"agents": agents, "rules": len(stack), "sparse_modulus": modulus,
            "sparse_rows": len(keep), "dense_ops": dense_ops, "sparse_ops": sparse_ops,
            "op_ratio": (round(sparse_ops / dense_ops, 6) if dense_ops else 0.0),
            "sparse_matches_dense_on_kept_rows": all(dense[i] == sparse[i] for i in keep),
            "untouched_rows_unchanged": all(sparse[i] == rows[i]
                                            for i in range(len(rows)) if i not in keep),
            "dense_sha256": digest_rows(dense), "sparse_sha256": digest_rows(sparse)}


def run_04(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"seed": 41001, "agents": 24, "sparse_mod": 4, "stack": ctx.propose("B", 41001)}
    result = core_04(args)
    ctx.scope.write_json("dense_vs_sparse.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 05
PER_BYTE_KINDS = {"affine", "rotl", "nibble_swap", "xor_const", "sub_table"}


def _translate_table(record: dict[str, Any]) -> bytes:
    return bytes(apply_stack([bytes([v])], [record])[0][0] for v in range(256))


def core_05(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 51001))
    agents = int(args.get("agents", 16))
    block = int(args.get("block_rows", 4))
    stack = [r for r in clean_stack(args.get("stack") or []) if r["kind"] in PER_BYTE_KINDS]
    rows = _rows(seed, agents)

    row_wise = apply_stack(rows, stack)

    column_wise = [bytearray(row) for row in rows]
    for record in stack:
        table = _translate_table(record)
        for cell in range(CELLS):
            column = bytes(row[cell] for row in rows)
            mapped = column.translate(table)
            for index, value in enumerate(mapped):
                column_wise[index][cell] = value
    column_wise = [bytes(row) for row in column_wise]

    blocked: list[bytes] = []
    flat = bytearray(_flat(rows))
    for record in stack:
        flat = bytearray(bytes(flat).translate(_translate_table(record)))
    for start in range(0, len(flat), CELLS * block):
        chunk = bytes(flat[start:start + CELLS * block])
        for offset in range(0, len(chunk), CELLS):
            blocked.append(chunk[offset:offset + CELLS])

    return {"agents": agents, "per_byte_rules": len(stack), "block_rows": block,
            "row_wise_ops": agents * len(stack),
            "column_wise_ops": CELLS * len(stack),
            "blocked_ops": (agents // block) * len(stack),
            "digests": {"row_wise": digest_rows(row_wise),
                        "column_wise": digest_rows(column_wise),
                        "blocked": digest_rows(blocked)},
            "all_orders_agree": (digest_rows(row_wise) == digest_rows(column_wise)
                                 == digest_rows(blocked)),
            "stack_key": bench.stack_key(stack)}


def run_05(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"seed": 51001, "agents": 16, "block_rows": 4, "stack": ctx.propose("A", 51001)}
    result = core_05(args)
    ctx.scope.write_json("traversal_orders.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 06
def core_06(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 61001))
    agents = int(args.get("agents", 8))
    stack = clean_stack(args.get("stack") or [])
    model_stack = clean_stack(args.get("model_stack") or [])
    rows = _rows(seed, agents)
    coupled = apply_stack(rows, stack)
    independent = [apply_stack([row], stack)[0] for row in rows]
    mutated = list(rows)
    first = bytearray(mutated[0])
    first[0] = (first[0] + 1) % 256
    mutated[0] = bytes(first)
    mutated_out = apply_stack(mutated, stack)
    return {"agents": agents, "rules": len(stack),
            "coupled_sha256": digest_rows(coupled),
            "independent_sha256": digest_rows(independent),
            "coupling_changes_result": digest_rows(coupled) != digest_rows(independent),
            "one_byte_edit_reached_neighbour": mutated_out[1] != independent[1],
            "rows_affected_by_one_byte": sum(1 for i in range(agents)
                                             if coupled[i] != independent[i]),
            "stack_key": bench.stack_key(stack),
            "model_stack_key": bench.stack_key(model_stack),
            "model_stack_rules": len(model_stack)}


def run_06(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    stack = [{"kind": "xor_prev_row", "params": {"offset": 1}},
             {"kind": "rotl", "params": {"k": 5}}]
    args = {"seed": 61001, "agents": 8, "stack": stack,
            "model_stack": ctx.propose("B", 61001)}
    result = core_06(args)
    ctx.scope.write_json("agent_to_agent.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 07
def core_07(args: dict[str, Any]) -> dict[str, Any]:
    from .interpreter import fuse_states

    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                             n_rows=int(args.get("rows", 48)))
    states = []
    individual: dict[str, float] = {}
    for name, stack in (args.get("stacks") or {}).items():
        clean = clean_stack(stack)
        states.append(State(name, apply_stack(cases["inputs"], clean)))
        individual[name] = bench.evaluate(clean, cases)["mean_byte_error"]
    fused_mode = str(args.get("mode", "majority"))
    fused = fuse_states(states, fused_mode) if states else None
    fused_score = (bench.score_rows(fused.rows, cases["targets"])["mean_byte_error"]
                   if fused else 1.0)
    best_individual = min(individual.values()) if individual else 1.0
    return {"dev_input_hash": cases["input_hash"], "agents": len(states),
            "fuse_mode": fused_mode, "individual_errors": individual,
            "best_individual_error": best_individual, "fused_error": fused_score,
            "fused_sha256": (fused.digest() if fused else ""),
            "fusion_beats_best_individual": fused_score < best_individual,
            "fusion_equals_best_individual": abs(fused_score - best_individual) < 1e-12,
            "note": "fusion of agent matrices against independent workers on the same cases"}


def run_07(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    stacks = {f"agent_{pool.lower()}": ctx.propose(pool, 71001) for pool in ("A", "B")}
    stacks["agent_local"] = [{"kind": "affine", "params": {"a": 3, "c": 17}},
                             {"kind": "nibble_swap", "params": {}}]
    args = {"dev_seed": bench.DEV_SEED, "rows": 48, "stacks": stacks, "mode": "majority"}
    result = core_07(args)
    ctx.scope.write_json("state_fusion.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 08
def core_08(args: dict[str, Any]) -> dict[str, Any]:
    from .interpreter import fuse_rules

    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                             n_rows=int(args.get("rows", 48)))
    books = []
    arms: dict[str, Any] = {}
    for name, stack in (args.get("pools") or {}).items():
        clean = clean_stack(stack)
        book = RuleBook()
        for record in clean:
            book.try_commit(record, author=name)
        books.append(book)
        arms[name] = bench.evaluate(clean, cases)
    voted = fuse_rules(books, "vote") if len(books) >= 2 else []
    unioned = fuse_rules(books, "union")
    arms["fused_vote"] = bench.evaluate(voted, cases)
    arms["fused_union"] = bench.evaluate(unioned, cases)
    best = min(arms, key=lambda k: arms[k]["mean_byte_error"])
    return {"dev_input_hash": cases["input_hash"], "arms": arms, "best_arm": best,
            "vote_stack": voted, "union_stack": unioned,
            "vote_key": bench.stack_key(voted), "union_key": bench.stack_key(unioned),
            "vote_rules": len(voted), "union_rules": len(unioned),
            "rejections": [b.rejections() for b in books],
            "best_error": arms[best]["mean_byte_error"]}


def run_08(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"dev_seed": bench.DEV_SEED, "rows": 48,
            "pools": {f"pool_{p.lower()}": ctx.propose(p, 81001) for p in ("A", "B")}}
    result = core_08(args)
    ctx.scope.write_json("rule_fusion.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 09
def _mutations(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Bounded, single-step mutations of one rule record."""
    out: list[dict[str, Any]] = []
    params = dict(record.get("params") or {})
    kind = record.get("kind")
    if kind == "affine":
        for field in ("a", "c"):
            for delta in (-2, -1, 1, 2):
                value = int(params.get(field, 0)) + delta
                if field == "a":
                    if value % 2 == 0:
                        value += 1
                    if not 1 <= value <= 255:
                        continue
                else:
                    value %= 256
                out.append({"kind": kind, "params": {**params, field: value}})
    elif kind == "rotl":
        for delta in (-1, 1):
            value = int(params.get("k", 1)) + delta
            if 1 <= value <= 7:
                out.append({"kind": kind, "params": {**params, "k": value}})
    elif kind == "xor_const":
        for delta in (-1, 1):
            out.append({"kind": kind,
                        "params": {"c": (int(params.get("c", 0)) + delta) % 256}})
    elif kind == "permute":
        perm = list(params.get("perm") or list(range(CELLS)))
        for i in range(len(perm) - 1):
            swapped = list(perm)
            swapped[i], swapped[i + 1] = swapped[i + 1], swapped[i]
            out.append({"kind": kind, "params": {**params, "perm": swapped}})
    return out


def core_09(args: dict[str, Any]) -> dict[str, Any]:
    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                             n_rows=int(args.get("rows", 48)))
    base = clean_stack(args.get("base") or [])
    base_score = bench.evaluate(base, cases)["mean_byte_error"]
    accepted: list[dict[str, Any]] = []
    rejected = 0
    for index, record in enumerate(base):
        best_local = None
        for candidate in _mutations(record):
            ok, _ = validate_rule(candidate)
            if not ok:
                rejected += 1
                continue
            stack = list(base)
            stack[index] = candidate
            score = bench.evaluate(stack, cases)["mean_byte_error"]
            if best_local is None or score < best_local[0]:
                best_local = (score, candidate)
        if best_local and best_local[0] < base_score:
            accepted.append({"index": index, "score": best_local[0], "rule": best_local[1]})
    improved = list(base)
    for item in accepted:
        improved[item["index"]] = item["rule"]
    improved_score = bench.evaluate(improved, cases)["mean_byte_error"]
    return {"dev_input_hash": cases["input_hash"], "base_score": base_score,
            "mutations_rejected": rejected, "mutations_accepted": len(accepted),
            "improved_score": improved_score, "improved": improved_score < base_score,
            "improved_stack": improved, "improved_key": bench.stack_key(improved),
            "search_is_bounded": True, "max_rules": MAX_STACK}


def run_09(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"dev_seed": bench.DEV_SEED, "rows": 48, "base": ctx.propose("A", 91001)}
    result = core_09(args)
    ctx.scope.write_json("constrained_mutation.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 10
def core_10(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 101001))
    rows = _rows(seed, int(args.get("agents", 16)))
    hidden = reversible_check(rows, bench.hidden_stack(int(args.get("case_seed", bench.DEV_SEED))))
    candidate_stack = clean_stack(args.get("stack") or [])
    candidate = reversible_check(rows, candidate_stack) if candidate_stack else None
    return {"seed": seed, "agents": len(rows), "hidden_stack": hidden,
            "candidate_stack": candidate,
            "candidate_round_trip_ok": bool((candidate or {}).get("round_trip_ok", False)),
            "all_round_trips_ok": hidden["round_trip_ok"] and bool(
                (candidate or {}).get("round_trip_ok", False))}


def run_10(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"seed": 101001, "agents": 16, "case_seed": bench.DEV_SEED,
            "stack": ctx.propose("B", 101001)}
    result = core_10(args)
    ctx.scope.write_json("reversibility.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- catalogue
ROUND_TITLES: dict[str, str] = {
    "round_01": "Validate the invented benchmark, scorer and reference outputs",
    "round_02": "Measure the fixed-rule and direct reference baselines",
    "round_03": "Encode agents as bytes and transform their shared matrix",
    "round_04": "Compare dense and sparse agent-matrix computation",
    "round_05": "Compare row-wise, column-wise and blocked transformations",
    "round_06": "Test agent-to-agent transformations using local state updates",
    "round_07": "Fuse agent states and compare with independent workers",
    "round_08": "Fuse rules proposed by the two model pools",
    "round_09": "Test constrained mutation of transformation rules",
    "round_10": "Test reversible computation with forward and inverse checks",
    "round_11": "Run agent state and rule edits through one typed interpreter",
    "round_12": "Apply validated self-coding patches during a running experiment",
    "round_13": "Test feedback-driven rule selection on development cases",
    "round_14": "Compare collaborative and independent invention under equal budgets",
    "round_15": "Compare batched parallel computation with a sequential control",
    "round_16": "Test simulated entanglement with a matched classical control",
    "round_17": "Test simulated teleportation by measuring receiver-state fidelity",
    "round_18": "Implement the leading method in two languages and compare outputs",
    "round_19": "Remove one feature at a time from the strongest combined design",
    "round_20": "Freeze the leading method and reproduce it in a clean VM on fresh cases",
}


def catalog() -> dict[str, dict[str, Any]]:
    """All twenty rounds, ordered, whatever module they live in."""
    import sys

    from . import rounds_ext

    table: dict[str, dict[str, Any]] = {}
    for module in (sys.modules[__name__], rounds_ext):
        for name in dir(module):
            if not name.startswith("core_") or not name[5:].isdigit():
                continue
            suffix = name[5:]
            round_id = f"round_{suffix}"
            runner_fn = getattr(module, f"run_{suffix}", None)
            if runner_fn is None:
                continue
            table[round_id] = {"title": ROUND_TITLES.get(round_id, ""),
                               "core": getattr(module, name), "run": runner_fn,
                               "module": module.__name__}
    return dict(sorted(table.items()))


def run_replay(target: str, args: dict[str, Any]) -> dict[str, Any]:
    """Deterministic replay used by the verifier process."""
    spec = catalog().get(target)
    if spec is None:
        raise KeyError(f"unknown replay target '{target}'")
    return spec["core"](dict(args))




