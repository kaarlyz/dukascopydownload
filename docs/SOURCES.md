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
| **Archive Format** | Yearly/monthly ZIP | Monthly ZIP + live API (`ms` pre-2025, `μs` 2025+) | Monthly/daily S3 ZIP (no `fapi` needed) | Chart JSON API | `jetta.dukascopy.com/v1` via `dukascopy-node` |
| **Dependencies** | Python 3 stdlib | Python 3 stdlib | Python 3 stdlib | Python 3 stdlib | Node.js 18+ (`dukascopy-node >= 1.52.0`, auto-installed locally) |

---

## ISP / Network Restrictions & Per-Project Cloudflare DoH

- On some networks (for example Telkomsel in Indonesia), `*.dukascopy.com`, `fapi.binance.com`, and several crypto exchanges return TLS hostname-mismatch blocks (`ERR_TLS_CERT_ALTNAME_INVALID`) via ISP DNS redirects (e.g. `internetbaik.telkomsel.com`).
- This repo includes a **process-scoped** Cloudflare DNS-over-HTTPS (DoH) helper (`scripts/net.py` for Python and `scripts/doh_hook.mjs` for Node) configured via local `.env` or CLI flags (`--doh on|auto|off`, `--proxy URL`). It **never** modifies system DNS and **never** disables TLS certificate verification.
  - `DUKA_DOH=on` (default): resolves all non-local target hosts via Cloudflare DoH (`1.1.1.1/dns-query`, fallback `1.0.0.1` and `cloudflare-dns.com`) inside the downloader process from the first request, preventing ISP DNS redirects on Linux, macOS, and Windows. If all DoH endpoints are unreachable, a 60-second circuit breaker falls back to system DNS cleanly.
  - `DUKA_DOH=auto`: uses direct DNS first and automatically retries a failing host via Cloudflare DoH only on DNS or TLS hostname/cert mismatch errors.
  - `DUKA_DOH=off`: uses system DNS only.
- **Important limit of DoH:** DoH fixes **DNS redirects/poisoning**, not origin-side HTTP `403`/`429`, WAF challenges, or ISP IP/SNI blocks. Note that Dukascopy also requires `dukascopy-node >= 1.52.0` (which uses the current `https://chart.dukascopy.com` `Referer`/`Origin` headers on `jetta.dukascopy.com`); older `1.51.x` releases hit HTTP `403`. If an origin or ISP still blocks traffic beyond DNS, use a full encrypted proxy/tunnel scoped via `DUKA_PROXY` (for example, your own official Cloudflare WARP local HTTP proxy) or use `HistData`, `Binance Spot`, `Binance Futures`, and `Yahoo Finance`.
- Note: Python stdlib and Node.js 22.14+ / 24 (`NODE_USE_ENV_PROXY=1`, automatically set by `run.py`, `download.py`, and `tui.py` when a proxy is configured) natively support `http://` / `https://` proxies. `socks5://` is not wired into Python `urllib` yet (use an HTTP proxy endpoint instead).
- Run `./run.sh --doctor` (Linux/macOS), `run.bat --doctor` / `.\run.ps1 --doctor` (Windows), or press **`h`** in the TUI to inspect venv status, Cloudflare DoH reachability, proxy/Cloudflare CLI availability, and live source status/latency.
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
