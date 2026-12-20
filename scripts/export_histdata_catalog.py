#!/usr/bin/env python3
"""Export available instruments from HistData.com into data/histdata_instruments.json."""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = BASE_DIR / "data" / "histdata_instruments.json"
INDEX_URL = "https://www.histdata.com/download-free-forex-data/?/ascii/1-minute-bar-quotes"

MONTHS = {
    "january": "01", "february": "02", "march": "03", "april": "04",
    "may": "05", "june": "06", "july": "07", "august": "08",
    "september": "09", "october": "10", "november": "11", "december": "12",
}

METADATA = {
    "XAUUSD": ("Metals/Cmdty", "Gold vs US Dollar", "gold emas xau"),
    "XAUEUR": ("Metals/Cmdty", "Gold vs Euro", "gold emas xau"),
    "XAUGBP": ("Metals/Cmdty", "Gold vs British Pound", "gold emas xau"),
    "XAUCHF": ("Metals/Cmdty", "Gold vs Swiss Franc", "gold emas xau"),
    "XAUAUD": ("Metals/Cmdty", "Gold vs Australian Dollar", "gold emas xau"),
    "XAGUSD": ("Metals/Cmdty", "Silver vs US Dollar", "silver perak xag"),
    "WTIUSD": ("Metals/Cmdty", "WTI Light Crude Oil", "wti oil usoil crude"),
    "BCOUSD": ("Metals/Cmdty", "Brent Crude Oil", "brent oil ukoil crude"),
    "NSXUSD": ("Indices", "US Tech 100 Index (NASDAQ 100)", "nas100 nasdaq nasdaq100 nq ustec"),
    "SPXUSD": ("Indices", "US 500 Index (S&P 500)", "spx500 sp500 us500 es"),
    "UDXUSD": ("Indices", "US Dollar Index (DXY)", "dxy dollar index"),
    "GRXEUR": ("Indices", "Germany DAX Index", "dax dax40 ger30 ger40"),
    "FRXEUR": ("Indices", "France CAC 40 Index", "cac40 fra40"),
    "ETXEUR": ("Indices", "Euro Stoxx 50 Index", "stoxx50 eu50"),
    "UKXGBP": ("Indices", "UK FTSE 100 Index", "ftse ftse100 uk100"),
    "JPXJPY": ("Indices", "Japan Nikkei 225 Index", "nikkei nk225 jp225"),
    "HKXHKD": ("Indices", "Hong Kong Hang Seng Index", "hsi hk50 hang seng"),
    "AUXAUD": ("Indices", "Australia ASX 200 Index", "asx200 aus200"),
}


def parse_since_date(since_text: str) -> str:
    # e.g. "2009/March" -> "2009-03-01"
    parts = [p.strip().lower() for p in since_text.split("/")]
    if len(parts) == 2 and parts[0].isdigit():
        mm = MONTHS.get(parts[1], "01")
        return f"{parts[0]}-{mm}-01T00:00:00.000Z"
    return "2009-01-01T00:00:00.000Z"


def main() -> None:
    req = urllib.request.Request(INDEX_URL, headers={"User-Agent": "Mozilla/5.0"})
    with net.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    matches = re.findall(
        r'/download-free-forex-historical-data/\?/ascii/1-minute-bar-quotes/([A-Za-z0-9]+)"[^>]*><strong>([^<]+)</strong></a><br/>\(([^)]+)\)',
        html,
    )

    instruments = []
    seen = set()
    for sym, display_name, since_text in matches:
        sym_up = sym.upper()
        if sym_up in seen:
            continue
        seen.add(sym_up)

        start_iso = parse_since_date(since_text)
        if sym_up in METADATA:
            cat, desc, aliases = METADATA[sym_up]
        else:
            cat = "Forex"
            desc = f"{display_name} Spot"
            aliases = ""

        instruments.append({
            "id": sym_up.lower(),
            "histdataSymbol": sym_up,
            "name": display_name,
            "code": display_name.replace("/", "-"),
            "description": desc,
            "category": cat,
            "aliases": aliases,
            "startDates": {
                "tick": start_iso,
                "m1": start_iso,
                "m5": start_iso,
                "m15": start_iso,
                "m30": start_iso,
                "h1": start_iso,
                "h4": start_iso,
                "d1": start_iso,
                "mn1": start_iso,
            },
        })

    instruments.sort(key=lambda x: x["id"])
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps({"count": len(instruments), "instruments": instruments}, indent=2),
        encoding="utf-8",
    )
    print(f"Exported {len(instruments)} HistData instruments to {OUT_PATH}")


if __name__ == "__main__":
    main()
