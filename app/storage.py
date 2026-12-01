"""Durable storage: SQLite for discoveries, runs, skills and source snapshots.

The database lives under DATA_DIR (a Render disk in production) so the
Discovery Board, run metadata and cached source snapshots survive restarts.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import SETTINGS

_LOCK = threading.RLock()
_CONN: sqlite3.Connection | None = None


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    license TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT '',
    units TEXT NOT NULL DEFAULT '',
    nature TEXT NOT NULL DEFAULT 'measured',
    payload_path TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS discoveries (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    hypothesis TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'general',
    status TEXT NOT NULL DEFAULT 'proposed',
    source_ids TEXT NOT NULL DEFAULT '[]',
    model_versions TEXT NOT NULL DEFAULT '{}',
    seed INTEGER,
    measured TEXT NOT NULL DEFAULT '{}',
    simulated TEXT NOT NULL DEFAULT '{}',
    uncertainty TEXT NOT NULL DEFAULT '{}',
    failed_experiments TEXT NOT NULL DEFAULT '[]',
    reproduction_steps TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    run_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    seed INTEGER,
    parent_run_id TEXT,
    params TEXT NOT NULL DEFAULT '{}',
    result TEXT,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resources TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS skills (
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    manifest TEXT NOT NULL DEFAULT '{}',
    test_report TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (name, version)
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disc_cat ON discoveries(category, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status, created_at);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect() -> sqlite3.Connection:
    global _CONN
    with _LOCK:
        if _CONN is None:
            SETTINGS.ensure_dirs()
            _CONN = sqlite3.connect(str(SETTINGS.db_path), check_same_thread=False, timeout=30)
            _CONN.row_factory = sqlite3.Row
            _CONN.execute("PRAGMA journal_mode=WAL")
            _CONN.execute("PRAGMA synchronous=NORMAL")
            _CONN.executescript(SCHEMA)
            _CONN.commit()
        return _CONN


def close() -> None:
    global _CONN
    with _LOCK:
        if _CONN is not None:
            _CONN.close()
            _CONN = None


# --------------------------------------------------------------------------- sources
def save_source(rec: dict[str, Any]) -> None:
    _exec(
        """INSERT INTO sources (source_id, provider, title, url, retrieved_at, license,
               checksum_sha256, timezone, units, nature, payload_path, meta_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(source_id) DO UPDATE SET
               retrieved_at=excluded.retrieved_at, checksum_sha256=excluded.checksum_sha256,
               payload_path=excluded.payload_path, meta_json=excluded.meta_json,
               nature=excluded.nature, units=excluded.units, timezone=excluded.timezone,
               license=excluded.license, url=excluded.url, title=excluded.title""",
        (
            rec["source_id"], rec["provider"], rec["title"], rec["url"], rec["retrieved_at"],
            rec["license"], rec["checksum_sha256"], rec.get("timezone", ""), rec.get("units", ""),
            rec.get("nature", "measured"), rec.get("payload_path", ""),
            json.dumps(rec.get("meta", {})),
        ),
    )


def get_source(source_id: str) -> dict[str, Any] | None:
    rows = _rows("SELECT * FROM sources WHERE source_id=?", (source_id,))
    if not rows:
        return None
    r = rows[0]
    r["meta"] = json.loads(r.pop("meta_json") or "{}")
    return r


def list_sources(limit: int = 50, provider: str | None = None) -> list[dict[str, Any]]:
    if provider:
        rows = _rows("SELECT * FROM sources WHERE provider=? ORDER BY retrieved_at DESC LIMIT ?", (provider, limit))
    else:
        rows = _rows("SELECT * FROM sources ORDER BY retrieved_at DESC LIMIT ?", (limit,))
    for r in rows:
        r["meta"] = json.loads(r.pop("meta_json") or "{}")
    return rows


# --------------------------------------------------------------------------- discoveries
_DISC_JSON = ("source_ids", "model_versions", "measured", "simulated", "uncertainty",
              "failed_experiments", "reproduction_steps", "tags")
_DISC_LISTS = {"source_ids", "failed_experiments", "reproduction_steps", "tags"}


def _decode_disc(row: dict[str, Any]) -> dict[str, Any]:
    for k in _DISC_JSON:
        default = "[]" if k in _DISC_LISTS else "{}"
        row[k] = json.loads(row.get(k) or default)
    return row


def record_discovery(rec: dict[str, Any]) -> dict[str, Any]:
    did = rec.get("id") or new_id("disc_")
    created = rec.get("created_at") or now_iso()
    _exec(
        """INSERT INTO discoveries (id, title, hypothesis, category, status, source_ids,
             model_versions, seed, measured, simulated, uncertainty, failed_experiments,
             reproduction_steps, tags, run_id, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            did, rec.get("title", "untitled"), rec.get("hypothesis", ""), rec.get("category", "general"),
            rec.get("status", "proposed"), json.dumps(rec.get("source_ids", [])),
            json.dumps(rec.get("model_versions", {})), rec.get("seed"),
            json.dumps(rec.get("measured", {})), json.dumps(rec.get("simulated", {})),
            json.dumps(rec.get("uncertainty", {})), json.dumps(rec.get("failed_experiments", [])),
            json.dumps(rec.get("reproduction_steps", [])), json.dumps(rec.get("tags", [])),
            rec.get("run_id"), created,
        ),
    )
    got = get_discovery(did)
    assert got is not None
    return got


def get_discovery(disc_id: str) -> dict[str, Any] | None:
    rows = _rows("SELECT * FROM discoveries WHERE id=?", (disc_id,))
    return _decode_disc(rows[0]) if rows else None


