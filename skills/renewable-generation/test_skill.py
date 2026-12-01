from skill import run


def test_pv():
    out = run({"capacity_kw": 1000, "irradiance_wm2": [0, 500, 1000], "temp_c": [20, 20, 20]})
    assert out["data"]["power_kw"][0] == 0
    assert 0 < out["data"]["energy_mwh"] < 3


def test_rejects_empty():
    try:
        run({"capacity_kw": 100})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
