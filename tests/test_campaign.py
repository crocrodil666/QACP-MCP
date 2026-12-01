"""Tests for the verified research campaign (no network, no model calls).

Everything here is deterministic: rule validation, the interpreter's step
boundary, fusion, the sandbox policy, the evidence hashing, and the separate
verifier's ability to catch a tampered artifact or a mismatched replay.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.campaign import bench, gateway, rounds, sandbox
from app.campaign.interpreter import (Interpreter, RuleBook, RuleRejected, State, apply_stack,
                                      digest_rows, fuse_rules, fuse_states, invert_stack,
                                      reversible_check, validate_rule)
from app.campaign.ledger import stable_hash
from app.campaign.workers import Scheduler, plagiarism_review, similarity

STACK = [{"kind": "affine", "params": {"a": 5, "c": 59}},
         {"kind": "rotl", "params": {"k": 3}},
         {"kind": "xor_prev_row", "params": {"offset": 1}}]


def _rows(n: int = 6) -> list[bytes]:
    return bench.make_cases(4242, n_rows=n)["inputs"]


def test_validate_rule_rejects_non_invertible():
    ok, reason = validate_rule({"kind": "affine", "params": {"a": 4, "c": 1}})
    assert not ok and "not invertible" in reason
    assert validate_rule({"kind": "affine", "params": {"a": 5, "c": 59}})[0]
    assert not validate_rule({"kind": "permute", "params": {"perm": [0, 0, 1, 2, 3, 4, 5, 6]}})[0]
    assert not validate_rule({"kind": "rotl", "params": {"k": 0}})[0]
    assert not validate_rule({"kind": "wat", "params": {}})[0]


def test_round_trip_is_exact_with_row_coupling():
    rows = _rows()
    assert reversible_check(rows, STACK)["round_trip_ok"]
    assert reversible_check(rows, bench.hidden_stack(bench.DEV_SEED))["round_trip_ok"]
    assert invert_stack(apply_stack(rows, STACK), STACK) == rows


def test_apply_stack_is_deterministic():
    rows = _rows()
    assert digest_rows(apply_stack(rows, STACK)) == digest_rows(apply_stack(rows, STACK))
    shuffled = [{"kind": "xor_const", "params": {"c": 7}}]
    assert apply_stack(rows, shuffled) != rows


def test_fuse_states_majority_ties_resolve_low():
    a = State("a", [bytes([10] * 8)])
    b = State("b", [bytes([20] * 8)])
    fused = fuse_states([a, b], "majority")
    assert fused.rows[0] == bytes([10] * 8)  # tie -> smaller byte
    assert fuse_states([a, a, b], "majority").rows[0] == bytes([10] * 8)
    assert fuse_states([a, b], "xor").rows[0] == bytes([30] * 8)


def test_fuse_rules_vote_requires_agreement():
    first, second = RuleBook(), RuleBook()
    first.commit({"kind": "rotl", "params": {"k": 2}}, author="a")
    first.commit({"kind": "xor_const", "params": {"c": 9}}, author="a")
    second.commit({"kind": "rotl", "params": {"k": 2}}, author="b")
    assert fuse_rules([first, second], "vote") == [{"kind": "rotl", "params": {"k": 2}}]
    assert len(fuse_rules([first, second], "union")) == 2


def test_interpreter_applies_only_at_the_boundary():
    interp = Interpreter(State("s", _rows(2)), RuleBook())
    before = interp.state.digest()
    interp.queue([{"op": "rule.commit", "rule": {"kind": "rotl", "params": {"k": 1}}}])
    interp.queue([{"op": "state.apply", "rule_id": "rule_0001"}])
    assert interp.state.digest() == before  # nothing applied yet
    outcome = interp.step()
    assert outcome["applied"] == 2 and interp.state.digest() != before


def test_interpreter_records_rejected_ops():
    interp = Interpreter(State("s", _rows(2)), RuleBook())
    interp.queue([{"op": "bogus"}])
    outcome = interp.step()
    assert outcome["rejected"] == 1 and interp.rejected_ops
    with pytest.raises(RuleRejected):
        interp.book.commit({"kind": "affine", "params": {"a": 2, "c": 0}})


def test_sandbox_blocks_network_import():
    run, parsed = sandbox.run_python("import socket\ndef main():\n    return {}\n")
    assert not run.ok and run.policy_violations and parsed is None
    assert run.exit_status == -3


def test_sandbox_runs_benign_code():
    run, parsed = sandbox.run_python(
        "def main():\n    return {'value': sum(range(5))}\n", timeout_s=60)
    assert run.ok, run.stderr
    assert parsed["result"]["value"] == 10
    assert run.peak_rss_mb is not None


def test_sandbox_enforces_wall_clock():
    run, _ = sandbox.run_python("def main():\n    while True:\n        pass\n", timeout_s=2)
    assert not run.ok and run.exit_status == -9


def test_gateway_never_returns_the_key(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "0123456789abcdef0123456789abcdef.ABCDEFGHIJ0123456789")
    report = gateway.config_report()
    assert report["configured"] and report["key_present"]
    assert "0123456789abcdef" not in json.dumps(report)
    assert "[redacted]" in gateway.redact("prefix 0123456789abcdef0123456789abcdef.ABCDEFGHIJ0123456789")
    monkeypatch.delenv("OLLAMA_API_KEY")
    assert not gateway.configured()
    with pytest.raises(gateway.GatewayUnavailable):
        gateway.Gateway().chat("m", "p")


def test_stable_hash_ignores_timing_only():
    a = {"score": 1, "nested": {"wall_s": 3.0, "error": 0.5}}
    b = {"score": 1, "nested": {"wall_s": 99.0, "error": 0.5}}
    c = {"score": 2, "nested": {"wall_s": 3.0, "error": 0.5}}
    assert stable_hash(a) == stable_hash(b)
    assert stable_hash(a) != stable_hash(c)


def _write_manifest(tmp_path: Path) -> Path:
    """Build a tiny one-round campaign on disk that the verifier can check."""
    campaign = tmp_path / "campaign_test"
    scope = campaign / "round_15"
    scope.mkdir(parents=True)
    args = {"stack": [{"kind": "affine", "params": {"a": 5, "c": 59}}],
            "items": [[1, 2, 3, 4, 5, 6, 7, 8]], "batch": 1}
    metrics = rounds.run_replay("round_15", args)
    article = scope / "batched_vs_sequential.json"
    article.write_text(json.dumps(metrics), encoding="utf-8")
    from app.campaign.ledger import sha256_file

    record = {"round_id": "round_15", "title": "batch", "status": "completed",
              "metrics": metrics, "metrics_hash": stable_hash(metrics),
              "replay": {"target": "round_15", "args": args,
                         "expect_hash": stable_hash(metrics)},
              "artifacts": [{"path": "round_15/batched_vs_sequential.json",
                             "sha256": sha256_file(article),
                             "bytes": article.stat().st_size}]}
    manifest = {"schema": "qacp-campaign/1.0.0", "campaign_id": "campaign_test",
                "rounds": [record], "round_hashes": {"round_15": record["metrics_hash"]}}
    manifest["manifest_sha256"] = stable_hash(manifest)
    path = campaign / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_verifier_accepts_a_clean_campaign(tmp_path):
    from app.campaign.verifier import verify

    verdict = verify(_write_manifest(tmp_path))
    assert verdict["rounds_checked"] == 1
    assert verdict["rounds_verified"] == 1
    assert verdict["verifier_is_separate_process"] is True


def test_verifier_rejects_a_tampered_artifact(tmp_path):
    from app.campaign.verifier import verify

    path = _write_manifest(tmp_path)
    article = path.parent / "round_15" / "batched_vs_sequential.json"
    article.write_text("{}", encoding="utf-8")
    verdict = verify(path)
    assert verdict["rounds_verified"] == 0 and verdict["rounds_failed"] == 1
    assert "artifact hash mismatch" in verdict["rounds"][0]["reason"]


def test_verifier_rejects_a_false_replay_claim(tmp_path):
    from app.campaign.verifier import verify

    path = _write_manifest(tmp_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["rounds"][0]["replay"]["expect_hash"] = "0" * 64
    path.write_text(json.dumps(manifest), encoding="utf-8")
    verdict = verify(path)
    assert verdict["rounds_verified"] == 0
    assert "replay produced a different result" in verdict["rounds"][0]["reason"]


def test_scheduler_enforces_both_ceilings(monkeypatch):
    scheduler = Scheduler(pool_start=2)
    scheduler.scale("A", 50)
    assert len(scheduler.active("A")) == 50
    scheduler.scale("B", 50)
    assert scheduler.live_count() == 100
    scheduler.scale("B", 60)
    assert len(scheduler.active("B")) == 50 and scheduler.live_count() == 100


def test_two_strikes_terminate_and_replace():
    scheduler = Scheduler(pool_start=1)
    worker_id = scheduler.active("A")[0].worker_id
    first = scheduler.strike(worker_id, "claimed an unverified round")
    assert first["worker"]["status"] != "terminated"
    second = scheduler.strike(worker_id, "claimed an unverified round again")
    assert second["worker"]["status"] == "terminated"
    assert second["worker"]["replaced_by"]
    assert scheduler.live_count() == 2  # one A replacement plus the original B
    assert any(e["event"] == "terminate" for e in scheduler.audit)


def test_fabrication_strike_is_fatal_immediately():
    scheduler = Scheduler(pool_start=1)
    worker_id = scheduler.active("A")[0].worker_id
    result = scheduler.strike(worker_id, "fabricated evidence", fatal=True)
    assert result["worker"]["status"] == "terminated"


def test_plagiarism_is_flagged_not_terminated():
    text = "def run(): return {'a': 1, 'b': 2, 'c': 3}\n" * 4
    assert similarity(text, text) == 1.0
    review = plagiarism_review("hermes-a01", text, [{"id": "arch-1", "code": text}])
    assert review["flagged"] and "review" in review["action"]
    clean = plagiarism_review("hermes-a01", text, [{"id": "arch-2", "code": "print(1)"}])
    assert not clean["flagged"]


def test_benchmark_reference_outputs_validate():
    report = bench.reference_outputs(bench.DEV_SEED, n_rows=32)
    assert report["all_checks_pass"], report["checks"]
    assert report["checks"]["hidden_is_not_a_single_affine_map"]


def test_catalog_has_twenty_rounds_in_order():
    table = rounds.catalog()
    assert len(table) == 20
    assert list(table) == [f"round_{i:02d}" for i in range(1, 21)]
    for round_id, spec in table.items():
        assert spec["title"], round_id
        assert callable(spec["core"]) and callable(spec["run"])

