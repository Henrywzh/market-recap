"""Paths, cache policy and the parsed dashboard contract.

Every panel reads its universe and labels from ``config/dashboard.toml``. A
builder that hard-codes a ticker or a series id is a bug: the contract is the
single place that says what this dashboard claims to cover.

Numbers that are *definitions* live here as named constants -- a trading year
is 252 sessions whatever the user wants the page to show. Numbers that are
*choices* live in the TOML, because someone should be able to change what the
page covers without editing Python.
"""

from __future__ import annotations

from datetime import time, timedelta
from functools import lru_cache
from pathlib import Path
import tomllib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config" / "dashboard.toml"
# The AI supply chain the CHAIN panel reads, and the filing evidence for each
# link (scripts/chain_evidence.py writes it).
CHAIN_PATH = REPO_ROOT / "config" / "ai_chain.toml"
CHAIN_EVIDENCE_PATH = REPO_ROOT / "config" / "ai_chain_evidence.json"
# The archived real-time comparison of the regime map's nowcast candidates.
NOWCAST_EVALUATION_PATH = REPO_ROOT / "config" / "nowcast_evaluation.json"
# The month-end real-time growth / inflation quadrant, 2014 on (scripts/nowcast_evaluation).
REGIME_QUADRANT_HISTORY_PATH = REPO_ROOT / "config" / "regime_quadrant_history.json"
# The S&P 500's breadth on each day's own members, 2021 to its freeze date
# (scripts/freeze_spx_pit_breadth.py); the live build continues it.
SPX_PIT_BREADTH_PATH = REPO_ROOT / "config" / "spx_pit_breadth.json"

CACHE_DIR = REPO_ROOT / "data" / "cache"
ARTIFACT_DIR = REPO_ROOT / "artifacts"
TICKER_ARTIFACT_DIR = ARTIFACT_DIR / "tickers"
DCF_ARTIFACT_DIR = ARTIFACT_DIR / "dcf"
FINANCIALS_ARTIFACT_DIR = ARTIFACT_DIR / "financials"
VALUATION_ARTIFACT_DIR = ARTIFACT_DIR / "valuation"
ETF_ARTIFACT_DIR = ARTIFACT_DIR / "etfs"
XRAY_ARTIFACT_DIR = ARTIFACT_DIR / "xray"
EVENTS_ARTIFACT_DIR = ARTIFACT_DIR / "events"
# One file per SECTORS page (MARKET, each sector, each sub-industry): the page's relative line and P/E band.
SECTORS_ARTIFACT_DIR = ARTIFACT_DIR / "sectors"

# Identify this client honestly. Sending a Chrome User-Agent from a Python
# process is actively counter-productive: FRED's edge accepts curl's own
# identifier instantly and stalls the same request when it claims to be a
# browser, because the claim contradicts the TLS fingerprint. SEC additionally
# requires a contactable identifier from automated clients.
USER_AGENT = "market-recap/0.1 (research; henrywzh88@gmail.com)"
SEC_USER_AGENT = USER_AGENT

# --- Calendar definitions ---------------------------------------------------
# A US trading year, used wherever a per-session figure is annualised. It is a
# convention, not a preference, so it is not in the TOML.
TRADING_DAYS_PER_YEAR = 252
MONTHS_PER_YEAR = 12

# Period windows shared by every multi-period table and heat map in the site.
# Trading-day counts, not calendar days: a return labelled 1M must be measured
# the same way on every panel or the tabs disagree with each other. ``YTD`` is
# deliberately ``None`` -- it is a calendar rule, not a fixed window, and every
# helper that walks this table has to branch on it anyway.
PERIOD_TRADING_DAYS: dict[str, int | None] = {
    "1D": 1,
    "1W": 5,
    "2W": 10,
    "1M": 21,
    "4W": 20,
    "2M": 42,
    "3M": 63,
    "4M": 84,
    "6M": 126,
    "YTD": None,
    "1Y": TRADING_DAYS_PER_YEAR,
    "2Y": TRADING_DAYS_PER_YEAR * 2,
    "3Y": TRADING_DAYS_PER_YEAR * 3,
    "5Y": TRADING_DAYS_PER_YEAR * 5,
    "10Y": TRADING_DAYS_PER_YEAR * 10,
}

# The longest window any chart offers, and therefore how much history a baked
# per-ticker artifact needs to carry. One number, so the technicals chart, the
# flow chart and the cross-listing chart cannot drift apart.
CHART_SESSIONS = PERIOD_TRADING_DAYS["2Y"]


def period_sessions(label: str) -> int | None:
    """Sessions in a named window. Raises on an unknown label rather than
    silently returning ``None``, which a caller would read as "YTD"."""
    if label not in PERIOD_TRADING_DAYS:
        raise KeyError(f"unknown period {label!r}; known: {', '.join(PERIOD_TRADING_DAYS)}")
    return PERIOD_TRADING_DAYS[label]


