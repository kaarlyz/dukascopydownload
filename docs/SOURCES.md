# Data Sources & Availability

This project integrates **five** free historical market data providers behind a unified TUI, `--source auto` CLI, and JSON event interface.

---

## Comparison Overview

| Feature | HistData (`histdata`) | Binance Spot (`binance`) | Binance Futures (`binance_futures`) | Yahoo Finance (`yahoo`) | Dukascopy (`dukascopy`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Instruments** | **66** (FX, Metals, Energy, Indices) | **849** (`USDT`/`USDC`/`EUR`/`BTC` Spot) | **972** (`USDT`/`USDC` USD-M Perp) | **57** curated (+ any ticker on CLI) | **1,499** (FX, Metals, Indices, Crypto, Stocks, Bonds) |
| **Crypto Start** | — | **Aug 2017** (`BTCUSDT`, `ETHUSDT`) | **Dec 2019 / Jan 2020** (perps); `metrics` from Dec 2021 | **Sep 2014** (`BTC-USD`, `d1`) | **May 2017** (`btcusd`) |
| **XAU / Gold Start** | **Mar 2009** (`XAUUSD`) | **Aug 2020** (`PAXGUSDT`) | — | **Aug 2000** (`GC=F`, `d1`) | **May 2003** (M1/Tick), **Jun 1999** (D1) |
| **Stocks / IDX** | — | — | — | **Yes** (`^JKSE`, `BBCA.JK`, `SPY`, `NVDA`, etc.) | **Yes** (1,074 CFD Stocks/ETFs, no IDX) |
| **Price / Data Side** | Bid OHLCV (ASCII M1 `vol=0`) | Trade OHLCV + base vol | Trade OHLCV, `funding`, `metrics` (OI/LS ratios) | Trade OHLCV | Bid, Ask, or merged `both` + tick vol |
| **Tick Data** | Yes (Bid/Ask) | Yes (`aggTrades` trade tape, no Bid/Ask) | — (`funding` 8h, `metrics` 5m) | — | Yes (Bid/Ask + volumes) |
| **Timeframes** | `tick`, `m1`–`mn1` | `tick`, `s1`, `m1`–`mn1` | `m1`–`d1`, `funding`, `metrics` | `m1` (~7d), `m5`–`m30` (~59d), `h1` (~729d), `d1`, `mn1` | `tick`, `s1`, `m1`–`mn1` |
| **Source Timezone** | Fixed **EST (UTC-5)** | **UTC** | **UTC** | **UTC** (chart API Unix sec) | **UTC** |
| **Archive Format** | Yearly/monthly ZIP | Monthly ZIP + live API (`ms` pre-2025, `μs` 2025+) | Monthly/daily S3 ZIP (no `fapi` needed) | Chart JSON API | `.bi5` via `dukascopy-node` |
| **Dependencies** | Python 3 stdlib | Python 3 stdlib | Python 3 stdlib | Python 3 stdlib | Node.js 18+ & `npm install` |

---

## ISP / Network Restrictions

- On some networks (for example Telkomsel in Indonesia), `*.dukascopy.com`, `fapi.binance.com`, and several crypto exchanges return TLS hostname-mismatch blocks (`ERR_TLS_CERT_ALTNAME_INVALID`).
- Run `python3 scripts/download.py --doctor` (or press **`h`** in the TUI) to inspect live reachability and latency for all 5 sources on your current network.
- `HistData`, `Binance Spot` (`data.binance.vision` / `data-api.binance.vision`), `Binance Futures` (`data.binance.vision/data/futures/um`), and `Yahoo Finance` all run with Python 3 stdlib alone and avoid blocked trading domains.
- `scripts/fetch.mjs` surfaces the underlying TLS error cause (e.g. host + certificate SAN) whenever Dukascopy is blocked.

---

## Timezone Handling

All fetchers normalize timestamps into your chosen `--timezone`:

- `utc`: `YYYY-MM-DD HH:MM:SS` (or `.mmm` for ticks) in UTC.
  - HistData's fixed `EST (UTC-5)` timestamps are converted using `+5 hours` without DST shifts.
- `wib`: `YYYY-MM-DD HH:MM:SS` in **UTC+7** (Western Indonesian Time).
- `unix`: Epoch timestamp in **milliseconds** (integer string).

---

## Refreshing Instrument Catalogs

All five catalogs are pre-cached as metadata under `data/` (no OHLCV data is bundled):

```bash
python3 scripts/export_histdata_catalog.py
python3 scripts/export_binance_catalog.py
python3 scripts/export_binance_futures_catalog.py
python3 scripts/export_yahoo_catalog.py
node scripts/export_catalog.mjs
```

`export_binance_catalog.py` and `export_binance_futures_catalog.py` reuse cached `startDates` from existing catalog JSON files so incremental refreshes only query newly listed symbols.
