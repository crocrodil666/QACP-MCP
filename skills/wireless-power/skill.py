"""Two-coil inductive link (series R-L, AC steady state)."""
import math


def run(payload: dict) -> dict:
    k = float(payload.get("k", 0.0))
    f = float(payload.get("freq_hz", 85000))
    l = float(payload.get("l_h", 1e-4))
    r = float(payload.get("r_ohm", 0.1))
    rload = float(payload.get("rload_ohm", 10.0))
    v = float(payload.get("v_in", 10.0))
    if not 0 < k <= 1 or f <= 0 or rload <= 0:
        raise ValueError("0 < k <= 1, f > 0, rload > 0 required")
    w = 2 * math.pi * f
    m = k * l
    xm = w * m
    z2 = r + rload
    i1 = v / (r + xm ** 2 / z2)
    i2 = xm * i1 / z2
    p_in = v * i1
    p_out = i2 ** 2 * rload
    return {"summary": f"efficiency {p_out / p_in:.3f} at k={k}",
            "data": {"efficiency": p_out / p_in, "output_w": p_out, "input_w": p_in,
                     "loss_w": p_in - p_out, "units": "W"},
            "assumptions": ["matched coils L1=L2", "coil-terminal boundary",
                            "no inverter/rectifier"]}
