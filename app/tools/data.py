"""Data connector tools (10)."""
from __future__ import annotations

from typing import Any

import numpy as np

from .. import connectors, storage
from ..charts import chart, downsample, series
from ..config import DATA_LICENSES
from ..provenance import provenance_for_cache, register_snapshot
from ..registry import tool
from .common import env

SANDIA_CYCLING_SNAPSHOT = {
    "note": "curated summary of published Sandia/DOE cycling reports; each row is a published condition, not a raw trace",
    "rows": [
        {"technology": "LFP graphite", "cycles_to_80pct": 4000, "temperature_c": 25,
         "depth_of_discharge": 1.0, "c_rate": 1.0, "reference": "Sandia/DOE ESS published summaries"},
        {"technology": "NMC graphite", "cycles_to_80pct": 2000, "temperature_c": 25,
         "depth_of_discharge": 1.0, "c_rate": 1.0, "reference": "Sandia/DOE ESS published summaries"},
        {"technology": "LFP graphite", "cycles_to_80pct": 2500, "temperature_c": 45,
         "depth_of_discharge": 1.0, "c_rate": 1.0, "reference": "Sandia thermal-aging studies"},
        {"technology": "NMC graphite", "cycles_to_80pct": 1200, "temperature_c": 45,
         "depth_of_discharge": 1.0, "c_rate": 1.0, "reference": "Sandia thermal-aging studies"},
        {"technology": "LTO", "cycles_to_80pct": 12000, "temperature_c": 25,
         "depth_of_discharge": 1.0, "c_rate": 2.0, "reference": "published Sandia/industry LTO summaries"},
    ],
}


@tool("fetch_ieso_demand", "Import public hourly Ontario demand from IESO (keyless CSV).",
      ("data", "ieso", "grid"))
def fetch_ieso_demand(year: int = 2024) -> dict[str, Any]:
    r = connectors.ieso_demand(year)
    vals = r["ontario_demand_mw"]
    clean = [v for v in vals if v == v]
    daily: dict[str, list[float]] = {}
    for ts, v in zip(r["timestamps"], vals):
        if v == v:
            daily.setdefault(ts[:10], []).append(v)
    days = sorted(daily)
    labels, means = downsample(days, [float(np.mean(daily[d])) for d in days])
    return env(
        f"IESO {year}: {len(clean)} hourly Ontario demand records, mean {np.mean(clean):.0f} MW, "
        f"peak {max(clean):.0f} MW, {len(days)} days.",
        data={"year": year, "timestamps": r["timestamps"], "ontario_demand_mw": vals,
              "market_demand_mw": r["market_demand_mw"], "timezone": r["timezone"],
              "statistics": {"mean_mw": float(np.mean(clean)), "peak_mw": float(np.max(clean)),
                             "min_mw": float(np.min(clean)), "hours": len(clean)}},
        chart=chart(f"Ontario hourly demand, daily mean ({year})", labels,
                    [series("Ontario demand", means, "MW")], x_unit="date"),
        provenance=[r["provenance"]], warnings=r["warnings"], metrics={"bytes": r["bytes"]},
        next_steps=["query_nasa_power for the same period", "align_load_and_weather"])


@tool("fetch_eia_bulk", "Probe the public EIA bulk electricity archive (EBA.zip) with a byte-range sample.",
      ("data", "eia", "grid"))
def fetch_eia_bulk(max_bytes: int = 65536) -> dict[str, Any]:
    r = connectors.eia_bulk_probe(max_bytes)
    total = r.get("total_bytes")
    return env(
        f"EIA bulk EBA.zip reachable: ZIP magic {r['zip_magic_ok']}, "
        f"sampled {r['sampled_bytes']} bytes" + (f" of {total:,} total." if total else "."),
        data=r, provenance=[r["provenance"]], warnings=r["warnings"],
        next_steps=["set EIA_API_KEY then call query_eia_api for a small series"])


@tool("query_eia_api", "Query the optional EIA v2 API adapter (requires a free EIA_API_KEY).",
      ("data", "eia"))
