"""Index gamma levels: OCC parsing, the model, the morning snapshot and the panel."""

from datetime import date, datetime, timezone
import json
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from market_recap.compute import gamma as G
from market_recap.sources import occ

NY = ZoneInfo("America/New_York")
OCC_TEXT = """Series Search Results for SPX

Products for this underlying symbol are traded on: 
CBOE 

\t\tSeries/contract\t\tStrike\t\t\tOpen Interest\t\t\t
ProductSymbol\tyear\tMonth\tDay\tInteger\tDec\tC/P\tCall\tPut\tPosition Limit\t
4SPX  \t\t2026\t12\t21\t68\t360\tC   \t5\t0\t0
SPXW  \t\t2026\t12\t21\t7000\t000\tC P \t100\t9000\t0
SPXW  \t\t2026\t12\t21\t7300\t000\tC P \t4000\t4000\t0
SPXW  \t\t2026\t12\t21\t7400\t000\tC P \t8000\t10\t0
SPX   \t\t2027\t01\t15\t7350\t500\tC P \t3000\t2500\t0
"""


def test_occ_parse_keeps_standard_roots_counts_the_rest_and_reads_fractional_strikes():
    rows, other = occ.parse(OCC_TEXT, "SPX", ("SPX", "SPXW"))
    assert other == {"4SPX": 1}
    assert {(r["root"], r["strike"], r["side"], r["oi"]) for r in rows if r["root"] == "SPX"} == {("SPX", 7350.5, "C", 3000), ("SPX", 7350.5, "P", 2500)}
    assert len(rows) == 8 and rows[0]["expiration"] == date(2026, 12, 21)
    with pytest.raises(ValueError):
        occ.parse(OCC_TEXT.replace("SPX   \t", "XSP   \t"), "SPX", ("SPX", "SPXW"))      # a standard root missing
    with pytest.raises(ValueError):
        occ.parse("<html>blocked</html>", "SPX", ("SPX", "SPXW"))


def _book(rows, evaluate_at, vols=None):
    times = {f"{r['root']} {r['expiration'].isoformat()}": datetime.combine(r["expiration"], datetime.min.time().replace(hour=16), tzinfo=NY)
             for r in rows}
    curve = G.term_curve(vols or {"VIX1D": 15, "VIX9D": 15, "VIX": 17, "VIX3M": 20})
    return G.contracts(rows, evaluate_at, curve, expiry_times=times)


def test_levels_sign_calls_positive_puts_negative_and_find_the_flip_between_the_walls():
    rows, _ = occ.parse(OCC_TEXT, "SPX", ("SPX", "SPXW"))
    book = _book(rows, datetime(2026, 12, 21, 9, 30, tzinfo=NY))
    out = G.summarize(book, 7300.0, 0.04, 0.015, grid_points=121)
    zero = out["0DTE"]
    assert zero["call_wall"] == 7400.0 and zero["put_wall"] == 7000.0
    assert zero["call_gex_bn"] > 0 and zero["put_gex_bn"] < 0
    assert zero["flip"] is not None and 7000 < zero["flip"] < 7400
    assert G.exposure(G._subset(book, 0, 0), zero["flip"], 0.04, 0.015) == pytest.approx(0, abs=1e-6)
    # Buckets add up; a bucket with no contracts is empty, not invented.
    assert sum(out[b]["net_gex_bn"] for b in G.BUCKETS if b != "all") == pytest.approx(out["all"]["net_gex_bn"])
    assert out["1DTE"]["contracts"] == 0 and out["1DTE"]["flip"] is None
    assert "by_strike" in out["all"] and "by_spot" in out["0DTE"] and "by_strike" not in out["2-7DTE"]


def test_a_contract_settled_by_the_evaluation_instant_carries_no_gamma():
    rows = [{"root": "SPXW", "expiration": date(2026, 12, 18), "strike": 7300.0, "side": "C", "oi": 100}]
    assert len(_book(rows, datetime(2026, 12, 21, 9, 30, tzinfo=NY))["oi"]) == 0


def test_term_curve_rescales_by_vxn_and_refuses_a_zero_close():
    days, vols = G.term_curve({"VIX1D": 15, "VIX9D": 15, "VIX": 20, "VIX3M": 22, "VXN": 25}, "VXN")
    assert days == (1, 9, 30, 90) and vols[2] == pytest.approx(0.25)
    with pytest.raises(ValueError):
        G.term_curve({"VIX1D": 0, "VIX9D": 15, "VIX": 20, "VIX3M": 22})


