"""Hermes: the lab orchestrator backed by DeepSeek Flash.

Credentials never leave the server. When DEEPSEEK_API_KEY is absent (or the
provider is unreachable) Hermes falls back to a deterministic offline mode that
never fabricates measurements.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .config import MODEL_INFO, SETTINGS, USER_AGENT

SYSTEM_PROMPT = (
    "You are Hermes, the coordinator agent of the Quantum Agentic Cybernetic Power lab by "
    "OneNess Technologies. You help with grid, storage, battery, solar, nuclear, atomic, "
    "wireless-power and quantum-circuit research. Be concise. Distinguish measured, modeled, "
    "forecast and simulated results. Never invent data, citations or numbers. If evidence is "
    "missing, say so and name the tool or public source that should be consulted. Energy claims "
    "must name the reservoir, conversion mechanism, system boundary and a measurable prediction."
)


def configured() -> bool:
    return bool(SETTINGS.deepseek_api_key)


def _offline(message: str, reason: str) -> dict[str, Any]:
    return {
        "ok": True, "source": "hermes-offline", "model": SETTINGS.deepseek_model,
        "text": (f"Hermes offline ({reason}). Request noted: {message.strip()[:280]}. "
                 "No measurement or citation is invented in offline mode. Configure "
                 "DEEPSEEK_API_KEY to enable the DeepSeek Flash planner."),
        "note": "deterministic offline fallback; no model call was made",
    }


def chat(message: str, system: str = "", max_tokens: int = 0, temperature: float = 0.2) -> dict[str, Any]:
    if not message.strip():
        raise ValueError("message must not be empty")
    if not configured():
        return _offline(message, "DEEPSEEK_API_KEY not set")
    url = SETTINGS.deepseek_base_url + "/chat/completions"
    payload = {
        "model": SETTINGS.deepseek_model,
        "messages": [{"role": "system", "content": system or SYSTEM_PROMPT},
                     {"role": "user", "content": message}],
        "max_tokens": max_tokens or SETTINGS.request_token_budget,
        "temperature": temperature,
        "thinking": {"type": "disabled"},
        "stream": False,
    }
    try:
        with httpx.Client(timeout=60) as client:
            r = client.post(url, json=payload, headers={
                "Authorization": f"Bearer {SETTINGS.deepseek_api_key}",
                "Content-Type": "application/json", "User-Agent": USER_AGENT})
        if r.status_code >= 400:
            return _offline(message, f"provider HTTP {r.status_code}")
        data = r.json()
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        if not text.strip():
            return _offline(message, "provider returned empty content")
        return {"ok": True, "source": "deepseek", "model": data.get("model", SETTINGS.deepseek_model),
                "text": text.strip(), "usage": data.get("usage", {})}
    except Exception as exc:
        return _offline(message, f"{type(exc).__name__}")


def status() -> dict[str, Any]:
    return {**MODEL_INFO, "fallback": "deterministic offline mode", "thinking": "disabled",
            "base_url_configured": bool(SETTINGS.deepseek_base_url)}



def _extract_json(text: str) -> dict[str, Any] | None:
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fence.group(1) if fence else text
    start, end = candidate.find("{"), candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None


def _offline_draft(name: str, description: str, category: str, reason: str = "offline") -> dict[str, Any]:
    safe = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_") or "draft_skill"
    code = (
        '"""Draft skill generated offline by Hermes for QACP."""\n'
        "from __future__ import annotations\n\n"
        "def run(payload: dict) -> dict:\n"
        "    values = [float(v) for v in payload.get('values', [])]\n"
        "    if not values:\n"
        "        raise ValueError('values must be a non-empty list of numbers')\n"
        "    mean = sum(values) / len(values)\n"
        "    return {\n"
        "        'summary': f'mean of {len(values)} values',\n"
        "        'data': {'mean': mean, 'n': len(values), 'unit': payload.get('unit', 'unit')},\n"
        "        'assumptions': ['offline draft computes only descriptive statistics'],\n"
        "    }\n"
    )
    tests = (
        "from skill import run\n\n"
        "def test_mean():\n"
        "    out = run({'values': [1, 2, 3], 'unit': 'MW'})\n"
        "    assert out['data']['mean'] == 2.0\n"
        "    assert out['data']['unit'] == 'MW'\n"
    )
    return {
        "manifest": {"name": name, "version": "0.1.0", "category": category,
                     "description": description, "inputs": {"values": "list[float]"},
                     "outputs": {"mean": "float"}, "license": "proprietary (OneNess Technologies)",
                     "generated_offline": True},
        "code": code, "tests": tests, "example": {"values": [1, 2, 3], "unit": "MW"},
        "source": "hermes-offline", "model": "none", "reason": reason, "slug": safe,
    }


def draft_skill_spec(name: str, description: str, category: str = "energy") -> dict[str, Any]:
    """Ask Hermes for a skill draft (manifest + code + tests + example)."""
    if not configured():
        return _offline_draft(name, description, category)
    prompt = (
        "Write a new QACP skill as strict JSON with keys: manifest (dict with name, version, "
        "description, inputs, outputs, license), code (a Python module as a string exposing "
        f"run(payload: dict) -> dict), tests (a Python test module as a string), example (dict). "
        f"Skill name: {name}. Category: {category}. Description: {description}. "
        "The code must use only the Python standard library, must not perform network access, "
        "must not read secrets, and must return explicit units. Reply with JSON only."
    )
    res = chat(prompt, system=SYSTEM_PROMPT + " You output strict JSON only.", max_tokens=1400,
               temperature=0.1)
    if res["source"] == "hermes-offline":
        return _offline_draft(name, description, category, reason=res["text"][:120])
    spec = _extract_json(res["text"])
    if not spec or "code" not in spec:
        return _offline_draft(name, description, category, reason="model reply was not valid JSON")
    spec.setdefault("manifest", {})
    spec["manifest"].update({"name": name, "version": spec["manifest"].get("version", "0.1.0"),
                             "category": category})
    spec["source"] = "deepseek"
    spec["model"] = res.get("model", SETTINGS.deepseek_model)
    return spec
