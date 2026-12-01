# QACP delivery evidence

Date: 2026-12-01 (deployment day; local evidence gathered 2026-11-30)
Repository: https://github.com/crocrodil666/QACP-MCP (public, branch `main`)
Publisher: OneNess Technologies
Live service: https://qacp-mcp.onrender.com

## Status summary

| Item | Status |
|---|---|
| Source code, 62 tools, 8 skills | complete, committed |
| Local smoke of all 60 required tools | **60/60 PASS** |
| Protocol/auth/CORS/persistence/reproducibility tests | **12/12 PASS** |
| Python stdio transport (official MCP SDK client) | PASS, 62 tools |
| Docker image build | PASS (`qacp-mcp:local`, 218 MB) |
| Docker container `/healthz` + tool call | PASS (62 tools, 200 OK) |
| First end-to-end Ontario + NASA POWER demo | PASS (see numbers below) |
| Live public data connectors | PASS |
| GitHub push | PASS (commit `e07e813` plus follow-ups) |
| Render deployment | **LIVE**: `srv-dc75hhu8bjmc73f583rg` in workspace `tea-dc73d517lnhs73bk3jeg`, `https://qacp-mcp.onrender.com`, deploy `ca71500`, 1 GB disk at `/var/data` |
| QAC Lab marketplace publish | **LIVE**: plugin `plugin_qacp_power` public on `https://quantumagenticcyberneticlab.onrender.com` (seeded in the lab repo), 1 install, 0.017 TOR payout attempted |
| Live acceptance tests (`tests/test_live_deploy.py`) | **6/6 PASS** against the deployed URL |
| Live 60-tool smoke (`tests/smoke_all_tools.py --url`) | **60/60 PASS** against the deployed URL |
| Live `scripts/verify_live.py` | **PASS** in 13.4 s (live IESO 8,784 rows, live NASA POWER, SSE, persistence read-back) |
| First public discovery | `disc_qacp_benchmark` on the lab board (seeded), mirrored from durable `disc_7d82aa389453` |
| Lab bridge compatibility | `/mcp` resolves the lab's `ping`, `getHealth` and `askCaptain` names without changing the 62-tool catalog (verified locally and against the deployment); the lab's own `MCP_URL` is still `qacb-mcp` |

The original blocker was external to the code: the first Render workspace
(`tea-da93b7hf2nfc73e599sg`) reported its billing as suspended (`402` for every
plan) and all of its services showed `suspended: true`. Deploying from the
workspace whose billing is in good standing (`tea-dc73d517lnhs73bk3jeg`) removed
the blocker; the live results above come from that service.

One defect surfaced only because of the live deploy and is fixed: the first
`/healthz` reported `"tools": 0` and `tools/list` returned `[]`. `.gitignore`
used a bare `_*` pattern that also matched `__init__.py`, so
`app/__init__.py` and `app/tools/__init__.py` were never committed and the
container imported `app` as a namespace package with no tools. The pattern is
now anchored to the repository root (`/_*`), both package inits are tracked, and
`tests/test_live_deploy.py` fails if the deployed catalog is not exactly 62
tools.

## End-to-end demo results

`python scripts/demo_e2e.py` (Ontario IESO 2024 + NASA POWER, 2024-07-01..07,
168 overlapping hours; Ontario demand scaled /100; 600 MWp PV; 800 MWh /
200 MW battery):

| Arm | Peak reduction | Net peak (MW) | Delivered (MWh) | Losses (MWh) | Grid-supplied (MWh) | Curtailed (MWh) |
|---|---|---|---|---|---|---|
| solar only | 7.50% | 198.57 | 14,388.1 | 0.0 | 13,835.1 | 8,572.0 |
| fixed rule, fresh | 7.54% | 198.49 | 18,998.6 | 410.1 | 9,224.7 | 3,335.1 |
| fixed rule, degraded | 7.54% | 198.49 | 18,007.7 | 919.4 | 10,215.6 | 3,910.0 |
| optimized peak-shaving, fresh | **50.34%** | **106.61** | 17,755.6 | 282.6 | 10,467.7 | 5,162.0 |
| optimized peak-shaving, degraded | **44.85%** | **118.40** | 16,770.8 | 573.0 | 11,452.5 | — |

