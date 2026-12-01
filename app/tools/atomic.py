"""Atomic, nuclear and wireless-power research tools (10)."""
from __future__ import annotations

from typing import Any

import numpy as np

from .. import connectors, energy
from ..charts import chart, series
from ..registry import tool
from .common import env

WIRELESS_EVIDENCE = [
    {"technique": "inductive (resonant, Kurs 2007)", "reported": "~60 W over ~2 m, ~40% end-to-end",
     "conditions": "4-coil resonant system, 9.9 MHz, lab bench", "status": "peer-reviewed demonstration",
     "citation": "Kurs et al., Science 317 (2007) 83-86", "boundary": "source input to load"},
    {"technique": "inductive EV charging (ORNL)", "reported": "120 kW at ~97% coil-to-coil",
     "conditions": "stationary lab pad, small gap, tuned coils", "status": "ORNL demonstration",
     "citation": "ORNL wireless charging demonstrations (public OSTI/press records)",
     "boundary": "coil terminals; grid-to-battery is lower"},
    {"technique": "inductive EV charging (ORNL)", "reported": "270 kW at ~95% coil-to-coil",
     "conditions": "stationary lab pad, tuned coils", "status": "ORNL demonstration",
     "citation": "ORNL 2024 public demonstration records",
     "boundary": "coil terminals; excludes inverter/rectifier"},
    {"technique": "radiative far-field", "reported": "Friis-limited; efficiency falls with (distance/wavelength)^2",
     "conditions": "line-of-sight, high-gain antennas, regulatory power limits", "status": "physics bound",
     "citation": "Friis transmission equation", "boundary": "antenna terminals"},
]


@tool("compare_civilian_nuclear_statistics", "Compare published IAEA PRIS civilian nuclear generation data.",
      ("atomic", "nuclear", "statistics"))
def compare_civilian_nuclear_statistics(countries: list[str] | None = None,
                                        year: int = 2023) -> dict[str, Any]:
    codes = [c.upper()[:2] for c in (countries or ["CA", "US", "FR", "CN", "GB"])]
    rows, prov, warnings = [], [], []
    for code in codes:
        try:
            r = connectors.pris_statistics(code)
        except Exception as exc:
            rows.append({"country": code, "error": str(exc)})
            continue
        rows.append(r["snapshot"] | {"country": code})
        prov.append(r["provenance"])
        warnings += r["warnings"]
    valid = [r for r in rows if "generation_twh" in r]
    valid.sort(key=lambda r: -r["generation_twh"])
    summary = (f"IAEA PRIS {year} snapshot for {len(valid)} countries; largest: "
               f"{valid[0]['name']} at {valid[0]['generation_twh']} TWh.") if valid else "No statistics returned."
    return env(summary,
               data={"year": year, "countries": rows, "units": "TWh", "nature": "published snapshot"},
               chart=chart("Net nuclear generation (PRIS snapshot)", [r["name"] for r in valid],
                           [series("generation", [r["generation_twh"] for r in valid], "TWh",
                                   [r["generation_twh"] * r.get("uncertainty_pct", 2) / 100 for r in valid],
                                   kind="bar")], chart_type="bar"),
               provenance=prov, warnings=warnings,
               next_steps=["review_nuclear_battery_evidence"])


@tool("review_nuclear_battery_evidence", "Review published radioisotope/RTG battery performance evidence.",
      ("atomic", "nuclear", "evidence"))
def review_nuclear_battery_evidence(technology: str = "") -> dict[str, Any]:
    rows = energy.NUCLEAR_BATTERY_EVIDENCE
    if technology:
        rows = [r for r in rows if technology.lower() in (r["technology"] + r["conversion"]).lower()]
        if not rows:
            raise ValueError("no matching technology in the published evidence table")
    return env(f"{len(rows)} published radioisotope power technologies reviewed with explicit boundaries.",
               data={"evidence": rows, "nature": "published measurements / flight data"},
               chart=chart("Reported specific thermal power", [r["technology"] for r in rows],
                           [series("thermal power", [r["specific_thermal_w_per_g"] for r in rows], "W/g",
                                   kind="bar")], chart_type="bar"),
               warnings=["thermal W/g is not electrical W/g; conversion efficiency is device-specific"])


@tool("simulate_decay_curve", "Simulate inert radioactive decay and cumulative decays for an isotope.",
      ("atomic", "nuclear", "simulation"))
def simulate_decay_curve(isotope: str = "Cs-137", days: int = 365,
                         initial_activity_bq: float = 1_000_000, points: int = 60,
                         half_life_days: float | None = None) -> dict[str, Any]:
    r = energy.decay_curve(isotope, half_life_days, days, initial_activity_bq, points)
    return env(f"{r['isotope']}: half-life {r['half_life_days']:.2f} d; activity falls to "
               f"{r['activity_after_window_bq']:.3g} Bq after {days} d.",
               data=r,
               chart=chart(f"Inert decay of {r['isotope']}", [f"{d:.0f}" for d in r["time_days"]],
                           [series("activity", r["activity_bq"], "Bq")], x_unit="day"),
               warnings=["inert classroom model; not a radiological safety or shielding assessment"])


