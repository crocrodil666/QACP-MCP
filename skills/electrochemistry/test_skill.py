from skill import run


def test_fade():
    caps = [2.0 - 0.004 * (i ** 0.5) for i in range(50)]
    out = run({"cycles": list(range(50)), "capacity_ah": caps})
    assert out["data"]["rmse"] < 1e-6
    assert out["data"]["cycle_life_80pct"] > 0


def test_requires_points():
    try:
        run({"cycles": [1], "capacity_ah": [2]})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
