# QACP delivery report

**Project:** Quantum Agentic Cybernetic Power
**Publisher:** OneNess Technologies
**Date:** 2026-12-01
**Repository:** https://github.com/crocrodil666/QACP-MCP (public, `main`, current head; `OneNessTORBlockchain` added as collaborator)
**Render workspace:** `tea-dc73d517lnhs73bk3jeg` (service `srv-dc75hhu8bjmc73f583rg`)
**Live service:** https://qacp-mcp.onrender.com (`/mcp`, `/healthz`)
**Marketplace:** https://quantumagenticcyberneticlab.onrender.com (plugin `plugin_qacp_power`, public discovery `disc_qacp_benchmark`)
**Local project folder:** `C:\Users\KATHY\.cline\data\workspaces\chat\qacp-mcp`

## 1. Delivery summary

The standalone Python MCP server, the installable QAC Lab plugin manifest, the
Docker image definition and the Render blueprint are complete and pushed. The
server exposes 62 tools (all 60 required plus `ask_hermes` and
`get_server_info`), authenticated-or-anonymous Streamable HTTP at `/mcp`, local
stdio, and `/healthz`. It uses Python 3.11, the official MCP Python SDK, Cirq
1.7.0 and DeepSeek Flash for Hermes, with all credentials read only from the
server environment.

**Verified working locally:** 60/60 required tools over HTTP, 12/12
protocol/auth/CORS/persistence/reproducibility tests, the official-SDK stdio
transport (62 tools), a 218 MB Docker image that answers `/healthz` and executes
tool calls, live public data from IESO, NASA POWER, NIST ASD, IAEA LiveChart,
IAEA PRIS, Sandia/OSTI, EIA bulk and NASA PCoE (168 measured B0005 cycles), and
the full Ontario + NASA POWER solar/storage demo with a reproducible seeded Cirq
benchmark.

**Deployed (2026-12-01):** the service is live on Render in workspace
`tea-dc73d517lnhs73bk3jeg` at `https://qacp-mcp.onrender.com`, built from
`crocrodil666/QACP-MCP` `main` (deploy `ca71500`) with a 1 GB disk at
`/var/data`. `/healthz` reports 62 tools. Verified against the live URL:
`tests/test_live_deploy.py` 6/6 and `tests/smoke_all_tools.py` 60/60. The plugin
is published in the QAC Lab marketplace (`plugin_qacp_power`, public, 1 install,
0.017 TOR payout attempted) and the first public discovery
`disc_qacp_benchmark` is on the lab Discovery Board, mirrored from the durable
record `disc_7d82aa389453` on this server. Both are seeded in the lab's own
`app.py`, so a lab restart re-creates them instead of dropping the listing.

The earlier blocker was resolved by moving the deployment to a workspace whose
billing is in good standing; the original workspace `tea-da93b7hf2nfc73e599sg`
still answers `402 {"message":"billing_suspended"}`.

## 2. Evidence (actual results)

| Check | Result |
|---|---|
| `python tests/smoke_all_tools.py` (all 60 required tools, real HTTP `/mcp`) | **60/60 PASS** |
| `python -m pytest tests/test_protocol.py -q` | **12 passed** (initialize, tools/list 62, call shape, unknown tool/method, 202 notifications, parse error 400, CORS, SSE, bearer auth 401/200, restart persistence, repeated-seed benchmark) |
| Stdio via official `mcp` client | server `qacp-mcp`, 62 tools, entanglement fidelity 0.99999997 |
| `docker build -t qacp-mcp:local .` | PASS, image 218 MB |
| Container `/healthz` + Cirq tool call | 200 OK, 62 tools, tool ok |
| IESO 2024 | 8,784 hourly rows, mean 15,986 MW, peak 23,852 MW |
| NASA POWER 2024-07-01..03 | 72 hourly rows, mean GHI 282.6 W/m2 |
| NIST ASD Fe I | lines and 8 evaluated levels returned |
| IAEA LiveChart U-238 | record retrieved |
| IAEA PRIS Canada | 89.0 TWh, 19 reactors, +/-2% (2023 published snapshot) |
| NASA PCoE B0005 | 168 measured discharge cycles from the 209,708,670-byte official archive |
| EIA bulk EBA.zip | ZIP magic OK, 707,618,047 bytes confirmed via range request |
| Seeded benchmark (seed 42, twice) | identical `input_hash 4b2d42d9b7c5c063`, identical arm MSEs |

### Demo (Ontario demand /100, NASA POWER July 1-7 2024, 600 MWp PV, 800 MWh / 200 MW battery, 168 h)

| Arm | Peak reduction | Net peak MW | Delivered MWh | Losses MWh | Grid-supplied MWh |
|---|---|---|---|---|---|
| solar only | 7.50% | 198.57 | 14,388.1 | 0.0 | 13,835.1 |
| fixed rule, fresh (RTE 0.92) | 7.54% | 198.49 | 18,998.6 | 410.1 | 9,224.7 |
| fixed rule, degraded (80% cap/power, RTE 0.80) | 7.54% | 198.49 | 18,007.7 | 919.4 | 10,215.6 |
| optimized peak-shaving, fresh | **50.34%** | **106.61** | 17,755.6 | 282.6 | 10,467.7 |
| optimized peak-shaving, degraded | **44.85%** | **118.40** | 16,770.8 | 573.0 | 11,452.5 |

