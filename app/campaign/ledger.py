"""Evidence ledger: artifacts, SHA-256 hashes, and a replayable manifest.

One directory per campaign, one sub-directory per round. Nothing is claimed
because a worker said so: every round record carries the exact command that ran,
its exit status, the code revision, the model identifiers, the worker identifiers,
the configuration, the seeds, the raw metrics, the artifact hashes and a
``stable_hash`` of the result that a separate verifier process recomputes.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VOLATILE_KEYS = {
    "wall_s", "elapsed_s", "runtime_s", "started_at", "finished_at", "timestamp",
    "created_at", "ts", "epoch", "duration_s", "generated_at", "took_s",
}


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def stable_hash(obj: Any) -> str:
    """Hash of a result with volatile timing fields removed."""
    if isinstance(obj, dict):
        trimmed = {k: (v if isinstance(v, str) else stable_hash(v))
                   for k, v in obj.items() if k.lower() not in VOLATILE_KEYS}
        return hashlib.sha256(canonical(trimmed).encode()).hexdigest()
    if isinstance(obj, list):
        return hashlib.sha256(
            canonical([v if isinstance(v, str) else stable_hash(v) for v in obj]).encode()
        ).hexdigest()
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def environment_snapshot() -> dict[str, Any]:
    import shutil
    import subprocess

    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                  text=True, timeout=10).stdout.strip()
    except Exception:
        revision = ""
    return {
        "python": sys.version.split()[0], "platform": platform.platform(),
        "node": (shutil.which("node") or "absent"),
        "git_revision": revision or "unavailable", "cwd": str(Path.cwd()),
    }


@dataclass
class RoundScope:
    ledger: "CampaignLedger"
    round_id: str
    title: str
    directory: Path
    started_at: str = ""
    artifacts: list[dict[str, Any]] = field(default_factory=list)

    def write_json(self, name: str, payload: Any) -> Path:
        path = self.directory / name
        path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str),
                        encoding="utf-8")
        self.add(path)
        return path

    def write_text(self, name: str, text: str, suffix: str = ".txt") -> Path:
        path = self.directory / (name if name.endswith(suffix) else name + suffix)
        path.write_text(text, encoding="utf-8")
        self.add(path)
        return path

    def add(self, path: str | os.PathLike[str]) -> dict[str, Any]:
        p = Path(path)
        entry = {"path": str(p.relative_to(self.ledger.root)).replace("\\", "/"),
                 "sha256": sha256_file(p), "bytes": p.stat().st_size}
        self.artifacts.append(entry)
        return entry


class CampaignLedger:
    def __init__(self, root: str | os.PathLike[str], campaign_id: str = "",
                 meta: dict[str, Any] | None = None) -> None:
        self.campaign_id = campaign_id or time.strftime("campaign_%Y%m%dT%H%M%SZ", time.gmtime())
        self.root = Path(root) / self.campaign_id
        self.root.mkdir(parents=True, exist_ok=True)
        self.created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.meta = {"campaign_id": self.campaign_id, "created_at": self.created_at,
                     "environment": environment_snapshot(), **(meta or {})}
        self.rounds: list[dict[str, Any]] = []
        self.ledger_path = self.root / "ledger.jsonl"

    def begin_round(self, round_id: str, title: str) -> RoundScope:
        directory = self.root / round_id
        directory.mkdir(parents=True, exist_ok=True)
        scope = RoundScope(self, round_id, title, directory,
                           started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        self._append({"event": "round_begin", "round_id": round_id, "title": title,
                      "at": scope.started_at})
        return scope

    def finish_round(self, scope: RoundScope, *, status: str, metrics: dict[str, Any],
                     replay: dict[str, Any] | None = None, note: str = "",
                     verdict: str = "pending") -> dict[str, Any]:
        record = {
            "round_id": scope.round_id, "title": scope.title, "status": status,
            "note": note, "verdict": verdict, "started_at": scope.started_at,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "metrics": metrics, "metrics_hash": stable_hash(metrics),
            "replay": replay or {}, "artifacts": list(scope.artifacts),
            "workers": metrics.get("worker_ids", []),
            "models": metrics.get("models", {}), "seeds": metrics.get("seeds", {}),
            "command": metrics.get("command", ""), "exit_status": metrics.get("exit_status"),
        }
        (scope.directory / "round.json").write_text(
            json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8")
        record["artifacts"].append(self._add_file(scope.directory / "round.json"))
        self.rounds.append(record)
        self._append({"event": "round_end", "round_id": scope.round_id, "status": status,
                      "metrics_hash": record["metrics_hash"]})
        return record

    def _add_file(self, path: Path) -> dict[str, Any]:
        return {"path": str(path.relative_to(self.root)).replace("\\", "/"),
                "sha256": sha256_file(path), "bytes": path.stat().st_size}

    def _append(self, entry: dict[str, Any]) -> None:
        with open(self.ledger_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")

    def manifest(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "schema": "qacp-campaign/1.0.0", "campaign_id": self.campaign_id,
            "created_at": self.created_at, "meta": self.meta,
            "rounds": sorted(self.rounds, key=lambda r: r["round_id"]),
        }
        body["round_hashes"] = {r["round_id"]: r["metrics_hash"] for r in body["rounds"]}
        body["manifest_sha256"] = stable_hash({k: v for k, v in body.items() if k != "meta"})
        return body

    def write_manifest(self) -> Path:
        manifest = self.manifest()
        path = self.root / "manifest.json"
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True, default=str),
                        encoding="utf-8")
        return path

    def summary(self) -> dict[str, Any]:
        attempted = len(self.rounds)
        completed = sum(1 for r in self.rounds if r["status"] == "completed")
        verified = sum(1 for r in self.rounds if r.get("verdict") == "verified")
        return {"campaign_id": self.campaign_id, "root": str(self.root),
                "rounds_attempted": attempted, "rounds_completed": completed,
                "rounds_independently_verified": verified,
                "verified_count_starts_at_zero": True}

