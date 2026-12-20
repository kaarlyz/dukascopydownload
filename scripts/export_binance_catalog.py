#!/usr/bin/env python3
"""Export active Binance Spot pairs (USDT, USDC, EUR, BTC) into data/binance_instruments.json."""

from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = BASE_DIR / "data" / "binance_instruments.json"
API_BASE = "https://data-api.binance.vision"
UA = "Mozilla/5.0 (compatible; dukascopydownload/1.0)"
QUOTES = ("USDT", "USDC", "EUR", "BTC")

COIN_INFO: dict[str, tuple[str, str]] = {
    "BTC": ("Bitcoin", "bitcoin btc xbt"),
    "ETH": ("Ethereum", "ethereum eth ether"),
    "BNB": ("BNB", "binance bnb"),
    "SOL": ("Solana", "solana sol"),
    "XRP": ("XRP (Ripple)", "ripple xrp"),
    "DOGE": ("Dogecoin", "dogecoin doge"),
    "ADA": ("Cardano", "cardano ada"),
    "TRX": ("TRON", "tron trx"),
    "AVAX": ("Avalanche", "avalanche avax"),
    "LINK": ("Chainlink", "chainlink link lnk lnkusd"),
    "DOT": ("Polkadot", "polkadot dot"),
    "LTC": ("Litecoin", "litecoin ltc"),
    "BCH": ("Bitcoin Cash", "bitcoin cash bch"),
    "UNI": ("Uniswap", "uniswap uni"),
    "XLM": ("Stellar", "stellar xlm"),
    "AAVE": ("Aave", "aave ave aveusd"),
    "COMP": ("Compound", "compound cmp cmpusd"),
    "DASH": ("Dash", "dash dsh dshusd"),
    "NEAR": ("NEAR Protocol", "near"),
    "SUI": ("Sui", "sui"),
    "APT": ("Aptos", "aptos apt"),
    "ARB": ("Arbitrum", "arbitrum arb"),
    "OP": ("Optimism", "optimism op"),
    "PEPE": ("Pepe", "pepe"),
    "SHIB": ("Shiba Inu", "shiba shib"),
    "TON": ("Toncoin", "toncoin ton"),
    "MATIC": ("Polygon", "polygon matic"),
    "POL": ("Polygon (POL)", "polygon pol matic"),
    "ATOM": ("Cosmos", "cosmos atom"),
    "FIL": ("Filecoin", "filecoin fil"),
    "ETC": ("Ethereum Classic", "ethereum classic etc"),
    "HBAR": ("Hedera", "hedera hbar"),
    "ICP": ("Internet Computer", "icp"),
    "VET": ("VeChain", "vechain vet"),
    "ALGO": ("Algorand", "algorand algo"),
    "PAXG": ("PAX Gold", "gold paxg xau xauusd"),
}

QUOTE_NAMES = {
    "USDT": "Tether",
    "USDC": "USD Coin",
    "EUR": "Euro",
    "BTC": "Bitcoin",
}


def http_get_json(url: str, timeout: int = 20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with net.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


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


def fetch_earliest_date(symbol: str) -> str:
    params = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": "1d",
        "startTime": 0,
        "limit": 1,
    })
    url = f"{API_BASE}/api/v3/klines?{params}"
    try:
        rows = http_get_json(url, timeout=12)
        if rows:
            ts_ms = int(rows[0][0])
            return dt.datetime.fromtimestamp(ts_ms / 1000, tz=dt.timezone.utc).strftime("%Y-%m-%dT00:00:00.000Z")
    except Exception:
        pass
    return "2020-01-01T00:00:00.000Z"


def build_aliases(base: str, quote: str) -> str:
    base_l = base.lower()
    quote_l = quote.lower()
    tokens: list[str] = []
    if quote == "USDT":
        # Keep exact {base}usd aliases on USDT pairs so searching e.g. "btcusd" puts BTCUSDT first.
        tokens.extend([f"{base_l}usd", f"{base_l}/usd"])
    tokens.extend([f"{base_l}{quote_l}", f"{base_l}/{quote_l}", base_l])
    if base in COIN_INFO:
        tokens.extend(COIN_INFO[base][1].split())
    return " ".join(dict.fromkeys(tokens))


def main() -> None:
    cached_dates = load_cached_start_dates()
    info = http_get_json(f"{API_BASE}/api/v3/exchangeInfo", timeout=30)
    raw_symbols = [
        s for s in info.get("symbols", [])
        if s.get("quoteAsset") in QUOTES
        and s.get("status") == "TRADING"
        and s.get("isSpotTradingAllowed", True)
        and s["symbol"].isascii()
        and s["symbol"].isalnum()
    ]

    earliest_map = dict(cached_dates)
    missing = [s["symbol"] for s in raw_symbols if s["symbol"] not in earliest_map]
    if missing:
        with ThreadPoolExecutor(max_workers=20) as pool:
            future_map = {pool.submit(fetch_earliest_date, sym): sym for sym in missing}
            for fut in as_completed(future_map):
                sym = future_map[fut]
                earliest_map[sym] = fut.result()

    instruments = []
    for s in raw_symbols:
        sym = s["symbol"].upper()
        base = s["baseAsset"].upper()
        quote = s["quoteAsset"].upper()
        start_iso = earliest_map.get(sym, "2020-01-01T00:00:00.000Z")
        base_name = COIN_INFO[base][0] if base in COIN_INFO else base
        quote_name = QUOTE_NAMES.get(quote, quote)
        desc = f"{base_name} vs {quote_name} (Spot)"

        instruments.append({
            "id": sym.lower(),
            "binanceSymbol": sym,
            "name": f"{base}/{quote}",
            "code": f"{base}-{quote}",
            "description": desc,
            "category": "Crypto",
            "aliases": build_aliases(base, quote),
            "startDates": {
                "tick": start_iso,
                "s1": start_iso,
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
        json.dumps(
            {
                "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "count": len(instruments),
                "quotes": list(QUOTES),
                "instruments": instruments,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Exported {len(instruments)} Binance Spot ({'/'.join(QUOTES)}) instruments to {OUT_PATH}")


if __name__ == "__main__":
    main()