def test_sessions_around_the_open_and_the_weekend():
    from market_recap.snapshots import gamma as snap
    assert snap.sessions_around(datetime(2026, 12, 21, 4, 40, tzinfo=NY)) == (date(2026, 12, 21), date(2026, 12, 18))   # Monday morning
    assert snap.sessions_around(datetime(2026, 12, 18, 18, 0, tzinfo=NY)) == (date(2026, 12, 21), date(2026, 12, 18))   # Friday evening
    assert snap.expiry_instant("SPX", date(2027, 1, 15), {"SPX"}).hour == 9
    assert snap.expiry_instant("SPXW", date(2026, 11, 27), {"SPX"}).hour == 13                                        # day after Thanksgiving


def _patch_inputs(monkeypatch, snap, text=OCC_TEXT):
    idx = pd.DatetimeIndex([pd.Timestamp("2026-12-17"), pd.Timestamp("2026-12-18")])
    monkeypatch.setattr(snap.cboe, "fetch_index", lambda name, session=None: pd.Series([18.0, 17.0], index=idx))
    monkeypatch.setattr(snap, "discount_rate", lambda symbol: (0.042, "2026-12-18T20:00:00+00:00"))
    monkeypatch.setattr(snap.yahoo, "fetch_closes", lambda symbols, **_: pd.DataFrame({"^GSPC": [7250.0, 7300.0]}, index=idx))
    monkeypatch.setattr(snap.occ, "fetch", lambda symbol: text)


def _settings(monkeypatch, snap):
    config = {"snapshots": {"gamma": {"grid_points": 61, "index": [
        {"key": "SPX", "label": "S&P 500", "symbol": "^GSPC", "occ_symbol": "SPX", "roots": ["SPX", "SPXW"],
         "am_roots": ["SPX"], "dividend_yield": 0.015}]}}}
    monkeypatch.setattr(snap, "load_config", lambda: config)


def test_snapshot_records_the_levels_and_a_second_run_reruns_only_when_occ_had_not_updated(monkeypatch, tmp_path):
    from market_recap.snapshots import gamma as snap
    _settings(monkeypatch, snap)
    _patch_inputs(monkeypatch, snap)
    monday = datetime(2026, 12, 21, 9, 40, tzinfo=timezone.utc)
    first = snap.run(root=tmp_path, now=monday)
    assert first["status"] == "ok" and first["evaluation_session"] == "2026-12-21"
    record = json.loads((tmp_path / "gamma/2026/2026-12-21.json").read_text())
    spx = record["indices"]["SPX"]
    assert spx["spot"] == 7300.0 and record["prior_session"] == "2026-12-18" and spx["occ"]["other_roots_lines"] == {"4SPX": 1}
    assert spx["buckets"]["0DTE"]["call_wall"] == 7400.0
    assert (tmp_path / "gamma/2026/2026-12-21-oi.csv.gz").exists()
    assert snap.run(root=tmp_path, now=monday)["status"] == "skipped"
    # Tuesday: OCC still serves Monday's file -> recorded as possibly stale, and asked again later.
    tuesday = datetime(2026, 12, 22, 9, 40, tzinfo=timezone.utc)
    idx = pd.DatetimeIndex([pd.Timestamp("2026-12-18"), pd.Timestamp("2026-12-21")])
    monkeypatch.setattr(snap.cboe, "fetch_index", lambda name, session=None: pd.Series([17.0, 16.0], index=idx))
    monkeypatch.setattr(snap.yahoo, "fetch_closes", lambda symbols, **_: pd.DataFrame({"^GSPC": [7300.0, 7320.0]}, index=idx))
    stale = snap.run(root=tmp_path, now=tuesday)
    assert stale["status"] == "partial"
    assert json.loads((tmp_path / "gamma/2026/2026-12-22.json").read_text())["oi_same_as_previous"] == ["SPX"]
    monkeypatch.setattr(snap.occ, "fetch", lambda symbol: OCC_TEXT.replace("\t4000\t4000", "\t4100\t4000"))
    assert snap.run(root=tmp_path, now=tuesday)["status"] == "ok"


