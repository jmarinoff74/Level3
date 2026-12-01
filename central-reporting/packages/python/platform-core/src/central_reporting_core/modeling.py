"""Trend smoothing and forecasting helpers shared by canvas/dashboard.

This is a scoped-down port of the trend/forecast approach used by the
production MetricHub trending + forecasting services: LOWESS smoothing for
"what's the underlying trend" and a small model-selection fallback chain
(Holt-Winters exponential smoothing, falling back to a moving average on
short/awkward series) for "what happens next", both with an empirical
residual-based confidence band. It intentionally drops everything that
doesn't pay for itself at TakGen's data volume (typically ~10-15 monthly
points per slice): no SARIMA/ARIMA, no autoregressive neural net, no
foundation model, and no offline per-metric model registry — those models
need 16-48+ points to ever engage and would silently no-op here.

Both entry points degrade gracefully: they never raise for short/messy
input, they just fall back to a simpler method and say so.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

# statsmodels pulls in scipy; both are already implied by numpy/pandas being
# present, so this is the only new heavy import.
from statsmodels.nonparametric.smoothers_lowess import lowess as _lowess
from statsmodels.tools.sm_exceptions import ConvergenceWarning, ValueWarning
from statsmodels.tsa.holtwinters import ExponentialSmoothing

MIN_POINTS_FOR_LOWESS = 4
LOWESS_FRAC = 0.4
LOWESS_ROBUST_ITERS = 2

DEFAULT_HORIZON = 6
MAX_HORIZON = 24


def _min_points_for_ets(horizon: int) -> int:
    """Same formula as the production ``ets_forecast`` threshold."""
    return max(horizon + 6, 10)


@dataclass(frozen=True)
class ForecastResult:
    """One forecast run: point predictions plus an empirical confidence band."""

    model: str
    reason: str
    values: list[float]
    lower: list[float]
    upper: list[float]
    used_fallback: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)


def _numeric_time_axis(periods: list[str]) -> np.ndarray | None:
    """Elapsed days since the first period, strictly increasing.

    Mirrors the production engine's seconds-since-epoch x-axis (it uses real
    elapsed time, not point order, so an irregular gap between two periods
    correctly down-weights how much they influence each other's local fit).
    Returns ``None`` if any period isn't a parseable ``YYYY-MM-DD`` date, so
    the caller can fall back to plain point order.
    """
    parsed: list[date] = []
    for p in periods:
        try:
            parsed.append(datetime.strptime(str(p)[:10], "%Y-%m-%d").date())
        except ValueError:
            return None
    base = parsed[0]
    x = np.asarray([(d - base).days for d in parsed], dtype=float)
    for idx in range(1, len(x)):
        if x[idx] <= x[idx - 1]:
            x[idx] = x[idx - 1] + 1e-6
    return x


def lowess_trend(periods: list[str], values: list[float | None]) -> list[float | None] | None:
    """Fit a LOWESS-smoothed line through ``values``, same length/order in/out.

    ``None`` entries are ignored for fitting and re-inserted as ``None`` in
    the output so callers can zip this directly against the original axis.
    Returns ``None`` (meaning: skip the smoothed series entirely) when there
    aren't enough real points to make smoothing meaningful.
    """
    indices = [i for i, v in enumerate(values) if isinstance(v, (int, float))]
    if len(indices) < MIN_POINTS_FOR_LOWESS:
        return None

    y = np.asarray([float(values[i]) for i in indices], dtype=float)
    x = _numeric_time_axis([periods[i] for i in indices]) if periods else None
    if x is None:
        x = np.asarray(indices, dtype=float)

    fit = _lowess(
        endog=y,
        exog=x,
        frac=min(1.0, max(LOWESS_FRAC, MIN_POINTS_FOR_LOWESS / len(indices))),
        it=LOWESS_ROBUST_ITERS,
        return_sorted=False,
    )

    out: list[float | None] = [None] * len(values)
    for i, fitted in zip(indices, fit, strict=True):
        out[i] = round(float(fitted), 4)
    return out


def empirical_interval(
    preds: np.ndarray,
    residuals: np.ndarray,
    alpha: float = 0.05,
) -> tuple[np.ndarray, np.ndarray]:
    """Percentile band from historical first-difference residuals.

    Ported as-is from the production forecasting service: a constant offset
    (not a horizon-widening one) added to every forecast point, derived from
    the empirical 2.5th/97.5th percentiles of period-over-period changes in
    the actual history. Simple and honest about being a rough band, not a
    calibrated statistical interval.
    """
    if residuals.size == 0:
        return preds.copy(), preds.copy()
    q_low = np.percentile(residuals, 100 * (alpha / 2.0))
    q_high = np.percentile(residuals, 100 * (1 - alpha / 2.0))
    return preds + q_low, preds + q_high


def _moving_average_forecast(values: np.ndarray, horizon: int, window: int = 3) -> np.ndarray:
    w = min(window, len(values))
    avg = float(np.mean(values[-w:]))
    return np.repeat(avg, horizon)


def _ets_forecast(values: np.ndarray, horizon: int) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=ValueWarning)
        warnings.filterwarnings("ignore", category=ConvergenceWarning)
        fit = ExponentialSmoothing(
            values,
            trend="add",
            seasonal=None,
            initialization_method="estimated",
        ).fit(optimized=True)
        return np.asarray(fit.forecast(horizon), dtype=float)


def regularize_monthly(periods: list[str], values: list[Any]) -> tuple[list[str], list[float]]:
    """Bucket-mean to one point per calendar month, then fill gaps.

    TakGen periods are always keyed on ``metric_range_end_dt`` (a monthly
    range boundary), but a given metric/OPU/site slice can still have
    missing months. Forecasting on the raw, unevenly-spaced periods produces
    a nonsense cadence for the projected dates (e.g. "every 59 days"
    because that happens to be this slice's median historical gap). Ported
    from the production service's ``aggregate_to_cadence`` +
    ``coerce_regular_series``: resample to month-end, mean per bucket, then
    time-weighted interpolation (plus edge fill) for any months still
    missing. Returns the input unchanged if there's too little data to
    regularize meaningfully.
    """
    parsed: list[tuple[date, float]] = []
    for p, v in zip(periods, values, strict=False):
        if not isinstance(v, (int, float)):
            continue
        try:
            d = datetime.strptime(str(p)[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        parsed.append((d, float(v)))

    if len(parsed) < 2:
        return periods, [v for v in values if isinstance(v, (int, float))]

    series = (
        pd.Series(
            [v for _, v in parsed],
            index=pd.DatetimeIndex([d for d, _ in parsed]),
        )
        .groupby(level=0)
        .mean()
        .sort_index()
    )

    monthly = series.resample("ME").mean()
    if monthly.isna().any():
        monthly = monthly.interpolate(method="time").ffill().bfill()

    regular_periods = [ts.date().isoformat() for ts in monthly.index]
    regular_values = [round(float(v), 4) for v in monthly.to_numpy()]
    return regular_periods, regular_values


def forecast_series(values: list[float], horizon: int = DEFAULT_HORIZON) -> ForecastResult:
    """Forecast the next ``horizon`` points of ``values``.

    Selection is a simple runtime heuristic (not the production system's
    offline per-metric registry, which needs a batch-trained CSV this demo
    doesn't have): try Holt's linear-trend exponential smoothing when there's
    enough history for it to be meaningful, otherwise fall back to a moving
    average. Both paths report why they were chosen so the agent can narrate
    it honestly instead of implying more rigor than a ~10-point series
    supports.
    """
    horizon = max(1, min(int(horizon or DEFAULT_HORIZON), MAX_HORIZON))
    y = np.asarray([float(v) for v in values if isinstance(v, (int, float))], dtype=float)
    n = len(y)

    if n == 0:
        return ForecastResult(
            model="none",
            reason="No usable history to forecast from.",
            values=[],
            lower=[],
            upper=[],
        )

    min_points_for_ets = _min_points_for_ets(horizon)
    model = "moving_average"
    reason = (
        f"Used a moving-average fallback — {n} usable point(s) is below the "
        f"~{min_points_for_ets} needed for exponential smoothing at this horizon."
    )
    used_fallback = n < min_points_for_ets
    preds: np.ndarray

    if n >= min_points_for_ets:
        try:
            preds = _ets_forecast(y, horizon)
            if not np.all(np.isfinite(preds)):
                raise ValueError("Non-finite forecast produced.")
            model = "ets"
            reason = f"Used Holt-Winters exponential smoothing (trend only, {n} points of history)."
        except Exception as exc:  # noqa: BLE001
            preds = _moving_average_forecast(y, horizon)
            used_fallback = True
            reason = f"Exponential smoothing failed ({exc}); fell back to a moving average."
    else:
        preds = _moving_average_forecast(y, horizon)

    residuals = np.diff(y)
    lower, upper = empirical_interval(preds, residuals, alpha=0.05)

    return ForecastResult(
        model=model,
        reason=reason,
        values=[round(float(v), 4) for v in preds],
        lower=[round(float(v), 4) for v in lower],
        upper=[round(float(v), 4) for v in upper],
        used_fallback=used_fallback,
        diagnostics={"n_history_points": n, "horizon": horizon},
    )


_MONTH_STEP_DAYS = (28, 31)
_WEEK_STEP_DAYS = (6, 8)


def future_periods(periods: list[str], horizon: int) -> list[str]:
    """Extend a list of ISO ``YYYY-MM-DD`` period labels by ``horizon`` steps.

    Infers cadence (daily/weekly/monthly) from the median gap between the
    last few observed periods, then keeps stepping by that cadence. Falls
    back to monthly steps if the periods can't be parsed as dates.
    """
    parsed: list[date] = []
    for p in periods:
        try:
            parsed.append(datetime.strptime(str(p)[:10], "%Y-%m-%d").date())
        except ValueError:
            continue

    if len(parsed) < 2:
        base = parsed[-1] if parsed else date.today()
        return [_add_months(base, i + 1).isoformat() for i in range(horizon)]

    gaps = [(b - a).days for a, b in zip(parsed[:-1], parsed[1:], strict=True)][-6:]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 30

    last = parsed[-1]
    out: list[date] = []
    if _MONTH_STEP_DAYS[0] <= median_gap <= _MONTH_STEP_DAYS[1]:
        for i in range(horizon):
            out.append(_add_months(last, i + 1))
    elif _WEEK_STEP_DAYS[0] <= median_gap <= _WEEK_STEP_DAYS[1]:
        for i in range(horizon):
            out.append(last + timedelta(days=7 * (i + 1)))
    else:
        step = max(1, median_gap)
        for i in range(horizon):
            out.append(last + timedelta(days=step * (i + 1)))
    return [d.isoformat() for d in out]


def _add_months(d: date, months: int) -> date:
    """Add whole months to a date, clamping to the target month's last day."""
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, _days_in_month(year, month))
    return date(year, month, day)


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return (date(year + 1, 1, 1) - date(year, 12, 1)).days
    return (date(year, month + 1, 1) - date(year, month, 1)).days
