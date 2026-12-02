# Quantum Agentic Cybernetic Power (QACP)

> **Deployment status (2026-12-01): LIVE.** The service is running on Render at
> `https://qacp-mcp.onrender.com` (workspace `tea-dc73d517lnhs73bk3jeg`, starter
> plan, 1 GB disk mounted at `/var/data`, auto-deploy from `main`). `/healthz`
> reports 62 tools; the live acceptance suite `tests/test_live_deploy.py` passes
> 6/6 and the 60-tool HTTP smoke passes 60/60 against the deployed URL. The
> plugin is published in the QAC Lab marketplace at
> `https://quantumagenticcyberneticlab.onrender.com` as
> `Quantum Agentic Cybernetic Power (QACP)` (`plugin_qacp_power`, seeded from the
> lab repository so it survives restarts) and the first public discovery
> (`disc_qacp_benchmark`) is on the lab Discovery Board. The plugin entry carries
> this service's absolute `/mcp` URL, and `/mcp` also answers the lab's legacy
> bridge names (`ping`, `getHealth`, `askCaptain`) alongside the 62-tool catalog,
> so a lab bridge pointed at this deployment works without a translation layer.
> See `docs/DELIVERY-REPORT.md` and `docs/EVIDENCE.md`.

**Publisher:** OneNess Technologies
**Slug:** `quantum-agentic-cybernetic-power`
**MCP endpoint:** `https://qacp-mcp.onrender.com/mcp`
**Health:** `https://qacp-mcp.onrender.com/healthz`
**Runtime:** Python 3.11, official MCP Python SDK, Cirq, FastAPI, SQLite on a Render disk

An energy research lab exposed as a standalone MCP server and an installable
QAC Lab marketplace plugin. It imports real public data, runs reproducible
simulations, and records findings with provenance on a durable Discovery Board.
Hermes (Ollama Cloud: primary `deepseek-v4.1-flash:cloud`, fallback `glm-5.3-flash:cloud`) plans, drafts skills and proposes follow-ups; it never
invents measurements.

---

## 1. What is in the box

| Area | Implementation |
|---|---|
| Transport | Streamable HTTP `POST /mcp` (stateless JSON-RPC 2.0) + `GET /mcp` SSE heartbeat, plus local stdio via the official SDK. The QAC Lab bridge names `ping`, `getHealth` and `askCaptain` are accepted as aliases for `ping`, `get_server_info` and `ask_hermes`, so the lab's own probes keep working against this deployment |
| Tools | 60 required tools + `ask_hermes` + `get_server_info` = **62** |
| Data | IESO, NASA POWER, NASA PCoE battery archives, Sandia ESS, IAEA LiveChart/PRIS, NIST ASD, OSTI/ORNL, EIA (optional key) |
| Models | PV (NOCT/PR), wind power curve, greedy dispatch, two LP dispatches (unmet-min and peak-shaving), battery fade fits, wireless circuit models, decay/energy-balance audits |
| Quantum | Cirq superposition, GHZ entanglement, teleportation with output-state fidelity, matched 3-arm benchmark |
| Agents | Typed agent states, versioned transforms, fusion with dispersion, bounded mutation, worker spawn/reproduction |
| Skills | 8 bundled versioned skills; Hermes drafts new ones; isolated validation; approval-gated install; rollback |
| Durability | SQLite at `DATA_DIR` (WAL) for discoveries, runs, skills, source snapshots |
| Outputs | Text summary + structured `chart` (labels, units, values, uncertainty) + provenance + warnings |

### Response shape

```json
{
  "ok": true,
  "tool": "fetch_ieso_demand",
  "summary": "IESO 2024: 8784 hourly Ontario demand records ...",
  "data": {"timestamps": ["..."], "ontario_demand_mw": [17091, 16658]},
  "chart": {
    "type": "line", "title": "Ontario hourly demand, daily mean (2024)",
    "labels": ["2024-01-01"],
    "series": [{"name": "Ontario demand", "unit": "MW", "values": [15986.1], "uncertainty": null}]
  },
  "provenance": [{"source_id": "src_ieso_...", "license": "...", "checksum_sha256": "...",
                  "timezone": "America/Toronto", "nature": "measured", "cached": false}],
  "warnings": [], "metrics": {"bytes": 225205}
}
```

`tools/call` returns this object both as `content[0].text` (JSON string) and as
`structuredContent`, matching the QAC Lab bridge contract.

---

