"""Shared test guards.

The macro panel's NOW point reads two live Fed files (Cleveland Fed inflation
nowcasts, Philadelphia Fed ADS). Tests that build the macro panel stub FRED and
Yahoo but used to reach these over the network: when Cleveland's file slowed to
20s+ per request, curl's 60s timeout with four retries hung the suite past
CI's 15-minute limit. Every test now sees both as unreachable -- the panel
already records that as a partial source -- unless a test stubs them itself.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_live_fed_nowcasts(monkeypatch):
    from market_recap.sources import nowcast

    def offline(*_args, **_kwargs):
        raise RuntimeError("live Fed nowcast fetch is disabled in tests")

    monkeypatch.setattr(nowcast, "core_pce_nowcasts", offline)
    monkeypatch.setattr(nowcast, "ads_daily", offline)
