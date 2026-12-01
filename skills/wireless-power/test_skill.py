from skill import run


def test_efficiency():
    out = run({"k": 0.2, "freq_hz": 85000, "l_h": 1e-4, "r_ohm": 0.1, "rload_ohm": 10})
    assert 0 < out["data"]["efficiency"] < 1


def test_bad_k():
    try:
        run({"k": 2})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
