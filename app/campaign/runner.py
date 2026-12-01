"""Campaign runner CLI.

    python -m app.campaign.runner --rounds all --out evidence

Runs the twenty rounds in order, writes one artifact directory per round plus a
SHA-256 manifest, then launches the verifier as a *separate process* and stores
its verdict. Its exit code reflects the verifier, not the runner: a campaign
where the runner "succeeded" but the verifier disagreed exits non-zero.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from . import bench, gateway, rounds
from .ledger import CampaignLedger, stable_hash
from .workers import Scheduler

SYSTEM = (
    "You are a Hermes worker inside the QACP verified research campaign by OneNess "
    "Technologies. Reply with strict JSON only. Never invent results: your reply is "
    "recorded as evidence and an independent verifier replays the computation. If you "
    "cannot answer, say so in the rationale instead of guessing."
)


class CampaignContext:
    """What a round is allowed to touch."""

    def __init__(self, ledger: CampaignLedger, gw: gateway.Gateway,
                 scheduler: Scheduler) -> None:
        self.ledger = ledger
        self.gateway = gw
        self.scheduler = scheduler
        self.scope = None  # set per round
        self.frozen_stack: list[dict[str, Any]] = []
        self.model_calls: list[dict[str, Any]] = []
        self._cache: dict[tuple[str, int], list[dict[str, Any]]] = {}

    def models(self) -> dict[str, str]:
        a, b = gateway.model_ids()
        return {"A": a, "B": b}

    def propose(self, pool: str, seed: int | None = None) -> list[dict[str, Any]]:
        """Ask one pool for a rule stack on the *shared* development cases.

        The development set is fixed at ``bench.DEV_SEED`` so both pools and every
        round see the same cases - that is what "shared held-out cases and matched
        budgets" requires. ``seed`` is recorded for traceability but does not change
        the prompt.
        """
        key = (pool, "shared")
        if key in self._cache:
            return self._cache[key]
        cases = bench.make_cases(bench.DEV_SEED, n_rows=64)
        prompt = bench.prompt_for(cases)
        model_a, model_b = gateway.model_ids()
        model = model_a if pool == "A" else model_b
        active = self.scheduler.active(pool)
        worker = active[0].worker_id if active else ""
        try:
            call = self.gateway.chat(model, prompt, pool=pool, worker_id=worker,
                                     system=SYSTEM, max_tokens=1200, think=False)
        except gateway.GatewayUnavailable as exc:
            self.model_calls.append({"pool": pool, "requested_seed": seed, "model": model,
                                     "blocked": str(exc), "stack": []})
            self._cache[key] = []
            return []
        parsed = gateway.extract_json(call.text) or {}
        stack = rounds.clean_stack(parsed.get("stack"))
        record = call.record()
        record.update({"pool": pool, "model": model, "worker_id": worker,
                       "requested_seed": seed, "parsed_stack": stack,
                       "rationale": gateway.redact(str(parsed.get("rationale", "")))[:300],
                       "dev_input_hash": cases["input_hash"],
                       "prompt_sha256": call.prompt_sha256})
        self.model_calls.append(record)
        self._cache[key] = stack
        return stack


def _rounds_to_run(selection: str) -> list[str]:
    table = rounds.catalog()
    if selection.strip().lower() in {"all", "", "*"}:
        return list(table)
    wanted: list[str] = []
    for part in selection.split(","):
        part = part.strip()
        if "-" in part:
            start, _, end = part.partition("-")
            for index in range(int(start), int(end) + 1):
                wanted.append(f"round_{index:02d}")
        elif part:
            wanted.append(f"round_{int(part):02d}")
    return [r for r in wanted if r in table]


def run_campaign(selection: str = "all", out: str = "evidence",
                 campaign_id: str = "", pool_start: int = 5,
                 load_test: int = 0) -> dict[str, Any]:
    gw = gateway.Gateway(timeout=600.0)
    probe = gw.probe()
    scheduler = Scheduler(pool_start=pool_start)
    ledger = CampaignLedger(out, campaign_id, meta={
        "models": {"A": gateway.model_ids()[0], "B": gateway.model_ids()[1]},
        "placeholders": list(gateway.PLACEHOLDERS),
        "model_probe": probe, "pool_start": pool_start,
        "seeds": {"dev": bench.DEV_SEED, "test": bench.TEST_SEED,
                  "fresh": bench.FRESH_SEED},
        "runner": "python -m app.campaign.runner",
    })
    (ledger.root / "model_probe.json").write_text(json.dumps(probe, indent=2),
                                                  encoding="utf-8")
    ctx = CampaignContext(ledger, gw, scheduler)
    results: list[dict[str, Any]] = []
    for round_id in _rounds_to_run(selection):
        spec = rounds.catalog()[round_id]
        scope = ledger.begin_round(round_id, spec["title"])
        ctx.scope = scope
        status, note = "completed", ""
        started = time.perf_counter()
        try:
            metrics, extra = spec["run"](ctx)
        except Exception as exc:
            status = "failed"
            note = traceback.format_exc().strip().splitlines()[-1][:400]
            metrics, extra = {"error": f"{type(exc).__name__}: {exc}"}, {}
        metrics = dict(metrics or {})
        metrics.setdefault("command", f"python -m app.campaign.runner --rounds {round_id}")
        metrics.setdefault("exit_status", 0 if status == "completed" else 1)
        metrics.setdefault("models", ctx.models())
        metrics.setdefault("worker_ids", sorted({str(r.get("worker_id", ""))
                                                 for r in ctx.model_calls
                                                 if r.get("worker_id")}))
        metrics["runner_wall_s"] = round(time.perf_counter() - started, 3)
        args = dict(extra.get("replay_args") or {})
        expect = stable_hash(spec["core"](dict(args))) if args else ""
        replay: dict[str, Any] = {"target": round_id, "args": args,
                                  "expect_hash": expect, "module": spec["module"]}
        if extra.get("frozen_stack"):
            replay["frozen_stack"] = extra["frozen_stack"]
        record = ledger.finish_round(scope, status=status, metrics=metrics,
                                     replay=replay, note=note)
        if round_id == "round_09" and metrics.get("improved_stack"):
            ctx.frozen_stack = rounds.clean_stack(metrics["improved_stack"])
        results.append({"round_id": round_id, "status": status,
                        "metrics_hash": record["metrics_hash"]})
    if not ctx.frozen_stack:
        ctx.frozen_stack = rounds.clean_stack(ctx.propose("A", 191001))
    (ledger.root / "model_calls.json").write_text(
        json.dumps(ctx.model_calls, indent=2, sort_keys=True, default=str), encoding="utf-8")
    manifest_path = ledger.write_manifest()
    load = _load_test(gw, scheduler, load_test) if load_test else {"ran": False}
    verdict = _verify(manifest_path, ledger.root)
    counts = ledger.summary()
    counts["rounds_independently_verified"] = verdict.get("rounds_verified", 0)
    counts["verified_by"] = "app.campaign.verifier (separate process)"
    report = {
        "campaign_id": ledger.campaign_id, "root": str(ledger.root),
        "manifest": str(manifest_path), "rounds": results,
        "counts": counts,
        "verdict": {k: verdict.get(k) for k in
                    ("rounds_checked", "rounds_verified", "rounds_failed",
                     "rounds_unverified")},
        "verdict_path": str(ledger.root / "verdict.json"),
        "fresh_replay": (verdict.get("fresh_replay") or {}),
        "model_usage": gw.usage(), "model_probe": probe,
        "worker_report": scheduler.report(), "load_test": load,
        "model_calls_recorded": len(ctx.model_calls),
    }
    (ledger.root / "campaign_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return report


def _verify(manifest_path: Path, root: Path) -> dict[str, Any]:
    command = [sys.executable, "-m", "app.campaign.verifier", "--manifest",
               str(manifest_path), "--fresh"]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=3600)
        (root / "verifier_stdout.txt").write_text(
            completed.stdout + "\n--- stderr ---\n" + completed.stderr, encoding="utf-8")
    except Exception as exc:
        (root / "verifier_stdout.txt").write_text(f"verifier failed to start: {exc}",
                                                  encoding="utf-8")
    path = root / "verdict.json"
    if not path.exists():
        return {"rounds_checked": 0, "rounds_verified": 0, "rounds_failed": 0,
                "rounds_unverified": 0}
    return json.loads(path.read_text(encoding="utf-8"))


def _load_test(gw: gateway.Gateway, scheduler: Scheduler,
               concurrency: int) -> dict[str, Any]:
    """Scale each pool toward the ceiling and report the concurrency achieved."""
    target = max(1, min(int(concurrency), 50))
    grown = [scheduler.scale("A", target), scheduler.scale("B", target)]
    roster = scheduler.active("A") + scheduler.active("B")
    tasks = []
    for index in range(min(len(roster), target * 2)):
        worker = roster[index]

        def task(worker_id: str, pool: str = worker.pool) -> dict[str, Any]:
            try:
                call = gw.chat(gateway.model_ids()[0 if pool == "A" else 1],
                               "Reply with the single word: READY", pool=pool,
                               worker_id=worker_id, max_tokens=48, think=False, attempts=2)
                return {"ok": call.ok, "status": call.status, "wall_s": call.wall_s}
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        tasks.append(task)
    batch = scheduler.run_batch(tasks, pool="both")
    ok = sum(1 for r in batch["results"] if r.get("ok"))
    return {"ran": True, "requested_per_pool": target, "scaled": grown,
            "live_workers": scheduler.live_count(),
            "peak_concurrency_measured": batch["peak_concurrency"],
            "live_calls": len(tasks), "live_calls_ok": ok,
            "wall_s": batch["wall_s"], "labelled": "live endpoint, not stubbed"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the QACP verified campaign")
    parser.add_argument("--rounds", default="all", help="all, 1-20, or 1,4,7")
    parser.add_argument("--out", default="evidence", help="evidence root directory")
    parser.add_argument("--campaign-id", default="", help="campaign id (default: timestamp)")
    parser.add_argument("--pool-start", type=int, default=5, help="workers per pool at start")
    parser.add_argument("--load-test", type=int, default=0,
                        help="also run a live load test at this per-pool size")
    args = parser.parse_args(argv)
    report = run_campaign(selection=args.rounds, out=args.out,
                          campaign_id=args.campaign_id, pool_start=args.pool_start,
                          load_test=args.load_test)
    print(json.dumps({"campaign_id": report["campaign_id"],
                      "counts": report["counts"], "verdict": report["verdict"],
                      "root": report["root"]}, indent=2))
    verified = report["verdict"].get("rounds_verified", 0)
    checked = report["verdict"].get("rounds_checked", 0)
    return 0 if checked and verified == checked else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