def query_eia_api(route: str = "electricity/rto/region-data/data/", data: list[str] | None = None,
                  facets: dict[str, Any] | None = None, start: str = "2024-01-01T00",
                  end: str = "2024-01-02T00", length: int = 24) -> dict[str, Any]:
    r = connectors.eia_api(route, data or ["value"], facets or {}, start, end, length)
    if not r.get("configured"):
        return env("EIA API adapter is not configured (set EIA_API_KEY). " + r["note"],
                   data=r, warnings=["keyless default workflows use IESO instead"],
                   next_steps=["set EIA_API_KEY on the service and redeploy"])
    payload = r["payload"].get("response", {}).get("data", [])
    labels = [str(x.get("period", i)) for i, x in enumerate(payload)]
    values = [float(x.get("value") or 0) for x in payload]
    return env(f"EIA query returned {len(payload)} rows for route {route}.",
               data={"rows": payload[:500]},
               chart=chart(f"EIA series {route}", labels, [series("value", values, "per series")]),
               provenance=[r["provenance"]], warnings=r["warnings"])


@tool("query_nasa_power", "Fetch public NASA POWER hourly solar and meteorological data.",
      ("data", "nasa", "solar", "weather"))
def query_nasa_power(lat: float = 43.65, lon: float = -79.38, start: str = "20240701",
                     end: str = "20240707",
                     parameters: list[str] | None = None) -> dict[str, Any]:
    params = parameters or ["ALLSKY_SFC_SW_DWN", "T2M", "WS10M"]
    r = connectors.nasa_power(lat, lon, start, end, params)
    ghi = r["series"].get("ALLSKY_SFC_SW_DWN") or []
    daily: dict[str, list[float]] = {}
    for ts, v in zip(r["timestamps"], ghi):
        if v is not None:
            daily.setdefault(ts[:10], []).append(float(v))
    days = sorted(daily)
    means = [float(np.mean(daily[d])) for d in days]
    good = [g for g in ghi if g is not None]
    return env(
        f"NASA POWER {start}-{end} at ({lat}, {lon}): {len(r['timestamps'])} hourly records; "
        f"mean GHI {np.mean(good) if good else 0:.1f} W/m2.",
        data=r,
        chart=chart("NASA POWER daily mean irradiance", days,
                    [series("ALLSKY_SFC_SW_DWN", means, "W/m2")], x_unit="date"),
        provenance=[r["provenance"]], warnings=r["warnings"],
        next_steps=["simulate_pv_output", "align_load_and_weather"])


@tool("import_sandia_dataset", "Import Sandia ESS published cycling/aging evidence with citations.",
      ("data", "sandia", "battery"))
def import_sandia_dataset(limit: int = 10) -> dict[str, Any]:
    pubs = connectors.sandia_publications(limit)
    sid, p = register_snapshot(provider="sandia", title="Sandia ESS curated cycling summary",
                               url=connectors.SANDIA_ESS_URL, payload=SANDIA_CYCLING_SNAPSHOT,
                               license=DATA_LICENSES["sandia"], units="cycles, degC, DoD, C-rate",
                               nature="curated", meta={"note": SANDIA_CYCLING_SNAPSHOT["note"]},
                               name="sandia-cycling-summary")
    rows = SANDIA_CYCLING_SNAPSHOT["rows"]
    return env(
        f"Imported {len(rows)} published Sandia cycling conditions and indexed "
        f"{pubs['count']} Sandia ESS publications.",
        data={"cycling_rows": rows, "publications": pubs["publications"], "snapshot_id": sid},
        chart=chart("Published cycles to 80% SOH (Sandia/DOE summaries)",
                    [f"{r['technology']} @{r['temperature_c']}C" for r in rows],
                    [series("cycles to 80% SOH", [r["cycles_to_80pct"] for r in rows], "cycles", kind="bar")],
                    chart_type="bar"),
        provenance=[p, pubs["provenance"]],
        warnings=pubs["warnings"] + [SANDIA_CYCLING_SNAPSHOT["note"]],
        next_steps=["estimate_cycle_life", "compare_battery_chemistries"])


@tool("import_nasa_battery_dataset",
      "Import NASA PCoE battery cycling/aging data (range-extracted from the official archive).",
      ("data", "nasa", "battery"))
def import_nasa_battery_dataset(dataset: str = "recommissioned", cell: str = "B0005",
                                extract: bool = False) -> dict[str, Any]:
    r = connectors.nasa_battery_dataset(dataset, cell, extract)
    rows = r.get("series") or []
    labels = [f"{int(x['cycle'])}" for x in rows]
    caps = [float(x["capacity_ah"]) for x in rows]
    summary = (f"NASA {dataset} / {cell}: archive {r.get('archive_bytes', 0)} bytes; "
               f"{len(rows)} parsed discharge-cycle capacity points.")
    if not rows:
        summary = (f"NASA {dataset} / {cell}: official archive reachable "
                   f"({r.get('archive_bytes', 0)} bytes) with no extracted cell series; metadata-only import.")
    ch = None
    if caps:
        ch = chart(f"NASA {cell} discharge capacity by cycle", labels,
                   [series("capacity", caps, "Ah")], x_unit="cycle")
    return env(summary, data=r, chart=ch, provenance=[r["provenance"]],
               warnings=r["warnings"] + [r["citation"]],
               next_steps=["estimate_capacity_fade", "fit_degradation_model", "evaluate_second_life"])



