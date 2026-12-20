"""Shared test guards: the suite never reaches a live publisher.

Tests that build a panel stub the sources they care about, but a panel also
reads others (Fed nowcasts, Nasdaq consensus pages, ...). Whether those get
fetched can depend on the date -- a release or an expiry falling near today --
so a test that passed for months started fetching live and, with curl's 60s
timeout and four retries, hung the suite past CI's 15-minute limit (2026-12-11
on the Cleveland Fed nowcast, 2026-12-17 on Nasdaq's expectations page).

Every request made through ``market_recap.sources.http`` now fails at once, as
an unreachable publisher would; the build already records that as a missing
source. A test that needs an answer stubs the fetch or uses
``httpx.MockTransport``, which this guard leaves alone.
"""

from __future__ import annotations

import httpx
import pytest

from market_recap.sources.http import FetchError


class LiveNetworkDisabled(FetchError):
    """An unreachable publisher: callers fall back to a cached copy as they would in an outage."""


@pytest.fixture(autouse=True)
def _no_live_network(monkeypatch):
    from market_recap.sources import http, nowcast

    def offline(*_args, **_kwargs):
        raise LiveNetworkDisabled("live network access is disabled in tests")

    # curl is the first path in http.get_bytes; without it the httpx fallback
    # runs, and its real transport refuses at once.
    monkeypatch.setattr(http, "_CURL", None)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline)
    # The Fed nowcasts are named directly too: a fixture that swaps the
    # transport back in must still not reach them.
    monkeypatch.setattr(nowcast, "core_pce_nowcasts", offline)
    monkeypatch.setattr(nowcast, "ads_daily", offline)
