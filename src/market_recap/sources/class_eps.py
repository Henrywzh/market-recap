"""Diluted EPS of companies that report it per share class.

SEC's company facts carry undimensioned figures only. A filer that tags its EPS
on the share-class axis (Visa's class A, Berkshire's class B) therefore has none
there, and had no trailing P/E history. The figures are in each filing's own
XBRL; this reads the listed class's from it and returns them as company-facts
rows, each with its own filing date, so the point-in-time history is built from
them exactly as from any other filer's.

Which class, and under which tag, is written down per company (``SPECS``): the
wrong one is off by orders of magnitude (Erie's class B earns $1,801 a share,
its class A $10.69), and filers rename the member (Hershey, Berkshire).

A filing never changes, so what was read up to the last seeding is committed
(``data/reference/sec_class_eps.json``, written by ``scripts/seed_class_eps.py``)
and a build reads only the filings made since, kept in the cache.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile

import httpx

from .. import cache

SEED = Path(__file__).resolve().parents[3] / "data" / "reference" / "sec_class_eps.json"
FORMS = ("10-K", "10-Q")
CLASS_AXIS = "StatementClassOfStockAxis"
# Company facts' name for the figure; whatever the filer tagged, it is read as this.
TARGET = "EarningsPerShareDiluted"
DILUTED = ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted")
# Ares still tags its EPS as a partnership's; KKR did until it converted in 2018.
UNIT_DILUTED = "NetIncomeLossNetOfTaxPerOutstandingLimitedPartnershipUnitDiluted"


@dataclass(frozen=True)
class Spec:
    ticker: str
    tags: tuple[str, ...]
    # The listed class's member names over the years. "" is an undimensioned figure.
    members: tuple[str, ...]
    # Another class to fall back on, {member: how many listed shares one is worth},
    # where the charter fixes the ratio.
    worth: dict[str, float] = field(default_factory=dict)


SPECS = {
    1403161: Spec("V", DILUTED, ("CommonClassAMember",)),
    # Berkshire has no dilutive securities and reports basic EPS only. Its 10-Qs
    # tagged class A alone until 2017; a class B share is 1/1,500 of one.
    1067983: Spec("BRK-B", ("EarningsPerShareBasic", *DILUTED),
                  ("EquivalentClassBMember", "CommonClassBMember", "EquivalentClassAMember", "CommonClassAMember"),
                  {"EquivalentClassAMember": 1500.0, "CommonClassAMember": 1500.0}),
    47111: Spec("HSY", DILUTED, ("CommonStockMember", "HersheyCommonStockMember")),
    16918: Spec("STZ", DILUTED, ("CommonClassAMember",)),
    1404912: Spec("KKR", (*DILUTED, UNIT_DILUTED), ("CommonStockMember", "CommonClassAMember", "")),
    1176948: Spec("ARES", (*DILUTED, UNIT_DILUTED),
                  ("ClassACommonStockAndNonVotingCommonStockMember", "CommonClassAMember", "")),
    922621: Spec("ERIE", DILUTED, ("CommonClassAMember",)),
}


def parse(data: bytes, spec: Spec) -> list[list]:
    """``[start, end, value]`` for every period of the listed class's EPS in one
    filing's ``-xbrl.zip``. Two different figures for one period are an error."""
    from . import segments as S

    archive = zipfile.ZipFile(io.BytesIO(data))
    names = archive.namelist()
    instance = next((n for n in names if n.endswith("_htm.xml")), None) or next(
        (n for n in names if n.endswith(".xml") and not S._NOT_AN_INSTANCE.search(n)), None)
    inline = instance is None
    if inline:
        instance = S._inline_document(archive, names)
    if instance is None:
        raise LookupError("no XBRL instance in the archive")
    contexts, raw = {}, []
    for _, element in ET.iterparse(io.BytesIO(archive.read(instance)), events=("end",)):
        name = S._local(element.tag)
        if name == "context":
            period = element.find(f"{{{S.XBRLI}}}period")
            dims = {(m.get("dimension") or "").split(":")[-1]: (m.text or "").split(":")[-1].strip()
                    for m in element.iter(f"{{{S.XBRLDI}}}explicitMember")}
            typed = next(element.iter(f"{{{S.XBRLDI}}}typedMember"), None) is not None
            start, end = (period.findtext(f"{{{S.XBRLI}}}{k}") for k in ("startDate", "endDate")) if period is not None else (None, None)
            if start and end and not typed and set(dims) <= {CLASS_AXIS}:
                contexts[element.get("id")] = (start.strip(), end.strip(), dims.get(CLASS_AXIS, ""))
        elif inline and name == "nonFraction":
            prefix, _, concept = (element.get("name") or "").partition(":")
            if prefix == "us-gaap" and concept in spec.tags:
                value = S._number("".join(element.itertext()), element.get("format"))
                if value is not None:
                    value *= 10 ** int(element.get("scale") or 0)
                    raw.append((concept, element.get("contextRef"), -value if element.get("sign") == "-" else value))
        elif not inline and name in spec.tags and "us-gaap" in element.tag:
            try:
                raw.append((name, element.get("contextRef"), float((element.text or "").strip())))
            except ValueError:
                pass
    # The first tag, then the first member, that the filer used for the period.
    picked: dict[tuple[str, str], tuple[tuple[int, int], float]] = {}
    for concept, context_id, value in raw:
        start, end, member = contexts.get(context_id, (None, None, None))
        if start is None or member not in spec.members:
            continue
        rank = (spec.tags.index(concept), spec.members.index(member))
        held = picked.get((start, end))
        if held is None or rank < held[0]:
            picked[(start, end)] = (rank, value / spec.worth.get(member, 1.0))
        elif rank == held[0] and abs(value / spec.worth.get(member, 1.0) - held[1]) > 1e-9:
            raise ValueError(f"{spec.ticker}: two EPS figures for {start}..{end}: {held[1]}, {value}")
    return [[start, end, round(value, 6)] for (start, end), (_, value) in sorted(picked.items())]


