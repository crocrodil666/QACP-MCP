"""Battery analysis tools (10)."""
from __future__ import annotations

from typing import Any

import numpy as np

from .. import energy
from ..charts import chart, series
from ..registry import tool
from .common import env


def _cycles(n: int, cycles: list[float] | None) -> list[float]:
    if cycles:
        if len(cycles) != n:
            raise ValueError("cycles and capacities must have equal length")
        return [float(c) for c in cycles]
    return [float(i + 1) for i in range(n)]


@tool("summarize_test_cycles", "Summarize measured battery test cycles (capacity, fade, variability).",
      ("battery", "data"))
def summarize_test_cycles(capacities: list[float], cycles: list[float] | None = None,
                          unit: str = "Ah") -> dict[str, Any]:
    caps = [float(x) for x in capacities]
    if len(caps) < 2:
        raise ValueError("need at least two capacity points")
    cyc = _cycles(len(caps), cycles)
    first, last = caps[0], caps[-1]
    loss = first - last
    return env(f"{len(caps)} cycles: capacity {first:.4f} -> {last:.4f} {unit} "
               f"({loss/first*100:.2f}% loss, {loss/max(1, len(caps)-1)*100:.3f}%/cycle).",
               data={"n": len(caps), "first": first, "last": last, "loss": loss,
                     "loss_pct": loss / first * 100 if first else None,
                     "mean": float(np.mean(caps)), "std": float(np.std(caps)),
                     "min": float(np.min(caps)), "max": float(np.max(caps)), "unit": unit,
                     "kind": "measured" if unit == "Ah" else "user supplied"},
               chart=chart("Capacity by cycle", [str(int(c)) for c in cyc],
                           [series("capacity", caps, unit)], x_unit="cycle"),
               next_steps=["fit_degradation_model", "estimate_cycle_life"])


@tool("estimate_capacity_fade", "Estimate linear capacity fade and cycles to an end-of-life threshold.",
      ("battery", "fade"))
def estimate_capacity_fade(capacities: list[float], cycles: list[float] | None = None,
                           eol_fraction: float = 0.8) -> dict[str, Any]:
    caps = np.asarray([float(x) for x in capacities])
    if caps.size < 2:
        raise ValueError("need at least two capacity points")
    cyc = np.asarray(_cycles(len(caps), cycles))
    if not 0.5 <= eol_fraction < 1:
        raise ValueError("eol_fraction must be in [0.5,1)")
    coef = np.polyfit(cyc, caps, 1)
    slope = float(coef[0])
    threshold = float(caps[0] * eol_fraction)
    eol = (caps[0] - threshold) / -slope if slope < 0 else None
    resid = caps - np.polyval(coef, cyc)
    msg = (f"Linear fade {abs(slope):.6f} per cycle; threshold {threshold:.4f} reached at "
           f"{eol:.0f} cycles (extrapolated)." if eol else "No negative fade slope estimated.")
    return env(msg,
               data={"slope_per_cycle": slope, "threshold": threshold,
                     "cycles_to_threshold": eol, "extrapolated": bool(eol and eol > cyc.max()),
                     "residual_std": float(np.std(resid)), "eol_fraction": eol_fraction,
                     "kind": "modeled from measured points"},
               chart=chart("Capacity fade", [str(int(c)) for c in cyc],
                           [series("capacity", caps.tolist(), "Ah")], x_unit="cycle"),
               warnings=["linear extrapolation beyond the measured window is an assumption"],
               next_steps=["fit_degradation_model", "report_battery_uncertainty"])


@tool("fit_degradation_model", "Fit a linear, sqrt-time or exponential capacity-fade model.",
      ("battery", "fade", "model"))
def fit_degradation_model(cycles: list[float], capacities: list[float], model: str = "sqrt") -> dict[str, Any]:
    r = energy.fit_fade(cycles, capacities, model)
    eol = r["cycle_life_80pct"]
    return env(f"{model} fade fit: RMSE {r['rmse']:.5f}, R2 {r['r2']:.4f}, "
               f"80% cycle life {eol if eol else 'not reached in model'}.",
               data={**r, "units": {"capacity": "Ah", "cycle_life": "cycles"}},
               chart=chart(f"Fade model ({model})", [str(int(c)) for c in cycles],
                           [series("observed", r["observed"], "Ah"),
                            series("fit", r["fit_prediction"], "Ah")], x_unit="cycle"),
               warnings=["fit quality does not prove the mechanism; held-out validation is separate"],
               next_steps=["validate_on_heldout_cells", "report_battery_uncertainty"])


@tool("validate_on_heldout_cells", "Fit on early cycles and score predictions on held-out cycles.",
      ("battery", "validation"))
