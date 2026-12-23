"""Once-a-session index gamma levels, recorded before the open.

OCC publishes today's open interest, never yesterday's, so the levels can only
have a history if they are computed and kept each morning. Taken on weekdays
before the session the levels are for (``[snapshots.gamma]``): the evaluation
instant is that session's 09:30 New York open; spot, the volatility indices and
the rate are the prior session's closes. One file set per evaluation date:

- ``gamma/YYYY/YYYY-MM-DD.json``: per index (SPX, NDX), the inputs and
  ``compute.gamma.summarize`` for every days-to-expiry bucket, with the
  exposure-vs-spot curve and net gamma by strike for the 0DTE and all buckets.
- ``gamma/YYYY/YYYY-MM-DD-oi.csv.gz``: the standard-root series with open
  interest, as OCC served them, for re-derivation.

A model on an assumption (dealers long calls, short puts) with a skew-free
volatility proxy: see compute.gamma. A second run for a date already recorded
is skipped, unless an index's OCC file was byte-identical to the one the
previous session's record used, or an index failed: OCC had not posted the new open interest yet,
so a later run records it again. A weekday run after the close is skipped: the
next session's open interest is only posted overnight, so it would record the
wrong day's.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math

import pandas as pd

from ..compute import gamma as G
from ..compute.catalysts import is_session, nyse_early_closes
from ..config import load_config
from ..sources import cboe, occ, yahoo
from . import store
from .options import discount_rate, yahoo_last

COLUMNS = ("index", "root", "expiration", "strike", "side", "oi")
VOL_INDICES = (*G.TERM_INDICES, "VXN")


def sessions_around(local: datetime) -> tuple[date, date]:
    """(evaluation session, prior session): today's if its close is still ahead, else the next."""
    day = local.date()
    if not (is_session(day) and local.time() < store.parse_clock("16:00")):
        day += timedelta(days=1)
        while not is_session(day):
            day += timedelta(days=1)
    prior = day - timedelta(days=1)
    while not is_session(prior):
        prior -= timedelta(days=1)
    return day, prior


def expiry_instant(root: str, expiration: date, am_roots) -> datetime:
    """AM-settled roots settle at the open; PM roots at the close (13:00 on an early close)."""
    if root in am_roots:
        clock = "09:30"
    else:
        clock = "13:00" if expiration in nyse_early_closes(expiration.year) else "16:00"
    return datetime.combine(expiration, store.parse_clock(clock), tzinfo=store.NEW_YORK)


def _close_on(series, day: date) -> float | None:
    """The close dated ``day`` exactly; never an earlier one standing in for it."""
    on_day = series[[pd.Timestamp(i).date() == day for i in series.index]].dropna()
    if on_day.empty:
        return None
    value = float(on_day.iloc[-1])
    return value if math.isfinite(value) and value > 0 else None


def _prior_close(spec: dict, closes, prior: date) -> tuple[float, str]:
    """The index's close on ``prior`` and where it was read.

    Yahoo's daily history sometimes carries the session with an empty close
    until after the next open (2026-12-22, both indices). Then: Cboe's own file
    where it publishes the index, else Yahoo's last quote, only if stamped on
    ``prior`` at or after that session's close.
    """
    symbol = spec["symbol"]
    value = _close_on(closes[symbol].dropna(), prior) if symbol in closes.columns else None
    if value is not None:
        return value, "Yahoo daily close"
    tried = ["Yahoo daily close is missing"]
    if spec.get("cboe_symbol"):
        try:
            value = _close_on(cboe.fetch_index(spec["cboe_symbol"], session=prior), prior)
            if value is not None:
                return value, "Cboe daily close"
            tried.append("Cboe has none")
        except Exception as exc:  # noqa: BLE001 - the quote is tried next
            tried.append(f"Cboe: {str(exc)[:80]}")
    try:
        price, stamp = yahoo_last(symbol)
        quoted = datetime.fromtimestamp(stamp, store.NEW_YORK)
        clock = store.parse_clock("13:00" if prior in nyse_early_closes(prior.year) else "16:00")
        if quoted.date() == prior and quoted.time() >= clock and math.isfinite(price) and price > 0:
            return float(price), "Yahoo last quote after the close"
        tried.append(f"Yahoo's quote is of {quoted:%Y-%m-%d %H:%M}")
    except Exception as exc:  # noqa: BLE001 - reported below
        tried.append(f"Yahoo quote: {str(exc)[:80]}")
    raise ValueError(f"no {symbol} close for {prior}: " + "; ".join(tried))


def _previous_hashes(base, evaluation: date) -> dict[str, str]:
    """OCC file hash per index in the latest record before ``evaluation``."""
    earlier = sorted(p for p in base.glob("*/*.json") if p.stem < evaluation.isoformat())
    if not earlier:
        return {}
    try:
        indices = json.loads(earlier[-1].read_text()).get("indices") or {}
    except (OSError, ValueError):
        return {}
    return {key: (row.get("occ") or {}).get("sha256") for key, row in indices.items()}


def _clean(levels: dict) -> dict:
    def tidy(value):
        if isinstance(value, float):
            return round(value, 6) if math.isfinite(value) else None
        if isinstance(value, list):
            return [tidy(v) for v in value]
        if isinstance(value, dict):
            return {k: tidy(v) for k, v in value.items()}
        return value
    return tidy(levels)


