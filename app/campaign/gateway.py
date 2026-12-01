"""Ollama Cloud gateway for the campaign's two model pools.

Configuration is read from the environment at call time, so the repository and
the evidence directory never contain a credential:

    OLLAMA_BASE_URL=<OLLAMA_ENDPOINT>
    OLLAMA_API_KEY=<INJECT_FROM_SECRET_STORE>
    MODEL_A=<FIRST_OLLAMA_MODEL_ID>
    MODEL_B=<SECOND_OLLAMA_MODEL_ID>

When the key is absent the gateway reports ``configured() == False`` and every
call raises ``GatewayUnavailable``. Nothing is invented in that case: the round
is recorded as ``blocked`` rather than filled with a plausible answer.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://ollama.com"
PLACEHOLDERS = ("OLLAMA_BASE_URL", "OLLAMA_API_KEY", "MODEL_A", "MODEL_B")
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
_KEY_PATTERN = re.compile(r"[0-9a-f]{32}\.[A-Za-z0-9]{20,}")


class GatewayUnavailable(RuntimeError):
    """Raised when no credential is present; rounds record this verbatim."""


def _key() -> str:
    return os.environ.get("OLLAMA_API_KEY", "").strip()


def base_url() -> str:
    return (os.environ.get("OLLAMA_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL).rstrip("/")


def model_ids() -> tuple[str, str]:
    return (
        os.environ.get("MODEL_A", "deepseek-v4.1-flash:cloud").strip(),
        os.environ.get("MODEL_B", "glm-5.3-flash:cloud").strip(),
    )


def configured() -> bool:
    return bool(_key())


def redact(text: str) -> str:
    """Remove the API key and anything shaped like one from a string."""
    key = _key()
    if key and key in text:
        text = text.replace(key, "[redacted]")
    return _KEY_PATTERN.sub("[redacted]", text)


def config_report() -> dict[str, Any]:
    a, b = model_ids()
    return {
        "base_url": base_url(),
        "configured": configured(),
        "models": {"A": a, "B": b},
        "placeholders": list(PLACEHOLDERS),
        "key_present": configured(),
        "key_length": len(_key()),
        "note": "credential value is never returned; only its presence and length",
    }


@dataclass
class ModelCall:
    call_id: str
    model: str
    pool: str
    worker_id: str
    prompt_sha256: str
    status: int
    wall_s: float
    eval_count: int
    text: str
    thinking_chars: int
    attempts: int
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == 200 and bool(self.text.strip())

    def record(self) -> dict[str, Any]:
        """Evidence record. The key is not a field, so it cannot leak."""
        data = asdict(self)
        data["text"] = redact(self.text)[:4000]
        data["error"] = redact(self.error)[:600]
        data["ok"] = self.ok
        return data


class Gateway:
    """Bounded, retrying client for one Ollama Cloud endpoint."""

    def __init__(self, max_concurrency: int = 100, timeout: float = 240.0) -> None:
        self._sem = threading.BoundedSemaphore(max(1, int(max_concurrency)))
        self.timeout = timeout
        self._lock = threading.Lock()
        self.calls: list[ModelCall] = []

    def chat(
        self,
        model: str,
        prompt: str,
        *,
        pool: str = "A",
        worker_id: str = "",
        system: str = "",
        max_tokens: int = 700,
        temperature: float = 0.0,
        think: bool = True,
        attempts: int = 3,
    ) -> ModelCall:
        if not configured():
            raise GatewayUnavailable(
                "OLLAMA_API_KEY is not set; the campaign cannot call a model pool"
            )
        prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": bool(think),
            "options": {"num_predict": int(max_tokens), "temperature": float(temperature)},
        }
        headers = {"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"}
        url = base_url() + "/api/chat"
        last = ModelCall(str(uuid.uuid4()), model, pool, worker_id, prompt_sha,
                         0, 0.0, 0, "", 0, 0, "")
        for attempt in range(1, max(1, attempts) + 1):
            started = time.perf_counter()
            try:
                with self._sem:
                    with httpx.Client(timeout=self.timeout) as client:
                        response = client.post(url, json=payload, headers=headers)
                wall = time.perf_counter() - started
                last = ModelCall(last.call_id, model, pool, worker_id, prompt_sha,
                                 response.status_code, round(wall, 3), 0, "", 0, attempt, "")
                if response.status_code == 200:
                    body = response.json()
                    message = body.get("message") or {}
                    last.text = (message.get("content") or "").strip()
                    last.thinking_chars = len(message.get("thinking") or "")
                    last.eval_count = int(body.get("eval_count") or 0)
                    break
                last.error = f"HTTP {response.status_code}: {response.text[:200]}"
                if response.status_code not in _RETRY_STATUS:
                    break
            except Exception as exc:  # network, timeout, decode
                wall = time.perf_counter() - started
                last = ModelCall(last.call_id, model, pool, worker_id, prompt_sha, 0,
                                 round(wall, 3), 0, "", 0, attempt,
                                 f"{type(exc).__name__}: {str(exc)[:200]}")
            if attempt < attempts:
                time.sleep(min(8.0, 0.5 * (2 ** (attempt - 1))))
        with self._lock:
            self.calls.append(last)
        return last

    def probe(self, prompt: str = "Answer with a single word: what is 2+2?") -> dict[str, Any]:
        """Cheap live check of both configured model IDs before any work starts."""
        a, b = model_ids()
        out: dict[str, Any] = {"base_url": base_url(), "configured": configured(), "models": {}}
        if not configured():
            out["error"] = "OLLAMA_API_KEY is not set"
            return out
        for pool, mid in (("A", a), ("B", b)):
            record: dict[str, Any] = {
                "model": mid,
                "prompt_sha256": hashlib.sha256(f"{pool}|{prompt}".encode()).hexdigest(),
            }
            try:
                call = self.chat(mid, prompt, pool=pool, worker_id="preflight",
                                 max_tokens=256, think=(pool == "A"))
                record.update({"status": call.status, "ok": call.ok, "wall_s": call.wall_s,
                               "eval_count": call.eval_count, "answer": redact(call.text)[:80],
                               "error": redact(call.error)[:200]})
            except GatewayUnavailable as exc:
                record.update({"ok": False, "error": str(exc)})
            out["models"][pool] = record
        out["both_ok"] = all(m.get("ok") for m in out["models"].values())
        return out

    def usage(self) -> dict[str, Any]:
        with self._lock:
            calls = list(self.calls)
        by_model: dict[str, dict[str, Any]] = {}
        for call in calls:
            bucket = by_model.setdefault(call.model, {"calls": 0, "ok": 0, "eval_tokens": 0,
                                                      "wall_s": 0.0})
            bucket["calls"] += 1
            bucket["ok"] += int(call.ok)
            bucket["eval_tokens"] += call.eval_count
            bucket["wall_s"] = round(bucket["wall_s"] + call.wall_s, 3)
        return {"total_calls": len(calls), "by_model": by_model,
                "credentials_in_records": False}


def extract_json(text: str) -> dict[str, Any] | None:
    """Pull the first JSON object out of a model reply (fences tolerated)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return None
