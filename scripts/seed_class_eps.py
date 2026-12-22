"""Write data/reference/sec_class_eps.json: the listed class's EPS from every
10-K and 10-Q since 2015 of the filers in sources.class_eps.SPECS.

Run again after adding a company there. Filings already in the file are kept as
read; only the missing ones are downloaded (about a second each, SEC's limit).

Usage: PYTHONPATH=src python scripts/seed_class_eps.py
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sys

from market_recap import cache
from market_recap.sources import class_eps as C, sec, segments

SINCE = "2015-01-01"


def filings(cik: int) -> list[tuple[str, str, str]]:
    document = segments._submissions(cik)
    rows = segments._rows(document["filings"]["recent"])
    for page in document["filings"].get("files", []):
        if (page.get("filingTo") or "9") >= SINCE:
            rows += segments._rows(json.loads(cache.fetch_text(
                f"{sec.NAMESPACE}/submissions", page["name"].removesuffix(".json"),
                lambda name=page["name"]: sec._get(f"https://data.sec.gov/submissions/{name}", 45.0),
                kind="archive", suffix=".json", compress=True)))
    return sorted({r[1]: r[:3] for r in rows if r[0] in C.FORMS and r[3] and r[2] >= SINCE}.values(), key=lambda r: r[2])


def main() -> int:
    out, failed = {}, []
    for cik, spec in C.SPECS.items():
        known = C.seeded(cik)
        todo = [f for f in filings(cik)]

        def read(f):
            try:
                return known[f[1]]["eps"] if f[1] in known else C.read_filing(cik, *f)
            except Exception as exc:  # noqa: BLE001 - reported below
                return f"{type(exc).__name__}: {exc}"

        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(read, todo))
        kept = {}
        for (form, accession, filed), eps in zip(todo, results):
            if isinstance(eps, str) or not eps:
                failed.append(f"{spec.ticker} {form} {accession} {filed}: {eps or 'no EPS found'}")
            else:
                kept[accession] = {"form": form, "filed": filed, "eps": eps}
        out[str(cik)] = {"ticker": spec.ticker, "filings": kept}
        print(f"{spec.ticker}: {len(kept)} of {len(todo)} filings", flush=True)
    for line in failed:
        print("not read:", line, file=sys.stderr)
    text = json.dumps({"source": "SEC EDGAR filings' own XBRL (sources/class_eps.py)", "filers": out}, indent=None, separators=(",", ":"))
    C.SEED.write_text(text.replace('"0', '\n"0') + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
