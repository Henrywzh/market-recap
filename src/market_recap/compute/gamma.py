"""Index option gamma levels from open interest: a model, not dealer inventory.

Every contract's Black-Scholes gamma is weighted by its open interest and signed
on one assumption: dealers are long the calls and short the puts customers
hold (calls +, puts -). Nobody publishes who holds what, so the levels say where
hedging flows would concentrate *if* that assumption held:

* ``net_gex_bn``: dollar gamma for a 1% move, $bn (gamma x OI x 100 x S^2 x 1%).
  Positive: hedging leans against moves; negative: it chases them.
* ``flip``: the spot, within 70-130% of today's, at which the net exposure
  crosses from negative to positive, nearest today's spot (a scenario reprice
  of every contract, not a strike sum). None when there is no such crossing.
* ``call_wall`` / ``put_wall``: the strike at or above (below) spot with the
  largest positive (negative) net gamma.

Implied volatility is a flat term curve read from Cboe's VIX1D / VIX9D / VIX /
VIX3M closes at 1 / 9 / 30 / 90 calendar days (clamped outside), scaled by
VXN / VIX for the Nasdaq-100: no skew. On a 2022 SPX sample this proxy put the
0DTE flip within 0.05% of spot of the per-contract-IV answer, the all-expiry
flip within 0.8% (quantamental-lab, docs/gamma_daily_refresh_feasibility_v1.md).
"""

from __future__ import annotations

from datetime import datetime
import math
from typing import Iterable, Mapping, Sequence

import numpy as np

# Non-overlapping buckets of calendar days to expiry, then everything.
BUCKETS: dict[str, tuple[int, int | None]] = {
    "0DTE": (0, 0), "1DTE": (1, 1), "2-7DTE": (2, 7), "8-30DTE": (8, 30),
    "31-90DTE": (31, 90), ">90DTE": (91, None), "all": (0, None),
}
TERM_DAYS = (1, 9, 30, 90)
TERM_INDICES = ("VIX1D", "VIX9D", "VIX", "VIX3M")
YEAR_SECONDS = 365 * 86400
FLIP_RANGE = (0.7, 1.3)


def term_curve(closes: Mapping[str, float], scale_by: str | None = None) -> tuple[tuple[int, ...], tuple[float, ...]]:
    """(days, vols as decimals) from the term indices; ``scale_by`` (VXN) rescales by it over VIX."""
    vols = [float(closes[name]) / 100 for name in TERM_INDICES]
    if scale_by:
        vols = [v * float(closes[scale_by]) / float(closes["VIX"]) for v in vols]
    if any(not math.isfinite(v) or v <= 0 for v in vols):
        raise ValueError("non-positive volatility index close")
    return TERM_DAYS, tuple(vols)


def contracts(rows: Iterable[Mapping], evaluate_at: datetime, curve, *, expiry_times: Mapping[str, datetime]) -> dict:
    """Arrays for the contracts with open interest still alive at ``evaluate_at``.

    ``rows``: ``{root, expiration (date), strike, side 'C'/'P', oi}``;
    ``expiry_times``: ``"{root} {expiration iso}"`` -> the expiry instant.
    """
    eval_day = evaluate_at.date()
    strike, years, dte, oi, call = [], [], [], [], []
    for row in rows:
        if row["oi"] <= 0:
            continue
        expires = expiry_times[f"{row['root']} {row['expiration'].isoformat()}"]
        t = (expires - evaluate_at).total_seconds() / YEAR_SECONDS
        if t <= 0:
            continue
        strike.append(float(row["strike"]))
        years.append(t)
        dte.append((row["expiration"] - eval_day).days)
        oi.append(float(row["oi"]))
        call.append(row["side"] == "C")
    dte_arr = np.asarray(dte, dtype=int)
    return {"strike": np.asarray(strike), "t": np.asarray(years), "dte": dte_arr, "oi": np.asarray(oi),
            "call": np.asarray(call, dtype=bool),
            "iv": np.interp(dte_arr, curve[0], curve[1]) if len(dte_arr) else np.asarray([])}


def _gamma(x, strike, t, iv, rate: float, dividend: float):
    vol = iv * np.sqrt(t)
    d1 = (np.log(x / strike) + (rate - dividend + iv * iv / 2) * t) / vol
    return np.exp(-dividend * t - 0.5 * d1 * d1) / (math.sqrt(2 * math.pi) * vol * x)


