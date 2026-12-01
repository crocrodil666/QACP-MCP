"""Shared helpers for tool modules."""
from __future__ import annotations

from typing import Any

from ..models import Chart, Provenance


def prov(p: Any) -> dict[str, Any]:
    if p is None:
        return {}
    if isinstance(p, Provenance):
        return p.model_dump()
    if isinstance(p, dict):
        return p
    if hasattr(p, "model_dump"):
        return p.model_dump()
    return {}


def env(summary: str, data: dict[str, Any] | None = None, chart: Chart | None = None,
        provenance: list[Any] | None = None, warnings: list[str] | None = None,
        metrics: dict[str, Any] | None = None, next_steps: list[str] | None = None,
        ok: bool = True) -> dict[str, Any]:
    return {
        "ok": ok, "summary": summary, "data": data or {},
        "chart": chart.model_dump() if isinstance(chart, Chart) else (chart or None),
        "provenance": [prov(p) for p in (provenance or []) if p],
        "warnings": [w for w in (warnings or []) if w],
        "metrics": metrics or {}, "next_steps": next_steps or [],
    }
