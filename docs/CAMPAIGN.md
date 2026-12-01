# Verified research campaign

Twenty ordered rounds that were actually executed, hashed and replayed by a
separate verifier process. This file reports what ran. Where a number appears it
comes from an artifact on disk under `evidence/<campaign_id>/`.

## How to reproduce

```bash
# 1. credentials (placeholders live in .env.example, never in the repo)
set OLLAMA_BASE_URL=https://ollama.com
set OLLAMA_API_KEY=<inject from the secret store>
set MODEL_A=deepseek-v4.1-flash:cloud
set MODEL_B=mimo-v2.6-flash

# 2. prove both model IDs answer before any work starts
python scripts/campaign_models.py --out evidence/model_candidates.json

# 3. run all twenty rounds, write the manifest, then verify in a separate process
python -m app.campaign.runner --rounds all --out evidence

# 4. optional live load test up to the lab ceiling
python -m app.campaign.runner --rounds 1 --out evidence --load-test 50

# 5. re-verify an existing campaign by hand
python -m app.campaign.verifier --manifest evidence/<campaign>/manifest.json --fresh
```

The runner's exit code is the verifier's verdict, not its own: a campaign where
every round "succeeded" but the replay disagreed exits non-zero.

## What is actually enforced in code

| Requirement | Where | Behaviour |
| --- | --- | --- |
| Isolated workspace per task | `app/campaign/sandbox.py` | fresh directory, `python -I`, credential-free environment (every `*KEY*`/`*TOKEN*`/`*SECRET*` variable dropped) |
| CPU, memory, disk, time limits | `sandbox.py` | wall clock enforced by kill; POSIX adds `RLIMIT_CPU`/`RLIMIT_AS`/`RLIMIT_FSIZE`; on Windows memory is **measured** (peak RSS) and the record says `memory_limit_enforced: false` |
| Import policy | `sandbox.py` | AST scan rejects `socket`, `ssl`, `http`, `urllib`, `requests`, `httpx`, `subprocess`, `multiprocessing`, `ctypes`, `asyncio`, and `os.system`/`os.popen`/`os.environ` before execution |
| Two model pools, 5 + 5 | `app/campaign/workers.py` | `POOL_START = 5`, `POOL_MAX = 50`, `LAB_MAX = 100`; work beyond a ceiling is queued |
| No credential in any record | `app/campaign/gateway.py` | key is read at call time, `redact()` scrubs it, `ModelCall` has no key field, `config_report()` returns presence and length only |
| One interpreter for state and rules | `app/campaign/interpreter.py` | typed ops (`rule.commit`, `state.apply_stack`, `state.set_byte`, `state.permute_rows`, ...) applied only at `step()` |
| Fabrication terminates a worker | `workers.py` | `strike(..., fatal=True)` or a second strike terminates and spawns a replacement, with the audit record kept |
| Copied work is not auto-punished | `workers.py` | `plagiarism_review()` only *flags* for human/verifier review |
| Evidence | `app/campaign/ledger.py` | per-round `round.json`, artifact SHA-256 list, `stable_hash` of metrics, `manifest.json` with `manifest_sha256` |
| Independent verdict | `app/campaign/verifier.py` | separate process re-hashes artifacts and replays every round from recorded arguments |

Model output is an *argument* of every replay, so verification never depends on
getting the same reply from a provider twice. Timing fields are excluded from the
replay hash and stay in the evidence record.

## The invented benchmark (SIGMA-8)

An agent state is a matrix of 8-byte rows. A pinned hidden transform is applied
to it; a candidate must recover the transformed matrix from the untransformed
one, seeing only development pairs. The hidden stack composes a keyed
substitution table, a row coupling, a rotation, an affine step, a permutation and
an xor constant. The benchmark proves exhaustively (all 256 byte values) that
this is **not** a single affine map, so the blind affine reference is a real
baseline and not an oracle.

Scorer: mean byte error in `[0, 1]` (0 is exact), exact-row fraction, tag-collision
rate. Seeds: dev `20260101`, test `20260202`, fresh `20260303` (fresh is never used
for fitting or selection).

## Results, campaign `campaign_20261201_v2`

Manifest `sha256 727b3084eb81788312caade0db0970df3c96fe59969119a992a40cdb32a8f3d9`,
20 rounds attempted, 20 completed, **20 independently verified, 0 failed,
0 unverified**.

| # | Round | Result |
| --- | --- | --- |
| 01 | Benchmark / scorer / references | all 7 checks pass, incl. `hidden_is_not_a_single_affine_map` |
| 02 | Baselines | fixed-rule 0.335639, blind affine 0.336144, model A 0.326562, model B 0.347541; model A best |
| 03 | Agents as bytes | 12 agents x 8 bytes = 96 bytes; matrix changed; collisions 0.0 before and after |
| 04 | Dense vs sparse | 6 of 24 rows touched, op ratio 0.25, sparse matches dense on the kept rows |
| 05 | Row / column / blocked | all three traversal orders agree on the digest |
| 06 | Agent-to-agent coupling | coupling changes the result; one byte edit reaches the neighbour, 7 rows affected |
| 07 | State fusion | fused 0.351869 vs best individual 0.313184, **fusion lost** (honest negative) |
| 08 | Rule fusion | vote 0.342228, union 0.329749, best single pool 0.336254, **union won** |
| 09 | Constrained mutation | 0.341901 to 0.323784, 2 mutations accepted, 0 rejected by validation |
| 10 | Reversibility | hidden stack and candidate stack both round-trip exactly |
| 11 | One typed interpreter | 7 ops applied, 1 rejected (even multiplier), identical digest across two runs |
| 12 | Self-coding patch mid-run | patch queued at boundary 3, applied at boundary 4, digest changed, 0 rejected ops |
| 13 | Cybernetic feedback | error-driven pool narrowing, 2 steps, monotone non-increasing |
| 14 | Collaboration vs independence | union 0.329749 beats best single proposal 0.336254 under equal budgets |
| 15 | Batched vs sequential | identical **sandbox** outputs, 3.885x wall-clock speedup at concurrency 8; the in-process batch diverges **and the divergence is explained by row coupling** |
| 16 | Simulated entanglement | state fidelity 0.999999966, GHZ mass 1.0 vs classical control 0.273438 |
| 17 | Simulated teleportation | receiver fidelity 1.000000064 vs 1-bit classical control 0.625 |
| 18 | Two languages | Python and Node agree byte-for-byte (same digest); 0.383 s vs 0.165 s |
| 19 | Ablation | removing `xor_prev_row` costs 0.014318, `affine` 0.001838, `permute` 0.001266 |
| 20 | Freeze + fresh reproduction | fresh cases (seed 20260303): 0.314453 vs identity 0.325781 and blind affine 0.329764 |

