"""Physics, energy-balance and analysis models used by the QACP tools.

Everything here is an explicit, inspectable model. Simulated outputs are always
labelled as simulations; published constants carry their source and uncertainty.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

H_PLANCK = 6.62607015e-34  # J s
C_LIGHT = 299_792_458.0  # m/s
EV_J = 1.602176634e-19  # J
K_B = 1.380649e-23  # J/K
MU0 = 4 * math.pi * 1e-7
RYDBERG_EV = 13.605693122994
HOURS_PER_YEAR = 8760.0


# --------------------------------------------------------------------------- series
def as_float_list(values: Sequence[float] | None) -> list[float]:
    if values is None:
        return []
    return [float(v) for v in values]


def normalize(values: Sequence[float], target: str = "per_unit", dt_hours: float = 1.0) -> dict[str, Any]:
    arr = np.asarray(as_float_list(values), dtype=float)
    if arr.size == 0:
        raise ValueError("values must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError("values contain NaN or infinity")
    out: dict[str, Any] = {
        "n": int(arr.size),
        "duration_hours": float(arr.size * dt_hours),
        "mean": float(arr.mean()),
        "min": float(arr.min()),
        "max": float(arr.max()),
        "std": float(arr.std(ddof=0)),
        "energy": float(arr.sum() * dt_hours),
        "p05": float(np.quantile(arr, 0.05)),
        "p50": float(np.quantile(arr, 0.5)),
        "p95": float(np.quantile(arr, 0.95)),
        "peak": float(arr.max()),
        "load_factor": float(arr.mean() / arr.max()) if arr.max() else 0.0,
    }
    target = (target or "per_unit").lower()
    if target in {"per_unit", "pu", "normalized"}:
        peak = arr.max() or 1.0
        out["values"] = [float(v / peak) for v in arr]
        out["unit"] = "per-unit of peak"
    elif target in {"kwh", "mwh"}:
        scale = dt_hours / (1000.0 if target == "mwh" else 1.0)
        out["values"] = [float(v * scale) for v in arr]
        out["unit"] = target
    else:
        out["values"] = [float(v) for v in arr]
        out["unit"] = target
    return out


def resample_hourly(timestamps: Sequence[str], values: Sequence[float], agg: str = "mean") -> dict[str, Any]:
    """Aggregate ISO timestamps into UTC hours without pandas."""
    from datetime import datetime, timezone

    buckets: dict[str, list[float]] = {}
    for ts, v in zip(timestamps, values):
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        key = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        buckets.setdefault(key, []).append(float(v))
    keys = sorted(buckets)
    fn = {"mean": np.mean, "sum": np.sum, "max": np.max}.get(agg, np.mean)
    vals = [float(fn(buckets[k])) for k in keys]
    return {"timestamps": keys, "values": vals, "counts": [len(buckets[k]) for k in keys], "aggregation": agg}


def align_series(load_ts: Sequence[str], load: Sequence[float], weather_ts: Sequence[str],
                 weather: Sequence[float]) -> dict[str, Any]:
    lmap = {str(t): float(v) for t, v in zip(load_ts, load)}
    wmap = {str(t): float(v) for t, v in zip(weather_ts, weather)}
    common = sorted(set(lmap) & set(wmap))
    return {
        "timestamps": common,
        "load": [lmap[t] for t in common],
        "weather": [wmap[t] for t in common],
        "overlap_hours": len(common),
        "load_coverage": round(len(common) / max(1, len(lmap)), 4),
        "weather_coverage": round(len(common) / max(1, len(wmap)), 4),
    }


# --------------------------------------------------------------------------- generation
def pv_power(capacity_kw: float, irradiance_wm2: Sequence[float], temp_c: Sequence[float] | None = None,
             performance_ratio: float = 0.85, temp_coeff_per_c: float = -0.0035,
             noct_c: float = 45.0) -> list[float]:
    """Simple PV model: P = C * G/1000 * PR * temperature derate."""
    out = []
    for i, g in enumerate(irradiance_wm2):
        g = max(0.0, float(g))
        derate = 1.0
        if temp_c is not None and i < len(temp_c):
            cell_t = float(temp_c[i]) + (noct_c - 20.0) / 800.0 * g
            derate = max(0.0, 1.0 + temp_coeff_per_c * (cell_t - 25.0))
        out.append(max(0.0, capacity_kw * g / 1000.0 * performance_ratio * derate))
    return out


def wind_power(capacity_kw: float, wind_ms: Sequence[float], hub_height_m: float = 80.0,
               measured_height_m: float = 10.0, cut_in: float = 3.0, rated: float = 12.0,
               cut_out: float = 25.0, shear_alpha: float = 0.143) -> list[float]:
    """IEC-style power curve with a power-law wind shear correction."""
    scale = (hub_height_m / max(1e-6, measured_height_m)) ** shear_alpha
    out = []
    for v in wind_ms:
        vh = max(0.0, float(v)) * scale
        if vh < cut_in or vh >= cut_out:
            out.append(0.0)
        elif vh < rated:
            out.append(capacity_kw * (vh ** 3 - cut_in ** 3) / (rated ** 3 - cut_in ** 3))
        else:
            out.append(capacity_kw)
    return out



# --------------------------------------------------------------------------- storage dispatch
def dispatch_greedy(load: Sequence[float], generation: Sequence[float], battery_mwh: float,
                    power_mw: float, rte: float = 0.90, initial_soc: float = 0.5,
                    reserve_frac: float = 0.05) -> dict[str, Any]:
    """Fixed-rule dispatch: store surplus, discharge to cover deficits."""
    eff = math.sqrt(max(0.01, rte))
    soc = battery_mwh * initial_soc
    reserve = battery_mwh * reserve_frac
    delivered, charge, discharge, curtailed, unmet, losses = [], [], [], [], [], []
    for l, g in zip(load, generation):
        net = g - l
        ch = dis = 0.0
        curt = unmet_i = 0.0
        if net >= 0:
            room = max(0.0, (battery_mwh - soc) / eff)
            ch = min(net, power_mw, room)
            soc += ch * eff
            curt = net - ch
        else:
            need = -net
            avail = max(0.0, soc - reserve)
            dis = min(need, power_mw, avail * eff)
            soc -= dis / eff
            unmet_i = need - dis
        charge.append(ch)
        discharge.append(dis)
        curtailed.append(curt)
        unmet.append(unmet_i)
        delivered.append(float(l) - unmet_i)
        losses.append(ch * (1 - eff) + dis * (1 / eff - 1))
    return {
        "charge": charge, "discharge": discharge, "curtailed": curtailed, "unmet": unmet,
        "delivered": delivered, "losses": losses, "soc": [float(soc)] * len(delivered),
        "final_soc_mwh": float(soc), "rte": rte, "rule": "greedy surplus/deficit",
    }


def peak_reduction(baseline: Sequence[float], net: Sequence[float]) -> dict[str, Any]:
    b = np.asarray(baseline, dtype=float)
    n = np.asarray(net, dtype=float)
    if b.size != n.size or b.size == 0:
        raise ValueError("baseline and net must be equal-length non-empty series")
    peak_b, peak_n = float(b.max()), float(n.max())
    return {
        "baseline_peak": peak_b, "net_peak": peak_n,
        "peak_reduction": peak_b - peak_n,
        "peak_reduction_pct": float((peak_b - peak_n) / peak_b * 100) if peak_b else 0.0,
        "mean_baseline": float(b.mean()), "mean_net": float(n.mean()),
        "energy_reduction_pct": float((b.sum() - n.sum()) / b.sum() * 100) if b.sum() else 0.0,
    }


def reliability(load: Sequence[float], supply: Sequence[float], dt_hours: float = 1.0) -> dict[str, Any]:
    l = np.asarray(load, dtype=float)
    s = np.asarray(supply, dtype=float)
    if l.size != s.size or l.size == 0:
        raise ValueError("load and supply must be equal-length non-empty series")
    unmet = np.clip(l - s, 0, None)
    served = np.clip(l, 0, s)
    lolh = int(np.sum(unmet > 0))
    scale = 1.0 / 1000.0 if float(np.max(l)) > 200 else 1.0
    return {
        "hours": int(l.size),
        "energy_served_mwh": float(served.sum() * dt_hours * scale),
        "energy_unmet_mwh": float(unmet.sum() * dt_hours * scale),
        "loss_of_load_hours": lolh,
        "loss_of_load_probability": float(lolh / l.size),
        "unserved_fraction": float(unmet.sum() / l.sum()) if l.sum() else 0.0,
        "reliability_index": float(1.0 - (unmet.sum() / l.sum() if l.sum() else 0.0)),
        "worst_shortfall": float(unmet.max()),
    }


def forecast_persistence(history: Sequence[float], horizon: int) -> list[float]:
    """Seasonal-naive baseline (same hour 24h earlier)."""
    h = [float(x) for x in history]
    if not h:
        raise ValueError("history is empty")
    out = []
    for i in range(horizon):
        idx = len(h) - 24 + (i % 24)
        out.append(h[idx] if 0 <= idx < len(h) else h[-1])
    return out


def forecast_ridge(history: Sequence[float], horizon: int, ridge: float = 1.0) -> list[float]:
    """Autoregressive ridge model on lags 1h, 24h and 168h."""
    y = np.asarray(history, dtype=float)
    lags = [1, 24, 168]
    rows, target = [], []
    start = max(lags)
    for t in range(start, len(y)):
        rows.append([y[t - l] for l in lags] + [1.0])
        target.append(y[t])
    if len(rows) < 4:
        return forecast_persistence(history, horizon)
    X = np.asarray(rows, dtype=float)
    beta = np.linalg.solve(X.T @ X + ridge * np.eye(X.shape[1]), X.T @ np.asarray(target))
    buf = list(y)
    out = []
    for _ in range(horizon):
        x = np.array([buf[-l] for l in lags] + [1.0])
        nxt = float(x @ beta)
        buf.append(nxt)
        out.append(nxt)
    return out


def dispatch_peak(load: Sequence[float], generation: Sequence[float], battery_mwh: float,
                  power_mw: float, rte: float = 0.90, initial_soc: float = 0.5,
                  peak_penalty: float = 10.0, curtail_penalty: float = 0.001,
                  terminal_soc_frac: float = 0.5) -> dict[str, Any]:
    """Grid-connected peak-shaving LP.

    The grid is the slack supply; charging is limited to behind-the-meter solar
    surplus. Variables: charge c, discharge d, peak P.
    Import: max(load - generation, 0) - d_t <= P.
    Curtailment: surplus_t - c_t.
    """
    from scipy.optimize import linprog

    n = len(load)
    if n == 0 or n != len(generation):
        raise ValueError("load and generation must be equal, non-empty series")
    surplus = [max(0.0, float(g) - float(l)) for l, g in zip(load, generation)]
    deficit = [max(0.0, float(l) - float(g)) for l, g in zip(load, generation)]
    m = 2 * n + 1
    p_idx = 2 * n
    cost = np.zeros(m)
    cost[n:2 * n] = 0.001
    cost[2 * n:3 * n] = curtail_penalty
    cost[p_idx] = peak_penalty

    eta = math.sqrt(max(0.01, rte))
    soc0 = battery_mwh * initial_soc
    A_ub, b_ub = [], []
    for t in range(n):
        net = np.zeros(m)
        net[n + t] = -1.0
        net[p_idx] = -1.0
        A_ub.append(net)
        b_ub.append(-deficit[t])
        soc = np.zeros(m)
        for j in range(t + 1):
            soc[j] = eta
            soc[n + j] = -1.0 / eta
        A_ub.append(soc)
        b_ub.append(battery_mwh - soc0)
        A_ub.append(-soc)
        b_ub.append(soc0)
    terminal = np.zeros(m)
    for j in range(n):
        terminal[j] = eta
        terminal[n + j] = -1.0 / eta
    A_ub.append(-terminal)
    b_ub.append(-(battery_mwh * terminal_soc_frac - soc0))

    bounds = [(0, min(power_mw, surplus[i])) for i in range(n)] + \
             [(0, power_mw)] * n + [(0, None)]
    res = linprog(cost, A_ub=np.array(A_ub), b_ub=np.array(b_ub), bounds=bounds,
                  method="highs")
    if not res.success:
        fallback = dispatch_greedy(load, generation, battery_mwh, power_mw, rte, initial_soc)
        fallback["objective"] = "peak"
        fallback["solver"] = f"peak LP failed ({res.message}); greedy fallback"
        return fallback
    x = res.x
    charge, discharge = list(x[:n]), list(x[n:2 * n])
    curtailed = [max(0.0, surplus[i] - charge[i]) for i in range(n)]
    soc_series, soc = [], soc0
    for t in range(n):
        soc = max(0.0, min(battery_mwh, soc + eta * charge[t] - discharge[t] / eta))
        soc_series.append(float(soc))
    losses = [c * (1 - eta) + d * (1 / eta - 1) for c, d in zip(charge, discharge)]
    net_import = [max(0.0, deficit[t] - discharge[t]) for t in range(n)]
    delivered_solar = [min(float(load[t]), float(generation[t])) + discharge[t]
                       for t in range(n)]
    return {
        "charge": charge, "discharge": discharge, "curtailed": curtailed,
        "unmet": [0.0] * n, "grid_import": net_import,
        "delivered": [float(x) for x in load],
        "delivered_solar": delivered_solar, "losses": losses, "soc": soc_series,
        "peak_net_mw": float(max(net_import)) if net_import else 0.0,
        "final_soc_mwh": float(soc), "rte": rte, "objective": "peak",
        "solver": "scipy linprog highs (peak-shaving, grid slack)",
    }


def dispatch_optimized(load: Sequence[float], generation: Sequence[float], battery_mwh: float,
                       power_mw: float, rte: float = 0.90, initial_soc: float = 0.5,
                       curtail_penalty: float = 0.01, unmet_penalty: float = 50.0,
                       terminal_soc_frac: float = 0.5) -> dict[str, Any]:
    """Linear program: minimise unmet load, then curtailment and throughput.

    Variables per hour: charge c_t, discharge d_t, curtail k_t, unmet u_t.
    Balance: g_t + d_t + u_t = l_t + c_t + k_t.
    SOC: soc_t = soc_{t-1} + eta*c_t - d_t/eta, bounded to [0, battery_mwh].
    """
    from scipy.optimize import linprog

    n = len(load)
    if n == 0 or n != len(generation):
        raise ValueError("load and generation must be equal, non-empty series")
    cost = np.zeros(4 * n)
    cost[n:2 * n] = 0.02
    cost[2 * n:3 * n] = curtail_penalty
    cost[3 * n:4 * n] = unmet_penalty

    A_eq, b_eq = [], []
    for t in range(n):
        row = np.zeros(4 * n)
        row[t] = 1.0
        row[n + t] = -1.0
        row[2 * n + t] = 1.0
        row[3 * n + t] = 1.0
        A_eq.append(row)
        b_eq.append(float(generation[t]) - float(load[t]))

    eta = math.sqrt(max(0.01, rte))
    A_ub, b_ub = [], []
    soc0 = battery_mwh * initial_soc
    for t in range(n):
        row = np.zeros(4 * n)
        for j in range(t + 1):
            row[j] = eta
            row[n + j] = -1.0 / eta
        A_ub.append(row)
        b_ub.append(battery_mwh - soc0)
        A_ub.append(-row)
        b_ub.append(soc0)
    row = np.zeros(4 * n)
    for j in range(n):
        row[j] = eta
        row[n + j] = -1.0 / eta
    A_ub.append(-row)
    b_ub.append(-(battery_mwh * terminal_soc_frac - soc0))

    bounds = [(0, power_mw)] * (2 * n) + [(0, None)] * (2 * n)
    res = linprog(cost, A_ub=np.array(A_ub), b_ub=np.array(b_ub), A_eq=np.array(A_eq),
                  b_eq=np.array(b_eq), bounds=bounds, method="highs")
    if not res.success:
        fallback = dispatch_greedy(load, generation, battery_mwh, power_mw, rte, initial_soc)
        fallback["solver"] = f"LP failed ({res.message}); greedy fallback"
        return fallback
    x = res.x
    charge = list(x[:n])
    discharge = list(x[n:2 * n])
    curtailed = list(x[2 * n:3 * n])
    unmet = list(x[3 * n:4 * n])
    soc_series, soc = [], soc0
    for t in range(n):
        soc = max(0.0, min(battery_mwh, soc + eta * charge[t] - discharge[t] / eta))
        soc_series.append(float(soc))
    delivered = [float(l) - u for l, u in zip(load, unmet)]
    losses = [c * (1 - eta) + d * (1 / eta - 1) for c, d in zip(charge, discharge)]
    return {
        "charge": charge, "discharge": discharge, "curtailed": curtailed, "unmet": unmet,
        "delivered": delivered, "losses": losses, "soc": soc_series,
        "final_soc_mwh": float(soc), "rte": rte, "objective": float(res.fun),
        "solver": "scipy linprog highs",
    }



# --------------------------------------------------------------------------- battery
def fit_fade(cycles: Sequence[float], capacity: Sequence[float], model: str = "sqrt") -> dict[str, Any]:
    """Fit capacity fade and extrapolate to the 80% end-of-life threshold."""
    from scipy.optimize import curve_fit

    x = np.asarray(cycles, dtype=float)
    y = np.asarray(capacity, dtype=float)
    if x.size < 3 or x.size != y.size:
        raise ValueError("need at least 3 paired cycle/capacity points")
    y0 = float(y[0]) or 1.0
    yn = y / y0

    def linear(n, a, b):
        return 1.0 - a * n - b

    def sqrt_model(n, a, b):
        return 1.0 - a * np.sqrt(np.maximum(n, 0)) - b

    def exp_model(n, a, b):
        return 1.0 - a * (1.0 - np.exp(-b * n))

    fns = {"linear": (linear, [1e-4, 0.0]), "sqrt": (sqrt_model, [1e-3, 0.0]),
           "exponential": (exp_model, [0.2, 1e-4])}
    if model not in fns:
        raise ValueError(f"model must be one of {sorted(fns)}")
    fn, p0 = fns[model]
    try:
        params, cov = curve_fit(fn, x, yn, p0=p0, maxfev=20000)
    except Exception as exc:
        raise ValueError(f"fit failed: {exc}") from exc
    pred = fn(x, *params)
    rmse = float(np.sqrt(np.mean((pred - yn) ** 2)))
    ss_res = float(np.sum((yn - pred) ** 2))
    ss_tot = float(np.sum((yn - yn.mean()) ** 2)) or 1.0
    r2 = 1.0 - ss_res / ss_tot
    perr = (np.sqrt(np.diag(cov)) if cov is not None and np.all(np.isfinite(cov))
            else np.full(len(params), np.nan))
    eol = None
    if model == "linear" and params[0] > 0:
        eol = (0.2 - params[1]) / params[0]
    elif model == "sqrt" and params[0] > 0 and (0.2 - params[1]) > 0:
        eol = ((0.2 - params[1]) / params[0]) ** 2
    elif model == "exponential" and params[0] > 0 and params[1] > 0:
        ratio = 1.0 - 0.2 / params[0]
        eol = -math.log(ratio) / params[1] if 0 < ratio < 1 else None
    return {
        "model": model, "params": [float(p) for p in params],
        "param_stderr": [float(p) for p in perr],
        "rmse": rmse, "r2": float(r2), "n_points": int(x.size),
        "cycle_life_80pct": float(eol) if eol and eol > 0 else None,
        "eol_extrapolated": bool(eol and eol > float(x.max())),
        "initial_capacity": y0,
        "fit_prediction": [float(v * y0) for v in pred],
        "observed": [float(v) for v in y],
    }


def roundtrip_efficiency(charge_energy: Sequence[float], discharge_energy: Sequence[float]) -> dict[str, Any]:
    q_in = float(np.sum(charge_energy))
    q_out = float(np.sum(discharge_energy))
    if q_in <= 0:
        raise ValueError("charge energy must be positive")
    eta = q_out / q_in
    rel = math.sqrt(0.02 ** 2 + 0.02 ** 2)  # 2% meter uncertainty on each side
    return {
        "charge_energy": q_in, "discharge_energy": q_out,
        "roundtrip_efficiency": eta, "roundtrip_efficiency_pct": eta * 100,
        "loss_energy": q_in - q_out, "uncertainty_abs": eta * rel,
        "measurement_boundary": "meter at the battery terminals unless stated otherwise",
    }


CHEMISTRIES: dict[str, dict[str, Any]] = {
    "LFP": {"energy_density_wh_kg": 160, "cycle_life": 4000, "cost_usd_kwh": 130,
            "thermal_stability_c": 270, "rte": 0.95,
            "uncertainty": {"energy_density_wh_kg": 15, "cycle_life": 800, "cost_usd_kwh": 25, "thermal_stability_c": 30}},
    "NMC": {"energy_density_wh_kg": 240, "cycle_life": 2500, "cost_usd_kwh": 150,
            "thermal_stability_c": 210, "rte": 0.94,
            "uncertainty": {"energy_density_wh_kg": 25, "cycle_life": 600, "cost_usd_kwh": 30, "thermal_stability_c": 25}},
    "LTO": {"energy_density_wh_kg": 90, "cycle_life": 15000, "cost_usd_kwh": 350,
            "thermal_stability_c": 300, "rte": 0.97,
            "uncertainty": {"energy_density_wh_kg": 10, "cycle_life": 3000, "cost_usd_kwh": 80, "thermal_stability_c": 30}},
    "VRFB": {"energy_density_wh_kg": 35, "cycle_life": 12000, "cost_usd_kwh": 300,
             "thermal_stability_c": 50, "rte": 0.75,
             "uncertainty": {"energy_density_wh_kg": 8, "cycle_life": 3000, "cost_usd_kwh": 80, "thermal_stability_c": 10}},
    "Na-ion": {"energy_density_wh_kg": 140, "cycle_life": 3000, "cost_usd_kwh": 110,
               "thermal_stability_c": 250, "rte": 0.92,
               "uncertainty": {"energy_density_wh_kg": 20, "cycle_life": 800, "cost_usd_kwh": 30, "thermal_stability_c": 30}},
}
CHEMISTRY_SOURCE = "public manufacturer / DOE-PNNL / literature ranges; verify per cell datasheet"


def second_life(initial_soh: float, cycles_first_life: int, second_life_cycles: int,
                rte_fresh: float = 0.95, calendar_years: float = 0.0) -> dict[str, Any]:
    """Second-life estimate with explicit assumptions and uncertainty."""
    if not 0 < initial_soh <= 1.0:
        raise ValueError("initial_soh must be in (0,1]")
    fade_per_cycle = max(0.0, (1.0 - initial_soh)) / max(1, cycles_first_life)
    soh_end = max(0.0, initial_soh - fade_per_cycle * second_life_cycles - 0.005 * calendar_years)
    rte_second = max(0.0, rte_fresh - 0.02 - 0.005 * calendar_years)
    return {
        "initial_soh": initial_soh, "assumed_first_life_cycles": cycles_first_life,
        "second_life_cycles": second_life_cycles, "soh_end_estimate": soh_end,
        "rte_second_life": rte_second, "uncertainty_soh_abs": 0.05,
        "usable_energy_fraction": soh_end,
        "assumptions": ["linear fade extrapolated from the published first-life endpoint",
                        "calendar fade 0.5%/yr", "no thermal or rate acceleration"],
    }



# --------------------------------------------------------------------------- wireless power
def inductive_coupling(k: float, freq_hz: float, l1_h: float, l2_h: float, r1_ohm: float,
                       r2_ohm: float, rload_ohm: float, v_in: float = 10.0) -> dict[str, Any]:
    """Two-coil equivalent circuit (series R-L, AC steady state)."""
    if not 0 <= k <= 1:
        raise ValueError("coupling coefficient k must be in [0,1]")
    w = 2 * math.pi * freq_hz
    m = k * math.sqrt(l1_h * l2_h)
    xm = w * m
    z2 = r2_ohm + rload_ohm
    i1 = v_in / (r1_ohm + xm ** 2 / z2)
    i2 = xm * i1 / z2
    p_in = v_in * i1
    p_out = i2 ** 2 * rload_ohm
    loss_coil = i1 ** 2 * r1_ohm + i2 ** 2 * r2_ohm
    eta = p_out / p_in if p_in else 0.0
    return {
        "mutual_inductance_h": m, "frequency_hz": freq_hz,
        "primary_current_a": i1, "secondary_current_a": i2,
        "input_power_w": p_in, "output_power_w": p_out,
        "coil_loss_w": loss_coil, "efficiency": eta, "efficiency_pct": eta * 100,
        "boundary": "coil terminals to load resistor (excludes inverter and rectifier)",
    }


def resonant_transfer(k: float, q1: float, q2: float, freq_hz: float, bandwidth_hz: float,
                      load_w: float) -> dict[str, Any]:
    """Strongly-coupled resonant (Witricity-style) efficiency estimate."""
    if k <= 0 or q1 <= 0 or q2 <= 0:
        raise ValueError("k, q1 and q2 must be positive")
    x = k ** 2 * q1 * q2
    eta = x / ((1 + math.sqrt(1 + x)) ** 2)
    ql = freq_hz / max(1e-9, bandwidth_hz)
    return {
        "operating_frequency_hz": freq_hz, "k_squared_qq": x, "loaded_q": ql,
        "efficiency": eta, "efficiency_pct": eta * 100,
        "delivered_power_w": load_w * eta, "loss_power_w": load_w * (1 - eta),
        "assumptions": ["matched resonant tanks", "loss dominated by coil Q",
                        "output rectifier and inverter excluded from this boundary"],
    }


def radiative_transfer(ptx_w: float, freq_hz: float, distance_m: float, gain_tx_db: float = 20.0,
                       gain_rx_db: float = 20.0, polarization_loss_db: float = 0.0,
                       other_loss_db: float = 1.0) -> dict[str, Any]:
    """Friis free-space link budget for radiative (far-field) power transfer."""
    if distance_m <= 0 or freq_hz <= 0:
        raise ValueError("distance and frequency must be positive")
    lam = C_LIGHT / freq_hz
    g_tx = 10 ** (gain_tx_db / 10)
    g_rx = 10 ** (gain_rx_db / 10)
    fspl = (lam / (4 * math.pi * distance_m)) ** 2
    p_rx = ptx_w * g_tx * g_rx * fspl
    p_rx *= 10 ** (-(polarization_loss_db + other_loss_db) / 10)
    eta = p_rx / ptx_w if ptx_w else 0.0
    return {
        "wavelength_m": lam, "distance_m": distance_m,
        "free_space_path_loss": fspl, "received_power_w": p_rx,
        "efficiency": eta, "efficiency_pct": eta * 100,
        "boundary": "transmit antenna terminals to receive antenna terminals",
        "note": "far-field model; not valid in the near field or beyond regulatory power limits",
    }


def audit_energy_balance(p_in: float, p_out: float, stored_delta_j: float, conversion_loss_j: float,
                         duration_s: float, measurement_uncertainty_frac: float = 0.02) -> dict[str, Any]:
    """Close an energy balance and flag apparent net generation."""
    if duration_s <= 0:
        raise ValueError("duration_s must be positive")
    e_in = p_in * duration_s
    e_out = p_out * duration_s
    residual = e_in + stored_delta_j - e_out - conversion_loss_j
    unc = measurement_uncertainty_frac * (abs(e_in) + abs(e_out) + abs(stored_delta_j))
    apparent_gain = e_out - e_in
    within = abs(residual) <= max(unc, 1e-12)
    apparent_gain = e_out - e_in
    net_claim = apparent_gain > 0 and stored_delta_j <= 0
    if net_claim:
        verdict = ("apparent net generation - reject until every input, stored term and meter error "
                   "is accounted for")
    elif not within:
        verdict = (f"balance open by {residual:.6g} J - identify the unmeasured loss or input; "
                   "no gain is claimed")
    else:
        verdict = "consistent"
    return {
        "input_energy_j": e_in, "output_energy_j": e_out,
        "stored_energy_delta_j": stored_delta_j, "conversion_loss_j": conversion_loss_j,
        "residual_j": residual, "uncertainty_j": unc,
        "closure_ratio": e_out / e_in if e_in else None,
        "apparent_gain_j": apparent_gain, "unexplained": not within or net_claim,
        "verdict": verdict,
        "boundary": "all inputs, outputs, storage change and measured losses inside the control volume",
    }



# --------------------------------------------------------------------------- atomic / nuclear
ISOTOPES: dict[str, dict[str, Any]] = {
    "Co-60": {"half_life_s": 166344192.0, "decay": "beta- then gamma", "energy_mev": 2.824},
    "Sr-90": {"half_life_s": 28.79 * 365.25 * 86400, "decay": "beta-", "energy_mev": 0.546},
    "Cs-137": {"half_life_s": 30.05 * 365.25 * 86400, "decay": "beta- then gamma", "energy_mev": 1.176},
    "Am-241": {"half_life_s": 432.6 * 365.25 * 86400, "decay": "alpha then gamma", "energy_mev": 5.486},
    "Pu-238": {"half_life_s": 87.7 * 365.25 * 86400, "decay": "alpha", "energy_mev": 5.593},
    "Ni-63": {"half_life_s": 101.2 * 365.25 * 86400, "decay": "beta-", "energy_mev": 0.06698},
    "H-3": {"half_life_s": 12.32 * 365.25 * 86400, "decay": "beta-", "energy_mev": 0.0186},
    "C-14": {"half_life_s": 5700 * 365.25 * 86400, "decay": "beta-", "energy_mev": 0.156},
}


def decay_curve(isotope: str, half_life_days: float | None = None, days: int = 365,
                initial_activity_bq: float = 1e6, points: int = 60) -> dict[str, Any]:
    key = isotope.strip().replace("_", "-")
    meta = ISOTOPES.get(key, {})
    hl_s = half_life_days * 86400 if half_life_days else meta.get("half_life_s")
    if not hl_s or hl_s <= 0:
        raise ValueError("provide half_life_days or a known isotope")
    t_days = np.linspace(0, max(1, days), max(2, points))
    lam = math.log(2) / hl_s
    activity = initial_activity_bq * np.exp(-lam * (t_days * 86400))
    cumulative = np.cumsum(activity) * (t_days[1] - t_days[0]) * 86400
    return {
        "isotope": key, "half_life_days": hl_s / 86400, "half_life_years": hl_s / 86400 / 365.25,
        "decay_mode": meta.get("decay", "user supplied"), "decay_energy_mev": meta.get("energy_mev"),
        "time_days": [float(x) for x in t_days], "activity_bq": [float(x) for x in activity],
        "cumulative_decays": [float(x) for x in cumulative],
        "activity_after_window_bq": float(activity[-1]),
        "kind": "simulated (inert decay model); not a radiological safety assessment",
    }


def hydrogen_transition(n_lower: int, n_upper: int) -> dict[str, Any]:
    if n_lower < 1 or n_upper <= n_lower:
        raise ValueError("require 1 <= n_lower < n_upper")
    e_ev = RYDBERG_EV * (1 / n_lower ** 2 - 1 / n_upper ** 2)
    lam_nm = H_PLANCK * C_LIGHT / (e_ev * EV_J) * 1e9
    series = {1: "Lyman", 2: "Balmer", 3: "Paschen", 4: "Brackett", 5: "Pfund"}.get(n_lower, "higher series")
    return {"n_lower": n_lower, "n_upper": n_upper, "energy_ev": e_ev,
            "wavelength_nm": lam_nm, "series": series,
            "kind": "reference calculation from the Rydberg formula (not a measurement)"}


def transitions_from_levels(levels_ev: Sequence[float], max_lines: int = 20) -> list[dict[str, Any]]:
    e = sorted({round(float(x), 8) for x in levels_ev if float(x) > 0})
    lines = []
    for i, lo in enumerate(e):
        for hi in e[i + 1:]:
            de = hi - lo
            if de <= 0:
                continue
            lam_nm = H_PLANCK * C_LIGHT / (de * EV_J) * 1e9
            lines.append({"lower_ev": lo, "upper_ev": hi, "delta_ev": de,
                          "wavelength_nm": lam_nm, "photon_energy_ev": de})
    lines.sort(key=lambda r: -r["delta_ev"])
    return lines[:max_lines]


NUCLEAR_BATTERY_EVIDENCE = [
    {"technology": "Pu-238 RTG (MMRTG)", "measured": "~0.54 W thermal per gram of Pu-238",
     "conversion": "thermoelectric, 4-7% efficient", "status": "flight-proven",
     "specific_thermal_w_per_g": 0.54,
     "citation": "NASA/DOE MMRTG public fact sheets", "boundary": "thermal source to electrical output"},
    {"technology": "Sr-90 RTG", "measured": "~0.46 W thermal per gram of Sr-90",
     "conversion": "thermoelectric, ~5%", "status": "historical RTGs",
     "specific_thermal_w_per_g": 0.46,
     "citation": "public IAEA / ORNL RTG literature", "boundary": "fuel to electrical terminals"},
    {"technology": "Ni-63 betavoltaic", "measured": "microwatt to milliwatt per device",
     "conversion": "semiconductor beta capture, a few %", "status": "commercial niche",
     "specific_thermal_w_per_g": 1e-6,
     "citation": "public betavoltaic literature", "boundary": "deposited beta power to electrical output"},
    {"technology": "Tritium betavoltaic", "measured": "microwatt per device, low power density",
     "conversion": "beta capture", "status": "commercial niche",
     "specific_thermal_w_per_g": 3e-7,
     "citation": "public betavoltaic literature", "boundary": "device terminals"},
]

SPECULATIVE_CLAIMS = {
    "vacuum": {"reservoir": "quantum vacuum / zero-point energy", "density_j_m3": 1e-9, "accessible": False,
               "note": "the cosmological-constant energy density is ~1e-9 J/m^3 and is not extractable as a net source in known physics"},
    "black_hole": {"reservoir": "black-hole rotational or mass energy", "density_j_m3": None, "accessible": False,
                   "note": "accretion/Penrose energy is real but needs a pre-existing compact object and infalling mass; the reservoir must be declared"},
    "particle": {"reservoir": "unspecified new particles", "density_j_m3": None, "accessible": False,
                 "note": "a claim must state the particle, coupling, production channel and a detectable signature"},
}
