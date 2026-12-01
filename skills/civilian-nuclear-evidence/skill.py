"""Energy accounting for published civilian nuclear generation."""


def run(payload: dict) -> dict:
    gen = float(payload.get("generation_twh", 0.0))
    cap = float(payload.get("capacity_gw", 0.0))
    hours = float(payload.get("year_hours", 8760))
    if cap <= 0:
        raise ValueError("capacity_gw must be positive")
    possible = cap * hours / 1000.0
    cf = gen / possible if possible else 0.0
    thermal_pj = gen * 3.6 * (1.0 / 0.33)
    return {"summary": f"capacity factor {cf:.3f}; ~{thermal_pj:.0f} PJ thermal at 33% efficiency",
            "data": {"capacity_factor": cf, "thermal_energy_pj": thermal_pj,
                     "generation_twh": gen, "possible_twh": possible, "units": "TWh, PJ"},
            "assumptions": ["published net generation is measured/reported",
                            "33% conversion efficiency is an explicit assumption"]}