@tool("lookup_iaea_isotope", "Look up IAEA LiveChart public ground-state and decay records for a nuclide.",
      ("data", "iaea", "nuclear"))
def lookup_iaea_isotope(nuclide: str = "u238") -> dict[str, Any]:
    r = connectors.iaea_isotope(nuclide)
    half = r["fields"].get("half_life", r["fields"].get("HalfLife", ""))
    return env(f"IAEA LiveChart record for {r['nuclide']} retrieved; half-life field: {half or 'see record'}.",
               data=r, provenance=[r["provenance"]], warnings=r["warnings"],
               next_steps=["simulate_decay_curve", "review_nuclear_battery_evidence"])


@tool("import_pris_statistics", "Import published IAEA PRIS civilian nuclear generation statistics.",
      ("data", "iaea", "nuclear"))
def import_pris_statistics(country: str = "CA", year: int = 2023) -> dict[str, Any]:
    r = connectors.pris_statistics(country)
    s = r["snapshot"]
    return env(f"IAEA PRIS {r['country']} ({s['year']}): {s['generation_twh']} TWh net nuclear "
               f"generation from {s['reactors']} reactors; snapshot uncertainty +/-{s['uncertainty_pct']}%.",
               data=r, provenance=[r["provenance"]], warnings=r["warnings"],
               next_steps=["compare_civilian_nuclear_statistics"])


@tool("lookup_nist_spectrum", "Query NIST ASD public evaluated energy levels or spectral lines.",
      ("data", "nist", "atomic"))
def lookup_nist_spectrum(element: str = "Fe", ion: str = "I", kind: str = "lines",
                        low_nm: float = 2000, high_nm: float = 9000, limit: int = 15) -> dict[str, Any]:
    r = connectors.nist_spectrum(element, ion, kind, low_nm, high_nm, limit)
    if kind == "lines":
        lines = r["lines"]
        wl = [x["observed_wavelength_nm"] or x["ritz_wavelength_nm"] or 0 for x in lines]
        intens = []
        for x in lines:
            try:
                intens.append(float(x["intensity"]))
            except (TypeError, ValueError):
                intens.append(0.0)
        ch = chart(f"NIST ASD {r['spectrum']} lines", [f"{w:.2f}" for w in wl],
                   [series("wavelength", wl, "nm", kind="scatter"),
                    series("relative intensity", intens, "arb.")], x_unit="line")
        summary = f"NIST ASD {r['spectrum']}: {len(lines)} evaluated spectral lines returned."
    else:
        lv = r["levels"]
        ch = chart(f"NIST ASD {r['spectrum']} levels",
                   [f"{x.get('config','')} {x.get('term','')}".strip() or str(i) for i, x in enumerate(lv)],
                   [series("energy", [float(x.get("energy_cm-1") or 0) for x in lv], "cm-1",
                           kind="bar")],
                   chart_type="bar", x_unit="level")
        summary = f"NIST ASD {r['spectrum']}: {len(lv)} evaluated energy levels returned."
    return env(summary, data=r, chart=ch, provenance=[r["provenance"]], warnings=r["warnings"],
               next_steps=["analyze_atomic_transitions"])


@tool("get_data_provenance", "Retrieve stored provenance records for imported sources and snapshots.",
      ("data", "provenance"))
def get_data_provenance(source_id: str = "", provider: str = "", limit: int = 10) -> dict[str, Any]:
    if source_id:
        p = provenance_for_cache(source_id)
        if not p:
            raise ValueError(f"unknown source_id {source_id}")
        return env(f"Provenance for {source_id} ({p.provider}).",
                   data={"source": p.model_dump()}, provenance=[p],
                   metrics=storage.storage_stats())
    rows = storage.list_sources(limit=limit, provider=provider or None)
    st = storage.storage_stats()
    summary = (f"{len(rows)} stored source record(s)"
               + (f" for provider {provider}" if provider else "")
               + f"; durable store {st['db_bytes']} bytes, {st['discoveries']} discoveries.")
    return env(summary, data={"sources": rows, "storage": st}, metrics=st,
               next_steps=["pass a source_id for one record",
                           "record_discovery with these source_ids"])
