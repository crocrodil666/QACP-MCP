"""Verify which Ollama Cloud model IDs can actually answer the campaign prompt.

    python scripts/campaign_models.py --out evidence/model_candidates.json

The campaign needs two pools that *return content*. Some reasoning models spend
the entire token budget inside a hidden thinking channel and return an empty
string with HTTP 200; that is a real provider behaviour and it is recorded here
instead of being papered over. The credential is read from OLLAMA_API_KEY and is
never written to the output file.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.campaign import bench, gateway  # noqa: E402

DEFAULT_MODELS = (
    "deepseek-v4.1-flash:cloud",
    "mimo-v2.6-flash",
    "glm-5.3-flash:cloud",
    "glm-5.3",
    "minimax-m3.1-flash",
)


def probe(model: str, prompt: str, timeout: float = 120.0) -> dict:
    key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if not key:
        return {"model": model, "ok": False, "error": "OLLAMA_API_KEY is not set"}
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "stream": False, "think": False,
            "options": {"num_predict": 900, "temperature": 0}}
    started = time.perf_counter()
    try:
        response = httpx.post(gateway.base_url() + "/api/chat",
                              headers={"Authorization": f"Bearer {key}"},
                              json=body, timeout=timeout)
    except Exception as exc:
        return {"model": model, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    wall = round(time.perf_counter() - started, 2)
    if response.status_code != 200:
        return {"model": model, "ok": False, "status": response.status_code,
                "wall_s": wall, "error": gateway.redact(response.text)[:300]}
    payload = response.json()
    message = payload.get("message") or {}
    content = message.get("content") or ""
    parsed = gateway.extract_json(content)
    return {
        "model": model, "ok": bool(content.strip()), "status": response.status_code,
        "wall_s": wall, "eval_count": payload.get("eval_count"),
        "done_reason": payload.get("done_reason"), "content_chars": len(content),
        "thinking_chars": len(message.get("thinking") or ""),
        "json_parsed": parsed is not None,
        "stack_rules": len(parsed.get("stack") or []) if isinstance(
            (parsed or {}).get("stack"), list) else 0,
        "head": gateway.redact(content[:160]),
        "verdict": ("returns content" if content.strip()
                    else "HTTP 200 with empty content: budget consumed by hidden reasoning"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe campaign model IDs")
    parser.add_argument("--out", default="evidence/model_candidates.json")
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS))
    args = parser.parse_args()
    cases = bench.make_cases(bench.DEV_SEED, n_rows=64)
    prompt = bench.prompt_for(cases)
    results = [probe(m.strip(), prompt) for m in args.models.split(",") if m.strip()]
    report = {"endpoint": gateway.base_url(), "prompt_sha256": __import__("hashlib")
              .sha256(prompt.encode()).hexdigest(), "dev_input_hash": cases["input_hash"],
              "configured_models": dict(zip(("A", "B"), gateway.model_ids())),
              "results": results,
              "usable": [r["model"] for r in results if r.get("ok")],
              "credentials_in_file": False}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for r in results:
        print(f"{r['model']:<28} ok={r.get('ok')} {r.get('wall_s')}s "
              f"eval={r.get('eval_count')} content={r.get('content_chars')} "
              f"think={r.get('thinking_chars')} rules={r.get('stack_rules')}")
    print("usable:", report["usable"])
    return 0 if len(report["usable"]) >= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