def _instance_archive(cik: int, accession: str) -> bytes:
    """The filing's XBRL instance from its folder, zipped as ``parse`` reads it:
    SEC answers some filings' ``-xbrl.zip`` with a 502 every time (Visa's 2025 10-K)."""
    from . import sec

    base = sec.ARCHIVE_FOLDER_URL.format(cik=cik, folder=accession.replace("-", ""))
    names = [i["name"] for i in json.loads(sec._get(base + "index.json", 45.0)).get("directory", {}).get("item", [])]
    name = next((n for n in names if n.endswith("_htm.xml")), None) or next(
        (n for n in names if n.endswith(".xml") and not sec._NOT_AN_INSTANCE.search(n)), None)
    if name is None:
        raise LookupError(f"{accession} lists no XBRL instance")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, sec._get(base + name, 180.0))
    return out.getvalue()


def read_filing(cik: int, form: str, accession: str, filed: str) -> list[list]:
    """One filing's rows, downloaded once and kept in the cache."""
    from . import sec, segments

    def fetch() -> str:
        try:
            data = segments._download(segments.Filing(cik, form, accession, filed, False))
        except httpx.HTTPError:
            data = _instance_archive(cik, accession)
        return json.dumps(parse(data, SPECS[cik]))

    namespace = f"{sec.NAMESPACE}/class_eps"
    text = cache.fetch_text(namespace, accession, fetch, kind="archive", suffix=".json", compress=True)
    sec._record_read(cache.path_for(namespace, accession, ".json" + cache.GZIP_SUFFIX))
    return json.loads(text)


def seeded(cik: int) -> dict[str, dict]:
    """``{accession: {form, filed, eps}}`` as committed."""
    if not SEED.exists():
        return {}
    return json.loads(SEED.read_text(encoding="utf-8"))["filers"].get(str(cik), {}).get("filings", {})


def add(cik: int, facts: dict) -> dict:
    """``facts`` with the listed class's EPS put where an undimensioned one would
    be. Any other filer's are returned untouched. A filing that cannot be read is
    reported once SEC's processing margin has passed, and tried again next build."""
    spec = SPECS.get(cik)
    if spec is None:
        return facts
    from . import sec

    filings = dict(seeded(cik))
    newest = max((f["filed"] for f in filings.values()), default="")
    now = datetime.now(timezone.utc)
    for filing in sec._statement_filings(sec._recent_block(cik)):
        if filing.form not in FORMS or filing.accession in filings or filing.filed < newest:
            continue
        try:
            rows = read_filing(cik, filing.form, filing.accession, filing.filed)
            if not rows:
                raise LookupError(f"no {spec.ticker} EPS under {', '.join(m or 'no member' for m in spec.members)}")
        except Exception as exc:  # noqa: BLE001 - one filing must not lose the filer
            sec._record_recheck(now)
            if now - filing.accepted >= sec.PROCESSING_MARGIN:
                sec._unprocessed[cik] = f"{spec.ticker} class EPS, {filing.form} {filing.accession}: {str(exc)[:200]}"
            continue
        filings[filing.accession] = {"form": filing.form, "filed": filing.filed, "eps": rows}
    rows = [{"start": start, "end": end, "val": value, "accn": accession, "form": f["form"],
             "fp": "FY" if f["form"] == "10-K" else "Q", "filed": f["filed"]}
            for accession, f in filings.items() for start, end, value in f["eps"]]
    merged = sec._merge(facts, {"facts": {"us-gaap": {TARGET: {"units": {"USD/shares": rows}}}}})
    return {**merged, "class_eps": spec.ticker}
