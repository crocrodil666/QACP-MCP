from skill import run


def test_capacity_factor():
    out = run({"generation_twh": 89.0, "capacity_gw": 13.6, "year_hours": 8760})
    assert 0.7 < out["data"]["capacity_factor"] < 0.8


def test_requires_capacity():
    try:
        run({"generation_twh": 10})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