Both results are recorded on the Discovery Board by `scripts/demo_e2e.py`; the
Cirq result is stored as `reproduced`.

### Cirq benchmark (simulator only, no advantage claimed)

- classical baseline MSE 0.16791, 0.00016 s
- classical agent fusion MSE 0.16674, 0.00025 s
- agent fusion + Cirq kernel MSE 0.46770, 0.315 s (encoding/decoding 0.315 s,
  depth 8, 3 qubits, 1024 shots, shot-sampling TVD 0.0288)

## 3. Deployment record (exact responses)

```
POST https://api.render.com/v1/services (owner tea-da93b7hf2nfc73e599sg)
    -> 402 {"message":"billing_suspended"}   (starter and free)
POST https://api.render.com/v1/services (owner tea-dc73d517lnhs73bk3jeg)
    -> 201  service srv-dc75hhu8bjmc73f583rg, url https://qacp-mcp.onrender.com
POST /v1/disks -> 201 1 GB at /var/data (dsk-dc75i6m8bmc73f5a5hg)
GET  /v1/services/<id>/deploys -> build_in_progress -> update_in_progress -> live
GET  https://qacp-mcp.onrender.com/healthz -> 200 {"tools":62,"deepseek":false,...}
```

**Defect found by the first deploy and fixed in `ca71500`:** the first live
`/healthz` reported `"tools": 0` and `tools/list` returned `[]`. Cause: the
`.gitignore` pattern `_*` (meant for local scratch files) also matched
`__init__.py`, so `app/__init__.py` and `app/tools/__init__.py` were never
committed. The container therefore imported `app` as a namespace package and
registered no tools. The pattern is now anchored to the repository root
(`/_*`), both package inits are tracked, and `tests/test_live_deploy.py`
asserts the deployed catalog is exactly 62 tools so this cannot regress
silently. The local tree was never affected because the files existed on disk.

## 4. Redeploy / republish runbook (executed once on 2026-12-01)

1. Deploy (the script creates the web service, a 1 GB disk at `/var/data`, the
   environment variables, and waits for `live`):

```powershell
cd C:\Users\KATHY\.cline\data\workspaces\chat\qacp-mcp
$env:RENDER_API_KEY='<render key>'
$env:DEEPSEEK_API_KEY='<deepseek key>'
python scripts/deploy_render.py --owner tea-dc73d517lnhs73bk3jeg `
  --repo https://github.com/crocrodil666/QACP-MCP.git --name qacp-mcp `
  --plan starter --region oregon --public-base-url https://qacp-mcp.onrender.com `
  --deepseek-key $env:DEEPSEEK_API_KEY --auth-token (New-Guid).Guid
```

The starter plan is $7/month; the 1 GB disk adds about $0.25/month. The current
deployment runs without `DEEPSEEK_API_KEY` (`"deepseek": false` in `/healthz`),
so `ask_hermes` returns the offline guidance path; set the key on the service and
redeploy to enable DeepSeek Flash.

2. Read the actual URL from the script output or from
   `https://api.render.com/v1/services`. If it differs from
   `https://qacp-mcp.onrender.com`, update `PUBLIC_BASE_URL` (PUT the complete
   env-var list), redeploy, and update `plugin/manifest.json` and the README.
3. Verify the live service (all three were run against the live URL):

```powershell
$env:QACP_LIVE_URL='https://qacp-mcp.onrender.com'
python -m pytest tests/test_live_deploy.py -q
python scripts/verify_live.py --url https://qacp-mcp.onrender.com
python tests/smoke_all_tools.py --url https://qacp-mcp.onrender.com/mcp
```

4. Publish and install the plugin (0.017 TOR per install is sent to the wallet
   `TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion`):

```powershell
$base='https://quantumagenticcyberneticlab.onrender.com'
$reg=Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' `
  -Body (@{username=('qacp'+(Get-Random));password='x';promo='ANON'}|ConvertTo-Json)
$H=@{'X-Session-Token'=$reg.token}
$p=Invoke-RestMethod "$base/api/plugins" -Method Post -ContentType 'application/json' -Headers $H -Body (@{
  name='Quantum Agentic Cybernetic Power (QACP)'
  description='62-tool OneNess Technologies MCP server: IESO/NASA/EIA energy data, grid and microgrid simulation, battery degradation, IAEA/NIST atomic reference data, Cirq simulations, a seeded 3-arm benchmark, Hermes agent and a durable Discovery Board. Streamable HTTP at https://qacp-mcp.onrender.com/mcp'
  url='https://qacp-mcp.onrender.com/mcp'
  logo=''
  tor_wallet='TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion'
  public=$true}|ConvertTo-Json)