## 2. Tool inventory (all 60 required + 2 extras)

**Data (10):** `fetch_ieso_demand`, `fetch_eia_bulk`, `query_eia_api`,
`query_nasa_power`, `import_sandia_dataset`, `import_nasa_battery_dataset`,
`lookup_iaea_isotope`, `import_pris_statistics`, `lookup_nist_spectrum`,
`get_data_provenance`

**Grid & renewables (10):** `normalize_timeseries`, `align_load_and_weather`,
`forecast_demand`, `simulate_pv_output`, `estimate_wind_output`,
`simulate_microgrid`, `optimize_storage_dispatch`, `compare_generation_mix`,
`estimate_peak_reduction`, `score_supply_reliability`

**Batteries (10):** `summarize_test_cycles`, `estimate_capacity_fade`,
`fit_degradation_model`, `validate_on_heldout_cells`,
`estimate_roundtrip_efficiency`, `estimate_cycle_life`,
`compare_battery_chemistries`, `evaluate_second_life`,
`rank_battery_candidates`, `report_battery_uncertainty`

**Atomic, nuclear & wireless (10):** `compare_civilian_nuclear_statistics`,
`review_nuclear_battery_evidence`, `simulate_decay_curve`,
`analyze_atomic_transitions`, `review_wireless_evidence`,
`simulate_inductive_coupling`, `simulate_resonant_transfer`,
`estimate_wireless_losses`, `audit_energy_balance`,
`evaluate_speculative_hypothesis`

**Agents & quantum (10):** `encode_agent_state`, `transform_agent_state`,
`fuse_agent_states`, `mutate_candidate`, `spawn_worker`, `reproduce_worker`,
`simulate_superposition`, `simulate_entanglement`, `simulate_teleportation`,
`run_matched_benchmark`

**Runs, skills & Discovery Board (10):** `submit_run`, `get_run_status`,
`cancel_run`, `get_run_results`, `draft_skill`, `validate_skill`,
`install_approved_skill`, `rollback_skill`, `record_discovery`,
`search_discoveries`

**Extras:** `ask_hermes`, `get_server_info`

---

## 3. Data connectors and what was verified

All default workflows are keyless. Each import records URL, retrieval time,
license, SHA-256, timezone, units, and measured/modeled/forecast nature. When a
source is unreachable the last good snapshot is served and flagged
`cached: true`.

| Source | Working access path | Verified |
|---|---|---|
| Ontario IESO | `reports-public.ieso.ca/public/Demand/PUB_Demand_<year>.csv` | 8,784 hourly rows for 2024, mean 15,986 MW, peak 23,852 MW |
| NASA POWER | `power.larc.nasa.gov/api/temporal/hourly/point` | 72 hourly records, mean GHI 282.6 W/m2 for 2024-07-01..03 |
| NASA PCoE battery | official S3 ZIP, central directory read via HTTP Range, nested `.mat` extraction | B0005: 168 real discharge cycles (1.8565 Ah first cycle) |
| Sandia ESS | `sandia.gov/ess/publications/` + OSTI fallback + curated published cycling table | 5 published cycling conditions with citations |
| IAEA LiveChart | `nds.iaea.org/relnsd/v1/data` | U-238 ground-state/decay record retrieved |
| IAEA PRIS | public country page + documented 2023 snapshot; account detail optional | Canada 89.0 TWh, 19 reactors (+/-2%) |
| NIST ASD | documented `lines1.pl` TSV export; levels derived from evaluated lines | Fe I and H I lines/levels with cm-1 and nm |
| OSTI / ORNL | `osti.gov/api/v1/records` | ORNL wireless-power records (fallback without org filter is recorded) |
| U.S. EIA | bulk `EBA.zip` byte-range probe; optional free `EIA_API_KEY` for v2 | ZIP magic OK, 707,618,047-byte archive confirmed |

`fetch_eia_bulk` samples only a byte range: the archive is ~675 MB and is not
kept in the container. `query_eia_api` reports `configured: false` when no key
is present instead of failing.

---

## 4. Research pipelines

1. **Grids & renewables** - align IESO demand with NASA POWER irradiance,
   simulate PV/wind, run greedy or LP storage dispatch, score peak reduction,
   losses, curtailment and reliability. Thermal/hydro/geothermal/waste-heat
   scenarios enter through the shared energy-balance tools. Grid access is
   read-only; all dispatch is simulated.