def validate_on_heldout_cells(cycles: list[float], capacities: list[float], holdout: int = 20,
                              model: str = "sqrt") -> dict[str, Any]:
    n = len(capacities)
    if holdout < 2 or holdout >= n - 2:
        raise ValueError("holdout must leave at least 3 training points")
    train = energy.fit_fade(cycles[:-holdout], capacities[:-holdout], model)
    pred = train["fit_prediction"][-holdout:]
    obs = capacities[-holdout:]
    err = np.asarray(pred) - np.asarray(obs)
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mape = float(np.mean(np.abs(err) / np.clip(np.abs(obs), 1e-9, None))) * 100
    return env(f"Held-out {holdout} cycles: MAE {mae:.4f} Ah, RMSE {rmse:.4f} Ah, MAPE {mape:.2f}%.",
               data={"model": model, "holdout": holdout, "mae_ah": mae, "rmse_ah": rmse,
                     "mape_pct": mape, "predictions": pred, "observed": obs,
                     "cycles": list(cycles[-holdout:]), "training_points": n - holdout},
               chart=chart("Held-out prediction", [str(int(c)) for c in cycles[-holdout:]],
                           [series("observed", obs, "Ah"), series("predicted", pred, "Ah")],
                           x_unit="cycle"),
               warnings=["held-out cycles are from the same cell/protocol; cross-cell validation is stronger"])


@tool("estimate_roundtrip_efficiency", "Compute round-trip efficiency from measured charge/discharge energy.",
      ("battery", "efficiency"))
def estimate_roundtrip_efficiency(charge_energy: list[float], discharge_energy: list[float]) -> dict[str, Any]:
    r = energy.roundtrip_efficiency(charge_energy, discharge_energy)
    return env(f"Round-trip efficiency {r['roundtrip_efficiency_pct']:.2f}% "
               f"(+/-{r['uncertainty_abs']*100:.2f} pp, 2% meter assumption).",
               data={**r, "kind": "measured inputs"},
               chart=chart("Energy in vs out", ["charge", "discharge", "loss"],
                           [series("energy", [r["charge_energy"], r["discharge_energy"], r["loss_energy"]],
                                   "energy units", kind="bar")], chart_type="bar"),
               warnings=["boundary matters: DC/DC, AC/AC and auxiliary loads change the result"])


@tool("estimate_cycle_life", "Estimate cycle life to a capacity threshold from measured fade.",
      ("battery", "cycle-life"))
def estimate_cycle_life(cycles: list[float], capacities: list[float], threshold_fraction: float = 0.8,
                        model: str = "sqrt") -> dict[str, Any]:
    fit = energy.fit_fade(cycles, capacities, model)
    eol = fit["cycle_life_80pct"]
    scaled = None
    if eol is not None and threshold_fraction != 0.8:
        scaled = eol * ((1 - threshold_fraction) / 0.2) ** (2 if model == "sqrt" else 1)
    return env(f"Estimated cycle life {scaled if scaled is not None else eol} cycles at "
               f"{threshold_fraction:.0%} capacity ({model} model).",
               data={"fit": fit, "threshold_fraction": threshold_fraction,
                     "cycle_life_estimate": scaled if scaled is not None else eol,
                     "units": "cycles", "kind": "modeled"},
               warnings=["extrapolated estimates depend on the chosen model form and test conditions"])


@tool("compare_battery_chemistries", "Compare chemistries with explicit trade-offs and uncertainty.",
      ("battery", "comparison"))
def compare_battery_chemistries(chemistries: list[str] | None = None) -> dict[str, Any]:
    names = [c for c in (chemistries or list(energy.CHEMISTRIES)) if c in energy.CHEMISTRIES]
    if not names:
        raise ValueError(f"choose from {sorted(energy.CHEMISTRIES)}")
    rows = [{"chemistry": n, **energy.CHEMISTRIES[n]} for n in names]
    return env(f"Compared {len(rows)} chemistries across energy density, cycle life, cost, "
               "thermal stability and efficiency.",
               data={"chemistries": rows, "source": energy.CHEMISTRY_SOURCE,
                     "tradeoff_note": "no single winner: LFP favors cycle life/cost, NMC energy density, "
                                      "LTO power/cycle life, VRFB duration, Na-ion cost"},
               chart=chart("Energy density (Wh/kg)", [r["chemistry"] for r in rows],
                           [series("energy density", [r["energy_density_wh_kg"] for r in rows], "Wh/kg",
                                   [r["uncertainty"]["energy_density_wh_kg"] for r in rows], kind="bar")],
                           chart_type="bar"),
               warnings=["published ranges vary by cell design; verify each datasheet"])


@tool("evaluate_second_life", "Estimate second-life performance with assumptions and uncertainty.",
      ("battery", "second-life"))
def evaluate_second_life(initial_soh: float = 0.8, first_life_cycles: int = 2000,
                         second_life_cycles: int = 1000, rte_fresh: float = 0.95,
                         calendar_years: float = 2.0) -> dict[str, Any]:
    r = energy.second_life(initial_soh, first_life_cycles, second_life_cycles, rte_fresh, calendar_years)
    return env(f"Second-life end SOH {r['soh_end_estimate']:.3f} (+/-{r['uncertainty_soh_abs']}), "
               f"RTE {r['rte_second_life']:.3f} after {second_life_cycles} cycles.",
               data={**r, "kind": "modeled"},
               chart=chart("Second-life SOH", ["start", "end"],
                           [series("SOH", [initial_soh, r["soh_end_estimate"]], "fraction")]),
               warnings=["linear fade assumption; real second-life performance needs cell testing"])



