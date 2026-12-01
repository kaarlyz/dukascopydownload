# Data Sources & Availability

This project integrates two free historical market data providers behind a unified TUI and CLI event interface.

---

## Comparison Overview

| Feature | HistData.com (`histdata`) | Dukascopy (`dukascopy`) |
| :--- | :--- | :--- |
| **Instruments** | **66** (FX, Metals, Energy, Major Indices) | **1,499** (FX, Metals, Commodities, Indices, Crypto, Stocks/ETFs, Bonds) |
| **XAU/USD Start** | **March 2009** (M1 & Tick) | **May 5, 2003** (M1 & Tick), **June 1999** (D1) |
| **NAS100 Start** | `NSXUSD` — **November 2010** (M1 & Tick) | `usatechidxusd` — **Sep 2011** (M1/H1), **Jan 2013** (Tick), **Nov 1990** (D1) |
| **EUR/USD Start** | **May 2000** (M1) | **May 2003** (M1 & Tick), **Mar 1973** (D1) |
| **Candle Price Side** | Bid OHLCV (`volume` is `0` in ASCII M1) | Bid, Ask, or merged Bid+Ask (`both`) with tick volume |
| **Tick Data** | Yes (`bid_price`, `ask_price`, `volume`) | Yes (`ask_price`, `bid_price`, `ask_volume`, `bid_volume`) |
| **Source Timezone** | Fixed **EST (UTC-5)** without DST | **UTC** |
| **Resampling** | M1 resampled in-stream to `m5`..`mn1` | Server-side / `dukascopy-node` native (`s1`, `m1`..`mn1`) |
| **Archive Latency** | Updated periodically (typically weekly/monthly) | Typically a few hours to ~1 day behind live market |

---

## Timezone Handling

Both fetchers normalize timestamps into your chosen `--timezone` flag:

- `utc`: `YYYY-MM-DD HH:MM:SS` (or `.mmm` for ticks) in UTC.
  - For HistData, fixed `EST (UTC-5)` is converted using `+5 hours` without DST shifts.
- `wib`: `YYYY-MM-DD HH:MM:SS` in **UTC+7** (Western Indonesian Time).
- `unix`: Epoch timestamp in **milliseconds** (integer string).

---

## Notes on ISP / Network Restrictions

- In some regions (for example certain Indonesian ISPs), `*.dukascopy.com` domains may be blocked at the DNS/TLS level.
- **HistData** is selected by default in the TUI so you can browse and download Forex, Gold (`XAUUSD`), Silver (`XAGUSD`), Oil (`WTIUSD`, `BCOUSD`), and Indices (`NSXUSD`, `SPXUSD`, etc.) immediately.
- If you run the tool on a network with unrestricted access to `*.dukascopy.com`, press `s` in the TUI (or run `scripts/fetch.mjs`) to access all **1,499** Dukascopy instruments including Crypto and Stock CFDs.

---

## Refreshing Instrument Catalogs

Both catalogs are pre-cached under `data/`, and can be regenerated anytime:

```bash
python3 scripts/export_histdata_catalog.py
node scripts/export_catalog.mjs
```
