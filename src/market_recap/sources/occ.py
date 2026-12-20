"""OCC series search: open interest of every listed series of one underlying.

OCC documents this as a batch endpoint for machine use
(https://www.theocc.com/specialpages/batch-processing-changes): a tab-separated
attachment, one line per root, expiration and strike, with call and put open
interest. OCC's morning figures are from the preceding settlement; the file
itself does not state its date, so the retrieval time is recorded beside it.

Only the standard roots configured per index are read (SPX/SPXW, NDX/NDXP):
FLEX and other non-standard roots (4SPX, 2SPX, SPXO...) have deliverables or
settlement this project has not verified, and are counted, not used.
"""

from __future__ import annotations

from datetime import date

from .http import get_text

URL = "https://marketdata.theocc.com/series-search?symbolType=U&symbol={symbol}"


def fetch(symbol: str) -> str:
    return get_text(URL.format(symbol=symbol), timeout=60.0, retries=2)


def parse(text: str, symbol: str, roots: tuple[str, ...] | list[str]) -> tuple[list[dict], dict[str, int]]:
    """``[{root, expiration, strike, side, oi}]`` for ``roots``, and line counts of every other root."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != f"Series Search Results for {symbol}":
        raise ValueError(f"not an OCC series search answer for {symbol}")
    try:
        header = next(i for i, line in enumerate(lines) if line.startswith("ProductSymbol\t"))
    except StopIteration as exc:
        raise ValueError("OCC answer has no column header") from exc
    rows, other, seen = [], {}, set()
    for line in lines[header + 1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) < 10:
            raise ValueError(f"short OCC line: {line[:60]!r}")
        root = cells[0].strip()
        if root not in roots:
            other[root] = other.get(root, 0) + 1
            continue
        expiration = date(int(cells[2]), int(cells[3]), int(cells[4]))
        strike = int(cells[5]) + int(cells[6]) / 1000
        sides = cells[7]
        for side, count in (("C", cells[8]), ("P", cells[9])):
            oi = int(count)
            if side not in sides:
                if oi:
                    raise ValueError("open interest on a side OCC does not list")
                continue
            key = (root, expiration, strike, side)
            if oi < 0 or strike <= 0 or key in seen:
                raise ValueError(f"bad or duplicate OCC series {key}")
            seen.add(key)
            rows.append({"root": root, "expiration": expiration, "strike": strike, "side": side, "oi": oi})
    missing = set(roots) - {r["root"] for r in rows}
    if missing:
        raise ValueError(f"OCC answer lacks roots {sorted(missing)}")
    return rows, other