@tool("analyze_atomic_transitions", "Compute transition wavelengths from NIST levels, a level list, or hydrogen.",
      ("atomic", "spectroscopy"))
def analyze_atomic_transitions(levels_ev: list[float] | None = None, element: str = "H",
                               ion: str = "I", n_lower: int = 0, n_upper: int = 0) -> dict[str, Any]:
    prov, warnings = [], []
    if n_lower and n_upper:
        rows = [energy.hydrogen_transition(n_lower, n_upper)]
        note = "Rydberg reference calculation"
    elif levels_ev:
        rows = energy.transitions_from_levels(levels_ev, 25)
        note = "user-supplied energy levels"
    else:
        nist = connectors.nist_spectrum(element, ion, "levels", 1, 1, 40)
        prov.append(nist["provenance"])
        warnings += nist["warnings"]
        levels = []
        for lv in nist["levels"]:
            try:
                levels.append(float(lv.get("energy_cm-1") or 0) / 8065.544)
            except (TypeError, ValueError):
                continue
        if len(levels) < 2:
            raise ValueError("NIST returned too few levels; pass levels_ev explicitly")
        rows = energy.transitions_from_levels([x for x in levels if x > 0], 25)
        note = f"NIST ASD {nist['spectrum']} evaluated levels converted from cm-1"
    return env(f"{len(rows)} transitions computed ({note}).",
               data={"transitions": rows, "method": note,
                     "constants": "Rydberg 13.605693 eV; hc = 1239.84198 eV nm"},
               chart=chart("Transition wavelengths", [f"{r['wavelength_nm']:.1f}" for r in rows[:30]],
                           [series("wavelength", [r["wavelength_nm"] for r in rows[:30]], "nm",
                                   kind="scatter")]),
               provenance=prov,
               warnings=warnings + ["reference calculation, not a spectral measurement"])


@tool("review_wireless_evidence", "Review published inductive/resonant/radiative wireless-power evidence.",
      ("wireless", "evidence"))
def review_wireless_evidence(technique: str = "", rows: int = 5) -> dict[str, Any]:
    papers = connectors.osti_search("wireless power transfer", rows, "ORNL")
    evidence = WIRELESS_EVIDENCE
    if technique:
        evidence = [r for r in evidence if technique.lower() in r["technique"].lower()]
    return env(f"{len(evidence)} published wireless-power results plus {papers['count']} ORNL/OSTI records.",
               data={"evidence": evidence, "osti_papers": papers["papers"]},
               provenance=[papers["provenance"]],
               warnings=papers["warnings"] + ["compare only at the stated measurement boundary"])


@tool("simulate_inductive_coupling", "Simulate a two-coil inductive link from an equivalent circuit.",
      ("wireless", "simulation"))
def simulate_inductive_coupling(k: float = 0.2, freq_hz: float = 85_000, l1_h: float = 100e-6,
                                l2_h: float = 100e-6, r1_ohm: float = 0.1, r2_ohm: float = 0.1,
                                rload_ohm: float = 10.0, v_in: float = 10.0) -> dict[str, Any]:
    r = energy.inductive_coupling(k, freq_hz, l1_h, l2_h, r1_ohm, r2_ohm, rload_ohm, v_in)
    return env(f"Inductive link: {r['output_power_w']:.2f} W out at {r['efficiency_pct']:.1f}% "
               f"(coil losses {r['coil_loss_w']:.2f} W).",
               data={**r, "kind": "simulated"},
               chart=chart("Inductive link power", ["input", "output", "coil loss"],
                           [series("power", [r["input_power_w"], r["output_power_w"], r["coil_loss_w"]],
                                   "W", kind="bar")], chart_type="bar"))


@tool("simulate_resonant_transfer", "Estimate strongly-coupled resonant transfer efficiency vs coupling.",
      ("wireless", "simulation"))
def simulate_resonant_transfer(k: float = 0.05, q1: float = 300, q2: float = 300,
                               freq_hz: float = 10_000_000, bandwidth_hz: float = 30_000,
                               load_w: float = 60.0) -> dict[str, Any]:
    r = energy.resonant_transfer(k, q1, q2, freq_hz, bandwidth_hz, load_w)
    ks = np.linspace(0.005, 0.5, 40)
    curve = [energy.resonant_transfer(float(x), q1, q2, freq_hz, bandwidth_hz, load_w)["efficiency"]
             for x in ks]
    return env(f"Resonant transfer: {r['efficiency_pct']:.1f}% at k={k}, Q={q1:.0f}/{q2:.0f}; "
               f"{r['delivered_power_w']:.1f} W delivered.",
               data={**r, "kind": "simulated"},
               chart=chart("Efficiency vs coupling coefficient", [f"{x:.3f}" for x in ks],
                           [series("efficiency", curve, "fraction")], x_unit="k"))



@tool("estimate_wireless_losses", "Friis far-field link budget with explicit loss terms.",
      ("wireless", "simulation"))