The verifier's own `--fresh` replay scored the frozen 3-rule stack
(`xor_prev_row`, `affine`, `permute`) at **0.314453** on unseen cases, matching
round 20 exactly.

### Live counts

* Models: `deepseek-v4.1-flash:cloud` and `mimo-v2.6-flash`, both verified with a
  live request before work started (`evidence/model_candidates.json`).
* Model calls: 12 + 12, all HTTP 200 with parsed content, 180 and 155 completion
  tokens, 67.6 s and 65.9 s total.
* Worker pools: 5 + 5 at start. Load test at 10 per pool: 20 live calls, 20 OK,
  measured peak concurrency 20. Load test at 50 per pool: **100 live workers,
  100 live calls, 100 OK, measured peak concurrency 100, 30.4 s**
  (`evidence/loadtest_50/`). Nothing in either test was stubbed.

## What did not work, and what it means

1. **`glm-5.3-flash:cloud` cannot answer this task.** It is reachable (HTTP 200)
   but spends the entire token budget inside a hidden reasoning channel and
   returns an empty string: at `num_predict=900` it produced 3,297 thinking
   characters and 0 content characters; at 4,000 it produced 11,896 thinking
   characters and 0 content; at 24,000 it produced 72,926 thinking characters and
   still 0 content. `glm-5.3` and `minimax-m3.1-flash` behave the same way. It is
   therefore unusable as a content-returning pool, so pool B was pinned to
   `mimo-v2.6-flash` instead. Evidence: `evidence/model_candidates.json`.
2. **State fusion (round 07) made the result worse.** Majority fusion of agent
   matrices lost to the best individual worker (0.351869 vs 0.313184). Rule fusion
   (round 08) did help, so fusion is not uniformly good - only the rule level paid
   off here.
3. **Batching is not free (round 15).** With a row-coupling rule in the stack,
   processing items in blocks changes their outputs. The round records this
   explicitly (`divergence_explained_by_row_coupling: true`) instead of hiding it,
   and the sandboxed parallel run - which isolates each item - stays identical.
4. **The improvement is real but small.** The frozen method beats the fixed rule by
   3.5% relative on unseen cases (0.314453 vs 0.325781) and beats the blind affine
   reference by 4.6%. That is a modest, reproducible gain on an invented benchmark.
   It is **not** a breakthrough, and this campaign claims none: `advantage_claimed`
   stays `false`, and the only defensible statement is the number itself.

## Verification counts, reported separately

| Count | Value |
| --- | --- |
| Rounds attempted | 20 |
| Rounds completed | 20 |
| Rounds independently verified | 20 |
| Rounds failed verification | 0 |
| Rounds claimed without evidence | 0 |
| Verified discoveries (breakthrough threshold) | **0** |

A discovery was only to be claimed if it beat its baseline on fresh cases after
orchestration cost and survived independent reproduction. The fresh-case gain is
small and stays inside the local benchmark, so the honest count of
breakthrough-level findings is zero.

## Tests

`tests/test_campaign.py` - 21 tests: rule validation (including the even
multiplier rejection), exact round-trips with row coupling, deterministic stacking,
fusion tie-breaks, interpreter step boundaries, sandbox policy and timeout,
credential redaction, timing-insensitive hashing, scheduler ceilings, two-strike
termination with replacement, plagiarism flagging without termination, benchmark
self-checks, and the verifier accepting a clean campaign while rejecting both a
tampered artifact and a false replay claim.

Full suite: `python -m pytest tests -q` -> 39 passed, 7 skipped (the skips are the
live-deployment tests that need `QACP_LIVE_URL`).

## Files added

```
app/campaign/__init__.py      package overview
app/campaign/gateway.py       Ollama Cloud pools, redaction, bounded retries
app/campaign/workers.py       pools, ceilings, strikes, termination, plagiarism review
app/campaign/sandbox.py       per-task workspace, import policy, resource limits
app/campaign/interpreter.py   bytes state, versioned rules, fusion, reversibility
app/campaign/bench.py         SIGMA-8 benchmark, scorer, reference outputs
app/campaign/ledger.py        artifacts, SHA-256, stable hashing, manifest
app/campaign/verifier.py      separate-process replay and verdict
app/campaign/rounds.py        rounds 01-10 and the catalogue
app/campaign/rounds_ext.py    rounds 11-20
app/campaign/runner.py        CLI, worker context, load test
scripts/campaign_models.py    live model-ID check before any work
tests/test_campaign.py        21 tests
docs/CAMPAIGN.md              this file
```


