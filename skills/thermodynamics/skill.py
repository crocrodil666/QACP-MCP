"""Energy-balance closure for a thermal/electrical control volume."""


def run(payload: dict) -> dict:
    pin = float(payload.get("input_w", 0.0))
    pout = float(payload.get("output_w", 0.0))
    loss = float(payload.get("loss_w", 0.0))
    stored = float(payload.get("stored_delta_w", 0.0))
    residual = pin - pout - loss - stored
    tol = 0.02 * max(1.0, abs(pin))
    return {"summary": f"residual {residual:.3f} W ({'closed' if abs(residual) <= tol else 'open'})",
            "data": {"residual_w": residual, "closed": abs(residual) <= tol,
                     "efficiency": pout / pin if pin else None, "units": "W"},
            "assumptions": ["steady state", "2% closure tolerance"]}