def estimate_wireless_losses(ptx_w: float = 100.0, freq_hz: float = 2.45e9, distance_m: float = 1.0,
                             gain_tx_db: float = 20.0, gain_rx_db: float = 20.0,
                             polarization_loss_db: float = 0.0, other_loss_db: float = 1.0) -> dict[str, Any]:
    r = energy.radiative_transfer(ptx_w, freq_hz, distance_m, gain_tx_db, gain_rx_db,
                                  polarization_loss_db, other_loss_db)
    distances = np.linspace(0.5, 10, 20)
    curve = [energy.radiative_transfer(ptx_w, freq_hz, float(d), gain_tx_db, gain_rx_db,
                                       polarization_loss_db, other_loss_db)["received_power_w"]
             for d in distances]
    return env(f"Radiative link at {distance_m} m: {r['received_power_w']:.4g} W received "
               f"({r['efficiency_pct']:.2e}% end-to-end).",
               data={**r, "kind": "simulated"}, warnings=["far-field model; check regulatory EIRP limits"],
               chart=chart("Received power vs distance", [f"{d:.1f}" for d in distances],
                           [series("received", curve, "W")], x_unit="m"))


@tool("audit_energy_balance", "Close an energy balance and flag apparent net generation.",
      ("wireless", "energy-balance"))
def audit_energy_balance(p_in: float = 100.0, p_out: float = 40.0, stored_delta_j: float = 0.0,
                         conversion_loss_j: float = 0.0, duration_s: float = 1.0,
                         measurement_uncertainty_frac: float = 0.02) -> dict[str, Any]:
    r = energy.audit_energy_balance(p_in, p_out, stored_delta_j, conversion_loss_j, duration_s,
                                    measurement_uncertainty_frac)
    return env(f"Energy audit: {r['verdict']} (residual {r['residual_j']:.3g} J, "
               f"uncertainty {r['uncertainty_j']:.3g} J).",
               data={**r, "kind": "calculation"},
               chart=chart("Energy balance", ["input", "output", "stored delta", "loss", "residual"],
                           [series("energy", [r["input_energy_j"], r["output_energy_j"],
                                              r["stored_energy_delta_j"], r["conversion_loss_j"],
                                              r["residual_j"]], "J", kind="bar")], chart_type="bar"),
               warnings=["unexplained gain is rejected, not celebrated"])


@tool("evaluate_speculative_hypothesis", "Audit a speculative energy claim against reservoir and boundary rules.",
      ("speculative", "audit"))
def evaluate_speculative_hypothesis(reservoir: str = "vacuum", conversion_mechanism: str = "",
                                    system_boundary: str = "", measurable_prediction: str = "",
                                    claimed_output_power_w: float = 0.0,
                                    claimed_input_power_w: float = 0.0,
                                    stored_energy_j: float = 0.0) -> dict[str, Any]:
    key = reservoir.strip().lower()
    meta = energy.SPECULATIVE_CLAIMS.get(key, {
        "reservoir": reservoir, "density_j_m3": None, "accessible": False,
        "note": "unrecognised reservoir; supply a physical energy density and coupling"})
    missing = [name for name, value in {
        "reservoir": reservoir, "conversion_mechanism": conversion_mechanism,
        "system_boundary": system_boundary, "measurable_prediction": measurable_prediction}.items()
        if not value]
    net = claimed_output_power_w - claimed_input_power_w
    net_claim = net > 0 and stored_energy_j <= 0
    checks = {
        "reservoir_named": bool(reservoir),
        "mechanism_named": bool(conversion_mechanism),
        "boundary_named": bool(system_boundary),
        "prediction_named": bool(measurable_prediction),
        "reservoir_density_known": meta.get("density_j_m3") is not None,
        "reservoir_accessible_by_known_physics": bool(meta.get("accessible")),
        "energy_balance_closes": not net_claim,
    }
    if net_claim:
        verdict = ("reject apparent net generation until uncounted inputs, initial stored energy or "
                   "meter error are excluded")
    elif missing:
        verdict = "hypothesis is incomplete"
    else:
        verdict = "physically bounded proposal; the stated prediction can be tested"
    return env(f"Speculative-claim audit: {verdict}.",
               data={"reservoir": meta,
                     "claims": {"conversion_mechanism": conversion_mechanism,
                                "system_boundary": system_boundary,
                                "measurable_prediction": measurable_prediction,
                                "claimed_output_power_w": claimed_output_power_w,
                                "claimed_input_power_w": claimed_input_power_w,
                                "stored_energy_j": stored_energy_j},
                     "net_claimed_power_w": net, "checks": checks, "missing_fields": missing,
                     "verdict": verdict, "kind": "audit"},
               chart=chart("Claimed power", ["claimed input", "claimed output"],
                           [series("power", [claimed_input_power_w, claimed_output_power_w], "W",
                                   kind="bar")], chart_type="bar"),
               warnings=["theoretical hypothesis review only; no device is endorsed or built"])
