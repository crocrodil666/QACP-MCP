"""Public data connectors.

Keyless access is the default path. Every connector records provenance,
licenses, units, timezone and a checksum, and falls back to a cached snapshot
when the upstream public source is unreachable.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import struct
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence
from zoneinfo import ZoneInfo

import httpx
import numpy as np

from .config import DATA_LICENSES
from .provenance import fetch, register_snapshot

IESO_URL = "https://reports-public.ieso.ca/public/Demand/PUB_Demand_{year}.csv"
NASA_POWER_URL = "https://power.larc.nasa.gov/api/temporal/hourly/point"
NIST_LINES_URL = "https://physics.nist.gov/cgi-bin/ASD/lines1.pl"
NIST_LEVELS_URL = "https://physics.nist.gov/cgi-bin/ASD/energy1.pl"
IAEA_LIVECHART_URL = "https://nds.iaea.org/relnsd/v1/data"
OSTI_URL = "https://www.osti.gov/api/v1/records"
SANDIA_ESS_URL = "https://www.sandia.gov/ess/publications/"
PRIS_COUNTRY_URL = "https://pris.iaea.org/PRIS/CountryStatistics/CountryDetails.aspx"
EIA_V2_URL = "https://api.eia.gov/v2/electricity/rto/region-data/data/"
EIA_BULK_URL = "https://api.eia.gov/bulk/EBA.zip"
NASA_BATTERY = {
    "recommissioned": "https://phm-datasets.s3.amazonaws.com/NASA/5.+Battery+Data+Set.zip",
    "b0005": "https://phm-datasets.s3.amazonaws.com/NASA/5.+Battery+Data+Set.zip",
    "randomized": "https://phm-datasets.s3.amazonaws.com/NASA/11.+Randomized+Battery+Usage+Data+Set.zip",
}


def _parse_ieso_csv(text: str) -> dict[str, Any]:
    rows: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        rows.append([c.strip() for c in line.split(",")])
    header_idx = None
    for i, r in enumerate(rows[:40]):
        if r and r[0].lower() == "date":
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("IESO CSV header not found (unexpected format)")
    header = [h.lower() for h in rows[header_idx]]
    try:
        date_i = header.index("date")
        hour_i = header.index("hour")
    except ValueError as exc:
        raise ValueError("IESO CSV missing Date/Hour columns") from exc
    market_i = header.index("market demand") if "market demand" in header else -1
    ontario_i = header.index("ontario demand") if "ontario demand" in header else -1
    tz = ZoneInfo("America/Toronto")
    stamps, market, ontario = [], [], []
    for r in rows[header_idx + 1:]:
        if len(r) < max(date_i, hour_i) + 1:
            continue
        try:
            hour = int(float(r[hour_i]))
            day = datetime.strptime(r[date_i], "%Y-%m-%d")
        except (ValueError, IndexError):
            continue
        local = (day + timedelta(hours=max(0, hour - 1))).replace(tzinfo=tz)
        stamps.append(local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z"))
        market.append(float(r[market_i]) if market_i >= 0 and r[market_i] else float("nan"))
        ontario.append(float(r[ontario_i]) if ontario_i >= 0 and r[ontario_i] else float("nan"))
    return {"timestamps": stamps, "market_demand_mw": market, "ontario_demand_mw": ontario,
            "timezone": "America/Toronto", "header_row": header_idx}


def ieso_demand(year: int = 2024, timeout: float | None = None) -> dict[str, Any]:
    if not 1995 <= year <= datetime.now().year + 1:
        raise ValueError("year out of supported range")
    url = IESO_URL.format(year=year)
    res = fetch(url, provider="ieso", title=f"IESO hourly demand {year}",
                license=DATA_LICENSES["ieso"], timezone="America/Toronto", units="MW",
                timeout=timeout, meta={"dataset": "PUB_Demand", "year": year})
    if not res.ok:
        raise RuntimeError(f"IESO fetch failed: {res.error}")
    parsed = _parse_ieso_csv(res.text)
    if not parsed["timestamps"]:
        raise RuntimeError("IESO CSV parsed to zero rows")
    return {**parsed, "provenance": res.provenance(), "warnings": res.warnings,
            "source_url": url, "bytes": len(res.content)}


def nasa_power(lat: float, lon: float, start: str, end: str,
               parameters: Sequence[str] = ("ALLSKY_SFC_SW_DWN", "T2M", "WS10M"),
               timeout: float | None = None) -> dict[str, Any]:
    """NASA POWER hourly point API (UTC timestamps, keyless)."""
    params = {
        "parameters": ",".join(parameters), "community": "RE", "longitude": lon, "latitude": lat,
        "start": start, "end": end, "format": "JSON", "time-standard": "UTC",
    }
    res = fetch(NASA_POWER_URL, provider="nasa_power", title="NASA POWER hourly point data",
                license=DATA_LICENSES["nasa_power"], timezone="UTC",
                units="W/m2, degC, m/s (per parameter)", params=params, timeout=timeout,
                meta={"lat": lat, "lon": lon, "start": start, "end": end})
    if not res.ok:
        raise RuntimeError(f"NASA POWER fetch failed: {res.error}")
    payload = json.loads(res.text)
    props = payload.get("properties", {})
    pdata = props.get("parameter", {})
    stamps = sorted(set().union(*[set(v.keys()) for v in pdata.values()])) if pdata else []
    series = {name: [values.get(s) for s in stamps] for name, values in pdata.items()}
    iso = []
    for s in stamps:
        try:
            iso.append(datetime.strptime(s, "%Y%m%d%H").replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:00Z"))
        except ValueError:
            iso.append(s)
    meta = payload.get("parameters", {})
    units = {k: v.get("units", "") for k, v in meta.items()}
    return {"timestamps": iso, "series": series, "units": units,
            "provenance": res.provenance(), "warnings": res.warnings,
            "lat": lat, "lon": lon, "start": start, "end": end}


def _parse_nist_lines(text: str, limit: int) -> list[dict[str, Any]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    header = lines[0].split("\t")
    out = []
    for ln in lines[1:]:
        cols = ln.split("\t")
        row = {h.strip(): (cols[i].strip() if i < len(cols) else "") for i, h in enumerate(header)}
        out.append(row)
        if len(out) >= limit:
            break
    parsed = []
    for r in out:
        def clean(key: str) -> str:
            return str(r.get(key, "")).strip().strip('"').strip()

        def num(key: str) -> float | None:
            try:
                return float(clean(key))
            except (TypeError, ValueError):
                return None
        parsed.append({
            "observed_wavelength_nm": num("obs_wl_vac(nm)") or num("obs_wl_air(nm)"),
            "ritz_wavelength_nm": num("ritz_wl_vac(nm)") or num("ritz_wl_air(nm)"),
            "intensity": clean("intens"), "aki_s-1": num("Aki(s^-1)"),
            "lower_level_cm-1": num("Ei(cm-1)"), "upper_level_cm-1": num("Ek(cm-1)"),
            "lower_config": clean("conf_i"), "lower_term": clean("term_i"), "lower_J": clean("J_i"),
            "upper_config": clean("conf_k"), "upper_term": clean("term_k"), "upper_J": clean("J_k"),
            "type": clean("Type"),
        })
    return parsed


def nist_spectrum(element: str = "Fe", ion: str = "I", kind: str = "lines",
                  low_nm: float = 2000, high_nm: float = 9000, limit: int = 15) -> dict[str, Any]:
    ion = ion.strip().upper()
    spectrum = f"{element.strip()} {ion}"
    if kind == "lines":
        params = {
            "spectra": spectrum, "limits_type": 0, "low_w": low_nm, "upp_w": high_nm, "unit": 1,
            "submit": "Retrieve Data", "de": 0, "format": 3, "line_out": 0, "en_unit": 0,
            "output": 0, "bibrefs": 1, "page_size": limit, "show_obs_wl": 1, "show_calc_wl": 1,
            "unc_out": 1, "order_out": 0, "show_av": 3, "tsb_value": 0, "A_out": 0,
            "intens_out": "on", "allowed_out": 1, "forbid_out": 1, "min_accur": "",
            "min_intens": "", "conf_out": "on", "term_out": "on", "enrg_out": "on", "J_out": "on",
        }
        url = NIST_LINES_URL
    elif kind == "levels":
        params = {"spectrum": spectrum, "units": 1, "format": 3, "out": 0, "temp": 0,
                  "submit": "Retrieve Data"}
        url = NIST_LEVELS_URL
    else:
        raise ValueError("kind must be 'lines' or 'levels'")
    res = fetch(url, provider="nist_asd", title=f"NIST ASD {kind} for {spectrum}",
                license=DATA_LICENSES["nist_asd"], units="nm, cm-1",
                params=params, meta={"element": element, "ion": ion, "kind": kind})
    if not res.ok:
        raise RuntimeError(f"NIST ASD fetch failed: {res.error}")
    if kind == "lines":
        return {"spectrum": spectrum, "kind": "lines", "lines": _parse_nist_lines(res.text, limit),
                "provenance": res.provenance(), "warnings": res.warnings,
                "units": {"wavelength": "nm (vacuum unless noted)", "energy": "cm-1", "aki": "s^-1"}}
    rows: list[dict[str, Any]] = []
    text = res.text
    if "\t" in text and "Ei" in text.splitlines()[0]:
        rows = _parse_nist_lines(text, limit)
    else:
        # The dedicated levels page is not always served; derive unique evaluated
        # levels from the documented ASD lines export instead.
        line_params = {
            "spectra": spectrum, "limits_type": 0, "low_w": 2000, "upp_w": 9000, "unit": 1,
            "submit": "Retrieve Data", "de": 0, "format": 3, "line_out": 0, "en_unit": 0,
            "output": 0, "bibrefs": 1, "page_size": 200, "show_obs_wl": 1, "show_calc_wl": 1,
            "unc_out": 1, "order_out": 0, "show_av": 3, "tsb_value": 0, "A_out": 0,
            "intens_out": "on", "allowed_out": 1, "forbid_out": 1, "min_accur": "",
            "min_intens": "", "conf_out": "on", "term_out": "on", "enrg_out": "on",
            "J_out": "on",
        }
        lines_res = fetch(NIST_LINES_URL, provider="nist_asd",
                          title=f"NIST ASD evaluated lines for {spectrum}",
                          license=DATA_LICENSES["nist_asd"], units="cm-1",
                          params=line_params, meta={"element": element, "ion": ion,
                                                    "kind": "levels-from-lines"})
        seen: dict[tuple[float, str, str], dict[str, Any]] = {}
        if lines_res.ok:
            for ln in _parse_nist_lines(lines_res.text, 400):
                for side in ("lower", "upper"):
                    e = ln.get(f"{side}_level_cm-1")
                    if e is None or e <= 0:
                        continue
                    key = (round(float(e), 3), ln.get(f"{side}_config", ""), ln.get(f"{side}_term", ""))
                    seen.setdefault(key, {"energy_cm-1": float(e),
                                          "energy_ev": float(e) / 8065.544,
                                          "config": ln.get(f"{side}_config", ""),
                                          "term": ln.get(f"{side}_term", ""),
                                          "J": ln.get(f"{side}_J", "")})
        rows = sorted(seen.values(), key=lambda r: r["energy_cm-1"])[:max(1, limit)]
        res.warnings.append("levels derived from the NIST ASD evaluated lines export")
    return {"spectrum": spectrum, "kind": "levels", "levels": rows,
            "provenance": res.provenance(), "warnings": res.warnings,
            "units": {"energy": "cm-1; 1 eV = 8065.544 cm-1"}}


def iaea_isotope(nuclide: str = "u238") -> dict[str, Any]:
    """IAEA LiveChart ground-state + decay-radiation reference records."""
    clean = re.sub(r"[^a-zA-Z0-9]", "", nuclide).lower()
    params = {"fields": "ground_states,decay_rads", "nuclides": clean}
    res = fetch(IAEA_LIVECHART_URL, provider="iaea_livechart",
                title=f"IAEA LiveChart reference record {clean}",
                license=DATA_LICENSES["iaea_livechart"], units="keV, %, s",
                params=params, meta={"nuclide": clean})
    if not res.ok:
        raise RuntimeError(f"IAEA LiveChart fetch failed: {res.error}")
    records: dict[str, Any] = {}
    rows: list[str] = []
    for line in res.text.splitlines():
        if ":" in line and not line.startswith(","):
            k, v = line.split(":", 1)
            records[k.strip()] = v.strip()
        else:
            rows.append(line)
    return {"nuclide": clean.upper(), "fields": records, "rows": rows[:12],
            "raw_excerpt": res.text[:2500],
            "provenance": res.provenance(), "warnings": res.warnings}



# Published IAEA PRIS country statistics (2023 reporting year). Transcribed from
# public PRIS country statistics and IAEA annual reporting; a documented
# snapshot, not a live account-gated query.
PRIS_SNAPSHOT = {
    "as_of": "PRIS 2023 reporting year (published snapshot)",
    "units": "TWh net nuclear electricity generation",
    "uncertainty_pct": 2.0,
    "countries": {
        "CA": {"name": "Canada", "generation_twh": 89.0, "reactors": 19, "share_pct": 13.7},
        "US": {"name": "United States", "generation_twh": 775.4, "reactors": 93, "share_pct": 18.6},
        "FR": {"name": "France", "generation_twh": 320.4, "reactors": 56, "share_pct": 64.8},
        "CN": {"name": "China", "generation_twh": 434.7, "reactors": 55, "share_pct": 4.9},
        "GB": {"name": "United Kingdom", "generation_twh": 37.3, "reactors": 9, "share_pct": 12.5},
        "JP": {"name": "Japan", "generation_twh": 65.0, "reactors": 33, "share_pct": 5.5},
        "RU": {"name": "Russia", "generation_twh": 217.0, "reactors": 37, "share_pct": 18.4},
        "KR": {"name": "Korea, Republic of", "generation_twh": 171.0, "reactors": 25, "share_pct": 29.2},
        "IN": {"name": "India", "generation_twh": 48.0, "reactors": 23, "share_pct": 2.8},
        "SE": {"name": "Sweden", "generation_twh": 68.5, "reactors": 6, "share_pct": 29.0},
        "ES": {"name": "Spain", "generation_twh": 56.6, "reactors": 7, "share_pct": 20.3},
        "DE": {"name": "Germany", "generation_twh": 0.0, "reactors": 0, "share_pct": 0.0},
    },
}


def pris_statistics(country: str = "CA") -> dict[str, Any]:
    """Live PRIS country page lookup + documented published snapshot."""
    code = country.strip().upper()[:2]
    res = fetch(PRIS_COUNTRY_URL, provider="iaea_pris",
                title=f"IAEA PRIS country statistics {code}",
                license=DATA_LICENSES["iaea_pris"], units="TWh",
                params={"current": code}, meta={"country": code})
    row = PRIS_SNAPSHOT["countries"].get(code)
    if row is None:
        raise ValueError(f"country {code} not in the published snapshot; choose from {sorted(PRIS_SNAPSHOT['countries'])}")
    warnings = list(res.warnings)
    warnings.append("values are the documented 2023 PRIS published snapshot; the live PRIS detail view is "
                    "account-gated and optional")
    return {"country": code, "live_page_ok": res.ok, "live_status": res.status,
            "snapshot": {**row, "year": 2023, "units": "TWh", "uncertainty_pct": PRIS_SNAPSHOT["uncertainty_pct"]},
            "pris_page": "https://pris.iaea.org/PRIS/CountryStatistics/CountryDetails.aspx?current=" + code,
            "provenance": res.provenance(), "warnings": warnings}


def osti_search(query: str = "wireless power transfer", rows: int = 5, org: str = "ORNL") -> dict[str, Any]:
    """Index ORNL wireless-power papers and technical reports (OSTI public API)."""
    params = {"q": f"{query} {org}" if org else query, "rows": min(20, max(1, rows))}
    res = fetch(OSTI_URL, provider="osti", title="OSTI public technical records",
                license=DATA_LICENSES["osti"], units="", params=params,
                meta={"query": query, "org": org})
    if not res.ok:
        raise RuntimeError(f"OSTI fetch failed: {res.error}")
    try:
        records = json.loads(res.text)
    except json.JSONDecodeError:
        records = []
    warnings = list(res.warnings)
    if not records and org:
        base_query = query.replace(org, "").strip() or query
        alt = fetch(OSTI_URL, provider="osti", title="OSTI public technical records",
                    license=DATA_LICENSES["osti"], units="",
                    params={"q": base_query, "rows": min(20, max(1, rows))},
                    meta={"query": base_query, "org": "any"})
        if alt.ok:
            try:
                records = json.loads(alt.text)
            except json.JSONDecodeError:
                records = []
        warnings.append(f"no ORNL-filtered records; retried without org filter ({len(records)} records)")
    papers = []
    for r in records if isinstance(records, list) else []:
        papers.append({
            "title": r.get("title", ""), "authors": r.get("authors", ""),
            "publication_date": r.get("publication_date", ""), "doi": r.get("doi", ""),
            "report_number": r.get("report_number", ""), "osti_id": r.get("osti_id", ""),
            "links": [l.get("href") for l in r.get("links", []) if isinstance(l, dict)][:3],
            "description": (r.get("description") or "")[:400],
            "citation": f"{r.get('authors','')} ({r.get('publication_date','')}). {r.get('title','')}. "
                        f"OSTI {r.get('osti_id','')} {r.get('doi','')}".strip(),
        })
    return {"query": query, "count": len(papers), "papers": papers,
            "provenance": res.provenance(), "warnings": warnings}



def sandia_publications(limit: int = 15) -> dict[str, Any]:
    """Sandia Energy Storage Safety public publication index."""
    res = fetch(SANDIA_ESS_URL, provider="sandia", title="Sandia ESS public publications",
                license=DATA_LICENSES["sandia"], units="", meta={"index": "ess_publications"})
    if not res.ok:
        raise RuntimeError(f"Sandia fetch failed: {res.error}")
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', res.text, re.S | re.I):
        href, label = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if href in seen:
            continue
        seen.add(href)
        links.append({"title": label or href.rsplit("/", 1)[-1],
                      "url": href if href.startswith("http") else
                      "https://www.sandia.gov" + (href if href.startswith("/") else "/" + href)})
        if len(links) >= limit:
            break
    warnings = list(res.warnings)
    if not links:
        try:
            osti = osti_search("Sandia energy storage safety battery", limit, "")
            for paper in osti["papers"]:
                links.append({"title": paper["title"], "url": paper["links"][0] if paper["links"] else
                              f"https://www.osti.gov/biblio/{paper.get('osti_id','')}",
                              "citation": paper["citation"]})
        except Exception as exc:
            warnings.append(f"OSTI fallback failed: {type(exc).__name__}")
        warnings.append("Sandia index had no direct PDF links; publications resolved through OSTI")
    return {"publications": links, "count": len(links),
            "provenance": res.provenance(), "warnings": warnings}


def eia_api(route: str = "electricity/rto/region-data/data/", data: Sequence[str] = ("value",),
            facets: dict[str, Any] | None = None, start: str = "2024-01-01T00",
            end: str = "2024-01-02T00", length: int = 24, frequency: str = "hourly") -> dict[str, Any]:
    """Optional EIA v2 API adapter (requires a free EIA_API_KEY)."""
    from .config import SETTINGS

    if not SETTINGS.eia_api_key:
        return {"configured": False, "required_env": "EIA_API_KEY",
                "note": "register a free key at https://www.eia.gov/opendata/register.php; keyless "
                        "Ontario benchmarks use the IESO connector instead",
                "requested_route": route}
    params: dict[str, Any] = {"api_key": SETTINGS.eia_api_key, "frequency": frequency,
                              "start": start, "end": end, "length": length}
    for i, d in enumerate(data):
        params[f"data[{i}]"] = d
    for k, v in (facets or {}).items():
        if isinstance(v, (list, tuple)):
            for i, item in enumerate(v):
                params[f"facets[{k}][{i}]"] = item
        else:
            params[f"facets[{k}]"] = v
    url = EIA_V2_URL if not route else "https://api.eia.gov/v2/" + route.strip("/") + "/"
    res = fetch(url, provider="eia", title="EIA v2 API query", license=DATA_LICENSES["eia"],
                units="per series", params=params, meta={"route": route})
    if not res.ok:
        raise RuntimeError(f"EIA API fetch failed: {res.error}")
    return {"configured": True, "payload": json.loads(res.text), "provenance": res.provenance(),
            "warnings": res.warnings}


def eia_bulk_probe(max_bytes: int = 65536) -> dict[str, Any]:
    """Probe the public EIA bulk electricity archive (EBA.zip ~675 MB).

    Only a byte range is fetched; the full archive is far too large to keep in
    the container. Pass a larger max_bytes to persist more of it.
    """
    res = fetch(EIA_BULK_URL, provider="eia", title="EIA bulk electricity archive (EBA.zip)",
                license=DATA_LICENSES["eia"], units="", max_bytes=max_bytes,
                range_header=f"bytes=0-{max_bytes - 1}", ttl_seconds=86400,
                meta={"dataset": "EBA.zip", "range_bytes": max_bytes})
    if not res.ok:
        raise RuntimeError(f"EIA bulk fetch failed: {res.error}")
    total = res.headers.get("content-range", "").split("/")[-1]
    return {"dataset": "EBA.zip", "zip_magic_ok": res.content[:2] == b"PK",
            "sampled_bytes": len(res.content),
            "total_bytes": int(total) if total.isdigit() else None,
            "provenance": res.provenance(),
            "warnings": res.warnings + ["sample only; the full archive is ~675 MB and is not persisted by default"]}



# --------------------------------------------------------------------------- NASA battery
def _range_get(url: str, start: int, end: int, timeout: float = 120) -> bytes:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        r = client.get(url, headers={"Range": f"bytes={start}-{end}",
                                     "User-Agent": "QACP-MCP/1.0"})
    if r.status_code not in (200, 206):
        raise RuntimeError(f"range request failed: HTTP {r.status_code}")
    return r.content


def remote_zip_listing(url: str, max_entries: int = 40) -> dict[str, Any]:
    """List a remote ZIP via HTTP range reads of its central directory."""
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        head = client.head(url)
    size = int(head.headers.get("content-length", "0") or 0)
    if size <= 0:
        raise RuntimeError("could not determine remote archive size")
    tail_len = min(size, 131072)
    tail = _range_get(url, size - tail_len, size - 1)
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(tail):
        raise RuntimeError("ZIP end-of-central-directory record not found")
    cd_size, cd_offset = struct.unpack("<II", tail[eocd + 12:eocd + 20])
    cd = _range_get(url, cd_offset, cd_offset + cd_size - 1)
    entries, pos = [], 0
    while pos + 46 <= len(cd) and len(entries) < max_entries:
        if cd[pos:pos + 4] != b"PK\x01\x02":
            break
        method = struct.unpack("<H", cd[pos + 10:pos + 12])[0]
        comp = struct.unpack("<I", cd[pos + 20:pos + 24])[0]
        uncomp = struct.unpack("<I", cd[pos + 24:pos + 28])[0]
        name_len = struct.unpack("<H", cd[pos + 28:pos + 30])[0]
        extra_len = struct.unpack("<H", cd[pos + 30:pos + 32])[0]
        comment_len = struct.unpack("<H", cd[pos + 32:pos + 34])[0]
        offset = struct.unpack("<I", cd[pos + 42:pos + 46])[0]
        name = cd[pos + 46:pos + 46 + name_len].decode("utf-8", "replace")
        entries.append({"name": name, "compressed_bytes": comp, "uncompressed_bytes": uncomp,
                        "method": method, "local_header_offset": offset})
        pos += 46 + name_len + extra_len + comment_len
    return {"url": url, "archive_bytes": size, "entries": entries, "entry_count": len(entries)}


def remote_zip_extract(url: str, entry_name: str, max_bytes: int = 64 * 1024 * 1024) -> bytes:
    """Extract one member from a remote ZIP using two small range requests."""
    listing = remote_zip_listing(url, max_entries=200)
    entry = next((e for e in listing["entries"] if e["name"] == entry_name), None)
    if entry is None:
        raise ValueError(f"{entry_name} not found; available: {[e['name'] for e in listing['entries'][:8]]}")
    if entry["compressed_bytes"] > max_bytes:
        raise ValueError(f"member too large ({entry['compressed_bytes']} bytes)")
    head = _range_get(url, entry["local_header_offset"], entry["local_header_offset"] + 1023)
    if head[:4] != b"PK\x03\x04":
        raise RuntimeError("bad local file header")
    name_len = struct.unpack("<H", head[26:28])[0]
    extra_len = struct.unpack("<H", head[28:30])[0]
    start = entry["local_header_offset"] + 30 + name_len + extra_len
    raw = _range_get(url, start, start + entry["compressed_bytes"] - 1)
    if entry["method"] == 0:
        return raw
    if entry["method"] == 8:
        return zlib.decompress(raw, -15)
    raise ValueError(f"unsupported ZIP compression method {entry['method']}")


def parse_nasa_capacity_csv(text: str) -> list[dict[str, float]]:
    """Parse a NASA PCoE battery CSV into one capacity point per discharge cycle."""
    import csv as _csv

    rows = list(_csv.reader(text.splitlines()))
    header_idx, cap_col = None, None
    for i, row in enumerate(rows[:60]):
        lowered = [c.strip().lower() for c in row]
        for j, cell in enumerate(lowered):
            if cell.startswith("capacity"):
                header_idx, cap_col = i, j
                break
        if header_idx is not None:
            break
    if header_idx is None:
        raise ValueError("capacity column not found in NASA CSV")
    series: list[dict[str, float]] = []
    cycle = 0
    prev = 0.0
    for row in rows[header_idx + 1:]:
        if cap_col >= len(row):
            continue
        try:
            cap = float(row[cap_col])
        except (TypeError, ValueError):
            continue
        if cap > 0 and prev <= 0:
            cycle += 1
        prev = cap
        if cap > 0:
            if series and series[-1]["cycle"] == cycle:
                series[-1]["capacity_ah"] = max(series[-1]["capacity_ah"], cap)
            else:
                series.append({"cycle": float(cycle), "capacity_ah": cap})
    if not series:
        raise ValueError("no discharge capacities parsed")
    return series



def parse_nasa_mat(raw: bytes, cell: str = "") -> list[dict[str, float]]:
    """Parse a NASA PCoE .mat cell record into per-discharge-cycle capacity."""
    import io as _io
    from scipy.io import loadmat

    mat = loadmat(_io.BytesIO(raw), simplify_cells=True)
    key = cell if cell in mat else next((k for k in mat if not k.startswith("__")), None)
    if key is None:
        raise ValueError("no cell record in MAT file")
    record = mat[key]
    cycles = record.get("cycle") if isinstance(record, dict) else None
    if cycles is None:
        raise ValueError("MAT record has no cycle list")
    if isinstance(cycles, dict):
        cycles = [cycles]
    series: list[dict[str, float]] = []
    for i, cyc in enumerate(cycles):
        if not isinstance(cyc, dict) or str(cyc.get("type", "")).lower() != "discharge":
            continue
        data = cyc.get("data", {})
        cap = data.get("Capacity") if isinstance(data, dict) else None
        if cap is None:
            continue
        try:
            cap_val = float(np.max(np.atleast_1d(cap).astype(float)))
        except Exception:
            continue
        if cap_val > 0:
            series.append({"cycle": float(len(series) + 1), "capacity_ah": cap_val})
    if not series:
        raise ValueError("no discharge capacities in MAT record")
    return series


NASA_CELL_META = {
    "B0005": {"chemistry": "Li-ion 18650 (LCO)", "rated_capacity_ah": 2.0, "ambient_c": 24,
              "protocol": "charge 1.5 A to 4.2 V, discharge 2 A to 2.7 V"},
    "B0006": {"chemistry": "Li-ion 18650 (LCO)", "rated_capacity_ah": 2.0, "ambient_c": 24,
              "protocol": "charge 1.5 A to 4.2 V, discharge 2 A to 2.7 V"},
    "B0007": {"chemistry": "Li-ion 18650 (LCO)", "rated_capacity_ah": 2.0, "ambient_c": 24,
              "protocol": "charge 1.5 A to 4.2 V, discharge 2 A to 2.7 V"},
    "B0018": {"chemistry": "Li-ion 18650 (LCO)", "rated_capacity_ah": 2.0, "ambient_c": 24,
              "protocol": "charge 1.5 A to 4.2 V, discharge 2 A to 2.7 V"},
}
NASA_BATTERY_CITATION = ("Saha, B. & Goebel, K. (2007). Battery Data Set. NASA Prognostics Center of "
                         "Excellence. https://www.nasa.gov/intelligent-systems-division/ (public domain)")


def nasa_battery_dataset(dataset: str = "recommissioned", cell: str = "B0005",
                         extract: bool = True) -> dict[str, Any]:
    """Import published NASA cycling/aging data with a real archive lookup.

    The official archive is 210 MB (recommissioned) or 1.06 GB (randomized), so
    the ZIP central directory is read with HTTP range requests and only the
    requested cell CSV is range-extracted.
    """
    key = dataset.strip().lower()
    if key not in NASA_BATTERY:
        raise ValueError(f"dataset must be one of {sorted(NASA_BATTERY)}")
    url = NASA_BATTERY[key]
    warnings: list[str] = []
    series: list[dict[str, float]] = []
    listing: dict[str, Any] = {}
    inner_name = ""
    try:
        listing = remote_zip_listing(url, max_entries=60)
    except Exception as exc:
        warnings.append(f"remote archive listing failed: {type(exc).__name__}: {exc}")
    if extract and listing.get("entries"):
        try:
            entries = listing["entries"]
            csv_entry = next((e for e in entries
                              if e["name"].lower().endswith((f"{cell.lower()}.csv",
                                                             f"{cell.lower()}.mat"))), None)
            nested = [e for e in entries if e["name"].lower().endswith(".zip")]
            if csv_entry:
                raw = remote_zip_extract(url, csv_entry["name"], 80 * 1024 * 1024)
                inner_name = csv_entry["name"]
                series = (parse_nasa_capacity_csv(raw.decode("utf-8", "replace"))
                          if inner_name.lower().endswith(".csv") else parse_nasa_mat(raw, cell.upper()))
            else:
                # Try up to four nested archives until the requested cell is found.
                for member in nested[:4]:
                    inner_bytes = remote_zip_extract(url, member["name"], 80 * 1024 * 1024)
                    with zipfile.ZipFile(io.BytesIO(inner_bytes)) as zf:
                        names = zf.namelist()
                        target = next((n for n in names
                                       if n.lower().endswith((f"{cell.lower()}.csv",
                                                              f"{cell.lower()}.mat"))), None)
                        if target is None:
                            continue
                        blob = zf.read(target)
                        inner_name = f"{member['name']}!{target}"
                        series = (parse_nasa_capacity_csv(blob.decode("utf-8", "replace"))
                                  if target.lower().endswith(".csv") else parse_nasa_mat(blob, cell.upper()))
                        break
                if not series:
                    warnings.append("no nested archive contained the requested cell file")
        except Exception as exc:
            warnings.append(f"cell extraction failed ({type(exc).__name__}: {exc}); "
                            "metadata-only import returned")
    meta = NASA_CELL_META.get(cell.upper(), {})
    snapshot = {
        "dataset": key, "cell": cell.upper(), "series": series, "cell_metadata": meta,
        "archive": url, "archive_entries": listing.get("entries", [])[:8],
        "archive_bytes": listing.get("archive_bytes"),
    }
    sid, prov = register_snapshot(
        provider="nasa_battery", title=f"NASA PCoE battery dataset {key} / {cell.upper()}",
        url=url, payload={k: v for k, v in snapshot.items() if k != "archive_entries"},
        license=DATA_LICENSES["nasa_battery"], timezone="local test bench (no tz)",
        units="Ah, cycle", nature="measured",
        meta={"citation": NASA_BATTERY_CITATION, "extracted_member": inner_name,
              "measured_or_modeled": "measured", "extraction": "HTTP range read of official archive"},
        name=f"nasa-{key}-{cell.lower()}",
    )
    prov.source_id = sid
    return {**snapshot, "provenance": prov, "warnings": warnings,
            "citation": NASA_BATTERY_CITATION,
            "measurement_conditions": meta.get("protocol", "see NASA PCoE documentation")}