Invoke-RestMethod "$base/api/plugins/$($p.plugin.id)/install" -Method Post -Headers $H
```

The lab keeps `PLUGINS`, `DISCOVERIES` and `SESSIONS` in process memory and its
runtime is `python` + `gunicorn app:app`, so a restart clears sessions and any
ad-hoc publish. QACP itself is seeded by the lab (`plugin_qacp_power` with its
`disc_qacp_benchmark` discovery), so the listing reappears on every boot. Rerun
the block above only when publishing a different service. Sessions live 5
minutes without a promo code, `7UP` grants 7 days and `ANON` grants unlimited
access.

5. Mirror a durable finding to the public Discovery Board
   (`POST /api/discoveries` with `visibility:"public"`, `attr_username`,
   `attr_email`, `attr_social`, `chart_data`) so the lab board and the server's
   own `record_discovery` record agree.

## 5. Files delivered

- `server.py`, `app/` (62 tools in `app/tools/`), `skills/` (8 versioned skills)
- `Dockerfile`, `requirements.txt`, `requirements.lock`, `.dockerignore`
- `render.yaml` (starter + 1 GB disk + env), `.env.example`
- `plugin/manifest.json`, `clients/` (Claude Desktop, VS Code, curl/PowerShell)
- `tests/smoke_all_tools.py`, `tests/test_protocol.py`,
  `tests/test_live_deploy.py`, `tests/test_provenance_redaction.py`
- `scripts/demo_e2e.py`, `scripts/verify_live.py`, `scripts/deploy_render.py`
- `README.md`, `SETUP-WINDOWS.md`, `SETUP-LINUX.md`, `DEPLOY-RENDER.md`,
  `docs/EVIDENCE.md`

## 6. Security handling

- No API key, PAT, Render key, DeepSeek key or wallet secret was committed. The
  repository is public and was scanned for `sk-...`, `rnd_...`, `gho_...`
  patterns before pushing.
- `DEEPSEEK_API_KEY` is sent only in the Authorization header from the server to
  the provider; it is never returned by a tool or logged.
- Because the manual file and chat transcript contain live keys, rotate the
  Render API key, GitHub PAT and DeepSeek key after this delivery. Re-enter them
  in Render's environment, not in git.
- `MCP_ALLOW_ANONYMOUS=true` is the default so the QAC chat-bridge (which sends
  no auth header) can install and call the public read-only tools. Set it to
  `false` and provide `MCP_AUTH_TOKEN` for a private deployment.
- The marketplace keeps plugins and discoveries in process memory and rebuilds
  them from `_seed()` in the lab's `app.py` on every start. QACP and its discovery
  are part of that seed (`plugin_qacp_power`, `disc_qacp_benchmark`), so they
  survive restarts; ad-hoc publishes and sessions do not. The service's own
  Discovery Board is durable (SQLite on the Render disk).

## 7. Live evidence (2026-12-01)

| Check | Result |
|---|---|
| Render deploy `ca71500` | `live`, service `srv-dc75hhu8bjmc73f583rg`, 1 GB disk at `/var/data` |
| `GET /healthz` | 200, 62 tools, skills 8, `"deepseek": false` (no key set yet) |
| `QACP_LIVE_URL=... pytest tests/test_live_deploy.py -q` | **6 passed** |
| `python tests/smoke_all_tools.py --url https://qacp-mcp.onrender.com/mcp` | **60/60 PASS** |
| `python scripts/verify_live.py --url https://qacp-mcp.onrender.com` | **PASS** in 13.4 s |
| Live IESO connector | 8,784 hourly rows, mean 15,986 MW, peak 23,852 MW |
| Live NASA POWER connector | 48 hourly rows, mean GHI 310.7 W/m2 |
| Plugin published | `plugin_qacp_power`, public, URL `https://qacp-mcp.onrender.com/mcp`, seeded in the lab repo |
| Plugin installed | `downloads: 1`, `paid: true`, 0.017 TOR to the collector wallet |
| Public discovery | `disc_qacp_benchmark` (lab, seeded), durable mirror `disc_7d82aa389453` (`reproduced`) |
| Lab bridge (`MCP_URL`) | the lab's bridge is still pointed at `qacb-mcp`; the QACP listing carries its own absolute URL. `/mcp` answers the lab's `ping`, `getHealth` and `askCaptain` names if the bridge is pointed here |
| GitHub collaborator | `OneNessTORBlockchain` on `crocrodil666/QACP-MCP` |

The public discovery is a negative result, reported as such: two identical seeded
runs (seed 20251201, 80 samples, 3 qubits, 512 shots) reproduce `input_hash`
`2193cccbd28370af` and identical arm scores, and the Cirq fusion arm loses to the
classical ridge baseline (test MSE 0.920 vs 0.409), so `advantage_claimed` is
false. The same record carries the PV-only microgrid measurement (peak 0.96 ->
0.47 MW, 51.04%; unmet energy -83.86%).


