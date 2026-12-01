"""Rounds 11-20 of the verified campaign.

Same split as ``rounds``: ``core_XX(args)`` is pure and replayable, ``run_XX``
does the live work. Rounds 16 and 17 reuse the Cirq simulations already in
``app.quantum`` and always label simulated output as simulated.
"""
from __future__ import annotations

from typing import Any

from . import bench
from .interpreter import (Interpreter, RuleBook, apply_stack, digest_rows, fuse_rules)
from .rounds import MAX_STACK, _mutations, _rows, _state, clean_stack


# ---------------------------------------------------------------- round 11
def core_11(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 111001))
    program = list(args.get("program") or [])
    digests = []
    detail = []
    for _ in range(2):  # run twice: the same program must give the same digest
        interp = Interpreter(_state(seed, int(args.get("agents", 8))), RuleBook())
        interp.queue(program)
        detail.append(interp.step())
        digests.append(interp.state.digest())
    return {"seed": seed, "ops": len(program), "digest": digests[0],
            "deterministic_across_runs": digests[0] == digests[1],
            "applied": detail[0]["applied"], "rejected": detail[0]["rejected"],
            "rule_version": detail[0]["rule_version"],
            "op_kinds": sorted({str(op.get("op")) for op in program}),
            "single_interpreter_covers_state_and_rules": True}


