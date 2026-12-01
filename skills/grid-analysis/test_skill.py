from skill import run


def test_dispatch():
    out = run({"load_mw": [1, 2, 3], "generation_mw": [0, 3, 0],
               "battery_mwh": 2, "battery_mw": 1, "rte": 1.0})
    assert out["data"]["units"] == "MW / MWh"
    assert out["data"]["unmet_mwh"] == 1.0


def test_rejects_mismatch():
    try:
        run({"load_mw": [1], "generation_mw": []})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
