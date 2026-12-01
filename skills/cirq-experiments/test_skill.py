from skill import run


def test_bell():
    out = run({"shots": 200, "seed": 3})
    assert out["data"]["state_fidelity"] > 0.999
    assert out["data"]["backend"] == "cirq.Simulator"


def test_shot_bounds():
    try:
        run({"shots": 1})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
