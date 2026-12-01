"""Independent verifier - a separate process with its own verdict.

Run as ``python -m app.campaign.verifier --manifest <path>``. It does three
things the runner is not allowed to do for itself:

1. recomputes the SHA-256 of every artifact listed in the manifest;
2. replays each round's recorded, deterministic replay target with the recorded
   arguments - model output is *in* those arguments, so no model is called and
   the replay cannot depend on getting the same reply twice;
3. writes ``verdict.json`` beside the manifest and exits non-zero unless every
   round matched.

``--fresh`` additionally re-scores the frozen leading method on case seeds the
runner never used (round 20's independent evaluator).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .ledger import sha256_file, stable_hash


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def check_artifacts(root: Path, record: dict[str, Any]) -> list[dict[str, Any]]:
    results = []
    for entry in record.get("artifacts", []):
        path = root / entry["path"]
        if not path.exists():
            results.append({"path": entry["path"], "ok": False, "error": "missing"})
            continue
        digest = sha256_file(path)
        results.append({"path": entry["path"], "ok": digest == entry["sha256"],
                        "expected": entry["sha256"], "actual": digest})
    return results


def replay_round(replay: dict[str, Any]) -> dict[str, Any]:
    from . import rounds

    target = replay.get("target", "")
    args = replay.get("args") or {}
    if not target:
        return {"ok": False, "error": "no replay target recorded"}
    return rounds.run_replay(target, args)


def verify(manifest_path: Path, fresh: bool = False) -> dict[str, Any]:
    manifest = _load(manifest_path)
    root = manifest_path.parent
    verdicts: list[dict[str, Any]] = []
    for record in manifest.get("rounds", []):
        artifacts = check_artifacts(root, record)
        replay = record.get("replay") or {}
        expect = replay.get("expect_hash", "")
        entry: dict[str, Any] = {
            "round_id": record["round_id"], "title": record.get("title", ""),
            "artifacts_ok": all(a["ok"] for a in artifacts) if artifacts else False,
            "artifact_count": len(artifacts),
            "artifact_failures": [a for a in artifacts if not a["ok"]],
            "replay_target": replay.get("target", ""),
        }
        if not replay:
            entry.update({"verdict": "unverified", "reason": "no replay spec recorded"})
            verdicts.append(entry)
            continue
        try:
            result = replay_round(replay)
        except Exception as exc:
            entry.update({"verdict": "failed", "reason": f"{type(exc).__name__}: {exc}"})
            verdicts.append(entry)
            continue
        recomputed = stable_hash(result)
        entry["recomputed_hash"] = recomputed
        entry["expected_hash"] = expect
        entry["replay_ok"] = recomputed == expect
        if not entry["artifacts_ok"]:
            entry["verdict"] = "failed"
            entry["reason"] = "artifact hash mismatch"
        elif not entry["replay_ok"]:
            entry["verdict"] = "failed"
            entry["reason"] = "replay produced a different result"
        else:
            entry["verdict"] = "verified"
            entry["reason"] = "artifacts hashed and replay reproduced the recorded result"
        verdicts.append(entry)

    body: dict[str, Any] = {
        "schema": "qacp-verdict/1.0.0", "manifest": manifest_path.name,
        "campaign_id": manifest.get("campaign_id", ""),
        "manifest_sha256_recorded": manifest.get("manifest_sha256", ""),
        "manifest_sha256_recomputed": stable_hash(
            {k: v for k, v in manifest.items() if k not in {"meta", "manifest_sha256"}}),
        "rounds_checked": len(verdicts),
        "rounds_verified": sum(1 for v in verdicts if v["verdict"] == "verified"),
        "rounds_failed": sum(1 for v in verdicts if v["verdict"] == "failed"),
        "rounds_unverified": sum(1 for v in verdicts if v["verdict"] == "unverified"),
        "rounds": verdicts, "verifier_process_pid": os.getpid(),
        "verifier_is_separate_process": True,
    }
    if fresh:
        body["fresh_replay"] = _fresh_replay(manifest)
    return body


def _fresh_replay(manifest: dict[str, Any]) -> dict[str, Any]:
    """Round 20: re-score the frozen method on case seeds the runner never used."""
    from . import bench

    frozen = None
    for record in manifest.get("rounds", []):
        candidate = (record.get("replay") or {}).get("frozen_stack")
        if candidate:
            frozen = candidate
            break
    if not frozen:
        return {"ok": False, "reason": "no frozen stack recorded in the manifest"}
    fresh_cases = bench.make_cases(bench.FRESH_SEED, n_rows=64)
    scored = bench.evaluate(frozen, fresh_cases)
    return {"ok": scored.get("ok", False), "seed": bench.FRESH_SEED,
            "fresh_input_hash": fresh_cases["input_hash"], "score": scored,
            "evaluator": "app.campaign.bench.evaluate inside the verifier process"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent campaign verifier")
    parser.add_argument("--manifest", required=True, help="path to manifest.json")
    parser.add_argument("--out", default="", help="verdict path (default: next to manifest)")
    parser.add_argument("--fresh", action="store_true",
                        help="also re-score the frozen method on fresh, unseen seeds")
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest).resolve()
    if not manifest_path.exists():
        print(f"manifest not found: {manifest_path}")
        return 2
    verdict = verify(manifest_path, fresh=args.fresh)
    out = Path(args.out) if args.out else manifest_path.parent / "verdict.json"
    out.write_text(json.dumps(verdict, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print(json.dumps({"rounds_checked": verdict["rounds_checked"],
                      "rounds_verified": verdict["rounds_verified"],
                      "rounds_failed": verdict["rounds_failed"],
                      "rounds_unverified": verdict["rounds_unverified"],
                      "verdict": str(out)}, indent=2))
    ok = verdict["rounds_checked"] > 0 and verdict["rounds_verified"] == verdict["rounds_checked"]
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

