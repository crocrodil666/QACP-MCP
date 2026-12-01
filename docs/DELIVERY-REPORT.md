# QACP delivery report

**Project:** Quantum Agentic Cybernetic Power
**Publisher:** OneNess Technologies
**Date:** 2026-11-30
**Repository:** https://github.com/crocrodil666/QACP-MCP (public, `main`, current head)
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

**Blocked:** the Render deployment and the marketplace listing. Render returns
`HTTP 402 {"message":"billing_suspended"}` for every plan (starter and free), and
every existing service in workspace `tea-da93b7hf2nfc73e599sg` shows
`suspended: true`. Separately, the QAC Lab MCP at
`https://qacc-mcp.onrender.com/health` returns 503 "Service Suspended" and the
chatbox is behind a Cloudflare challenge, so there is nowhere to publish or
install the plugin yet. These are external account/platform states, not code
defects.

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

## 3. Why deployment is blocked (exact responses)

```
POST https://api.render.com/v1/services -> 402 {"message":"billing_suspended"}
POST with plan=free                    -> 402 {"message":"billing_suspended"}
GET  /v1/services                      -> every service has "suspended": true
GET  https://qacc-mcp.onrender.com/health        -> 503 Service Suspended
GET  https://qacc-chatbox.onrender.com/api/subscription -> Cloudflare challenge (429)
```

No service id or URL was created, so `PUBLIC_BASE_URL` cannot be finalized and
the marketplace listing cannot point at a live endpoint.

## 4. Finish steps once billing is restored

1. Fix the Render payment method (Dashboard -> Billing), then confirm the
   workspace is no longer suspended.
2. Deploy (the script creates the web service, a 1 GB disk at `/var/data`, the
   environment variables, and waits for `live`):

```powershell
cd C:\Users\KATHY\.cline\data\workspaces\chat\qacp-mcp
$env:RENDER_API_KEY='<render key>'
$env:DEEPSEEK_API_KEY='<deepseek key>'
python scripts/deploy_render.py --owner tea-da93b7hf2nfc73e599sg `
  --repo https://github.com/crocrodil666/QACP-MCP.git --name qacp-mcp `
  --plan starter --region oregon --public-base-url https://qacp-mcp.onrender.com `
  --deepseek-key $env:DEEPSEEK_API_KEY --auth-token (New-Guid).Guid
```

The starter plan is $7/month; the 1 GB disk adds about $0.25/month.

3. Read the actual URL from the script output or from
   `https://api.render.com/v1/services`. If it differs from
   `https://qacp-mcp.onrender.com`, update `PUBLIC_BASE_URL` (PUT the complete
   env-var list), redeploy, and update `plugin/manifest.json` and the README.
4. Verify the live service:

```powershell
python scripts/verify_live.py --url https://<actual-url>
python tests/smoke_all_tools.py --url https://<actual-url>/mcp
```

5. Publish and install the plugin (0.017 TOR installment collector wallet
   `TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion`):

```powershell
$base='https://qacc-chatbox.onrender.com'
$reg=Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' `
  -Body (@{username=('qacp'+(Get-Random));password='x';promo='ANON'}|ConvertTo-Json)
$H=@{'X-Session-Token'=$reg.token}
$p=Invoke-RestMethod "$base/api/plugins" -Method Post -ContentType 'application/json' -Headers $H -Body (@{
  name='Quantum Agentic Cybernetic Power'
  description='An energy research lab powered by Hermes, DeepSeek Flash, and Cirq. Explore electricity grids, batteries, solar, wireless power, and atomic and nuclear energy evidence. Run reproducible experiments and track findings on a Discovery Board.'
  url='https://<actual-url>/mcp'
  logo=''
  tor_wallet='TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion'
  public=$true}|ConvertTo-Json)
Invoke-RestMethod "$base/api/plugins/$($p.plugin.id)/install" -Method Post -Headers $H
```

The QAC MCP must be resumed before this works.

## 5. Files delivered

- `server.py`, `app/` (62 tools in `app/tools/`), `skills/` (8 versioned skills)
- `Dockerfile`, `requirements.txt`, `requirements.lock`, `.dockerignore`
- `render.yaml` (starter + 1 GB disk + env), `.env.example`
- `plugin/manifest.json`, `clients/` (Claude Desktop, VS Code, curl/PowerShell)
- `tests/smoke_all_tools.py`, `tests/test_protocol.py`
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

