"""The gap-fill source record is dated by the build, not by the oldest repaired session."""

from market_recap.context import gap_fill_record

SESSIONS = {
    "2026-11-26 constituents": {"ishares": 3, "nasdaq": 1, "fred": 0, "unfilled": 0},
    "2026-12-02 etfs": {"ishares": 0, "nasdaq": 2, "fred": 1, "unfilled": 1},
}


def test_an_old_repair_does_not_make_the_source_stale():
    record = gap_fill_record(SESSIONS, "2026-12-03").to_dict()
    assert record["observed_date"] == "2026-12-03"
    assert record["freshness"] != "stale"
    assert "2026-11-26 to 2026-12-02" in record["label"]
    assert record["rows"] == 7 and record["error"] == "1 series left empty" and record["status"] == "partial"


def test_one_repaired_day_is_named_alone():
    record = gap_fill_record({"2026-11-26 indices": {"ishares": 0, "nasdaq": 0, "fred": 1, "unfilled": 0}}, "2026-12-03")
    assert "(2026-11-26)" in record.label and record.error is None
