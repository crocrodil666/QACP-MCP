"""Grid and renewables tools (10). Read-only analysis; dispatch is simulated."""
from __future__ import annotations

from typing import Any

import numpy as np

from .. import connectors, energy
from ..charts import chart, downsample, series
from ..registry import tool
from .common import env


@tool("normalize_timeseries", "Validate, resample and normalize a power/energy time series.",
      ("grid", "timeseries"))
def normalize_timeseries(values: list[float], unit: str = "MW", target: str = "per_unit",
                         dt_hours: float = 1.0, timestamps: list[str] | None = None) -> dict[str, Any]:
    r = energy.normalize(values, target, dt_hours)
    labels = timestamps if timestamps else [str(i) for i in range(r["n"])]
    lab, vals = downsample(labels, r["values"])
    return env(f"Normalized {r['n']} points ({r['duration_hours']:.0f} h): mean {r['mean']:.3f}, "
               f"peak {r['peak']:.3f}, load factor {r['load_factor']:.3f} [{r['unit']}].",
               data={**r, "input_unit": unit},
               chart=chart("Normalized series", lab, [series("value", vals, r["unit"])]),
               warnings=["normalization is arithmetic only; it does not validate the meter"])


@tool("align_load_and_weather", "Align load and weather series on exact matching timestamps.",
      ("grid", "timeseries"))
def align_load_and_weather(load: list[float], load_timestamps: list[str], irradiance: list[float],
                           weather_timestamps: list[str]) -> dict[str, Any]:
    if len(load) != len(load_timestamps) or len(irradiance) != len(weather_timestamps):
        raise ValueError("load/irradiance values must match their timestamp lists")
    r = energy.align_series(load_timestamps, load, weather_timestamps, irradiance)
    lab, lv = downsample(r["timestamps"], r["load"])
    _, wv = downsample(r["timestamps"], r["weather"])
    return env(f"Aligned {r['overlap_hours']} overlapping hours "
               f"(load coverage {r['load_coverage']:.1%}, weather coverage {r['weather_coverage']:.1%}).",
               data=r, warnings=["only exact hour matches are aligned; no interpolation"],
               chart=chart("Aligned load and irradiance", lab,
                           [series("load", lv, "MW"), series("irradiance", wv, "W/m2")]),
               next_steps=["simulate_pv_output", "simulate_microgrid"])


@tool("forecast_demand", "Forecast hourly demand with a seasonal-naive or ridge baseline.",
      ("grid", "forecast"))
def forecast_demand(history: list[float], horizon_hours: int = 24, method: str = "ridge") -> dict[str, Any]:
    if not 1 <= horizon_hours <= 720:
        raise ValueError("horizon_hours must be 1..720")
    method = method.lower()
    if method == "persistence":
        pred = energy.forecast_persistence(history, horizon_hours)
    elif method == "ridge":
        pred = energy.forecast_ridge(history, horizon_hours)
    else:
        raise ValueError("method must be 'ridge' or 'persistence'")
    naive = energy.forecast_persistence(history, min(len(history), 168))
    tail = [float(x) for x in history][-len(naive):]
    mape = float(np.mean(np.abs(np.subtract(tail, naive)) / np.clip(np.abs(tail), 1e-9, None))) * 100
    return env(f"{method} forecast over {horizon_hours} h: min {min(pred):.1f}, max {max(pred):.1f}. "
               f"In-sample persistence error reference {mape:.1f}%.",
               data={"forecast": pred, "method": method, "horizon_hours": horizon_hours,
                     "reference_mape_pct": mape, "kind": "forecast"},
               chart=chart(f"{method} demand forecast", [f"+{i+1}h" for i in range(horizon_hours)],
                           [series("forecast", pred, "MW")], x_unit="hour"),
               warnings=["forecasts are model outputs, not measurements"],
               next_steps=["score_supply_reliability"])



@tool("simulate_pv_output", "Model PV output from NASA POWER irradiance (or a supplied irradiance series).",
      ("grid", "solar", "simulation"))
