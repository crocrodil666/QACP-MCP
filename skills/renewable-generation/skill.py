"""PV output model: P = C * G/1000 * PR * thermal derate."""


def run(payload: dict) -> dict:
    cap = float(payload.get("capacity_kw", 0.0))
    ghi = [float(x) for x in payload.get("irradiance_wm2", [])]
    temp = [float(x) for x in payload.get("temp_c", [20.0] * len(ghi))]
    if cap <= 0 or not ghi:
        raise ValueError("capacity_kw > 0 and irradiance_wm2 are required")
    pr = float(payload.get("performance_ratio", 0.85))
    power = []
    for i, g in enumerate(ghi):
        g = max(0.0, g)
        cell = temp[i] + (45.0 - 20.0) / 800.0 * g
        derate = max(0.0, 1.0 - 0.0035 * (cell - 25.0))
        power.append(cap * g / 1000.0 * pr * derate)
    energy_mwh = sum(power) / 1000.0
    return {"summary": f"{energy_mwh:.2f} MWh from {cap:.0f} kWp",
            "data": {"energy_mwh": energy_mwh,
                     "capacity_factor": sum(power) / cap / len(power),
                     "power_kw": power, "units": "kW / MWh"},
            "assumptions": ["NOCT 45 C", "gamma -0.35%/C", "PR as supplied"]}
