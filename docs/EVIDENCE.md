# QACP delivery evidence

Date: 2026-11-30 (workspace date)
Repository: https://github.com/crocrodil666/QACP-MCP (public, branch `main`)
Publisher: OneNess Technologies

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
| Render deployment | **BLOCKED: `billing_suspended` (HTTP 402)** for every plan, including free |
| QAC Lab marketplace publish | **BLOCKED**: `qacc-mcp` returns 503 Service Suspended; chatbox behind a Cloudflare challenge; no live endpoint exists to publish |

The blocker is external to the code: Render reports the workspace's billing as
suspended, and all existing services in the workspace show `suspended: true`.
No service can be created or resumed until the payment method is fixed in the
Render dashboard. The QAC Lab MCP and chatbox are also suspended/challenged, so
a marketplace listing cannot be registered right now.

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

The QAC Lab MCP must be resumed first (it returned 503 Service Suspended), and
the chatbox must be reachable past its Cloudflare challenge.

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

