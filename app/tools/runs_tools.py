"""Runs, skills and Discovery Board tools (10) plus Hermes and server info."""
from __future__ import annotations

from typing import Any

from .. import hermes, runs, skills, storage
from ..charts import chart, series
from ..config import MODEL_INFO, SETTINGS
from ..registry import SERVER_NAME, SERVER_VERSION, TOOLS, server_instructions, tool
from .common import env


@tool("submit_run", "Submit a reproducible research pipeline (grid_study, battery_study, quantum_benchmark, source_audit).",
      ("runs", "research"))
def submit_run(name: str = "quantum_benchmark", params: dict[str, Any] | None = None,
               seed: int = 42, parent_run_id: str = "", max_seconds: int = 300) -> dict[str, Any]:
    rec = runs.submit(name, params or {}, seed, parent_run_id or None, max_seconds)
    return env(f"Run {rec['run_id']} ({name}) submitted with seed {seed}.",
               data={"run": rec, "pipelines": runs.PIPELINES},
               next_steps=["get_run_status", "get_run_results", "record_discovery"],
               metrics={"status": rec.get("status")})


@tool("get_run_status", "Get the status and resource use of a submitted run.", ("runs",))
def get_run_status(run_id: str) -> dict[str, Any]:
    rec = storage.get_run(run_id)
    if not rec:
        raise ValueError(f"unknown run_id {run_id}")
    return env(f"Run {run_id}: {rec['status']}.", data={"run": rec})


@tool("cancel_run", "Cancel a queued or running research run.", ("runs",))
def cancel_run(run_id: str) -> dict[str, Any]:
    rec = runs.cancel(run_id)
    return env(f"Run {run_id}: {rec['status']}.", data={"run": rec})


@tool("get_run_results", "Fetch results for a completed research run.", ("runs",))
def get_run_results(run_id: str) -> dict[str, Any]:
    rec = storage.get_run(run_id)
    if not rec:
        raise ValueError(f"unknown run_id {run_id}")
    if rec["status"] != "succeeded":
        return env(f"Run {run_id} is {rec['status']}; results are not available yet.",
                   data={"run": rec, "result": None},
                   warnings=[rec.get("error", "")] if rec.get("error") else [])
    return env(f"Run {run_id} succeeded in {rec.get('resources', {}).get('elapsed_s', '?')} s.",
               data={"run": rec, "result": rec.get("result")},
               next_steps=["record_discovery with the measured/simulated fields"])


@tool("draft_skill", "Ask Hermes to draft a versioned skill (code, manifest, tests, example).",
      ("skills", "hermes"))
def draft_skill(name: str = "demand-shift-screen",
                description: str = "Screen a load series for shiftable demand.",
                category: str = "grid") -> dict[str, Any]:
    r = skills.draft(name, description, category)
    return env(f"Drafted skill {r['draft']['name']} v{r['draft']['version']} "
               f"({r['generated_by']}); validate before install.",
               data=r, next_steps=["validate_skill", "install_approved_skill"])


@tool("validate_skill", "Validate a drafted skill's tests in an isolated temp environment.",
      ("skills", "validation"))
def validate_skill(name: str, version: str = "") -> dict[str, Any]:
    r = skills.validate(name, version)
    return env(f"Skill {name}: validation {'PASSED' if r['passed'] else 'FAILED'}.",
               data=r, warnings=[] if r["passed"] else ["inspect output_tail; fix the draft or reject it"],
               next_steps=["install_approved_skill"] if r["passed"] else ["draft_skill a corrected version"])


@tool("install_approved_skill", "Install a validated skill version into the registry.",
      ("skills", "registry"))
def install_approved_skill(name: str, version: str = "") -> dict[str, Any]:
    r = skills.install(name, version)
    return env(f"Installed {r['name']} {r['version']} (previous: {r['previous_version'] or 'none'}).",
               data=r, next_steps=["rollback_skill if the new version regresses"])


@tool("rollback_skill", "Roll a skill back to its previously installed version.",
      ("skills", "rollback"))
def rollback_skill(name: str) -> dict[str, Any]:
    r = skills.rollback(name)
    return env(f"Rolled back {name} from {r['rolled_back_from']} to {r['installed_version']}.", data=r)



@tool("record_discovery", "Persist a Discovery Board entry with provenance, seeds and reproduction steps.",
      ("discoveries", "persistence"))