2. **Batteries** - cycle summaries, linear/sqrt/exponential fade fits, held-out
   validation, bootstrap uncertainty, cycle-life and second-life estimates,
   chemistry comparison, and candidate ranking with explicit goals plus a Pareto
   front (no single unexplained score).
3. **Nuclear & atomic** - published PRIS generation comparison, published RTG /
   betavoltaic evidence, inert decay curves, NIST-derived transitions.
4. **Wireless power** - published inductive/resonant/radiative evidence,
   equivalent-circuit coupling, resonant efficiency, Friis link budgets, and an
   energy-balance audit with a stated measurement boundary.
5. **Speculative energy** - every claim must state reservoir, conversion
   mechanism, system boundary and a measurable prediction. Apparent net
   generation is rejected when uncounted inputs, stored energy or meter error
   can explain it.

---

## 5. Agents, fusion and the Cirq benchmark

Agent state is a typed payload (`particle`, `atomic_transition`,
`battery_cell`, `grid_component`, `energy_hypothesis`) carried directly into
versioned transforms (`age_cycles`, `scale_power`, `shift_transition`, `decay`,
`relabel`) and fusion operators (`weighted_mean`, `max`, `min`, `consensus`).
Mutation varies computational candidates only inside declared bounds. Workers
spawn from versioned manifests with parent-run IDs, fixed seeds and resource
limits, and can be reproduced from the stored manifest hash.

`run_matched_benchmark` compares three arms on the same data and split:

- classical ridge baseline
- classical agent fusion (three bootstrap ridge members averaged)
- agent fusion with a Cirq statevector kernel (encoding + decoding included)

It records test MSE, runtime, encoding/decoding time, circuit depth, qubit
count, shots and a shot-sampling TVD diagnostic. **No quantum advantage is
claimed**; simulator results are labelled as simulations.

---

## 6. Hermes skills and the Discovery Board

Eight bundled skills (v1.0.0) each ship a manifest, code, tests and example:
`grid-analysis`, `electrochemistry`, `renewable-generation`, `thermodynamics`,
`spectroscopy`, `civilian-nuclear-evidence`, `wireless-power`,
`cirq-experiments`.

`draft_skill` asks Hermes for code + manifest + tests + example and writes a
draft. `validate_skill` runs the tests in a clean temp directory with a scrubbed
environment (no production secrets) and a 20 s limit. `install_approved_skill`
copies a validated version into the registry and records the previous version;
`rollback_skill` restores it.

Discovery entries store hypothesis, source IDs, model versions, seed, measured
and simulated outcomes, uncertainty, failed experiments, reproduction steps and
tags (`proposed` / `observed` / `reproduced`). `search_discoveries` can ask
Hermes for follow-ups and surfaces conflicting evidence. The database lives on
the Render disk, so entries survive restarts.

---

## 7. Configuration

| Variable | Required | Meaning |
|---|---|---|
| `PUBLIC_BASE_URL` | yes (deployed) | public origin, e.g. `https://qacp-mcp.onrender.com` |
| `PORT` | Render sets it | bind port; the server listens on `0.0.0.0` |
| `DATA_DIR` | recommended | durable SQLite + snapshot directory (`/var/data` on Render) |
| `OLLAMA_API_KEY` | for live Hermes | kept server-side |
| `OLLAMA_MODEL` | no | defaults to `deepseek-v4.1-flash:cloud` |
| `OLLAMA_FALLBACK_MODEL` | no | defaults to `glm-5.3-flash:cloud` |
| `OLLAMA_BASE_URL` | no | defaults to `https://ollama.com` |
| `MCP_AUTH_TOKEN` | no | enables bearer authentication |
| `MCP_ALLOW_ANONYMOUS` | no | default `true` so the QAC chat-bridge can install the plugin |
| `EIA_API_KEY` | no | optional EIA v2 adapter |
| `PRIS_USER` / `PRIS_PASSWORD` | no | optional account-gated PRIS access |

Secrets are never returned by a tool, logged, or committed. `.env.example` has
placeholders only.


---

## 8. Run locally

