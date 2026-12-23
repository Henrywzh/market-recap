"""POSITIONING -> INDEX GAMMA: the levels the morning gamma snapshot recorded.

Reads ``gamma/`` on the snapshots branch (snapshots/gamma.py); no HTTP
requests. The latest record is shown whole; earlier ones give each index's
flip and walls over time. Levels derived from OCC open interest are published
only with ``publish_allowed`` and a ``permission_reference`` recorded.
"""

from __future__ import annotations

from datetime import date

from ..compute.gamma import BUCKETS
from ..sources import snapshot_store
from ..util import SourceRecord

# The buckets a skew-free volatility proxy reads reliably. Beyond a week the
# put skew decides the sign: on 2026-12-18 the proxy put SPX all-expiry net
# gamma at +9.3bn where quote-implied vols gave -5.4bn.
RELIABLE = ("0DTE", "1DTE", "2-7DTE")
HISTORY_BUCKETS = ("0DTE", "all")
METHOD = ("Open interest from OCC's series search (standard roots only) x Black-Scholes gamma, signed on one assumption: "
          "dealers are long the calls and short the puts customers hold. Nobody publishes who holds what, so these are "
          "where hedging would concentrate if that held, not observed dealer positions. Net GEX: $bn of gamma for a 1% "
          "move (gamma x OI x 100 x spot^2 x 1%); positive means hedging leans against moves, negative means it chases "
          "them. Flip: the spot, within 70-130% of the close, where the whole book's net gamma turns from negative to "
          "positive, nearest the close (every contract repriced; not a strike sum). Call / put wall: the strike above "
          "(below) the close with the largest positive (negative) net gamma. Implied volatility is a flat term curve "
          "from Cboe's VIX1D / VIX9D / VIX / VIX3M closes at 1 / 9 / 30 / 90 days, rescaled by VXN / VIX for the "
          "Nasdaq-100: no skew. Within a week that proxy matched per-contract quote IV closely (SPX 0DTE flip within "
          "0.05% of spot on a 2022 sample; 7,279 vs 7,281 on 2026-12-18); beyond a week the put skew can reverse the "
          "sign of net GEX, so those buckets and the all-expiry total are marked as skew-blind. Spot, volatility "
          "indices and the T-bill rate are the prior session's closes; the evaluation instant is the next open, so "
          "contracts settling at that open (AM SPX/NDX) are already gone. OCC's file does not state its own date.")


def build_component(as_of: str, settings: dict, log=None) -> dict | None:
    if not (settings.get("publish_allowed") is True and str(settings.get("permission_reference", "")).strip()):
        return {"unavailable": "public display permission not recorded"}
    records = snapshot_store.gamma_records(date.fromisoformat(as_of), sessions=int(settings.get("history_sessions", 120)))
    if not records:
        return {"unavailable": "no gamma snapshot recorded yet"}
    latest = records[-1]
    indices = {}
    order = list(settings.get("order") or [])
    recorded = latest.get("indices") or {}
    for key in sorted(recorded, key=lambda k: (order.index(k) if k in order else len(order), k)):
        row = recorded[key]
        history = {name: [] for name in HISTORY_BUCKETS}
        for record in records:
            past = (record.get("indices") or {}).get(key)
            if not past:
                continue
            for name in HISTORY_BUCKETS:
                b = (past.get("buckets") or {}).get(name) or {}
                history[name].append({"date": record["evaluation_session"], "spot": past.get("spot"),
                                      "flip": b.get("flip"), "call_wall": b.get("call_wall"),
                                      "put_wall": b.get("put_wall"), "net_gex_bn": b.get("net_gex_bn")})
        indices[key] = {
            "label": row.get("label"), "spot": row.get("spot"),
            "spot_source": row.get("spot_source"), "term_vols": row.get("term_vols"),
            "open_interest": (row.get("occ") or {}).get("open_interest"),
            "series_with_oi": (row.get("occ") or {}).get("series_with_oi"),
            "buckets": [{"name": name, "reliable": name in RELIABLE, **(row.get("buckets") or {}).get(name, {})}
                        for name in BUCKETS],
            "history": history,
        }
    if log is not None:
        log.add(SourceRecord("occ_gamma", "OCC series search open interest (gamma snapshot)", settings.get("source_url", ""),
                             latest["prior_session"], rows=len(records),
                             status="ok" if indices and not latest.get("failed") else "partial",
                             error="; ".join(f"{k}: {v}" for k, v in (latest.get("failed") or {}).items()) or None))
    return {"evaluation_session": latest["evaluation_session"], "prior_session": latest["prior_session"],
            "fetched_at": latest.get("fetched_at"), "vol_closes": latest.get("vol_closes"), "rate": latest.get("rate"),
            "oi_same_as_previous": latest.get("oi_same_as_previous") or [], "failed": latest.get("failed") or {},
            "sessions_recorded": len(records), "indices": indices, "reliable_buckets": list(RELIABLE),
            "source_url": settings.get("source_url"), "permission_reference": settings.get("permission_reference"),
            "method": METHOD}
