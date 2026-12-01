# Deploying QACP to Render

The repository ships a Dockerfile and a starter-plan Render blueprint.

## Option A - Blueprint (dashboard)

1. Push this repository to GitHub.
2. Render -> **New** -> **Blueprint** -> select the repo (`render.yaml`).
3. Set `DEEPSEEK_API_KEY` (and optionally `EIA_API_KEY`, `MCP_AUTH_TOKEN`) when
   prompted; the rest are defined in `render.yaml`.
4. Deploy. The disk `qacp-data` mounts at `/var/data`; `DATA_DIR=/var/data`.
5. Open `https://<service>.onrender.com/healthz` and confirm
   `{"ok": true, "tools": 62, ...}`.

## Option B - API (used for this delivery)

`scripts/deploy_render.py` creates the Docker web service, attaches a 1 GB
disk, sets environment variables and waits for the deploy.

```powershell
$env:RENDER_API_KEY='rnd_...'
python scripts/deploy_render.py `
  --owner tea-da93b7hf2nfc73e599sg `
  --repo https://github.com/crocrodil666/QACP-MCP.git `
  --name qacp-mcp --plan starter --region oregon `
  --public-base-url https://qacp-mcp.onrender.com `
  --deepseek-key $env:DEEPSEEK_API_KEY `
  --auth-token (New-Guid).Guid
```

It writes `artifacts/render_deploy.json` with the service id, URL and deploy
status. If Render assigns a different hostname (name already taken), use the
returned `serviceDetails.url`.

## After the first deploy

1. Read the actual URL from Render.
2. Update `PUBLIC_BASE_URL` (PUT `/v1/services/{id}/env-vars` replaces **all**
   vars, so send the complete list) and redeploy.
3. Update `render.yaml`, `.env.example` and `plugin/manifest.json` with the
   final URL.
4. Verify:

```powershell
python scripts/verify_live.py --url https://<service>.onrender.com
python tests/smoke_all_tools.py --url https://<service>.onrender.com/mcp
```

5. Publish the plugin in the QAC Lab marketplace (`POST /api/plugins`) and
   install it once to confirm the 0.017 TOR installment step.

## Operational notes

- The container runs as a non-root user and listens on `0.0.0.0:$PORT`.
- `/healthz` is the Render health check; it reports tool count, model
  configuration and SQLite storage stats.
- The service is stateless except for `DATA_DIR`; the attached disk keeps the
  Discovery Board, run metadata and cached source snapshots across restarts.
- Render starter instances sleep/idle-depending on plan; first request after a
  cold start may take longer while Cirq imports.
- Never put secrets in `render.yaml`, the Dockerfile, git, or the plugin
  manifest. Set them in Render's environment (or with the API).