def record_discovery(title: str, hypothesis: str = "", category: str = "general",
                     status: str = "proposed", source_ids: list[str] | None = None,
                     model_versions: dict[str, str] | None = None, seed: int | None = None,
                     measured: dict[str, Any] | None = None, simulated: dict[str, Any] | None = None,
                     uncertainty: dict[str, Any] | None = None,
                     failed_experiments: list[str] | None = None,
                     reproduction_steps: list[str] | None = None,
                     tags: list[str] | None = None, run_id: str = "") -> dict[str, Any]:
    if not title.strip():
        raise ValueError("title is required")
    if status not in {"proposed", "observed", "reproduced"}:
        raise ValueError("status must be proposed, observed or reproduced")
    rec = storage.record_discovery({
        "title": title.strip(), "hypothesis": hypothesis, "category": category, "status": status,
        "source_ids": source_ids or [], "model_versions": model_versions or {},
        "seed": seed, "measured": measured or {}, "simulated": simulated or {},
        "uncertainty": uncertainty or {}, "failed_experiments": failed_experiments or [],
        "reproduction_steps": reproduction_steps or [], "tags": tags or [],
        "run_id": run_id or None,
    })
    return env(f"Recorded discovery {rec['id']} ({rec['status']}).", data={"discovery": rec},
               next_steps=["search_discoveries to surface related or conflicting evidence"])


@tool("search_discoveries", "Search the Discovery Board and optionally propose follow-up experiments.",
      ("discoveries", "search", "hermes"))
def search_discoveries(query: str = "", category: str = "", status: str = "",
                       tags: list[str] | None = None, limit: int = 10,
                       propose_followups: bool = False) -> dict[str, Any]:
    rows = storage.search_discoveries(query, category, status, tags, limit)
    follow = []
    if propose_followups and rows:
        lines = [f"- {r['title']} [{r['status']}]" for r in rows[:5]]
        res = hermes.chat("Given these lab findings, propose 3 concrete follow-up experiments. "
                          "Name the tool to use for each and do not invent results:\n" + "\n".join(lines),
                          max_tokens=500)
        follow = [{"agent": "hermes", "source": res["source"], "proposal": res["text"]}]
    summary = f"{len(rows)} discovery record(s) matched."
    if rows:
        reproduced = sum(1 for r in rows if r["status"] == "reproduced")
        summary += f" {reproduced} reproduced, {sum(1 for r in rows if r['status'] == 'proposed')} proposed."
    return env(summary, data={"discoveries": rows, "followups": follow,
                              "storage": storage.storage_stats()},
               chart=chart("Discoveries by status", ["proposed", "observed", "reproduced"],
                           [series("count", [sum(1 for r in rows if r["status"] == s)
                                             for s in ("proposed", "observed", "reproduced")],
                                   "entries", kind="bar")], chart_type="bar"),
               warnings=["local records only; conflicting evidence is surfaced for review, not auto-resolved"])


@tool("ask_hermes", "Ask Hermes (DeepSeek Flash) a research question. Credentials stay server-side.",
      ("hermes", "llm"))
def ask_hermes(question: str, context: str = "", max_tokens: int = 700) -> dict[str, Any]:
    res = hermes.chat(question if not context else f"{question}\n\nContext:\n{context}",
                      max_tokens=max_tokens)
    return env(f"Hermes ({res['source']}) answered."
               + (" Offline fallback was used." if res["source"] == "hermes-offline" else ""),
               data=res, metrics={"model": res.get("model"),
                                  "configured": MODEL_INFO["configured"]},
               warnings=["model text is not measured data; verify claims against a tool result"])


@tool("get_server_info", "Server identity, tool catalog, persistence and model configuration.",
      ("meta",))
def get_server_info() -> dict[str, Any]:
    st = storage.storage_stats()
    return env(f"{SERVER_NAME} v{SERVER_VERSION}: {len(TOOLS)} tools, {st['discoveries']} discoveries, "
               f"{st['sources']} sources, durable SQLite store.",
               data={"server": {"name": SERVER_NAME, "version": SERVER_VERSION,
                                "endpoint": f"{SETTINGS.public_base_url}/mcp",
                                "health": f"{SETTINGS.public_base_url}/healthz",
                                "auth": "bearer token supported; anonymous allowed"
                                        if SETTINGS.allow_anonymous else "bearer token required",
                                "instructions": server_instructions()},
                     "model": hermes.status(), "storage": st,
                     "tools": [{"name": t.name, "tags": list(t.tags)} for t in TOOLS.values()]},
               metrics={"tool_count": len(TOOLS), "discoveries": st["discoveries"]})