@tool("rank_battery_candidates", "Rank candidates against explicit goals with a Pareto front.",
      ("battery", "ranking"))
def rank_battery_candidates(candidates: list[dict[str, Any]],
                            goals: dict[str, float] | None = None) -> dict[str, Any]:
    if not candidates:
        raise ValueError("provide at least one candidate")
    weights = {"energy_density_wh_kg": 0.25, "cycle_life": 0.3, "cost_usd_kwh": 0.25,
               "thermal_stability_c": 0.1, "rte": 0.1}
    if goals:
        weights.update({k: float(v) for k, v in goals.items() if k in weights})
    total_w = sum(weights.values()) or 1.0
    weights = {k: v / total_w for k, v in weights.items()}
    keys = list(weights)
    lowered = ["cost_usd_kwh"]
    matrix = np.array([[float(c.get(k, 0)) for k in keys] for c in candidates])
    norm = np.zeros_like(matrix)
    for j, k in enumerate(keys):
        col = matrix[:, j]
        lo, hi = float(col.min()), float(col.max())
        span = hi - lo or 1.0
        norm[:, j] = (hi - col) / span if k in lowered else (col - lo) / span
    scores = norm @ np.array([weights[k] for k in keys])
    ranked = []
    for i, c in enumerate(candidates):
        ranked.append({"candidate": c.get("name", f"candidate_{i+1}"),
                       "weighted_score": float(scores[i]),
                       "values": {k: float(c.get(k, 0)) for k in keys},
                       "tradeoffs": {k: ("best" if norm[i, j] >= 0.999 else
                                        "worst" if norm[i, j] <= 0.001 else "mid")
                                     for j, k in enumerate(keys)}})
    ranked.sort(key=lambda r: -r["weighted_score"])
    pareto = []
    for r in ranked:
        def better_or_equal(o: dict[str, Any]) -> bool:
            return all(o["values"][k] >= r["values"][k] if k not in lowered
                       else o["values"][k] <= r["values"][k] for k in keys)
        if not any(better_or_equal(o) and o["candidate"] != r["candidate"] for o in ranked):
            pareto.append(r["candidate"])
    return env(f"Ranked {len(ranked)} candidates; Pareto front: {', '.join(pareto) or 'all dominated'}.",
               data={"ranked": ranked, "weights": weights, "pareto_front": pareto,
                     "goal_units": {"energy_density_wh_kg": "Wh/kg", "cycle_life": "cycles",
                                    "cost_usd_kwh": "USD/kWh", "thermal_stability_c": "degC",
                                    "rte": "fraction"},
                     "note": "the weighted score is a decision aid, not an unexplained single number; "
                             "per-goal values and the Pareto front are shown alongside it"},
               chart=chart("Candidate weighted score", [r["candidate"] for r in ranked],
                           [series("score", [r["weighted_score"] for r in ranked], "0-1", kind="bar")],
                           chart_type="bar"),
               warnings=["weights are user-editable and encode value judgements"])


@tool("report_battery_uncertainty", "Bootstrap uncertainty bands for a capacity-fade fit.",
      ("battery", "uncertainty"))
def report_battery_uncertainty(cycles: list[float], capacities: list[float], model: str = "sqrt",
                               bootstrap: int = 200, seed: int = 7) -> dict[str, Any]:
    if not 20 <= bootstrap <= 1000:
        raise ValueError("bootstrap must be 20..1000")
    rng = np.random.default_rng(seed)
    base = energy.fit_fade(cycles, capacities, model)
    preds = []
    n = len(capacities)
    for _ in range(bootstrap):
        idx = np.sort(rng.choice(n, size=n, replace=True))
        try:
            f = energy.fit_fade([cycles[i] for i in idx], [capacities[i] for i in idx], model)
            preds.append(f["fit_prediction"])
        except Exception:
            continue
    if not preds:
        raise ValueError("bootstrap produced no successful fits")
    arr = np.array(preds)
    lo = np.quantile(arr, 0.05, axis=0).tolist()
    hi = np.quantile(arr, 0.95, axis=0).tolist()
    band = (np.array(hi) - np.array(lo)) / 2
    return env(f"Bootstrap {len(preds)} fits: 90% band half-width at final cycle {band[-1]:.4f} Ah; "
               f"fit RMSE {base['rmse']:.5f}.",
               data={"model": model, "bootstrap_samples": len(preds), "p05": lo, "p95": hi,
                     "half_width": band.tolist(), "point_fit": base["fit_prediction"],
                     "cycle_life_80pct": base["cycle_life_80pct"], "seed": seed,
                     "kind": "simulated uncertainty from measured points"},
               chart=chart("Fade fit with 90% bootstrap band", [str(int(c)) for c in cycles],
                           [series("fit", base["fit_prediction"], "Ah"),
                            series("p05", lo, "Ah"), series("p95", hi, "Ah")], x_unit="cycle"),
               warnings=["bootstrap resamples one cell history; it does not capture cell-to-cell variation"])
