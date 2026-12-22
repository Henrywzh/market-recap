"""EPS reported per share class, read from the filing's own XBRL."""

from datetime import datetime, timedelta, timezone
import io
import json
import zipfile

import pytest

from market_recap.sources import class_eps as C, sec

YEAR = ("2025-01-01", "2025-12-31")


def _zip(facts, tag="EarningsPerShareDiluted"):
    """An instance with one context per (member, start, end)."""
    contexts, values = [], []
    for i, (member, start, end, value) in enumerate(facts):
        dims = f'<e><x:explicitMember dimension="us-gaap:StatementClassOfStockAxis">{member}</x:explicitMember></e>' if member else ""
        contexts.append(f'<i:context id="c{i}">{dims}<i:period><i:startDate>{start}</i:startDate><i:endDate>{end}</i:endDate></i:period></i:context>')
        values.append(f'<g:{tag} contextRef="c{i}" unitRef="u">{value}</g:{tag}>')
    xml = ('<r xmlns:i="http://www.xbrl.org/2003/instance" xmlns:x="http://xbrl.org/2006/xbrldi" xmlns:g="http://fasb.org/us-gaap/2025">'
           + "".join(contexts + values) + "</r>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("filing_htm.xml", xml)
    return out.getvalue()


def test_the_listed_class_is_read_and_the_others_are_not():
    erie = _zip([("us-gaap:CommonClassBMember", *YEAR, 1801), ("us-gaap:CommonClassAMember", *YEAR, 10.69), ("", *YEAR, 7)])
    assert C.parse(erie, C.SPECS[922621]) == [[*YEAR, 10.69]]


def test_a_partnership_tag_and_a_class_a_only_filing_are_read():
    ares = _zip([("ares:ClassACommonStockAndNonVotingCommonStockMember", *YEAR, 1.71)], tag=C.UNIT_DILUTED)
    assert C.parse(ares, C.SPECS[1176948]) == [[*YEAR, 1.71]]
    berkshire = C.SPECS[1067983]
    assert C.parse(_zip([("brka:EquivalentClassAMember", *YEAR, 15502)], tag="EarningsPerShareBasic"), berkshire) == [[*YEAR, pytest.approx(10.334667)]]
    both = _zip([("brka:EquivalentClassAMember", *YEAR, 46563), ("brka:EquivalentClassBMember", *YEAR, 31.04)], tag="EarningsPerShareBasic")
    assert C.parse(both, berkshire) == [[*YEAR, 31.04]]                 # its own figure wins over the converted one


def test_two_figures_for_one_period_are_an_error():
    with pytest.raises(ValueError, match="two EPS figures"):
        C.parse(_zip([("us-gaap:CommonClassAMember", *YEAR, 1.0), ("us-gaap:CommonClassAMember", *YEAR, 2.0)]), C.SPECS[1403161])


def _filing(accession, filed, accepted):
    return sec.LatestFiling("10-Q", accession, filed, accepted)


def test_new_filings_are_added_to_the_seed_and_a_failure_is_reported(monkeypatch):
    now = datetime.now(timezone.utc)
    seed = {"a": {"form": "10-K", "filed": "2026-02-01", "eps": [[*YEAR, 10.0]]}}
    monkeypatch.setattr(C, "seeded", lambda cik: seed)
    monkeypatch.setattr(sec, "_recent_block", lambda cik: {})
    monkeypatch.setattr(sec, "_statement_filings", lambda block: [
        _filing("a", "2026-02-01", now), _filing("b", "2026-05-01", now), _filing("old", "2020-05-01", now),
        _filing("fresh", "2026-08-01", now), _filing("bad", "2026-08-01", now - timedelta(days=2))])
    read = []

    def read_filing(cik, form, accession, filed):
        read.append(accession)
        if accession in ("bad", "fresh"):
            raise LookupError("down")
        return [["2026-01-01", "2026-03-31", 3.0]]

    monkeypatch.setattr(C, "read_filing", read_filing)
    monkeypatch.setattr(sec, "_unprocessed", {})
    facts = C.add(1403161, {"facts": {"us-gaap": {}}})
    rows = facts["facts"]["us-gaap"][C.TARGET]["units"]["USD/shares"]
    assert [(r["accn"], r["filed"], r["fp"], r["val"]) for r in rows] == [("a", "2026-02-01", "FY", 10.0), ("b", "2026-05-01", "Q", 3.0)]
    assert read == ["b", "fresh", "bad"]                                # neither the seeded one nor one older than the seed
    assert "bad" in sec._unprocessed[1403161] and "fresh" not in sec._unprocessed[1403161]
    untouched = {"facts": {}}
    assert C.add(320193, untouched) is untouched


def test_the_committed_seed_covers_every_company_without_a_missing_quarter():
    filers = json.loads(C.SEED.read_text())["filers"]
    assert set(filers) == {str(cik) for cik in C.SPECS}
    for cik in C.SPECS:
        history = sec.eps_history({"facts": {"us-gaap": {C.TARGET: {"units": {"USD/shares": [
            {"start": s, "end": e, "val": v, "form": f["form"], "filed": f["filed"]}
            for f in C.seeded(cik).values() for s, e, v in f["eps"]]}}}}})
        ends = [datetime.fromisoformat(q["period_end"]) for q in history if q["period_end"] >= "2016-09"]
        assert len(ends) >= 40 and all((b - a).days < 110 for a, b in zip(ends, ends[1:])), C.SPECS[cik].ticker


def _annual(filed, values):
    return [{"start": f"{y}-01-01", "end": f"{y}-12-31", "val": v, "form": "10-K", "fp": "FY", "filed": filed} for y, v in values.items()]


def test_a_restatement_that_is_not_a_split_is_not_read_as_one():
    def facts(rows):
        return {"class_eps": "KKR", "facts": {"us-gaap": {C.TARGET: {"units": {"USD/shares": rows}}}}}
    restated = _annual("2023-02-27", {2021: 7.31, 2022: -1.21}) + _annual("2024-02-29", {2021: 7.42, 2022: -0.79})
    assert sec.share_splits(facts(restated)) == []
    split = _annual("2023-02-27", {2021: 8.0, 2022: 4.0}) + _annual("2024-02-29", {2021: 2.0, 2022: 1.0})
    assert sec.share_splits(facts(split)) == [("2023-02-27", 4.0)]


def test_blackrock_is_joined_to_its_old_registrant_up_to_the_reorganisation(monkeypatch):
    def facts(rows):
        return {"entityName": "x", "facts": {"us-gaap": {C.TARGET: {"units": {"USD/shares": rows}}}}}
    new, old = facts(_annual("2025-02-25", {2024: 42.01})), facts(_annual("2024-02-23", {2023: 36.51}) + _annual("2025-03-01", {2024: 9.0}))
    monkeypatch.setattr(sec, "fetch_company_facts", lambda cik, use_cache=True: {2012383: new, 1364742: old}[cik])
    merged, ciks = sec.fetch_filer_facts(2012383)
    assert ciks == [2012383, 1364742]
    assert sorted(r["val"] for r in merged["facts"]["us-gaap"][C.TARGET]["units"]["USD/shares"]) == [36.51, 42.01]
