"""Sqrt-time capacity fade fit (pure Python, least squares on a grid)."""
import math


def run(payload: dict) -> dict:
    cycles = [float(x) for x in payload.get("cycles", [])]
    caps = [float(x) for x in payload.get("capacity_ah", [])]
    if len(cycles) < 3 or len(cycles) != len(caps):
        raise ValueError("need at least 3 paired points")
    y0 = caps[0]
    ys = [c / y0 for c in caps]
    best = None
    for i in range(1, 2000):
        a = i * 1e-4
        # closed-form intercept for y = 1 - a*sqrt(n) - b
        b = sum(1.0 - a * math.sqrt(n) - y for n, y in zip(cycles, ys)) / len(ys)
        rmse = math.sqrt(sum((1.0 - a * math.sqrt(n) - b - y) ** 2 for n, y in zip(cycles, ys)) / len(ys))
        if best is None or rmse < best[0]:
            best = (rmse, a, b)
    rmse, a, b = best
    eol = ((0.2 - b) / a) ** 2 if a > 0 and 0.2 - b > 0 else None
    return {"summary": f"sqrt fade fit rmse {rmse:.5f}; 80% at {eol} cycles",
            "data": {"a": a, "b": b, "rmse": rmse, "cycle_life_80pct": eol,
                     "initial_capacity_ah": y0},
            "assumptions": ["sqrt-time fade", "single cell history", "extrapolation beyond data"]}