See `SETUP-WINDOWS.md` and `SETUP-LINUX.md`. Short version:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate ; Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
python server.py            # HTTP on :8000
python server.py --stdio    # local MCP stdio transport
```

Smoke all 60 tools over HTTP:

```bash
python tests/smoke_all_tools.py
```

Protocol/auth/persistence/reproducibility tests:

```bash
python -m pytest tests/test_protocol.py -q
```

Live acceptance tests against the deployed service (skipped unless the URL is
set; they assert the manifest and the deployment agree, including the full
62-tool catalog):

```bash
# Windows
$env:QACP_LIVE_URL='https://qacp-mcp.onrender.com'
python -m pytest tests/test_live_deploy.py -q
# Linux/macOS
QACP_LIVE_URL=https://qacp-mcp.onrender.com python -m pytest tests/test_live_deploy.py -q
```

First end-to-end demo (Ontario + NASA POWER, fresh vs degraded storage, seeded
Cirq benchmark, two Discovery entries):

```bash
python scripts/demo_e2e.py
```

---

## 9. Deploy with Docker / Render

```bash
docker build -t qacp-mcp .
docker run --rm -p 8000:8000 -e PUBLIC_BASE_URL=http://localhost:8000 \
  -e DATA_DIR=/var/data -v qacp-data:/var/data qacp-mcp
```

Render: create a Docker web service from this repository with the settings in
`render.yaml` (starter plan, 1 GB disk at `/var/data`, `/healthz` health check).
`DEPLOY-RENDER.md` documents the API-driven path, including updating
`PUBLIC_BASE_URL` after the first deploy.

---

## 10. Publish to the QAC Lab marketplace

A plugin is a published pointer to the MCP endpoint plus metadata and a payout
wallet. After deployment:

```powershell
$base='https://quantumagenticcyberneticlab.onrender.com'
$reg=Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' `
  -Body (@{username=('qacp'+(Get-Random));password='x';promo='ANON'}|ConvertTo-Json)
$H=@{'X-Session-Token'=$reg.token}
$body=@{
  name='Quantum Agentic Cybernetic Power (QACP)'
  description='An energy research lab powered by Hermes, an Ollama Cloud reasoning core, and Cirq...'
  url='https://qacp-mcp.onrender.com/mcp'
  logo=''
  tor_wallet='TOR1os3f7vcw4n3clhd2twdf6rbffvsjxofuonion'
  public=$true
}|ConvertTo-Json
$p=Invoke-RestMethod "$base/api/plugins" -Method Post -ContentType 'application/json' -Headers $H -Body $body
$p.plugin.id
```

`plugin/manifest.json` mirrors the marketplace fields plus capabilities and data
sources.

---

## 11. Honesty and limits

- Values are labelled `measured`, `modeled`, `forecast`, `simulated`,
  `published`, `reference` or `curated`. Simulations are never presented as
  hardware results.
- PRIS values are a documented 2023 published snapshot because the detail
  portal is account-gated; the live page is still contacted and its status is
  recorded.
- The Sandia cycling table is a curated summary of published reports, not a raw
  lab trace; it is marked `curated`.
- NASA extraction reads the official archive with HTTP range requests; it is
  real measured data, but only the requested cell is imported.
- The matched Cirq benchmark is a small simulator study. Differences are
  reported only for the tested conditions, with encoding cost included, and no
  advantage is claimed.
- Free/paid Render instances can restart; SQLite and source snapshots live on
  the attached disk, but in-flight `submit_run` jobs are process-local and are
  marked failed rather than silently resumed after a restart.
- The verified research campaign (`app/campaign/`, `docs/CAMPAIGN.md`) reports
  counts separately: rounds attempted, completed and **independently verified**.
  Only a separate verifier process can mark a round verified, and the honest
  count of breakthrough-level discoveries in the current campaign is **zero**.

---

## 12. Repository layout

```
server.py                 entrypoint (HTTP or --stdio)
app/                      config, registry, storage, provenance, connectors,
                          physics models, cirq, hermes, skills, runs, transports
app/tools/                the 62 MCP tools in six modules
skills/                   8 versioned bundled skills (manifest/code/tests/example)
tests/smoke_all_tools.py  60-tool HTTP smoke suite
tests/test_protocol.py    protocol/auth/CORS/persistence/reproducibility tests
tests/test_live_deploy.py live deployment acceptance (manifest vs deployment)
tests/test_provenance_redaction.py  credential redaction in stored provenance
scripts/demo_e2e.py       first end-to-end study -> Discovery Board
scripts/verify_live.py    deployed-service verification
scripts/make_skills_*.py  reproducible skill generators
clients/                  Claude Desktop, VS Code, curl/PowerShell connection notes
plugin/manifest.json      marketplace manifest
Dockerfile                Python 3.11 image, non-root, healthcheck
requirements.lock         pinned dependencies used by the image
render.yaml               Render service + disk + env blueprint
```