Degraded = 80% capacity, 80% power, RTE 0.80. The optimized arm trades some
direct solar use (more curtailment) for a much lower peak; degraded storage
loses ~5.5 percentage points of peak reduction. Both optimized arms end with an
explicit terminal SOC reserve. All PV/storage numbers are simulations over
measured IESO load and NASA POWER irradiance.

Seeded Cirq benchmark (`samples=120, qubits=3, shots=1024, seed=42`), run twice:
identical `input_hash 4b2d42d9b7c5c063` and identical arm MSEs.

- classical baseline: 0.16790901913383538, runtime 0.00016 s
- classical agent fusion: 0.1667388741662413, runtime 0.00025 s
- agent fusion + Cirq kernel: 0.46769655034287044, runtime 0.315 s
  (encoding/decoding 0.315 s, depth 8, 3 qubits, 1024 shots, shot TVD 0.0288)

No advantage is claimed; the simulator result is reported with its costs.

## Live connector checks

- IESO 2024: 8,784 hourly Ontario demand rows, mean 15,986 MW, peak 23,852 MW.
- NASA POWER 2024-07-01..03: 72 hourly rows, mean GHI 282.6 W/m2.
- NIST ASD Fe I: evaluated lines returned; Fe I levels (8) derived from the
  evaluated-lines export; H I levels also returned.
- IAEA LiveChart U-238: ground-state/decay record retrieved.
- IAEA PRIS Canada: 89.0 TWh, 19 reactors, +/-2% (2023 published snapshot;
  live page contacted, account-gated detail intentionally optional).
- Sandia ESS: 5 published cycling conditions + publication index/OSTI fallback.
- OSTI/ORNL: 5 wireless-power records (org-filter fallback recorded).
- EIA bulk: ZIP magic true, 707,618,047 bytes total, sampled range only.
- NASA PCoE B0005: 168 measured discharge cycles extracted from the official
  209,708,670-byte archive via HTTP range reads and nested MAT parsing.

## Commands used (reproducible)

```powershell
cd qacp-mcp
python tests/smoke_all_tools.py                 # 60/60 PASS
python -m pytest tests/test_protocol.py -q      # 12 passed
python scripts/demo_e2e.py                      # writes artifacts/demo_results.json
docker build -t qacp-mcp:local .
docker run --rm -p 8000:8000 -e DATA_DIR=/var/data qacp-mcp:local
python scripts/verify_live.py --url https://<service>.onrender.com
```

Stdio was verified with the official SDK client:
`ClientSession.initialize()` -> `qacp-mcp`, `list_tools()` -> 62,
`simulate_entanglement` -> fidelity 0.99999997.

## What remains once Render billing is restored

1. Deploy (one command; the script writes `artifacts/render_deploy.json`):

```powershell
$env:RENDER_API_KEY='rnd_...'
python scripts/deploy_render.py --owner tea-da93b7hf2nfc73e599sg `
  --repo https://github.com/crocrodil666/QACP-MCP.git --name qacp-mcp `
  --plan starter --region oregon `
  --public-base-url https://qacp-mcp.onrender.com `
  --deepseek-key $env:DEEPSEEK_API_KEY --auth-token (New-Guid).Guid
```

2. Confirm `/healthz` shows `tools: 62`, then run:

```powershell
python scripts/verify_live.py --url https://<actual-url>
python tests/smoke_all_tools.py --url https://<actual-url>/mcp
```

3. If Render assigned a different hostname, update `PUBLIC_BASE_URL` (PUT the
   full env-var list), redeploy, and update `plugin/manifest.json` and the
   README.

4. Publish and install the marketplace plugin (0.017 TOR installment):

```powershell
$base='https://qacc-chatbox.onrender.com'
$reg=Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' `
  -Body (@{username=('qacp'+(Get-Random));password='x';promo='ANON'}|ConvertTo-Json)
$H=@{'X-Session-Token'=$reg.token}
$p=Invoke-RestMethod "$base/api/plugins" -Method Post -ContentType 'application/json' -Headers $H -Body (@{
  name='Quantum Agentic Cybernetic Power'
  description='An energy research lab powered by Hermes, DeepSeek Flash, and Cirq...'
  url='https://<actual-url>/mcp'
  logo=''
  tor_wallet='TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion'
  public=$true}|ConvertTo-Json)
