#!/usr/bin/env python3
"""Generate curated Yahoo Finance catalog (US Stocks/ETFs, IDX/IHSG, Global Indices, FX/Crypto fallbacks)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = BASE_DIR / "data" / "yahoo_instruments.json"

# (symbol, display_name, category, description, aliases, earliest_d1)
CURATED: list[tuple[str, str, str, str, str, str]] = [
    # Indonesian (IDX)
    ("^JKSE", "IHSG / ^JKSE", "Indices", "IDX Composite Index (Indonesia)", "ihsg jkse idx indonesia composite", "1990-04-06"),
    ("BBCA.JK", "BBCA.JK", "Stocks/ETFs", "Bank Central Asia Tbk", "bbca bca indonesia idx bank", "2004-06-08"),
    ("BBRI.JK", "BBRI.JK", "Stocks/ETFs", "Bank Rakyat Indonesia Tbk", "bbri bri indonesia idx bank", "2003-11-10"),
    ("BMRI.JK", "BMRI.JK", "Stocks/ETFs", "Bank Mandiri Tbk", "bmri mandiri indonesia idx bank", "2003-07-14"),
    ("BBNI.JK", "BBNI.JK", "Stocks/ETFs", "Bank Negara Indonesia Tbk", "bbni bni indonesia idx bank", "2003-10-08"),
    ("TLKM.JK", "TLKM.JK", "Stocks/ETFs", "Telkom Indonesia Tbk", "tlkm telkom indonesia idx", "2004-09-29"),
    ("ASII.JK", "ASII.JK", "Stocks/ETFs", "Astra International Tbk", "asii astra indonesia idx", "2000-01-03"),
    ("ICBP.JK", "ICBP.JK", "Stocks/ETFs", "Indofood CBP Sukses Makmur", "icbp indofood indonesia idx", "2010-10-07"),
    ("INDF.JK", "INDF.JK", "Stocks/ETFs", "Indofood Sukses Makmur", "indf indofood indonesia idx", "2000-01-03"),
    ("UNVR.JK", "UNVR.JK", "Stocks/ETFs", "Unilever Indonesia Tbk", "unvr unilever indonesia idx", "2000-01-03"),
    ("ANTM.JK", "ANTM.JK", "Stocks/ETFs", "Aneka Tambang Tbk", "antm antam gold indonesia idx", "2000-01-03"),
    ("ADRO.JK", "ADRO.JK", "Stocks/ETFs", "Alamtri Resources Indonesia", "adro adaro coal indonesia idx", "2008-07-16"),
    ("GOTO.JK", "GOTO.JK", "Stocks/ETFs", "GoTo Gojek Tokopedia Tbk", "goto gojek tokopedia indonesia idx", "2022-04-11"),
    ("BRIS.JK", "BRIS.JK", "Stocks/ETFs", "Bank Syariah Indonesia Tbk", "bris bsi syariah indonesia idx", "2018-05-09"),
    ("AMMN.JK", "AMMN.JK", "Stocks/ETFs", "Amman Mineral Internasional", "ammn amman indonesia idx", "2023-07-07"),
    ("PTBA.JK", "PTBA.JK", "Stocks/ETFs", "Bukit Asam Tbk", "ptba coal indonesia idx", "2002-12-23"),
    ("MDKA.JK", "MDKA.JK", "Stocks/ETFs", "Merdeka Copper Gold Tbk", "mdka merdeka indonesia idx", "2015-06-19"),
    ("KLBF.JK", "KLBF.JK", "Stocks/ETFs", "Kalbe Farma Tbk", "klbf kalbe indonesia idx", "2000-01-03"),
    # Global Indices
    ("^GSPC", "SPX / ^GSPC", "Indices", "S&P 500 Index", "spx spx500 sp500 us500", "1950-01-03"),
    ("^NDX", "NDX / ^NDX", "Indices", "NASDAQ 100 Index", "nas100 nasdaq nasdaq100 ndx ustec", "1985-10-01"),
    ("^IXIC", "IXIC / ^IXIC", "Indices", "NASDAQ Composite Index", "nasdaq ixic composite", "1971-02-05"),
    ("^DJI", "DJI / ^DJI", "Indices", "Dow Jones Industrial Average", "us30 dow dj30 dji", "1992-01-02"),
    ("^VIX", "VIX / ^VIX", "Indices", "CBOE Volatility Index", "vix volatility fear", "1990-01-02"),
    ("^N225", "N225 / ^N225", "Indices", "Nikkei 225 Index", "nikkei jp225 nk225 japan", "1965-01-05"),
    ("^HSI", "HSI / ^HSI", "Indices", "Hang Seng Index", "hsi hk50 hong kong", "1986-12-31"),
    ("^GDAXI", "DAX / ^GDAXI", "Indices", "Germany DAX Index", "dax dax40 ger40 ger30", "1987-12-30"),
    ("^FTSE", "FTSE / ^FTSE", "Indices", "UK FTSE 100 Index", "ftse ftse100 uk100", "1984-01-03"),
    ("DX-Y.NYB", "DXY / DX-Y.NYB", "Indices", "US Dollar Index (DXY)", "dxy dollar index", "1971-01-04"),
    # US ETFs
    ("SPY", "SPY", "Stocks/ETFs", "SPDR S&P 500 ETF Trust", "spy sp500 etf", "1993-01-29"),
    ("QQQ", "QQQ", "Stocks/ETFs", "Invesco QQQ Trust (NASDAQ 100)", "qqq nasdaq nas100 etf", "1999-03-10"),
    ("IWM", "IWM", "Stocks/ETFs", "iShares Russell 2000 ETF", "iwm russell etf", "2000-05-26"),
    ("DIA", "DIA", "Stocks/ETFs", "SPDR Dow Jones Industrial ETF", "dia dow etf", "1998-01-20"),
    ("GLD", "GLD", "Stocks/ETFs", "SPDR Gold Shares ETF", "gld gold etf", "2004-11-18"),
    ("SLV", "SLV", "Stocks/ETFs", "iShares Silver Trust ETF", "slv silver etf", "2006-04-28"),
    ("TLT", "TLT", "Bonds/Funds", "iShares 20+ Year Treasury Bond ETF", "tlt treasury bond etf", "2002-07-30"),
    ("IBIT", "IBIT", "Stocks/ETFs", "iShares Bitcoin Trust ETF", "ibit bitcoin btc etf", "2024-01-11"),
    # US Mega-Cap Stocks
    ("AAPL", "AAPL", "Stocks/ETFs", "Apple Inc.", "aapl apple", "1980-12-12"),
    ("MSFT", "MSFT", "Stocks/ETFs", "Microsoft Corporation", "msft microsoft", "1986-03-13"),
    ("NVDA", "NVDA", "Stocks/ETFs", "NVIDIA Corporation", "nvda nvidia ai", "1999-01-22"),
    ("AMZN", "AMZN", "Stocks/ETFs", "Amazon.com Inc.", "amzn amazon", "1997-05-15"),
    ("GOOGL", "GOOGL", "Stocks/ETFs", "Alphabet Inc. Class A", "googl google alphabet", "2004-08-19"),
    ("META", "META", "Stocks/ETFs", "Meta Platforms Inc.", "meta facebook", "2012-05-18"),
    ("TSLA", "TSLA", "Stocks/ETFs", "Tesla Inc.", "tsla tesla", "2010-06-29"),
    ("AMD", "AMD", "Stocks/ETFs", "Advanced Micro Devices Inc.", "amd", "1980-03-17"),
    ("NFLX", "NFLX", "Stocks/ETFs", "Netflix Inc.", "nflx netflix", "2002-05-23"),
    ("BRK-B", "BRK-B", "Stocks/ETFs", "Berkshire Hathaway Class B", "brk berkshire buffett", "1996-05-09"),
    ("JPM", "JPM", "Stocks/ETFs", "JPMorgan Chase & Co.", "jpm jpmorgan bank", "1980-03-17"),
    # Commodities / FX / Crypto Fallbacks
    ("GC=F", "GC=F", "Metals/Cmdty", "Gold Futures (COMEX)", "gold xau xauusd emas", "2000-08-30"),
    ("SI=F", "SI=F", "Metals/Cmdty", "Silver Futures (COMEX)", "silver xag xagusd perak", "2000-08-30"),
    ("CL=F", "CL=F", "Metals/Cmdty", "Crude Oil WTI Futures", "oil wti usoil crude", "2000-08-23"),
    ("USDIDR=X", "USD/IDR", "Forex", "US Dollar vs Indonesian Rupiah", "usdidr rupiah idr", "2003-12-01"),
    ("EURUSD=X", "EUR/USD", "Forex", "Euro vs US Dollar", "eurusd eur", "2003-12-01"),
    ("GBPUSD=X", "GBP/USD", "Forex", "British Pound vs US Dollar", "gbpusd gbp", "2003-12-01"),
    ("USDJPY=X", "USD/JPY", "Forex", "US Dollar vs Japanese Yen", "usdjpy jpy", "2003-12-01"),
    ("BTC-USD", "BTC/USD", "Crypto", "Bitcoin USD (Yahoo)", "btcusd bitcoin btc", "2014-09-17"),
    ("ETH-USD", "ETH/USD", "Crypto", "Ethereum USD (Yahoo)", "ethusd ethereum eth", "2017-11-09"),
    ("SOL-USD", "SOL/USD", "Crypto", "Solana USD (Yahoo)", "solusd solana sol", "2020-04-10"),
]


def main() -> None:
    now_utc = dt.datetime.now(dt.timezone.utc).date()
    m1_floor = (now_utc - dt.timedelta(days=7)).isoformat() + "T00:00:00.000Z"
    m_floor = (now_utc - dt.timedelta(days=59)).isoformat() + "T00:00:00.000Z"
    h1_floor = (now_utc - dt.timedelta(days=729)).isoformat() + "T00:00:00.000Z"

    instruments = []
    for sym, name, cat, desc, aliases, earliest_d1 in CURATED:
        d1_iso = f"{earliest_d1}T00:00:00.000Z"
        instruments.append({
            "id": sym.lower(),
            "yahooSymbol": sym,
            "name": name,
            "code": sym.replace("^", "").replace("=", "-"),
            "description": desc,
            "category": cat,
            "aliases": aliases,
            "startDates": {
                "m1": m1_floor,
                "m5": m_floor,
                "m15": m_floor,
                "m30": m_floor,
                "h1": h1_floor,
                "d1": d1_iso,
                "mn1": d1_iso,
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
    print(f"Exported {len(instruments)} curated Yahoo Finance instruments to {OUT_PATH}")


if __name__ == "__main__":
    main()