# --- Freshness --------------------------------------------------------------
# A quote older than one session is not a "latest" value; a daily history may
# legitimately span a weekend or an exchange holiday.
#
# ``monthly_release`` is dated by the observation's *reference month*, not by
# when it was published. July PCE is the current print through late September
# because BEA publishes it with a two-month lag, so a window sized to the
# reference date has to carry that lag or it labels a perfectly current series
# stale every single month.
FRESHNESS = {
    "daily_close": {"stale_after_calendar_days": 7},
    "published_curve": {"stale_after_calendar_days": 7},
    "monthly_release": {"stale_after_calendar_days": 100},
    # A frozen copy of a series its publisher withdrew (Yahoo's forward P/E,
    # snapshots branch archive/): it is dated by its last point and never updates.
    "frozen_archive": {"stale_after_calendar_days": 36500},
    # A quarter is dated by its first day and its advance estimate lands about four
    # months later, so the prior quarter stays current until the next one prints.
    "quarterly_release": {"stale_after_calendar_days": 190},
    # Cleveland's inflation nowcast moves daily, ADS after each input release;
    # two weeks without either means the source stopped, not a quiet stretch.
    "nowcast": {"stale_after_calendar_days": 14},
    "fund_holdings": {"stale_after_calendar_days": 10},
    # The newest 10-K/10-Q across the whole universe. Some member files one in
    # almost every week of the year; three without any means the check broke.
    "filings": {"stale_after_calendar_days": 21},
    # A 10-K, by contrast, comes once a year per company: among the largest
    # 120 the gap between two runs to about 45 days (Cisco on 2026-09-10, then
    # Micron in mid-October), so 21 days failed every build in between.
    "annual_filings": {"stale_after_calendar_days": 75},
    # Vanguard publishes holdings monthly, a few weeks after month end.
    "monthly_holdings": {"stale_after_calendar_days": 60},
    # FactSet's Earnings Insight: weekly in season, less often between them.
    "weekly_article": {"stale_after_calendar_days": 45},
    # Weekly series (Fed H.4.1, NFCI, CFTC positions): one missed release is late, two is stale.
    "weekly_release": {"stale_after_calendar_days": 16},
    # FINRA short interest: two rounds a month, each published about seven
    # business days after its settlement date. One missed round is late.
    "biweekly_release": {"stale_after_calendar_days": 30},
    # A quarter-end figure (capex from 10-Qs): due about 45 days after the
    # quarter closes, so it is not stale until the next one is overdue.
    "quarterly_filing": {"stale_after_calendar_days": 140},
    # The Fed's Z.1 comes out about ten weeks after a quarter ends, but on its
    # own calendar: Q2 on 2026-09-11, Q3 on 2026-12-10, so a quarter-end figure
    # stays the newest for about 163 days. 140 failed every build from
    # 2026-11-18 until the December release.
    "z1_release": {"stale_after_calendar_days": 185},
    # OFR's Form PF aggregates trail further: large advisers file within 60
    # days of quarter end, and OFR publishes the quarter months after that, so
    # a quarter-end figure is the newest for well over five months.
    "form_pf_release": {"stale_after_calendar_days": 250},
}
DEFAULT_FRESHNESS_POLICY = "daily_close"

# How old the *build itself* may be before the page stops calling itself
# current. Published into the manifest so the browser reads one set of
# thresholds rather than a second copy hard-coded in JavaScript.
BUILD_AGE_HOURS = {"current": 24, "recent": 72}

# --- Cache policy -----------------------------------------------------------
# One table instead of a TTL invented separately inside each source module.
# The key names the *kind* of thing being cached, because the right lifetime
# follows from how often the publisher changes it, not from which vendor it is.
#
# ``missing`` is the negative cache: how long to believe a 404. An issuer that
# does not publish a file for a fund today will not start within the week, and
# re-probing thirty-four funds on every build cost more than the fetches that
# succeeded.
CACHE_TTL = {
    "intraday_snapshot": timedelta(hours=12),   # quotes / fund facts
    "daily_file": timedelta(days=1),            # per session: see SESSION_KINDS
    # alternative-data commits at any hour, not once a session: a daily lifetime
    # left a rebuild started right after its update on the previous evening's file.
    "sibling_repo": timedelta(hours=1),
    "macro_series": timedelta(hours=12),        # FRED, revised on a publication schedule
    "reference_data": timedelta(days=7),        # ticker maps, screeners, GICS labels
    # SEC company facts are refetched when the filer's submissions index shows
    # a newer 10-K/10-Q, or when they pass a backstop age staggered by filer
    # (sources.sec); this lifetime is only the last resort behind both.
    "filings": timedelta(days=40),
    "missing": timedelta(days=7),               # negative cache for a 404
    "archive": timedelta(days=365),             # published articles, past calendar pages
}


# A session is "complete" when nearly the whole panel has printed a close.
# Anything less is a session in progress: the provider serves an intraday bar
# for whatever it refreshed most recently, and a few hundred cached symbols
# still end on the prior close. The same share decides when a basket return
# still describes the basket rather than part of it.
SESSION_COVERAGE_THRESHOLD = 0.90

# A "daily" file is stale once a new session has been published, not 24 hours
# after it was fetched. With a pure TTL, a nightly run that starts a few minutes
# earlier than the night before finds yesterday's closes still "fresh", never
# fetches today's session, and passes validation a day behind. So these kinds
# are also invalidated at every rollover: the weekday time in New York by which
# the evening publishers (State Street holdings/NAV, Treasury's par curve, the
# settled close) have posted. The nightly job runs after it for the same reason.
SESSION_KINDS = frozenset({"daily_file"})
MARKET_TIMEZONE = "America/New_York"
SESSION_ROLLOVER = time(18, 30)


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("rb") as handle:
        return tomllib.load(handle)


def ensure_dirs() -> None:
    for path in (CACHE_DIR, ARTIFACT_DIR, TICKER_ARTIFACT_DIR, DCF_ARTIFACT_DIR, FINANCIALS_ARTIFACT_DIR, VALUATION_ARTIFACT_DIR, ETF_ARTIFACT_DIR,
                 XRAY_ARTIFACT_DIR, EVENTS_ARTIFACT_DIR, SECTORS_ARTIFACT_DIR):
        path.mkdir(parents=True, exist_ok=True)