Invoke-RestMethod "$base/api/plugins/$($p.plugin.id)/install" -Method Post -Headers $H
```

The QAC Lab MCP that the lab used to bridge (`qacc-mcp`, and later `qacb-mcp`)
is independent of this listing: the marketplace stores only the `/mcp` URL, so
the plugin works whether or not the lab's own bridge service is up. The lab is
live now and the publish/install calls above returned `201` and `200`.

## Known limitations

- `submit_run` jobs are process-local; a restart marks them failed rather than
  silently resuming. Discovery Board, skills and source snapshots persist.
- PRIS values are a documented 2023 published snapshot (detail portal is
  account-gated); the live page is still contacted and its status recorded.
- Sandia cycle-life numbers are a curated summary of published reports.
- The NASA import downloads the requested cell only, via range reads; the first
  call takes ~13 s, then the snapshot is cached on the disk.
- `MCP_ALLOW_ANONYMOUS=true` is the default so the QAC chat-bridge can install
  and call the public read-only tools. Set it to `false` and provide
  `MCP_AUTH_TOKEN` for a private deployment.

## Live deployment evidence (2026-12-01)

**Service:** https://qacp-mcp.onrender.com

| Item | Observed |
|---|---|
| Render service | `srv-dc75hhu8bjmc73f583rg`, workspace `tea-dc73d517lnhs73bk3jeg`, plan starter (0.5c-512mb), region oregon, autoDeploy on commit, health check `/healthz` |
| Disk | `dsk-dc75i6m8bmc73f5a5hg`, 1 GB at `/var/data` (`db_path` `/var/data/qacp.sqlite3`) |
| Build | commit `ca71500`: `build_in_progress` -> `update_in_progress` -> `live` |
| `/healthz` | 200, `{"ok":true,"service":"qacp-mcp","tools":62,"deepseek":false,"storage":{...skills:8}}` |
| `tools/list` | 62 unique tool names |
| `tests/test_live_deploy.py` (`QACP_LIVE_URL`) | **6 passed** |
| `tests/smoke_all_tools.py --url .../mcp` | **RESULT: 60/60 PASS** |
| `scripts/verify_live.py --url ...` | **RESULT: PASS**, 13.4 s; live IESO 8,784 rows (mean 15,986 MW, peak 23,852 MW); live NASA POWER 48 rows (mean GHI 310.7 W/m2); SSE 200; persistence read-back `true` |

**Public discovery:** `disc_qacp_benchmark` on the lab board (seeded in the lab
repository, so it survives restarts), mirrored from the durable record
`disc_7d82aa389453` (`status: reproduced`) on the service:

- `run_matched_benchmark` run twice with `samples=80, qubits=3, shots=512,
  seed=20251201` returned the same `input_hash 2193cccbd28370af` and identical
  arm scores; only `runtime_s` and `encoding_decoding_s` differ.
- Arms (test MSE): `classical_baseline` 0.409494, `classical_agent_fusion`
  0.473792, `agent_fusion_cirq` 0.920016; `best_arm` classical_baseline,
  `advantage_claimed` false.
- PV-only microgrid dispatch on the same 24-hour profile: peak 0.96 -> 0.47 MW
  (51.04% reduction), unmet energy down 83.86%.

**Marketplace:** the lab seeds QACP from its own `app.py` (`plugin_qacp_power`,
public, URL `https://qacp-mcp.onrender.com/mcp`); a separate live publish returned
201 and a live install returned 200 with `downloads: 1`, `paid: true` (0.017 TOR
to `TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion`). `GET /api/plugins` lists
`plugin_qacb_official` (biotech) and `plugin_qacp_power`; `GET /api/discoveries/all`
lists `disc_qacp_benchmark` (public) and the seeded `disc_seed_01`. The lab's own
`MCP_URL` is `https://qacb-mcp.onrender.com` (biotech), so its "Ping MCP" and "Run
getHealth" probes answer from that service; pointing `MCP_URL` at
`https://qacp-mcp.onrender.com` works too, because `/mcp` accepts the same
`ping`, `getHealth` and `askCaptain` names through the compatibility aliases in
`app/http_server.py` (verified locally and against the deployment).

**Repository access:** `OneNessTORBlockchain` is listed as a collaborator on
`crocrodil666/QACP-MCP`. A repository with the same name cannot be created
inside a personal account by another user's token, so the collaborator route is
the correct one.

