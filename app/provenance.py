"""HTTP source access with provenance, checksums and cached snapshots.

Every connector goes through `fetch()`. It records the URL, retrieval time,
license, byte checksum, timezone and units, writes the payload to DATA_DIR,
and serves the last good snapshot when a public source is unreachable.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import httpx

from .config import SETTINGS, USER_AGENT
from .models import Provenance
from .storage import get_source, now_iso, save_source

_FETCH_LOCK = threading.Lock()


@dataclass
class FetchResult:
    ok: bool
    status: int
    content: bytes
    url: str
    final_url: str = ""
    content_type: str = ""
    from_cache: bool = False
    retrieved_at: str = ""
    checksum: str = ""
    source_id: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        if not self.content:
            return ""
        return self.content.decode("utf-8", errors="replace")

    def provenance(self) -> Provenance:
        src = get_source(self.source_id) if self.source_id else None
        return Provenance(
            source_id=self.source_id or "",
            provider=(src or {}).get("provider", ""),
            title=(src or {}).get("title", self.url),
            url=_sanitize_url(self.final_url or self.url),
            retrieved_at=self.retrieved_at or now_iso(),
            license=(src or {}).get("license", "see source"),
            checksum_sha256=self.checksum,
            timezone=(src or {}).get("timezone", ""),
            units=(src or {}).get("units", ""),
            nature=(src or {}).get("nature", "measured"),
            cached=self.from_cache,
            notes="; ".join(self.warnings),
        )


def _cache_key(url: str, params: Mapping[str, Any] | None, extra: str = "") -> str:
    raw = url + "|" + json.dumps(params or {}, sort_keys=True, default=str) + "|" + extra
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _stable_source_id(provider: str, url: str) -> str:
    h = hashlib.sha256(f"{provider}|{url}".encode()).hexdigest()[:10]
    safe = "".join(c for c in provider.lower() if c.isalnum())[:12] or "src"
    return f"src_{safe}_{h}"


def _read_cache(meta_path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def provenance_for_cache(source_id: str) -> Provenance | None:
    src = get_source(source_id)
    if not src:
        return None
    return Provenance(
        source_id=src["source_id"], provider=src["provider"], title=src["title"], url=src["url"],
        retrieved_at=src["retrieved_at"], license=src["license"], checksum_sha256=src["checksum_sha256"],
        timezone=src["timezone"], units=src["units"], nature=src["nature"],
        cached=Path(src["payload_path"]).exists() if src["payload_path"] else False,
        notes=json.dumps(src.get("meta", {}))[:400],
    )

def _sanitize_query(params: Mapping[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (params or {}).items():
        lk = str(k).lower()
        if any(s in lk for s in ("api_key", "apikey", "token", "password", "secret")):
            out[k] = "[redacted]"
        else:
            out[k] = v
    return out


def _sanitize_url(url: str) -> str:
    if "?" not in url:
        return url
    base, _, query = url.partition("?")
    parts = []
    for pair in query.split("&"):
        key = pair.split("=", 1)[0].lower()
        if any(s in key for s in ("api_key", "apikey", "token", "password", "secret")):
            parts.append(pair.split("=", 1)[0] + "=[redacted]")
        else:
            parts.append(pair)
    return base + "?" + "&".join(parts)


def fetch(
    url: str,
    *,
    provider: str,
    title: str,
    license: str,
    timezone: str = "",
    units: str = "",
    nature: str = "measured",
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    ttl_seconds: int | None = None,
    max_bytes: int | None = None,
    method: str = "GET",
    range_header: str = "",
    timeout: float | None = None,
    source_id: str = "",
    allow_cache: bool = True,
    meta: Mapping[str, Any] | None = None,
) -> FetchResult:
    SETTINGS.ensure_dirs()
    sid = source_id or _stable_source_id(provider, url + json.dumps(sorted((params or {}).items())))
    key = _cache_key(url, params, range_header)
    payload_path = SETTINGS.cache_dir / f"{key}.bin"
    meta_path = SETTINGS.cache_dir / f"{key}.json"
    ttl = SETTINGS.cache_ttl_seconds if ttl_seconds is None else ttl_seconds
    cap = SETTINGS.max_download_bytes if max_bytes is None else max_bytes

    with _FETCH_LOCK:
        cached = _read_cache(meta_path) if allow_cache else None
        if cached and time.time() - cached.get("epoch", 0) < ttl and payload_path.exists():
            return FetchResult(
                ok=True, status=200, content=payload_path.read_bytes(), url=url,
                final_url=cached.get("final_url", url), content_type=cached.get("content_type", ""),
                from_cache=True, retrieved_at=cached.get("retrieved_at", now_iso()),
                checksum=cached.get("checksum", ""), source_id=sid,
                warnings=["served from local cache (fresh)"],
            )

        hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if headers:
            hdrs.update({k: v for k, v in headers.items() if v})
        if range_header:
            hdrs["Range"] = range_header
        warnings: list[str] = []
        try:
            with httpx.Client(timeout=timeout or SETTINGS.http_timeout, follow_redirects=True) as client:
                resp = client.request(method, url, params=params, headers=hdrs)
            body = resp.content
            if cap and len(body) > cap:
                warnings.append(f"payload truncated to {cap} bytes (source returned {len(body)})")
                body = body[:cap]
            checksum = hashlib.sha256(body).hexdigest()
            retrieved = now_iso()
            result = FetchResult(
                ok=resp.status_code < 400, status=resp.status_code, content=body, url=url,
                final_url=str(resp.url), content_type=resp.headers.get("content-type", ""),
                from_cache=False, retrieved_at=retrieved, checksum=checksum, source_id=sid,
                warnings=warnings,
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
            if not result.ok:
                result.error = f"HTTP {resp.status_code}: {body[:300].decode('utf-8', 'replace')}"
        except Exception as exc:  # network failure -> cached snapshot
            if cached and payload_path.exists():
                return FetchResult(
                    ok=True, status=200, content=payload_path.read_bytes(), url=url,
                    final_url=cached.get("final_url", url), content_type=cached.get("content_type", ""),
                    from_cache=True, retrieved_at=cached.get("retrieved_at", now_iso()),
                    checksum=cached.get("checksum", ""), source_id=sid,
                    warnings=[f"source unreachable ({type(exc).__name__}); served cached snapshot"],
                )
            return FetchResult(
                ok=False, status=0, content=b"", url=url, source_id=sid,
                error=f"{type(exc).__name__}: {exc}",
                warnings=["source unreachable and no cached snapshot available"],
            )

    if result.ok and result.content:
        try:
            payload_path.write_bytes(result.content)
            meta_path.write_text(json.dumps({
                "url": url, "final_url": result.final_url, "retrieved_at": result.retrieved_at,
                "epoch": time.time(), "content_type": result.content_type,
                "checksum": checksum, "bytes": len(result.content),
            }), encoding="utf-8")
        except OSError as exc:  # disk full etc. - do not fail the call
            warnings.append(f"could not persist snapshot: {exc}")

    if result.ok:
        save_source({
            "source_id": sid, "provider": provider, "title": title,
            "url": _sanitize_url(result.final_url or url),
            "retrieved_at": result.retrieved_at, "license": license, "checksum_sha256": checksum,
            "timezone": timezone, "units": units, "nature": nature,
            "payload_path": str(payload_path) if result.content else "",
            "meta": {**dict(meta or {}), "query": _sanitize_query(params),
                     "content_type": result.content_type, "bytes": len(result.content),
                     "status": result.status},
        })
    elif cached and payload_path.exists():
        return FetchResult(
            ok=True, status=200, content=payload_path.read_bytes(), url=url,
            final_url=cached.get("final_url", url), content_type=cached.get("content_type", ""),
            from_cache=True, retrieved_at=cached.get("retrieved_at", now_iso()),
            checksum=cached.get("checksum", ""), source_id=sid,
            warnings=[f"live fetch failed ({result.error}); served cached snapshot"],
        )
    return result


def register_snapshot(
    *,
    provider: str,
    title: str,
    url: str,
    payload: Any,
    license: str,
    timezone: str = "",
    units: str = "",
    nature: str = "curated",
    meta: Mapping[str, Any] | None = None,
    name: str = "snapshot",
) -> tuple[str, Provenance]:
    """Persist a bundled/curated snapshot as a first-class source record."""
    SETTINGS.ensure_dirs()
    body = json.dumps(payload, indent=2, sort_keys=True).encode()
    checksum = hashlib.sha256(body).hexdigest()
    sid = _stable_source_id(provider, url + name + checksum[:8])
    path = SETTINGS.cache_dir / f"{sid}.json"
    path.write_bytes(body)
    retrieved = now_iso()
    save_source({
        "source_id": sid, "provider": provider, "title": title, "url": url,
        "retrieved_at": retrieved, "license": license, "checksum_sha256": checksum,
        "timezone": timezone, "units": units, "nature": nature,
        "payload_path": str(path),
        "meta": {**dict(meta or {}), "snapshot": name, "bytes": len(body)},
    })
    prov = Provenance(
        source_id=sid, provider=provider, title=title, url=url, retrieved_at=retrieved,
        license=license, checksum_sha256=checksum, timezone=timezone, units=units,
        nature=nature, cached=True, notes="bundled curated snapshot; verify against primary source",
    )
    return sid, prov
