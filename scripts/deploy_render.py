"""Create/update the QACP Render web service via the Render API.

    python scripts/deploy_render.py --owner tea-... --repo https://github.com/... \
        --name qacp-mcp --ollama-key 0123...abcdef --auth-token <random>

The API key is read from RENDER_API_KEY (never hard-coded). Writes
artifacts/render_deploy.json.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from pathlib import Path

import httpx

API = "https://api.render.com/v1"
ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--owner", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--name", default="qacp-mcp")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--plan", default="starter")
    ap.add_argument("--region", default="oregon")
    ap.add_argument("--public-base-url", default="https://qacp-mcp.onrender.com")
    ap.add_argument("--ollama-key", default="")
    ap.add_argument("--ollama-model", default="deepseek-v4.1-flash:cloud")
    ap.add_argument("--ollama-fallback-model", default="glm-5.3-flash:cloud")
    ap.add_argument("--ollama-base-url", default="https://ollama.com")
    ap.add_argument("--auth-token", default="")
    ap.add_argument("--eia-key", default="")
    ap.add_argument("--disk-gb", type=int, default=1)
    ap.add_argument("--no-wait", action="store_true")
    a = ap.parse_args()

    key = os.environ.get("RENDER_API_KEY", "")
    if not key:
        raise SystemExit("set RENDER_API_KEY")
    h = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    token = a.auth_token or secrets.token_hex(24)

    env_vars = [
        {"key": "PORT", "value": "8000"},
        {"key": "DATA_DIR", "value": "/var/data"},
        {"key": "PUBLIC_BASE_URL", "value": a.public_base_url},
        {"key": "OLLAMA_MODEL", "value": a.ollama_model},
        {"key": "OLLAMA_FALLBACK_MODEL", "value": a.ollama_fallback_model},
        {"key": "OLLAMA_BASE_URL", "value": a.ollama_base_url},
        {"key": "MCP_ALLOW_ANONYMOUS", "value": "true"},
        {"key": "PYTHON_VERSION", "value": "3.11.9"},
        {"key": "MCP_AUTH_TOKEN", "value": token},
    ]
    if a.ollama_key:
        env_vars.append({"key": "OLLAMA_API_KEY", "value": a.ollama_key})
    if a.eia_key:
        env_vars.append({"key": "EIA_API_KEY", "value": a.eia_key})

    body = {
        "type": "web_service",
        "name": a.name,
        "ownerId": a.owner,
        "repo": a.repo,
        "branch": a.branch,
        "autoDeploy": "yes",
        "serviceDetails": {
            "env": "docker",
            "plan": a.plan,
            "region": a.region,
            "healthCheckPath": "/healthz",
            "envSpecificDetails": {"dockerfilePath": "./Dockerfile",
                                   "dockerContext": ".", "dockerCommand": ""},
        },
        "envVars": env_vars,
    }
    with httpx.Client(timeout=90, headers=h) as c:
        r = c.post(API + "/services", json=body)
        print("create service:", r.status_code)
        if r.status_code >= 400:
            print(r.text[:1000])
            return 1
        svc = r.json().get("service", r.json())
        sid = svc["id"]
        url = svc.get("serviceDetails", {}).get("url") or ""
        print("service id:", sid, "url:", url)

        disk = c.post(API + "/disks", json={"name": f"{a.name}-data", "mountPath": "/var/data",
                                            "sizeGB": a.disk_gb, "serviceId": sid})
        print("disk:", disk.status_code, disk.text[:300])

        # wait for the initial deploy
        status, deploy = "created", {}
        if a.no_wait:
            d = c.get(API + "/services/" + sid + "/deploys", params={"limit": 1})
            items = d.json() if d.status_code == 200 else []
            deploy = items[0].get("deploy", {}) if items else {}
            status = deploy.get("status", "queued")
            print("not waiting; deploy status:", status)
        for _ in range(0 if a.no_wait else 120):
            time.sleep(15)
            d = c.get(API + "/services/" + sid + "/deploys", params={"limit": 1})
            items = d.json() if d.status_code == 200 else []
            deploy = items[0].get("deploy", {}) if items else {}
            status = deploy.get("status", "")
            print("deploy status:", status)
            if status in {"live", "build_failed", "canceled", "update_failed"}:
                break
        fresh = c.get(API + "/services/" + sid)
        svc_now = fresh.json().get("service", fresh.json()) if fresh.status_code == 200 else svc
        url = svc_now.get("serviceDetails", {}).get("url") or url

    out = {"service_id": sid, "url": url, "mcp_endpoint": url.rstrip("/") + "/mcp",
           "health": url.rstrip("/") + "/healthz", "deploy_status": status,
           "deploy": deploy, "plan": a.plan, "region": a.region,
           "disk_gb": a.disk_gb, "auth_token": token}
    (ROOT / "artifacts").mkdir(exist_ok=True)
    (ROOT / "artifacts" / "render_deploy.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "auth_token"}, indent=2))
    return 0 if status == "live" else 1


if __name__ == "__main__":
    raise SystemExit(main())