def test_snapshot_refuses_a_volatility_close_from_an_earlier_session(monkeypatch, tmp_path):
    from market_recap.snapshots import gamma as snap
    _settings(monkeypatch, snap)
    _patch_inputs(monkeypatch, snap)
    monkeypatch.setattr(snap.cboe, "fetch_index", lambda name, session=None: pd.Series([18.0], index=pd.DatetimeIndex([pd.Timestamp("2026-12-17")])))
    result = snap.run(root=tmp_path, now=datetime(2026, 12, 21, 9, 40, tzinfo=timezone.utc))
    assert result["status"] == "failed" and "no close for 2026-12-18" in result["reason"]


def test_panel_reads_records_without_look_ahead_and_needs_a_recorded_permission(monkeypatch, tmp_path):
    from market_recap.panels import gamma as panel
    from market_recap.snapshots import gamma as snap
    _settings(monkeypatch, snap)
    _patch_inputs(monkeypatch, snap)
    snap.run(root=tmp_path, now=datetime(2026, 12, 21, 9, 40, tzinfo=timezone.utc))
    monkeypatch.setattr(panel.snapshot_store, "root", lambda: tmp_path)
    allowed = {"publish_allowed": True, "permission_reference": "owner decision", "history_sessions": 10}
    assert panel.build_component("2026-12-18", {"publish_allowed": True}) == {"unavailable": "public display permission not recorded"}
    assert "unavailable" in panel.build_component("2026-12-17", allowed)              # recorded from 12-18 closes: later than the build
    out = panel.build_component("2026-12-18", allowed)
    spx = out["indices"]["SPX"]
    assert out["evaluation_session"] == "2026-12-21" and [b["name"] for b in spx["buckets"]] == list(G.BUCKETS)
    assert {b["name"]: b["reliable"] for b in spx["buckets"]}["all"] is False
    assert spx["history"]["0DTE"][-1]["call_wall"] == 7400.0
    assert spx["spot_source"] == "Yahoo daily close"


def test_a_late_weekday_run_does_not_record_the_next_session(tmp_path):
    from datetime import datetime, timezone
    from market_recap.snapshots import gamma as snapshot
    late = datetime(2026, 12, 21, 21, 30, tzinfo=timezone.utc)      # 16:30 New York
    result = snapshot.run(root=tmp_path, now=late)
    assert result["status"] == "skipped" and "after the close" in result["reason"]
    assert not list(tmp_path.rglob("*.json"))


def test_a_missing_yahoo_close_falls_back_to_cboe_then_to_a_quote_after_the_close(monkeypatch):
    from market_recap.snapshots import gamma as snap

    prior, idx = date(2026, 12, 22), pd.DatetimeIndex([pd.Timestamp("2026-12-21"), pd.Timestamp("2026-12-22")])
    closes = pd.DataFrame({"^GSPC": [7349.16, float("nan")], "^NDX": [27897.92, float("nan")]}, index=idx)
    spx, ndx = {"symbol": "^GSPC", "cboe_symbol": "SPX"}, {"symbol": "^NDX"}
    stamp = lambda *clock: datetime(*clock, tzinfo=snap.store.NEW_YORK).timestamp()  # noqa: E731
    monkeypatch.setattr(snap.cboe, "fetch_index", lambda name, session=None: pd.Series([7349.16, 7318.07], index=idx))
    monkeypatch.setattr(snap, "yahoo_last", lambda symbol: (27528.256, stamp(2026, 12, 22, 17, 15)))
    assert snap._prior_close(spx, closes, prior) == (7318.07, "Cboe daily close")
    assert snap._prior_close(ndx, closes, prior) == (27528.256, "Yahoo last quote after the close")
    assert snap._prior_close(ndx, closes.ffill(), prior) == (27897.92, "Yahoo daily close")
    for moment in ((2026, 12, 22, 15, 59), (2026, 12, 23, 9, 31), (2026, 12, 21, 17, 0)):
        monkeypatch.setattr(snap, "yahoo_last", lambda symbol, m=moment: (27000.0, stamp(*m)))
        with pytest.raises(ValueError, match="no \\^NDX close for 2026-12-22"):
            snap._prior_close(ndx, closes, prior)