def search_discoveries(query: str = "", category: str = "", status: str = "",
                       tags: list[str] | None = None, limit: int = 25) -> list[dict[str, Any]]:
    sql = "SELECT * FROM discoveries WHERE 1=1"
    params: list[Any] = []
    if query:
        sql += " AND (title LIKE ? OR hypothesis LIKE ? OR measured LIKE ? OR simulated LIKE ?)"
        like = f"%{query}%"
        params += [like, like, like, like]
    if category:
        sql += " AND category=?"
        params.append(category)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(int(limit))
    rows = [_decode_disc(r) for r in _rows(sql, tuple(params))]
    if tags:
        rows = [r for r in rows if set(tags) & set(r["tags"])]
    return rows


def update_discovery(disc_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {"status", "tags", "measured", "simulated", "uncertainty", "failed_experiments",
               "reproduction_steps", "hypothesis", "title"}
    sets, params = [], []
    for k, v in patch.items():
        if k in allowed:
            sets.append(f"{k}=?")
            params.append(json.dumps(v) if isinstance(v, (list, dict)) else v)
    if sets:
        params.append(disc_id)
        _exec(f"UPDATE discoveries SET {', '.join(sets)} WHERE id=?", tuple(params))
    return get_discovery(disc_id)


def count_discoveries() -> int:
    return int(_rows("SELECT COUNT(*) AS n FROM discoveries")[0]["n"])

    global _CONN
    with _LOCK:
        if _CONN is not None:
            _CONN.close()
            _CONN = None


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with _LOCK:
        cur = connect().execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def _exec(sql: str, params: tuple[Any, ...] = ()) -> None:
    with _LOCK:
        conn = connect()
        conn.execute(sql, params)
        conn.commit()


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


# --------------------------------------------------------------------------- runs
def insert_run(rec: dict[str, Any]) -> None:
    _exec(
        """INSERT INTO runs (run_id, name, status, seed, parent_run_id, params, result, error,
              created_at, updated_at, resources) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (rec["run_id"], rec["name"], rec["status"], rec.get("seed"), rec.get("parent_run_id"),
         json.dumps(rec.get("params", {})),
         json.dumps(rec.get("result")) if rec.get("result") is not None else None,
         rec.get("error", ""), rec["created_at"], rec["updated_at"], json.dumps(rec.get("resources", {}))),
    )


def update_run(run_id: str, **fields: Any) -> None:
    sets, params = [], []
    for k, v in fields.items():
        if k in {"status", "result", "error", "resources"}:
            sets.append(f"{k}=?")
            params.append(json.dumps(v) if k in {"result", "resources"} else v)
    sets.append("updated_at=?")
    params.append(now_iso())
    params.append(run_id)
    _exec(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", tuple(params))


def get_run(run_id: str) -> dict[str, Any] | None:
    rows = _rows("SELECT * FROM runs WHERE run_id=?", (run_id,))
    if not rows:
        return None
    r = rows[0]
    r["params"] = json.loads(r.get("params") or "{}")
    r["resources"] = json.loads(r.get("resources") or "{}")
    if r.get("result"):
        try:
            r["result"] = json.loads(r["result"])
        except Exception:
            pass
    return r


def list_runs(limit: int = 20, status: str = "") -> list[dict[str, Any]]:
    if status:
        rows = _rows("SELECT * FROM runs WHERE status=? ORDER BY created_at DESC LIMIT ?", (status, limit))
    else:
        rows = _rows("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,))
    return rows


# --------------------------------------------------------------------------- skills
def upsert_skill(rec: dict[str, Any]) -> None:
    _exec(
        """INSERT INTO skills (name, version, status, path, manifest, test_report, created_at, notes)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(name, version) DO UPDATE SET status=excluded.status, path=excluded.path,
               manifest=excluded.manifest, test_report=excluded.test_report, notes=excluded.notes""",
        (rec["name"], rec["version"], rec["status"], rec.get("path", ""),
         json.dumps(rec.get("manifest", {})), json.dumps(rec.get("test_report", {})),
         rec.get("created_at") or now_iso(), rec.get("notes", "")),
    )


def get_skill(name: str, version: str = "") -> dict[str, Any] | None:
    if version:
        rows = _rows("SELECT * FROM skills WHERE name=? AND version=?", (name, version))
    else:
        rows = _rows("SELECT * FROM skills WHERE name=? ORDER BY created_at DESC LIMIT 1", (name,))
    if not rows:
        return None
    r = rows[0]
    r["manifest"] = json.loads(r.get("manifest") or "{}")
    r["test_report"] = json.loads(r.get("test_report") or "{}")
    return r


def list_skills(status: str = "") -> list[dict[str, Any]]:
    if status:
        rows = _rows("SELECT * FROM skills WHERE status=? ORDER BY name, created_at DESC", (status,))
    else:
        rows = _rows("SELECT * FROM skills ORDER BY name, created_at DESC")
    for r in rows:
        r["manifest"] = json.loads(r.get("manifest") or "{}")
        r["test_report"] = json.loads(r.get("test_report") or "{}")
    return rows


# --------------------------------------------------------------------------- kv
def kv_set(key: str, value: str) -> None:
    _exec("INSERT INTO kv (k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, value))


def kv_get(key: str, default: str = "") -> str:
    rows = _rows("SELECT v FROM kv WHERE k=?", (key,))
    return rows[0]["v"] if rows else default


def storage_stats() -> dict[str, Any]:
    p = Path(SETTINGS.db_path)
    return {
        "db_path": str(p),
        "db_bytes": p.stat().st_size if p.exists() else 0,
        "sources": int(_rows("SELECT COUNT(*) AS n FROM sources")[0]["n"]),
        "discoveries": count_discoveries(),
        "runs": int(_rows("SELECT COUNT(*) AS n FROM runs")[0]["n"]),
        "skills": int(_rows("SELECT COUNT(*) AS n FROM skills")[0]["n"]),
    }

