"""Rydberg reference calculation for hydrogen-like transitions."""
RYDBERG_EV = 13.605693122994
HC_EV_NM = 1239.841984


def run(payload: dict) -> dict:
    n1 = int(payload.get("n_lower", 0))
    n2 = int(payload.get("n_upper", 0))
    if n1 < 1 or n2 <= n1:
        raise ValueError("require 1 <= n_lower < n_upper")
    energy = RYDBERG_EV * (1 / n1 ** 2 - 1 / n2 ** 2)
    lam = HC_EV_NM / energy
    series = {1: "Lyman", 2: "Balmer", 3: "Paschen"}.get(n1, "higher")
    return {"summary": f"{series} transition {n1}->{n2}: {lam:.2f} nm",
            "data": {"energy_ev": energy, "wavelength_nm": lam, "series": series,
                     "units": "eV, nm"},
            "assumptions": ["ideal hydrogen", "infinitely heavy nucleus"]}
