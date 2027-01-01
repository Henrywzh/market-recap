"""alternative-data files are re-read within a session, not once a session."""

from datetime import timedelta
import os
import time

from market_recap import cache
from market_recap.sources import altdata


def test_a_file_cached_earlier_the_same_session_is_fetched_again(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    served = {"sha": "old"}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return [{"sha": served["sha"], "commit": {"committer": {"date": "2027-01-01T20:03:35Z"}}}]

    monkeypatch.setattr(altdata.httpx, "get", lambda *a, **k: Response())
    path = "ramp/ramp_ai_token_activity.parquet"
    assert altdata.commit(path)["sha"] == "old"
    served["sha"] = "new"
    assert altdata.commit(path)["sha"] == "old"            # a second read in the same build

    earlier = time.time() - timedelta(hours=2).total_seconds()
    for file in tmp_path.rglob("*"):
        if file.is_file():
            os.utime(file, (earlier, earlier))
    assert altdata.commit(path)["sha"] == "new"
