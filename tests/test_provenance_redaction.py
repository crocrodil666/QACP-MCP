"""Provenance redaction tests.

Credentials supplied as query parameters (the optional EIA API key is the real
world case) must never reach the stored source record or the provenance URL.
Everything else has to survive untouched so a finding stays reproducible.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.provenance import _sanitize_query, _sanitize_url  # noqa: E402


def test_secret_query_params_are_redacted():
    out = _sanitize_query({"api_key": "SEKRET-VALUE", "frequency": "hourly",
                           "respondent": "IESO", "offset": 0})
    assert out["api_key"] == "[redacted]"
    assert out["frequency"] == "hourly"
    assert out["respondent"] == "IESO"
    assert out["offset"] == 0


def test_secret_key_variants_are_redacted():
    out = _sanitize_query({"apikey": "a", "access_token": "b", "PASSWORD": "c",
                           "client_secret": "d", "latitude": 43.65})
    for key in ("apikey", "access_token", "PASSWORD", "client_secret"):
        assert out[key] == "[redacted]"
    assert out["latitude"] == 43.65


def test_url_query_values_are_redacted():
    url = ("https://api.eia.gov/v2/electricity/rto/region-data/data"
           "?api_key=SEKRET-VALUE&frequency=hourly&data[0]=value")
    clean = _sanitize_url(url)
    assert "SEKRET-VALUE" not in clean
    assert "api_key=[redacted]" in clean
    assert "frequency=hourly" in clean
    assert "data[0]=value" in clean


def test_url_without_query_is_untouched():
    url = "https://www.ieso.ca/Power-Data/Data-Directory"
    assert _sanitize_url(url) == url


def test_empty_query_map_is_safe():
    assert _sanitize_query(None) == {}
    assert _sanitize_query({}) == {}