def run(*, root=None, now: datetime | None = None, force: bool = False) -> dict:
    config = load_config()
    settings = config.get("snapshots", {}).get("gamma", {})
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(store.NEW_YORK)
    if local.weekday() >= 5 and not force:
        return {"status": "skipped", "reason": f"{local:%a} is not a weekday"}
    if is_session(local.date()) and local.time() >= store.parse_clock("16:00") and not force:
        return {"status": "skipped", "reason": "after the close: OCC posts the next session's open interest overnight"}
    evaluation, prior = sessions_around(local)
    evaluate_at = datetime.combine(evaluation, store.parse_clock("09:30"), tzinfo=store.NEW_YORK)
    folder = store.day_dir(store.root_dir(root), "gamma", evaluate_at)
    meta_path = folder / f"{evaluation}.json"
    if meta_path.exists() and not force:
        try:
            recorded = json.loads(meta_path.read_text())
            stale = recorded.get("oi_same_as_previous") or recorded.get("failed")
        except (OSError, ValueError):
            stale = True
        if not stale:
            return {"status": "skipped", "reason": f"{evaluation} already recorded"}
    previous = _previous_hashes(folder.parent, evaluation)

    vols, vol_dates = {}, {}
    for name in VOL_INDICES:
        try:
            series = cboe.fetch_index(name, session=prior)
        except Exception as exc:  # noqa: BLE001 - reported, the run fails below
            return {"status": "failed", "reason": f"Cboe {name}: {str(exc)[:200]}"}
        value = _close_on(series, prior)
        if value is None:
            return {"status": "failed", "reason": f"Cboe {name} has no close for {prior}"}
        vols[name], vol_dates[name] = value, prior.isoformat()
    try:
        rate, rate_time = discount_rate(settings.get("rate_symbol", "^IRX"))
        rate_source = settings.get("rate_symbol", "^IRX")
    except Exception:  # noqa: BLE001 - a fixed rate moves the levels by a strike at most
        rate, rate_time, rate_source = float(settings.get("fallback_rate", 0.04)), None, "fixed fallback"
    indices = settings.get("index") or []
    try:
        closes = yahoo.fetch_closes([spec["symbol"] for spec in indices], period="1mo", use_cache=False)
    except Exception:  # noqa: BLE001 - _prior_close has other sources
        closes = pd.DataFrame()

    fetched_at = store.utc_stamp(now)
    record = {"evaluation_session": evaluation.isoformat(), "evaluate_at": evaluate_at.isoformat(),
              "prior_session": prior.isoformat(), "fetched_at": fetched_at,
              "vol_closes": vols, "rate": {"continuous": rate, "source": rate_source, "quoted_at": rate_time},
              "model": "OI x Black-Scholes gamma; dealers long calls, short puts; skew-free VIX-term IV",
              "indices": {}, "failed": {}}
    oi_rows = []
    for spec in indices:
        key = spec["key"]
        try:
            spot, spot_source = _prior_close(spec, closes, prior)
            text = occ.fetch(spec["occ_symbol"])
            rows, other = occ.parse(text, spec["occ_symbol"], tuple(spec["roots"]))
            am_roots = set(spec.get("am_roots") or [])
            times = {f"{r['root']} {r['expiration'].isoformat()}": expiry_instant(r["root"], r["expiration"], am_roots)
                     for r in rows}
            curve = G.term_curve(vols, spec.get("vol_scale"))
            book = G.contracts(rows, evaluate_at, curve, expiry_times=times)
            dividend = float(spec["dividend_yield"])
            buckets = G.summarize(book, spot, rate, dividend, grid_points=int(settings.get("grid_points", 241)),
                                  strike_band=float(settings.get("strike_band", 0.06)))
        except Exception as exc:  # noqa: BLE001 - one index must not lose the other
            record["failed"][key] = str(exc)[:300]
            continue
        record["indices"][key] = {
            "label": spec["label"], "spot": spot, "spot_symbol": spec["symbol"], "spot_source": spot_source,
            "dividend_yield": dividend,
            "term_vols": dict(zip([str(d) for d in curve[0]], curve[1])),
            "occ": {"url": occ.URL.format(symbol=spec["occ_symbol"]), "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "roots": list(spec["roots"]), "series_with_oi": int(len(book["oi"])),
                    "open_interest": float(book["oi"].sum()), "other_roots_lines": other},
            "buckets": _clean(buckets),
        }
        oi_rows += [{"index": key, **r} for r in rows if r["oi"] > 0]
        if previous.get(key) == record["indices"][key]["occ"]["sha256"]:
            record.setdefault("oi_same_as_previous", []).append(key)
    if not record["indices"]:
        return {"status": "failed", "reason": "no index computed", **record}
    if meta_path.exists() and not force:
        try:
            kept = set(json.loads(meta_path.read_text()).get("indices") or {})
        except (OSError, ValueError):
            kept = set()
        if kept - set(record["indices"]):
            return {"status": "partial", "reason": "kept the earlier record: this run read fewer indices",
                    "evaluation_session": evaluation.isoformat(), "indices": sorted(kept), "failed": record["failed"]}
    store.write_csv(folder / f"{evaluation}-oi.csv.gz", oi_rows, COLUMNS, compress=True)
    meta_path.write_text(json.dumps(record, indent=1, sort_keys=True, default=str) + "\n")
    status = "ok" if not record["failed"] and not record.get("oi_same_as_previous") else "partial"
    return {"status": status, "evaluation_session": evaluation.isoformat(), "indices": sorted(record["indices"]),
            "failed": record["failed"]}
