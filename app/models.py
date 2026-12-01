"""Typed response models shared by every MCP tool."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Series(BaseModel):
    name: str
    unit: str
    values: list[float]
    uncertainty: list[float] | None = None
    kind: Literal["line", "bar", "scatter", "area"] = "line"


class Chart(BaseModel):
    type: Literal["line", "bar", "scatter", "area", "table"] = "line"
    title: str
    labels: list[str] = Field(default_factory=list)
    x_label: str = ""
    x_unit: str = ""
    series: list[Series] = Field(default_factory=list)
    notes: str = ""


class Provenance(BaseModel):
    source_id: str
    provider: str
    title: str
    url: str
    retrieved_at: str
    license: str
    checksum_sha256: str = ""
    timezone: str = ""
    units: str = ""
    nature: Literal["measured", "modeled", "forecast", "simulated", "published", "reference", "curated"] = "measured"
    cached: bool = False
    notes: str = ""


class ToolEnvelope(BaseModel):
    ok: bool = True
    tool: str = ""
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    chart: Chart | None = None
    provenance: list[Provenance] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    next_steps: list[str] = Field(default_factory=list)


class Discovery(BaseModel):
    id: str
    title: str
    hypothesis: str = ""
    category: str = "general"
    status: Literal["proposed", "observed", "reproduced"] = "proposed"
    source_ids: list[str] = Field(default_factory=list)
    model_versions: dict[str, str] = Field(default_factory=dict)
    seed: int | None = None
    measured: dict[str, Any] = Field(default_factory=dict)
    simulated: dict[str, Any] = Field(default_factory=dict)
    uncertainty: dict[str, Any] = Field(default_factory=dict)
    failed_experiments: list[str] = Field(default_factory=list)
    reproduction_steps: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    run_id: str | None = None
    created_at: str = ""


class RunRecord(BaseModel):
    run_id: str
    name: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    seed: int | None = None
    parent_run_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str = ""
    created_at: str = ""
    updated_at: str = ""
    resources: dict[str, Any] = Field(default_factory=dict)


class SkillRecord(BaseModel):
    name: str
    version: str
    status: Literal["draft", "validated", "installed", "rolled_back", "rejected"]
    path: str = ""
    manifest: dict[str, Any] = Field(default_factory=dict)
    test_report: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    notes: str = ""
