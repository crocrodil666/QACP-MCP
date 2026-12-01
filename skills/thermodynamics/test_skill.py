from skill import run


def test_closed():
    out = run({"input_w": 100, "output_w": 40, "loss_w": 60, "stored_delta_w": 0})
    assert out["data"]["closed"] is True


def test_open():
    out = run({"input_w": 100, "output_w": 120, "loss_w": 0, "stored_delta_w": 0})
    assert out["data"]["closed"] is False
