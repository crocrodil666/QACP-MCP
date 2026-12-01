"""Greedy storage dispatch screen (no network, no secrets)."""
import math


def run(payload: dict) -> dict:
    load = [float(x) for x in payload.get("load_mw", [])]
    gen = [float(x) for x in payload.get("generation_mw", [])]
    if not load or len(load) != len(gen):
        raise ValueError("load_mw and generation_mw must be equal-length, non-empty lists")
    cap = float(payload.get("battery_mwh", 0.0))
    power = float(payload.get("battery_mw", 0.0))
    rte = float(payload.get("rte", 0.90))
    eff = math.sqrt(max(0.01, rte))
    soc = cap * 0.5
    unmet, delivered, curtailed = 0.0, 0.0, 0.0
    for l, g in zip(load, gen):
        net = g - l
        hour_unmet = 0.0
        if net >= 0:
            charge = min(net, power, max(0.0, (cap - soc) / eff))
            soc += charge * eff
            curtailed += net - charge
        else:
            need = -net
            discharge = min(need, power, soc * eff)
            soc -= discharge / eff
            hour_unmet = need - discharge
            unmet += hour_unmet
        delivered += l - hour_unmet
    return {"summary": f"{unmet:.2f} MWh unmet, {curtailed:.2f} MWh curtailed",
            "data": {"unmet_mwh": unmet, "delivered_mwh": delivered, "curtailed_mwh": curtailed,
                     "peak_mw": max(load), "final_soc_mwh": soc, "units": "MW / MWh"},
            "assumptions": ["greedy rule", "no forecast", "sqrt round-trip efficiency split"]}