def simulate_pv_output(capacity_kw: float = 1000.0, irradiance_wm2: list[float] | None = None,
                       temp_c: list[float] | None = None, performance_ratio: float = 0.85,
                       lat: float = 43.65, lon: float = -79.38, start: str = "20240701",
                       end: str = "20240707") -> dict[str, Any]:
    if capacity_kw <= 0:
        raise ValueError("capacity_kw must be positive")
    prov, warnings, labels = [], [], []
    if not irradiance_wm2:
        r = connectors.nasa_power(lat, lon, start, end, ["ALLSKY_SFC_SW_DWN", "T2M"])
        irradiance_wm2 = [float(v or 0) for v in r["series"].get("ALLSKY_SFC_SW_DWN", [])]
        temp_c = [float(v or 20) for v in r["series"].get("T2M", [])]
        labels = r["timestamps"]
        prov.append(r["provenance"])
        warnings += r["warnings"]
    power = energy.pv_power(capacity_kw, irradiance_wm2, temp_c, performance_ratio)
    labels = labels or [str(i) for i in range(len(power))]
    daily: dict[str, list[float]] = {}
    for ts, p in zip(labels, power):
        daily.setdefault(ts[:10], []).append(p)
    days = sorted(daily)
    means = [float(np.mean(daily[d])) / 1000 for d in days]
    cf = float(np.mean(power) / capacity_kw) if capacity_kw else 0.0
    return env(f"Simulated {capacity_kw:,.0f} kW PV: {sum(power)/1000:.1f} MWh over {len(power)} h, "
               f"capacity factor {cf:.2%}.",
               data={"power_kw": power, "timestamps": labels, "capacity_kw": capacity_kw,
                     "performance_ratio": performance_ratio, "capacity_factor": cf,
                     "energy_mwh": sum(power) / 1000, "kind": "simulated",
                     "model": "P = C * G/1000 * PR * thermal derate"},
               chart=chart("Daily mean PV output", days, [series("PV", means, "MW", kind="bar")],
                           chart_type="bar", x_unit="date"),
               provenance=prov, warnings=warnings + ["PV output is a simulation, not metered generation"],
               next_steps=["simulate_microgrid", "optimize_storage_dispatch"])


@tool("estimate_wind_output", "Estimate wind turbine output with a power curve and wind shear.",
      ("grid", "wind", "simulation"))
def estimate_wind_output(capacity_kw: float = 1000.0, wind_speeds_ms: list[float] | None = None,
                         hub_height_m: float = 80.0, measured_height_m: float = 10.0,
                         cut_in_ms: float = 3.0, rated_ms: float = 12.0,
                         cut_out_ms: float = 25.0) -> dict[str, Any]:
    if capacity_kw <= 0:
        raise ValueError("capacity_kw must be positive")
    prov, warnings = [], []
    if not wind_speeds_ms:
        r = connectors.nasa_power(43.65, -79.38, "20240701", "20240707", ["WS10M"])
        wind_speeds_ms = [float(v or 0) for v in r["series"].get("WS10M", [])]
        prov.append(r["provenance"])
        warnings += r["warnings"]
    power = energy.wind_power(capacity_kw, wind_speeds_ms, hub_height_m, measured_height_m,
                              cut_in_ms, rated_ms, cut_out_ms)
    cf = float(np.mean(power) / capacity_kw) if capacity_kw else 0.0
    return env(f"Simulated {capacity_kw:,.0f} kW wind: {sum(power)/1000:.1f} MWh, capacity factor {cf:.2%}.",
               data={"power_kw": power, "capacity_factor": cf, "kind": "simulated",
                     "model": "IEC-style cubic power curve with power-law shear"},
               chart=chart("Simulated wind output", [str(i) for i in range(len(power))],
                           [series("wind", power, "kW")], x_unit="hour"),
               provenance=prov, warnings=warnings + ["wind output is a simulation"])


@tool("simulate_microgrid", "Run a synthetic microgrid with PV, wind, storage and dispatch.",
      ("grid", "microgrid", "simulation"))
def simulate_microgrid(load_kw: list[float], pv_kw: list[float] | None = None,
                       wind_kw: list[float] | None = None, battery_mwh: float = 2.0,
                       battery_mw: float = 0.5, rte: float = 0.90,
                       dispatch: str = "optimized") -> dict[str, Any]:
    if not load_kw:
        raise ValueError("load_kw must be non-empty")
    n = len(load_kw)
    pv = list(pv_kw or [0.0] * n)
    wind = list(wind_kw or [0.0] * n)
    if len(pv) != n or len(wind) != n:
        raise ValueError("pv_kw and wind_kw must match the load length")
    generation = [p / 1000 + w / 1000 for p, w in zip(pv, wind)]
    load = [float(x) / 1000 for x in load_kw]
    fn = energy.dispatch_optimized if dispatch == "optimized" else energy.dispatch_greedy
    d = fn(load, generation, battery_mwh, battery_mw, rte)
    peak = energy.peak_reduction(load, d["delivered"])
    rel = energy.reliability(load, d["delivered"])
    lab, lv = downsample([str(i) for i in range(n)], load)
    _, nets = downsample([str(i) for i in range(n)], d["delivered"])
    return env(f"Microgrid ({dispatch}): {peak['peak_reduction_pct']:.1f}% peak reduction, "
               f"{sum(d['unmet']):.2f} MWh unmet, {sum(d['losses']):.2f} MWh battery losses.",
               data={"dispatch": {k: d[k] for k in ("charge", "discharge", "unmet", "losses", "soc", "final_soc_mwh")},
                     "peak": peak, "reliability": rel, "battery_mwh": battery_mwh,
                     "battery_mw": battery_mw, "kind": "simulated", "rule": dispatch},
               chart=chart("Microgrid load vs delivered", lab,
                           [series("load", lv, "MW"), series("delivered", nets, "MW")], x_unit="hour"),
               warnings=["simulation only; no real grid control is performed"])


