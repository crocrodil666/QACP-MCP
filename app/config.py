"""Runtime configuration for the QACP MCP server.

All secrets stay server-side and are read from the environment. Nothing in this
module is ever serialised into a tool response.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional .env support for local development
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - python-dotenv is optional
    pass

SERVER_NAME = "qacp-mcp"
SERVER_TITLE = "Quantum Agentic Cybernetic Power"
SERVER_VERSION = "1.0.0"
PUBLISHER = "OneNess Technologies"
SLUG = "quantum-agentic-cybernetic-power"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL = PROTOCOL_VERSIONS[0]

USER_AGENT = "QACP-MCP/1.0 (+https://github.com/crocrodil666/QACP-MCP; OneNess Technologies)"


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _ollama_root() -> str:
    """Ollama Cloud endpoint root, whichever shape ``OLLAMA_BASE_URL`` was given.

    Accepts ``https://ollama.com``, ``https://ollama.com/v1`` or
    ``https://ollama.com/api``; the root is what both the OpenAI-compatible chat
    path and the campaign ``/api/chat`` path build on.
    """
    raw = (os.environ.get("OLLAMA_BASE_URL") or "https://ollama.com").strip().rstrip("/")
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    for suffix in ("/v1/chat/completions", "/api/chat", "/chat/completions", "/v1", "/api"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return raw.rstrip("/") or "https://ollama.com"


@dataclass(frozen=True)
class Settings:
    port: int = int(os.environ.get("PORT", "8000"))
    data_dir: Path = Path(os.environ.get("DATA_DIR", "./data")).resolve()
    public_base_url: str = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    mcp_auth_token: str = os.environ.get("MCP_AUTH_TOKEN", "").strip()
    allow_anonymous: bool = _bool("MCP_ALLOW_ANONYMOUS", True)
    ollama_api_key: str = os.environ.get("OLLAMA_API_KEY", "").strip()
    ollama_model: str = os.environ.get("OLLAMA_MODEL", "deepseek-v4.1-flash:cloud").strip()
    ollama_fallback_model: str = os.environ.get(
        "OLLAMA_FALLBACK_MODEL", "glm-5.3-flash:cloud").strip()
    ollama_base_url: str = _ollama_root()
    eia_api_key: str = os.environ.get("EIA_API_KEY", "").strip()
    pris_user: str = os.environ.get("PRIS_USER", "").strip()
    pris_password: str = os.environ.get("PRIS_PASSWORD", "").strip()
    http_timeout: float = float(os.environ.get("HTTP_TIMEOUT", "45"))
    cache_ttl_seconds: int = int(os.environ.get("CACHE_TTL_SECONDS", str(7 * 24 * 3600)))
    max_download_bytes: int = int(os.environ.get("MAX_DOWNLOAD_BYTES", str(8 * 1024 * 1024)))
    run_workers: int = int(os.environ.get("RUN_WORKERS", "2"))
    request_token_budget: int = int(os.environ.get("HERMES_MAX_TOKENS", "700"))

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "qacp.sqlite3"

    @property
    def mcp_endpoint(self) -> str:
        return f"{self.public_base_url}/mcp"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)


SETTINGS = Settings()

# Model identifiers are discoverable but never the credentials.
MODEL_INFO = {
    "provider": "Ollama Cloud",
    "model": SETTINGS.ollama_model,
    "fallback": SETTINGS.ollama_fallback_model,
    "role": "Hermes planner / skill author",
    "configured": bool(SETTINGS.ollama_api_key),
}

DATA_LICENSES = {
    "ieso": "IESO public data - reproduced with attribution (https://www.ieso.ca)",
    "nasa_power": "NASA POWER - public domain (NASA Langley)",
    "eia": "U.S. EIA public data - public domain",
    "nist_asd": "NIST ASD - public reference data (https://physics.nist.gov/asd)",
    "iaea_livechart": "IAEA Nuclear Data Services - public reference data",
    "iaea_pris": "IAEA PRIS - public statistics, attribution required",
    "osti": "OSTI/ORNL - public DOE technical reports",
    "sandia": "Sandia ESS - public DOE technical publications",
    "nasa_battery": "NASA PCoE Battery Data Set - public domain",
}
