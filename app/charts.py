"""Structured chart payloads.

Every response can carry chart data with explicit labels, units, values and
(where available) uncertainty. The QAC Lab chatbox renders the `chart` object
directly; clients that only read text still get a summary.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from .models import Chart, Series


def series(
    name: str,
    values: Sequence[float],
    unit: str,
    uncertainty: Sequence[float] | None = None,
    kind: str = "line",
) -> Series:
    vals = [float(v) if v is not None else 0.0 for v in values]
    unc = None
    if uncertainty is not None:
        unc = [float(u) for u in uncertainty]
        if len(unc) != len(vals):
            unc = None
    return Series(name=name, unit=unit, values=vals, uncertainty=unc, kind=kind)


def chart(
    title: str,
    labels: Sequence[str],
    series_list: Iterable[Series],
    chart_type: str = "line",
    x_unit: str = "",
    x_label: str = "",
    notes: str = "",
) -> Chart:
    return Chart(
        type=chart_type,  # type: ignore[arg-type]
        title=title,
        labels=[str(x) for x in labels],
        x_label=x_label,
        x_unit=x_unit,
        series=list(series_list),
        notes=notes,
    )


def empty_chart(title: str, note: str = "no chart data") -> Chart:
    return Chart(type="table", title=title, labels=[], series=[], notes=note)


def quantiles(values: Sequence[float], probs: Sequence[float] = (0.05, 0.5, 0.95)) -> dict[str, float]:
    import numpy as np

    arr = np.asarray(list(values), dtype=float)
    if arr.size == 0:
        return {f"q{p}": 0.0 for p in probs}
    return {f"q{p}": float(np.quantile(arr, p)) for p in probs}


def downsample(labels: Sequence[Any], values: Sequence[float], max_points: int = 240) -> tuple[list[str], list[float]]:
    """Keep charts readable: bucket-average long series."""
    n = len(values)
    if n <= max_points:
        return [str(x) for x in labels], [float(v) for v in values]
    import numpy as np

    arr = np.asarray(values, dtype=float)
    idx = np.linspace(0, n, max_points + 1).astype(int)
    out = []
    lab = []
    for a, b in zip(idx[:-1], idx[1:]):
        b = max(b, a + 1)
        out.append(float(np.nanmean(arr[a:b])))
        lab.append(str(labels[a]))
    return lab, out