@tool("optimize_storage_dispatch", "Linear-program battery dispatch against a load and generation series.",
      ("grid", "storage", "optimization"))
def optimize_storage_dispatch(load: list[float], generation: list[float], battery_mwh: float = 4.0,
                              battery_mw: float = 1.0, rte: float = 0.90,
                              initial_soc: float = 0.5, objective: str = "unmet") -> dict[str, Any]:
    if objective not in {"unmet", "peak"}:
        raise ValueError("objective must be 'unmet' or 'peak'")
    fn = energy.dispatch_peak if objective == "peak" else energy.dispatch_optimized
    d = fn(load, generation, battery_mwh, battery_mw, rte, initial_soc)
    net = d.get("net_import") or [l - dis + ch for l, dis, ch in
                                  zip(load, d["discharge"], d["charge"])]
    peak = energy.peak_reduction(load, net)
    return env(f"LP dispatch ({objective} objective): {peak['peak_reduction_pct']:.1f}% peak reduction, "
               f"{sum(d['unmet']):.2f} MWh unmet, {sum(d['losses']):.2f} MWh losses.",
               data={"result": d, "peak": peak, "kind": "simulated", "objective": objective,
                     "variables": "charge, discharge, curtail, unmet per hour"},
               chart=chart("Optimized dispatch", [str(i) for i in range(len(load))],
                           [series("charge", d["charge"], "MW"), series("discharge", d["discharge"], "MW"),
                            series("unmet", d["unmet"], "MW")], x_unit="hour"),
               warnings=["LP optimality is with respect to the stated objective and constraints only"])



@tool("compare_generation_mix", "Compare energy, capacity factor and cost across generation scenarios.",
      ("grid", "comparison"))
def compare_generation_mix(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    if not scenarios:
        raise ValueError("provide at least one scenario")
    rows = []
    for s in scenarios:
        name = str(s.get("name", "scenario"))
        energy_mwh = float(s.get("energy_mwh", 0))
        capacity_mw = float(s.get("capacity_mw", 0) or 0)
        cost = float(s.get("capex_usd", 0))
        opex = float(s.get("opex_usd_per_year", 0))
        lifetime = float(s.get("lifetime_years", 20) or 20)
        hours = float(s.get("hours", 8760) or 8760)
        cf = energy_mwh / (capacity_mw * hours) if capacity_mw else 0.0
        lcoe = ((cost + opex * lifetime) / (energy_mwh * lifetime)) if energy_mwh else None
        rows.append({"name": name, "energy_mwh": energy_mwh, "capacity_mw": capacity_mw,
                     "capacity_factor": cf, "lcoe_usd_per_mwh": lcoe,
                     "co2_kg_per_mwh": s.get("co2_kg_per_mwh")})
    total = sum(r["energy_mwh"] for r in rows) or 1.0
    for r in rows:
        r["share_pct"] = r["energy_mwh"] / total * 100
    return env(f"Compared {len(rows)} generation scenarios, total {total:,.1f} MWh.",
               data={"scenarios": rows, "total_mwh": total},
               chart=chart("Scenario energy", [r["name"] for r in rows],
                           [series("energy", [r["energy_mwh"] for r in rows], "MWh", kind="bar")],
                           chart_type="bar"),
               warnings=["LCOE is a simple levelized screen; financing, taxes and curtailment are excluded"])


@tool("estimate_peak_reduction", "Compute peak and energy reduction between a baseline and a net series.",
      ("grid", "metrics"))
def estimate_peak_reduction(baseline: list[float], net: list[float]) -> dict[str, Any]:
    r = energy.peak_reduction(baseline, net)
    n = min(len(baseline), len(net))
    lab, bv = downsample([str(i) for i in range(n)], baseline[:n])
    _, nv = downsample([str(i) for i in range(n)], net[:n])
    return env(f"Peak reduced {r['peak_reduction']:.2f} ({r['peak_reduction_pct']:.1f}%).",
               data=r, chart=chart("Baseline vs net load", lab,
                                   [series("baseline", bv, "MW"), series("net", nv, "MW")]))


@tool("score_supply_reliability", "Score loss-of-load hours, unserved energy and reliability index.",
      ("grid", "reliability"))
def score_supply_reliability(load: list[float], supply: list[float],
                             dt_hours: float = 1.0) -> dict[str, Any]:
    r = energy.reliability(load, supply, dt_hours)
    return env(f"Reliability index {r['reliability_index']:.4f}; {r['loss_of_load_hours']} loss-of-load hours, "
               f"{r['energy_unmet_mwh']:.2f} MWh unmet.",
               data=r, warnings=["aggregate historical/synthetic data only; not a security-of-supply study"])