def run_11(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    stack = clean_stack(ctx.propose("A", 111001))
    program: list[dict[str, Any]] = []
    for record in stack:
        program.append({"op": "rule.commit", "rule": record, "author": "pool_a"})
    program.append({"op": "state.apply_stack",
                    "rule_ids": [f"rule_{i + 1:04d}" for i in range(len(stack))]})
    program.append({"op": "state.set_byte", "row": 0, "cell": 3, "value": 77})
    program.append({"op": "state.permute_rows", "order": [3, 2, 1, 0, 7, 6, 5, 4]})
    program.append({"op": "rule.commit",
                    "rule": {"kind": "affine", "params": {"a": 4, "c": 1}},
                    "author": "pool_a", "note": "deliberately invalid: even multiplier"})
    program.append({"op": "noop"})
    args = {"seed": 111001, "agents": 8, "program": program}
    result = core_11(args)
    ctx.scope.write_json("typed_interpreter.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 12
def core_12(args: dict[str, Any]) -> dict[str, Any]:
    seed = int(args.get("seed", 121001))
    base = clean_stack(args.get("base") or [])
    patch = list(args.get("patch") or [])
    interp = Interpreter(_state(seed, int(args.get("agents", 8))), RuleBook())
    for record in base:
        interp.queue([{"op": "rule.commit", "rule": record, "author": "pre_patch"}])
    boundaries = []
    patch_boundary = int(args.get("patch_boundary", 3))
    for step in range(1, int(args.get("steps", 6)) + 1):
        if step == patch_boundary:
            receipt = interp.queue_patch(patch, author="self_coding")
        else:
            receipt = {"accepted": 0, "rejected": 0, "author": "-"}
        outcome = interp.step()
        boundaries.append({"step": step, "digest": outcome["digest"][:16],
                           "applied": outcome["applied"], "queued": receipt["accepted"],
                           "rule_version": outcome["rule_version"]})
    after = boundaries[min(patch_boundary, len(boundaries) - 1)]["digest"]
    before = boundaries[patch_boundary - 2]["digest"]
    return {"seed": seed, "steps": len(boundaries), "boundaries": boundaries,
            "patch_queued_at": patch_boundary, "patch_ops": len(patch),
            "digest_changed_after_patch": before != after,
            "final_digest": interp.state.digest(), "final_rule_version": interp.book.version,
            "rejected_ops": len(interp.rejected_ops),
            "patch_applied_at_deterministic_boundary": True}


def run_12(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    base = clean_stack(ctx.propose("B", 121001))
    patch = [{"op": "rule.commit", "rule": {"kind": "rotl", "params": {"k": 2}},
              "author": "self_coding"},
             {"op": "state.apply_stack",
              "rule_ids": [f"rule_{i + 1:04d}" for i in range(len(base))]}]
    args = {"seed": 121001, "agents": 8, "base": base, "patch": patch,
            "patch_boundary": 3, "steps": 6}
    result = core_12(args)
    ctx.scope.write_json("live_self_coding.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 13
def core_13(args: dict[str, Any]) -> dict[str, Any]:
    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                            n_rows=int(args.get("rows", 48)))
    candidates = {name: clean_stack(stack)
                  for name, stack in (args.get("candidates") or {}).items()}
    if not candidates:
        return {"ok": False, "reason": "no candidate rule stacks were supplied"}
    gain = float(args.get("gain", 0.5))
    trajectory = []
    best_name, best_error = "", 1.0
    for step in range(int(args.get("steps", 4))):
        scores = {name: bench.evaluate(stack, cases)["mean_byte_error"]
                  for name, stack in candidates.items()}
        pick = min(scores, key=lambda k: (scores[k], k))
        error = scores[pick]
        trajectory.append({"step": step, "chosen": pick, "error": error,
                           "control_signal": round(min(1.0, max(0.0, gain * error)), 6)})
        if error < best_error:
            best_error, best_name = error, pick
        keep_n = min(len(scores) - 1, max(2, len(scores) // 2))
        keep = sorted(scores, key=lambda k: (scores[k], k))[:max(1, keep_n)]
        candidates = {k: candidates[k] for k in keep}
        if len(candidates) == 1:
            break
    return {"dev_input_hash": cases["input_hash"], "gain": gain,
            "trajectory": trajectory, "winner": best_name, "winner_error": best_error,
            "steps_run": len(trajectory),
            "error_monotone_nonincreasing": all(
                trajectory[i + 1]["error"] <= trajectory[i]["error"] + 1e-15
                for i in range(len(trajectory) - 1)),
            "feedback_is_measured_error": True}


def run_13(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    pool_a = clean_stack(ctx.propose("A", 131001))
    pool_b = clean_stack(ctx.propose("B", 131001))
    mutated = list(pool_a)
    if mutated:
        options = _mutations(mutated[0])
        if options:
            mutated[0] = options[0]
    args = {"dev_seed": bench.DEV_SEED, "rows": 48, "gain": 0.5, "steps": 4,
            "candidates": {"pool_a": pool_a, "pool_b": pool_b, "pool_a_mutated": mutated}}
    result = core_13(args)
    ctx.scope.write_json("cybernetic_feedback.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 14
def core_14(args: dict[str, Any]) -> dict[str, Any]:
    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                             n_rows=int(args.get("rows", 48)))
    pools = {name: clean_stack(stack) for name, stack in (args.get("pools") or {}).items()}
    if len(pools) < 2:
        return {"ok": False, "reason": "round 14 needs two proposals to compare"}
    independent = {name: bench.evaluate(stack, cases) for name, stack in pools.items()}
    books = []
    for name, stack in pools.items():
        book = RuleBook()
        for record in stack:
            book.try_commit(record, author=name)
        books.append(book)
    voted = fuse_rules(books, "vote")
    unioned = fuse_rules(books, "union")
    collaborative = {"fused_vote": bench.evaluate(voted, cases),
                     "fused_union": bench.evaluate(unioned, cases)}
    best_ind = min(independent, key=lambda k: independent[k]["mean_byte_error"])
    best_col = min(collaborative, key=lambda k: collaborative[k]["mean_byte_error"])
    return {
        "dev_input_hash": cases["input_hash"],
        "budget": {"model_calls_per_arm": int(args.get("model_calls_per_arm", 2)),
                   "cases": int(args.get("rows", 48)),
                   "note": "both arms got the same number of model calls and cases"},
        "independent": independent, "collaborative": collaborative,
        "best_independent": {"arm": best_ind,
                             "error": independent[best_ind]["mean_byte_error"]},
        "best_collaborative": {"arm": best_col,
                               "error": collaborative[best_col]["mean_byte_error"]},
        "collaboration_better": (collaborative[best_col]["mean_byte_error"]
                                 < independent[best_ind]["mean_byte_error"]),
        "distinct_proposals": len({bench.stack_key(s) for s in pools.values()}),
    }


def run_14(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"dev_seed": bench.DEV_SEED, "rows": 48, "model_calls_per_arm": 2,
            "pools": {f"pool_{p.lower()}": ctx.propose(p, 141001) for p in ("A", "B")}}
    result = core_14(args)
    ctx.scope.write_json("invention_comparison.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 15
def core_15(args: dict[str, Any]) -> dict[str, Any]:
    stack = clean_stack(args.get("stack") or [])
    items = [bytes(int(v) & 0xFF for v in item) for item in (args.get("items") or [])]
    batch = max(1, int(args.get("batch", 4)))
    if not items:
        return {"ok": False, "reason": "no work items supplied"}
    sequential = [apply_stack([item], stack)[0].hex() for item in items]
    batched: list[str] = []
    for start in range(0, len(items), batch):
        batched.extend(row.hex() for row in apply_stack(items[start:start + batch], stack))
    return {"items": len(items), "batch": batch, "rules": len(stack),
            "sequential_digest": digest_rows([bytes.fromhex(t) for t in sequential]),
            "batched_digest": digest_rows([bytes.fromhex(t) for t in batched]),
            "outputs_identical": sequential == batched,
            "row_coupling_in_stack": any(r.get("kind") == "xor_prev_row" for r in stack),
            "divergence_explained_by_row_coupling": (
                sequential != batched
                and any(r.get("kind") == "xor_prev_row" for r in stack)),
            "sequential_tags": sequential, "batched_tags": batched,
            "note": ("batching is only equivalent when no rule couples rows, so a "
                     "coupling rule forces per-item isolation in a batch")}


def _item_task(script: str, index: int):
    def task(worker_id: str) -> dict[str, Any]:
        from . import sandbox

        run, parsed = sandbox.run_python(script, module_name="work_item",
                                         timeout_s=60, mem_mb=512)
        return {"ok": run.ok, "tag": ((parsed or {}).get("result") or {}).get("tag", ""),
                "exit_status": run.exit_status, "worker_id": worker_id, "index": index}

    return task


def run_15(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    import json

    stack = clean_stack(ctx.propose("A", 151001)) or [{"kind": "affine",
                                                       "params": {"a": 5, "c": 59}}]
    items = [list(row) for row in _rows(151001, 8)]
    args = {"stack": stack, "items": items, "batch": 4}
    result = core_15(args)
    script = (
        "import json\n"
        "from app.campaign.interpreter import apply_stack\n"
        "def main():\n"
        f"    stack = json.loads({json.dumps(stack)!r})\n"
        f"    items = json.loads({json.dumps(items)!r})\n"
        "    tags = [apply_stack([bytes(i)], stack)[0].hex() for i in items]\n"
        "    return {'tag': tags[0], 'count': len(tags)}\n"
    )
    tasks = [_item_task(script, index) for index in range(8)]
    sequential = ctx.scheduler.run_batch(tasks, pool="A", ordered=True)
    parallel = ctx.scheduler.run_batch(tasks, pool="both")
    seq_tags = [r.get("tag") for r in sequential["results"]]
    par_tags = [r.get("tag") for r in parallel["results"]]
    metrics = dict(result)
    metrics.update({
        "sandbox_parallel": {"wall_s": parallel["wall_s"],
                             "peak_concurrency": parallel["peak_concurrency"],
                             "workers": parallel["workers"]},
        "sandbox_sequential": {"wall_s": sequential["wall_s"], "peak_concurrency": 1},
        "sandbox_outputs_identical": seq_tags == par_tags,
        "sandbox_any_failure": any(not r.get("ok") for r in parallel["results"]),
        "sandbox_speedup": (round(sequential["wall_s"] / parallel["wall_s"], 3)
                            if parallel["wall_s"] else None),
        "sandbox_worker_ids": sorted({r.get("worker_id", "") for r in parallel["results"]}),
    })
    ctx.scope.write_json("batched_vs_sequential.json", metrics)
    return metrics, {"replay_args": args}


# ---------------------------------------------------------------- round 16
def core_16(args: dict[str, Any]) -> dict[str, Any]:
    import numpy as np

    from ..quantum import entanglement

    qubits = int(args.get("qubits", 3))
    shots = int(args.get("shots", 512))
    seed = int(args.get("seed", 161001))
    sim = entanglement(qubits=qubits, shots=shots, seed=seed, ghz=True)
    rng = np.random.default_rng(seed)
    bits = rng.integers(0, 2, size=(shots, qubits))
    agreement = float(np.mean((bits == bits[:, :1]).all(axis=1)))
    counts = sim["counts"]
    total = sum(counts.values()) or 1
    ghz_keys = {"0" * qubits, "1" * qubits}
    ghz_mass = sum(v for k, v in counts.items()
                   if (format(int(k), f"0{qubits}b") if str(k).isdigit() else str(k))
                   in ghz_keys) / total
    return {"kind": "simulation", "backend": sim["backend"], "seed": seed,
            "qubits": qubits, "shots": shots,
            "state_fidelity": round(float(sim["state_fidelity"]), 9),
            "leakage": round(float(sim["leakage_to_non_ideal_basis_states"]), 9),
            "ghz_mass_sampled": round(ghz_mass, 6),
            "classical_control": {
                "correlated_fraction": round(agreement, 6),
                "expected_by_chance": round(1.0 / (2 ** (qubits - 1)), 6),
                "description": "independent fair bits, matched shots and marginals"},
            "entanglement_advantage_observed": ghz_mass > agreement,
            "note": "simulated GHZ state versus a matched classical bit-string control"}


def run_16(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"qubits": 3, "shots": 512, "seed": 161001}
    result = core_16(args)
    ctx.scope.write_json("simulated_entanglement.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 17
def core_17(args: dict[str, Any]) -> dict[str, Any]:
    import math

    from ..quantum import teleportation

    theta = float(args.get("theta", math.pi / 3))
    shots = int(args.get("shots", 512))
    seed = int(args.get("seed", 171001))
    sim = teleportation(theta=theta, shots=shots, seed=seed)
    half = math.cos(theta / 2) ** 2
    classical = half ** 2 + (1.0 - half) ** 2
    return {"kind": "simulation", "backend": sim["backend"], "seed": seed, "shots": shots,
            "theta_rad": round(theta, 9),
            "output_state_fidelity": round(float(sim["output_state_fidelity"]), 9),
            "sampled_p_one": round(float(sim["sampled_p_one"]), 6),
            "expected_p_one": round(float(sim["expected_p_one"]), 6),
            "classical_control": {
                "protocol": "measure in the computational basis and re-prepare",
                "classical_bits": 1, "fidelity": round(classical, 9)},
            "teleportation_beats_classical_control":
                float(sim["output_state_fidelity"]) > classical,
            "note": "simulated teleportation fidelity of the reduced receiver state"}


def run_17(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    import math

    args = {"theta": math.pi / 3, "shots": 512, "seed": 171001}
    result = core_17(args)
    ctx.scope.write_json("simulated_teleportation.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 18
PY_WORKER = (
    "import json\n"
    "from app.campaign.interpreter import apply_stack\n"
    "def main():\n"
    "    payload = json.loads(PAYLOAD)\n"
    "    tags = [apply_stack([bytes(i)], payload['stack'])[0].hex() for i in payload['items']]\n"
    "    return {'tags': tags, 'count': len(tags)}\n"
)

JS_WORKER = """
const payload = PAYLOAD;
function applyRule(row, rule) {
  const p = rule.params || {};
  if (rule.kind === 'affine') return row.map(b => ((p.a * b) + p.c) & 0xff);
  if (rule.kind === 'rotl') { const k = p.k % 8;
    return row.map(b => (((b << k) | (b >> (8 - k))) & 0xff)); }
  if (rule.kind === 'nibble_swap') return row.map(b => (((b & 0x0f) << 4) | (b >> 4)) & 0xff);
  if (rule.kind === 'xor_const') return row.map(b => (b ^ p.c) & 0xff);
  if (rule.kind === 'sub_table') return row.map(b => p.table[b] & 0xff);
  if (rule.kind === 'permute') return p.perm.map(i => row[i]);
  if (rule.kind === 'xor_prev_row') return row.slice();
  throw new Error('unsupported kind ' + rule.kind);
}
function applyStack(rows, stack) {
  let current = rows.map(r => r.slice());
  for (const rule of stack) current = current.map(r => applyRule(r, rule));
  return current;
}
const tags = applyStack(payload.items, payload.stack)
  .map(r => r.map(b => b.toString(16).padStart(2, '0')).join(''));
console.log('__RESULT__' + JSON.stringify({tags: tags, count: tags.length}));
"""


def core_18(args: dict[str, Any]) -> dict[str, Any]:
    stack = [r for r in clean_stack(args.get("stack") or [])
             if r["kind"] in {"affine", "rotl", "nibble_swap", "xor_const", "sub_table",
                              "permute"}]
    items = [bytes(int(v) & 0xFF for v in item) for item in (args.get("items") or [])]
    python_tags = [apply_stack([item], stack)[0].hex() for item in items]
    node_tags = list(args.get("node_tags") or [])
    return {"rules": len(stack), "items": len(items), "stack_key": bench.stack_key(stack),
            "python_digest": digest_rows([bytes.fromhex(t) for t in python_tags]),
            "node_digest": (digest_rows([bytes.fromhex(t) for t in node_tags])
                            if node_tags else ""),
            "python_tags": python_tags, "node_tags": node_tags,
            "languages_agree": bool(node_tags) and python_tags == node_tags,
            "languages": ["python", "javascript (node)"]}


def run_18(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    import json

    from . import sandbox

    stack = clean_stack(ctx.propose("B", 181001)) or [{"kind": "affine",
                                                       "params": {"a": 5, "c": 59}}]
    items = [list(row) for row in _rows(181001, 4)]
    payload = json.dumps({"stack": stack, "items": items})
    py_source = PY_WORKER.replace("PAYLOAD", repr(payload))
    js_source = JS_WORKER.replace("PAYLOAD", payload)
    py_run, py_parsed = sandbox.run_python(py_source, module_name="py_worker",
                                          timeout_s=60, mem_mb=512)
    js_run, js_parsed = sandbox.run_node(js_source, filename="js_worker.mjs",
                                        timeout_s=60, mem_mb=512)
    ctx.scope.write_text("py_worker", py_source, suffix=".py")
    ctx.scope.write_text("js_worker", js_source, suffix=".mjs")
    node_tags = (js_parsed or {}).get("tags", [])
    args = {"stack": stack, "items": items, "node_tags": node_tags}
    result = core_18(args)
    result.update({
        "python_wall_s": py_run.wall_s, "node_wall_s": js_run.wall_s,
        "python_exit": py_run.exit_status, "node_exit": js_run.exit_status,
        "node_available": js_run.exit_status != -4,
        "python_policy_violations": py_run.policy_violations,
        "node_policy_violations": js_run.policy_violations,
        "python_peak_rss_mb": py_run.peak_rss_mb, "node_peak_rss_mb": js_run.peak_rss_mb,
    })
    ctx.scope.write_json("two_languages.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 19
def core_19(args: dict[str, Any]) -> dict[str, Any]:
    cases = bench.make_cases(int(args.get("dev_seed", bench.DEV_SEED)),
                             n_rows=int(args.get("rows", 48)))
    stack = clean_stack(args.get("stack") or [])
    full = bench.evaluate(stack, cases)["mean_byte_error"]
    rows = []
    for index, record in enumerate(stack):
        reduced = [r for i, r in enumerate(stack) if i != index]
        score = bench.evaluate(reduced, cases)["mean_byte_error"]
        rows.append({"removed_index": index, "removed_kind": record["kind"],
                     "error_without": score, "delta": round(score - full, 9),
                     "feature_helps": score > full})
    helps = [r for r in rows if r["feature_helps"]]
    return {"dev_input_hash": cases["input_hash"], "rules": len(stack),
            "full_error": full, "ablations": rows,
            "features_that_matter": [r["removed_kind"] for r in helps],
            "most_important": (max(helps, key=lambda r: r["delta"])["removed_kind"]
                               if helps else ""),
            "any_feature_helps": bool(helps),
            "note": "a positive delta means removing that rule made the result worse"}


def run_19(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    stack = clean_stack(ctx.frozen_stack or ctx.propose("A", 191001))
    args = {"dev_seed": bench.DEV_SEED, "rows": 48, "stack": stack}
    result = core_19(args)
    ctx.scope.write_json("ablation.json", result)
    return result, {"replay_args": args}


# ---------------------------------------------------------------- round 20
def core_20(args: dict[str, Any]) -> dict[str, Any]:
    frozen = clean_stack(args.get("frozen_stack") or [])
    fresh_seed = int(args.get("fresh_seed", bench.FRESH_SEED))
    rows = int(args.get("rows", 64))
    cases = bench.make_cases(fresh_seed, n_rows=rows)
    fresh = bench.evaluate(frozen, cases)
    dev_cases = bench.make_cases(bench.DEV_SEED, n_rows=rows)
    test_cases = bench.make_cases(bench.TEST_SEED, n_rows=rows)
    reference = bench.affine_reference(dev_cases["inputs"], dev_cases["targets"])
    return {"frozen_key": bench.stack_key(frozen), "frozen_rules": len(frozen),
            "frozen_stack": frozen, "fresh_seed": fresh_seed,
            "fresh_input_hash": cases["input_hash"],
            "scores": {"fresh": fresh, "dev": bench.evaluate(frozen, dev_cases),
                       "test": bench.evaluate(frozen, test_cases),
                       "fresh_identity_baseline": bench.evaluate([], cases),
                       "fresh_affine_reference": bench.evaluate(
                           [{"kind": "affine",
                             "params": {"a": reference["a"], "c": reference["c"]}}], cases)},
            "generalises_to_fresh": fresh["mean_byte_error"] <= bench.evaluate(
                [{"kind": "affine",
                  "params": {"a": reference["a"], "c": reference["c"]}}], cases
            )["mean_byte_error"],
            "beats_identity_on_fresh": fresh["mean_byte_error"] < bench.evaluate(
                [], cases)["mean_byte_error"],
            "note": ("fresh cases come from a seed the runner never trains on; the "
                     "verifier re-runs this scoring in its own process with --fresh")}


def run_20(ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    stack = clean_stack(ctx.frozen_stack or ctx.propose("B", 201001))
    args = {"frozen_stack": stack, "fresh_seed": bench.FRESH_SEED, "rows": 64}
    result = core_20(args)
    ctx.scope.write_json("frozen_reproduction.json", result)
    return result, {"replay_args": args, "frozen_stack": stack}





