from skill import run


def test_balmer_alpha():
    out = run({"n_lower": 2, "n_upper": 3})
    assert abs(out["data"]["wavelength_nm"] - 656.1) < 1.0


def test_order():
    try:
        run({"n_lower": 3, "n_upper": 2})
    except ValueError:
        return
    raise AssertionError("expected ValueError")
