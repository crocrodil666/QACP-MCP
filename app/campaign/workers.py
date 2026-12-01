"""Hermes worker pools and accountability.

Two pools (A and B) start at five workers each, may grow to fifty each, and the
lab as a whole never exceeds one hundred simultaneous workers. Work beyond a
limit is queued, not silently dropped.

Accountability lives here too, because a rule that is not in code is a wish:

* a worker cannot mark a round complete - only the verifier can;
* a submission that asserts an unverified result is rejected, and a second
  offence (or a claim of a round that did not run) terminates the worker and
  spawns a replacement;
* a suspected copy is *flagged for review*, never terminated automatically,
  because a false plagiarism charge is worse than a late one.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .gateway import model_ids

POOL_START = 5
POOL_MAX = 50
LAB_MAX = 100


@dataclass
class Worker:
    worker_id: str
    pool: str
    model: str
    status: str = "idle"
    tasks: int = 0
    strikes: int = 0
    terminated_reason: str = ""
    replaced_by: str = ""
    spawned_at: str = ""
    generation: int = 1

    def record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Scheduler:
    """Bounded worker pools with queueing and a termination audit trail."""

    pool_start: int = POOL_START
    pool_max: int = POOL_MAX
    lab_max: int = LAB_MAX
    workers: dict[str, Worker] = field(default_factory=dict)
    audit: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        model_a, model_b = model_ids()
        for pool, model in (("A", model_a), ("B", model_b)):
            for _ in range(self.pool_start):
                self._spawn(pool, model)

    def _spawn(self, pool: str, model: str, generation: int = 1) -> Worker:
        index = sum(1 for w in self.workers.values() if w.pool == pool) + 1
        worker = Worker(worker_id=f"hermes-{pool.lower()}{index:02d}", pool=pool, model=model,
                        spawned_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        generation=generation)
        self.workers[worker.worker_id] = worker
        self.audit.append({"event": "spawn", "worker_id": worker.worker_id, "pool": pool,
                           "model": model, "generation": generation})
        return worker

    def active(self, pool: str = "") -> list[Worker]:
        return [w for w in self.workers.values()
                if w.status != "terminated" and (not pool or w.pool == pool)]

    def live_count(self) -> int:
        return len(self.active())

    def scale(self, pool: str, target: int) -> dict[str, Any]:
        """Grow a pool toward ``target`` without breaking either ceiling."""
        with self._lock:
            current = len(self.active(pool))
            room_pool = max(0, min(self.pool_max, int(target)) - current)
            room_lab = max(0, self.lab_max - self.live_count())
            added = min(room_pool, room_lab)
            model = model_ids()[0 if pool == "A" else 1]
            for _ in range(added):
                self._spawn(pool, model)
            self.audit.append({"event": "scale", "pool": pool, "requested": int(target),
                               "added": added, "pool_size": current + added,
                               "lab_size": self.live_count(),
                               "capped_by": ("lab_max" if room_lab < room_pool else "pool_max")})
            return {"pool": pool, "requested": int(target), "added": added,
                    "pool_size": current + added, "lab_size": self.live_count()}

    def terminate(self, worker_id: str, reason: str, evidence: dict[str, Any] | None = None,
                  replace: bool = True) -> dict[str, Any]:
        with self._lock:
            worker = self.workers.get(worker_id)
            if worker is None:
                raise KeyError(f"unknown worker {worker_id}")
            worker.status = "terminated"
            worker.terminated_reason = reason
            self.audit.append({"event": "terminate", "worker_id": worker_id, "pool": worker.pool,
                               "reason": reason, "evidence": evidence or {}})
            if replace:
                model = model_ids()[0 if worker.pool == "A" else 1]
                replacement = self._spawn(worker.pool, model, generation=worker.generation + 1)
                worker.replaced_by = replacement.worker_id
                self.audit.append({"event": "replace", "worker_id": worker_id,
                                   "replacement": replacement.worker_id})
            return worker.record()

    def strike(self, worker_id: str, reason: str, evidence: dict[str, Any] | None = None,
               fatal: bool = False) -> dict[str, Any]:
        """Record an offence. A second strike, or a fatal one, ends the worker."""
        worker = self.workers[worker_id]
        with self._lock:
            worker.strikes += 1
            strikes = worker.strikes
        self.audit.append({"event": "strike", "worker_id": worker_id, "reason": reason,
                           "strikes": strikes, "fatal": fatal, "evidence": evidence or {}})
        if fatal or strikes >= 2:
            return {"worker": self.terminate(worker_id, reason, evidence), "strikes": strikes}
        return {"worker": worker.record(), "strikes": strikes}

    # -- execution ---------------------------------------------------------
    def run_batch(self, tasks: list[Callable[[str], dict[str, Any]]], pool: str = "both",
                  ordered: bool = False) -> dict[str, Any]:
        """Run tasks on the requested pools.

        ``ordered=True`` runs them one at a time on a single worker: that is the
        sequential control used by the parallel rounds.
        """
        started = time.perf_counter()
        peak = {"live": 0}
        if ordered:
            worker = self.active(pool if pool in {"A", "B"} else "A")[0]
            results = []
            for task in tasks:
                worker.tasks += 1
                results.append(task(worker.worker_id))
            return {"mode": "sequential", "tasks": len(tasks), "results": results,
                    "peak_concurrency": 1, "wall_s": round(time.perf_counter() - started, 3)}

        roster = self.active() if pool == "both" else self.active(pool)
        if not roster:
            raise RuntimeError("no active workers; cannot run a batch")
        if len(tasks) > len(roster):
            for target in (self.pool_start * 2, self.pool_max):
                pools = ("A", "B") if pool == "both" else (pool,)
                grown = [self.scale(p, target) for p in pools]
                roster = self.active() if pool == "both" else self.active(pool)
                if len(tasks) <= len(roster) or all(g["added"] == 0 for g in grown):
                    break
        counter = {"now": 0}
        guard = threading.Lock()

        def _wrapped(index: int, task: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
            worker = roster[index % len(roster)]
            with guard:
                counter["now"] += 1
                peak["live"] = max(peak["live"], counter["now"])
                worker.tasks += 1
            try:
                return {**task(worker.worker_id), "worker_id": worker.worker_id,
                        "pool": worker.pool}
            finally:
                with guard:
                    counter["now"] -= 1

        with ThreadPoolExecutor(max_workers=max(1, len(roster)),
                                thread_name_prefix="hermes") as pool_exec:
            futures = [pool_exec.submit(_wrapped, i, t) for i, t in enumerate(tasks)]
            results = [f.result() for f in futures]
        return {"mode": "parallel", "tasks": len(tasks), "results": results,
                "peak_concurrency": peak["live"], "workers": len(roster),
                "wall_s": round(time.perf_counter() - started, 3),
                "lab_max": self.lab_max, "pool_max": self.pool_max}

    def report(self) -> dict[str, Any]:
        return {
            "live_workers": self.live_count(), "pool_a": len(self.active("A")),
            "pool_b": len(self.active("B")), "pool_max": self.pool_max, "lab_max": self.lab_max,
            "models": {"A": model_ids()[0], "B": model_ids()[1]},
            "terminated": [w.record() for w in self.workers.values() if w.status == "terminated"],
            "strikes": sum(w.strikes for w in self.workers.values()),
            "audit_events": len(self.audit),
        }


def similarity(a: str, b: str, shingle: int = 6) -> float:
    """Jaccard similarity over character shingles; used to flag suspected copies."""
    a, b = a or "", b or ""
    if len(a) < shingle or len(b) < shingle:
        return 0.0
    ga = {a[i:i + shingle] for i in range(len(a) - shingle + 1)}
    gb = {b[i:i + shingle] for i in range(len(b) - shingle + 1)}
    if not ga or not gb:
        return 0.0
    return round(len(ga & gb) / len(ga | gb), 4)


def plagiarism_review(worker_id: str, submission: str, archive: list[dict[str, Any]],
                       threshold: float = 0.85) -> dict[str, Any]:
    """Flag near-copies for review. Never terminates on its own."""
    best = {"similarity": 0.0, "against": ""}
    for entry in archive:
        score = similarity(submission, str(entry.get("code", "")))
        if score > best["similarity"]:
            best = {"similarity": score, "against": str(entry.get("id", ""))}
    flagged = best["similarity"] >= threshold
    return {"worker_id": worker_id, "flagged": flagged, "best_match": best,
            "threshold": threshold,
            "action": ("queued for human or verifier review" if flagged
                       else "no action; reuse below the threshold is allowed")}

