#!/usr/bin/env python3
"""Export Binance USD-M Futures symbols from data.binance.vision S3 index (no fapi dependency)."""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = BASE_DIR / "data" / "binance_futures_instruments.json"
S3_BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
UA = "Mozilla/5.0 (compatible; dukascopydownload/1.0)"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}

COIN_NAMES = {
    "BTC": ("Bitcoin", "bitcoin btc xbt"),
    "ETH": ("Ethereum", "ethereum eth ether"),
    "BNB": ("BNB", "binance bnb"),
    "SOL": ("Solana", "solana sol"),
    "XRP": ("XRP (Ripple)", "ripple xrp"),
    "DOGE": ("Dogecoin", "dogecoin doge"),
    "ADA": ("Cardano", "cardano ada"),
    "TRX": ("TRON", "tron trx"),
    "AVAX": ("Avalanche", "avalanche avax"),
    "LINK": ("Chainlink", "chainlink link lnk"),
    "DOT": ("Polkadot", "polkadot dot"),
    "LTC": ("Litecoin", "litecoin ltc"),
    "BCH": ("Bitcoin Cash", "bitcoin cash bch"),
    "UNI": ("Uniswap", "uniswap uni"),
    "XLM": ("Stellar", "stellar xlm"),
    "AAVE": ("Aave", "aave"),
    "SUI": ("Sui", "sui"),
    "NEAR": ("NEAR", "near"),
    "APT": ("Aptos", "aptos apt"),
    "ARB": ("Arbitrum", "arbitrum arb"),
    "OP": ("Optimism", "optimism op"),
    "PAXG": ("PAX Gold", "gold paxg xau"),
    "XAU": ("Gold Perp", "gold xau xauusd"),
}


def s3_list(prefix: str, delimiter: str = "", max_keys: int = 1000, marker: str = "") -> ET.Element:
    params = {"prefix": prefix, "max-keys": str(max_keys)}
    if delimiter:
        params["delimiter"] = delimiter
    if marker:
        params["marker"] = marker
    url = f"{S3_BASE}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with net.urlopen(req, timeout=20) as resp:
        return ET.fromstring(resp.read())


def list_um_symbols() -> list[str]:
    syms: list[str] = []
    marker = ""
    while True:
        root = s3_list("data/futures/um/monthly/klines/", delimiter="/", max_keys=1000, marker=marker)
        prefixes = root.findall("s3:CommonPrefixes/s3:Prefix", NS)
        for cp in prefixes:
            if not cp.text:
                continue
            part = cp.text.rstrip("/").split("/")[-1]
            if not (part.isascii() and part.isalnum()):
                continue
            if part.endswith("USDT") or part.endswith("USDC"):
                syms.append(part)
        if root.findtext("s3:IsTruncated", default="false", namespaces=NS) != "true":
            break
        marker = root.findtext("s3:NextMarker", default="", namespaces=NS) or (prefixes[-1].text if prefixes else "")
        if not marker:
            break
    return sorted(set(syms))


def load_cached_start_dates() -> dict[str, str]:
    if not OUT_PATH.exists():
        return {}
    try:
        items = json.loads(OUT_PATH.read_text(encoding="utf-8")).get("instruments", [])
        return {
            x["binanceSymbol"]: x["startDates"]["m1"]
            for x in items
            if x.get("binanceSymbol") and x.get("startDates", {}).get("m1")
        }
    except Exception:
        return {}


def fetch_earliest_month(symbol: str) -> str:
    try:
        root = s3_list(f"data/futures/um/monthly/klines/{symbol}/1d/", max_keys=1)
        key = root.findtext("s3:Contents/s3:Key", default="", namespaces=NS)
        m = re.search(r"-(\d{4})-(\d{2})\.zip$", key)
        if m:
            return f"{m.group(1)}-{m.group(2)}-01T00:00:00.000Z"
    except Exception:
        pass
    return "2020-01-01T00:00:00.000Z"


def build_aliases(base: str, quote: str) -> str:
    b = base.lower()
    q = quote.lower()
    tokens = ["perp", "futures", "um", f"{b}{q}", f"{b}/{q}", b]
    if quote == "USDT":
        tokens.extend([f"{b}usd", f"{b}/usd", f"{b}perp"])
    if base in COIN_NAMES:
        tokens.extend(COIN_NAMES[base][1].split())
    return " ".join(dict.fromkeys(tokens))


def main() -> None:
    cached_dates = load_cached_start_dates()
    symbols = list_um_symbols()

    earliest_map = dict(cached_dates)
    missing = [s for s in symbols if s not in earliest_map]
    if missing:
        with ThreadPoolExecutor(max_workers=20) as pool:
            futs = {pool.submit(fetch_earliest_month, sym): sym for sym in missing}
            for fut in as_completed(futs):
                earliest_map[futs[fut]] = fut.result()

    instruments = []
    for sym in symbols:
        quote = "USDT" if sym.endswith("USDT") else "USDC"
        base = sym[: -len(quote)]
        start_iso = earliest_map.get(sym, "2020-01-01T00:00:00.000Z")
        base_label = COIN_NAMES[base][0] if base in COIN_NAMES else base
        desc = f"{base_label} Perpetual ({quote}, Funding/OI)"

        instruments.append({
            "id": f"{sym.lower()}_perp",
            "binanceSymbol": sym,
            "name": f"{base}/{quote}-P",
            "code": f"{base}-{quote}-PERP",
            "description": desc,
            "category": "Crypto",
            "aliases": build_aliases(base, quote),
            "startDates": {
                "m1": start_iso,
                "m5": start_iso,
                "m15": start_iso,
                "m30": start_iso,
                "h1": start_iso,
                "h4": start_iso,
                "d1": start_iso,
                "funding": start_iso,
                "metrics": "2021-12-01T00:00:00.000Z" if start_iso < "2021-12-01" else start_iso,
            },
        })

    instruments.sort(key=lambda x: x["id"])
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(
            {
                "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "count": len(instruments),
                "instruments": instruments,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Exported {len(instruments)} Binance USD-M Futures instruments to {OUT_PATH}")


if __name__ == "__main__":
    main()