def _subset(book: dict, lo: int, hi: int | None) -> dict:
    keep = book["dte"] >= lo
    if hi is not None:
        keep &= book["dte"] <= hi
    return {k: v[keep] for k, v in book.items()}


def exposure(book: dict, x: float, rate: float, dividend: float) -> float:
    """Net dollar gamma per 1% at a hypothetical spot ``x``, $bn."""
    if not len(book["oi"]):
        return 0.0
    g = _gamma(x, book["strike"], book["t"], book["iv"], rate, dividend)
    signed = np.where(book["call"], book["oi"], -book["oi"])
    return float(np.sum(g * signed) * x * x / 1e9)


def _flip(book: dict, spot: float, rate: float, dividend: float, points: int) -> tuple[float | None, list[list[float]]]:
    grid = np.linspace(FLIP_RANGE[0] * spot, FLIP_RANGE[1] * spot, points)
    values = [exposure(book, x, rate, dividend) for x in grid]
    roots = []
    for i in range(len(grid) - 1):
        left, right = values[i], values[i + 1]
        if left < 0 <= right and not (left == 0 and right == 0):
            lo, hi = grid[i], grid[i + 1]
            for _ in range(60):
                mid = (lo + hi) / 2
                if exposure(book, mid, rate, dividend) < 0:
                    lo = mid
                else:
                    hi = mid
            roots.append((lo + hi) / 2)
    flip = min(roots, key=lambda r: abs(r - spot)) if roots else None
    return flip, [[float(x), v] for x, v in zip(grid, values)]


def levels(book: dict, spot: float, rate: float, dividend: float, *, grid_points: int = 241,
           profile: bool = False, strike_band: float = 0.06) -> dict:
    """One bucket's levels. ``profile`` adds the exposure-vs-spot curve and net gamma by strike near spot."""
    oi = book["oi"]
    out: dict = {"contracts": int(len(oi)), "call_oi": float(oi[book["call"]].sum()), "put_oi": float(oi[~book["call"]].sum())}
    if not len(oi):
        out.update(net_gex_bn=0.0, gross_gex_bn=0.0, call_gex_bn=0.0, put_gex_bn=0.0, flip=None, call_wall=None, put_wall=None)
        return out
    g = _gamma(spot, book["strike"], book["t"], book["iv"], rate, dividend) * oi * spot * spot / 1e9
    calls, puts = float(g[book["call"]].sum()), float(g[~book["call"]].sum())
    strikes = np.unique(book["strike"])
    at = np.searchsorted(strikes, book["strike"])
    net = np.zeros(len(strikes))
    np.add.at(net, at, np.where(book["call"], g, -g))
    above, below = (strikes >= spot) & (net > 0), (strikes <= spot) & (net < 0)
    flip, curve = _flip(book, spot, rate, dividend, grid_points)
    out.update(net_gex_bn=calls - puts, gross_gex_bn=calls + puts, call_gex_bn=calls, put_gex_bn=-puts,
               flip=flip,
               call_wall=float(strikes[above][np.argmax(net[above])]) if above.any() else None,
               put_wall=float(strikes[below][np.argmin(net[below])]) if below.any() else None)
    if profile:
        near = np.abs(strikes / spot - 1) <= strike_band
        out["by_strike"] = [[float(k), float(v)] for k, v in zip(strikes[near], net[near]) if v != 0]
        out["by_spot"] = curve[::4] + ([curve[-1]] if (len(curve) - 1) % 4 else [])
    return out


def summarize(book: dict, spot: float, rate: float, dividend: float, *, grid_points: int = 241,
              profiles: Sequence[str] = ("0DTE", "all"), strike_band: float = 0.06) -> dict[str, dict]:
    """Every bucket; the non-overlapping ones add up to ``all`` (checked)."""
    out = {name: levels(_subset(book, lo, hi), spot, rate, dividend, grid_points=grid_points,
                        profile=name in profiles, strike_band=strike_band)
           for name, (lo, hi) in BUCKETS.items()}
    parts = sum(out[n]["net_gex_bn"] for n in BUCKETS if n != "all")
    if not math.isclose(parts, out["all"]["net_gex_bn"], rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError("bucket net exposure does not add up to the total")
    return out
