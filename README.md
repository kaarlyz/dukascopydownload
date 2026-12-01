# Market Data Downloader TUI

An interactive terminal UI (TUI) and CLI toolkit for downloading historical Forex, Metals, Indices, Commodities, Crypto, and Stock CFD market data from **HistData.com** and **Dukascopy**.

Built with zero Python third-party dependencies (`curses` + Python 3 stdlib) and Node.js (`dukascopy-node`), designed for both interactive browsing and automated quantitative backtesting workflows.

---

## Features

- **Multi-Source Support (`s` to switch)**
  - **HistData.com (Default):** 66 Forex, Metals (`XAUUSD`, `XAGUSD`), Energy (`WTIUSD`, `BCOUSD`), and Index (`NSXUSD`/NAS100, `SPXUSD`, `GRXEUR`, etc.) symbols with data starting as early as **2000** (Forex) and **2009** (`XAUUSD`). Works directly via standard HTTPS without needing API keys.
  - **Dukascopy:** 1,499 instruments across Forex, Metals, Commodities, Indices, Crypto, Stocks/ETFs, and Bonds/Funds, with tick/M1 history back to **May 2003** for major pairs and Gold.
- **Instant Search & Category Filtering**
  - Fuzzy/ranked search (`/`) across instrument IDs, symbols, descriptions, and common aliases (e.g. `nas100`, `gold`, `oil`, `dax`, `spx500`, `btc`).
  - Category tabs (`1`–`7`): `All`, `Forex`, `Metals`, `Indices`, `Crypto`, `Stocks`, `Bonds`.
- **Flexible Timeframes & Resampling**
  - Raw **Tick** and **M1** bars, plus automatic streaming resampling for HistData (`m5`, `m15`, `m30`, `h1`, `h4`, `d1`, `mn1`) and native aggregation via Dukascopy (`tick`, `s1`, `m1`–`mn1`).
- **Streamed, Memory-Safe Downloads**
  - Downloads in chronological chunks and streams directly to `.part` temp files before atomic rename, keeping RAM usage low even for multi-year datasets.
  - Outputs **CSV** (`.csv`), **Gzipped CSV** (`.csv.gz`), or **JSON Lines** (`.jsonl`) in **UTC**, **WIB (UTC+7)**, or **Unix ms**.
- **CLI & Workflow Ready**
  - Both fetchers emit newline-delimited JSON progress events (`start`, `progress`, `done`, `error`) so you can drive them directly from Python backtest pipelines or CI scripts.

---

## TUI Preview

```text
 MARKET DATA DOWNLOADER | Source: HistData (66 pairs) | Free Disk: 465.0 GB
[1:All] [2:Forex] [3:Metals] [4:Indices] [5:Crypto] [6:Stocks] [7:Bonds]
+--- Instruments (66) -------------------+--- Configuration & Details -----------------------+
| Search (/): nas100                     | NSX/USD  (nsxusd)                                 |
|----------------------------------------| US 100 Tech Index (NASDAQ 100) [Indices]          |
| nsxusd          NSX/USD     US Tech... | Earliest: tick=2010-11-01 | m1=2010-11-01 | d1=.. |
|                                        |---------------------------------------------------|
|                                        | Data Source  : < HistData (66 pairs) >           |
|                                        | Timeframe    : < m1 >                             |
|                                        | Price Side   : < bid (histdata) >                 |
|                                        | Date Preset  : < Last 1Y >                        |
|                                        | From (UTC)   : 2025-12-01  [Enter edit]           |
|                                        | To (UTC)     : 2026-12-01  [Enter edit]           |
|                                        | Output TZ    : < WIB (UTC+7) >                    |
|                                        | File Format  : < csv >                            |
|                                        | Output Dir   : /home/user/Downloads/market_data   |
|                                        |   >>> [ START DOWNLOAD ] (or press 'd') <<<       |
+----------------------------------------+---------------------------------------------------+
```

---

## Requirements

- **Linux / macOS** terminal with UTF-8 support (recommended minimum size: `72x19`)
- **Python 3.10+** (standard library only — uses built-in `curses`, `urllib`, `zipfile`, `gzip`)
- **Node.js 18+** & **npm** (required for Dukascopy source / catalog export)

---

## Installation

```bash
git clone https://github.com/kaarlyz/dukascopydownload.git
cd dukascopydownload

# Install Node dependencies (dukascopy-node)
npm install

# Optional: refresh instrument catalogs
python3 scripts/export_histdata_catalog.py
node scripts/export_catalog.mjs

# Make launcher executable
chmod +x run.sh tui.py
```

---

## Usage

### 1. Launch Interactive TUI

```bash
./run.sh
# or
python3 tui.py
```

#### Keybindings

| Key | Action |
| :--- | :--- |
| `/` | Focus search box (`Enter`/`Esc` to apply, `Ctrl+U` to clear) |
| `s` | Switch data source (`HistData` <-> `Dukascopy`) |
| `1` – `7` | Filter by asset category |
| `Tab` | Switch focus between instrument list and configuration pane |
| `↑` / `↓` or `j` / `k` | Navigate list or config fields (`PgUp`/`PgDn`, `Home`/`End` also supported) |
| `←` / `→` or `Enter` | Cycle option values or edit `From`, `To`, and `Output Dir` |
| `d` | Start download |
| `c` / `Esc` | Cancel active download |
| `q` | Quit |

---

### 2. CLI Usage (Headless / Automation)

#### HistData Fetcher (`scripts/fetch_histdata.py`)

```bash
# Download XAUUSD M1 from 2009 to 2026 in WIB timezone as gzipped CSV
python3 scripts/fetch_histdata.py \
  --instrument XAUUSD \
  --timeframe m1 \
  --from 2009-03-01 \
  --to 2026-11-30 \
  --timezone wib \
  --format csv.gz \
  --output ~/Downloads/market_data/xauusd_m1_wib.csv.gz

# Download NAS100 (NSXUSD) resampled directly to H1 bars
python3 scripts/fetch_histdata.py \
  --instrument NSXUSD \
  --timeframe h1 \
  --from 2015-01-01 \
  --to 2026-11-30 \
  --timezone utc \
  --format csv \
  --output ~/Downloads/market_data/nsxusd_h1_utc.csv

# Download raw XAUUSD Tick data in JSONL
python3 scripts/fetch_histdata.py \
  --instrument XAUUSD \
  --timeframe tick \
  --from 2026-11-01 \
  --to 2026-11-07 \
  --timezone unix \
  --format jsonl \
  --output ~/Downloads/market_data/xauusd_tick.jsonl
```

#### Dukascopy Fetcher (`scripts/fetch.mjs`)

```bash
# Download XAUUSD M1 with merged Bid + Ask columns
node scripts/fetch.mjs \
  --instrument xauusd \
  --timeframe m1 \
  --price-type both \
  --from 2024-01-01 \
  --to 2026-11-30 \
  --timezone wib \
  --format csv \
  --output ~/Downloads/market_data/xauusd_duka_m1_both.csv
```

---

## Project Structure

```text
.
├── tui.py                             # Interactive curses TUI
├── run.sh                             # Shell launcher
├── package.json                       # Node dependencies (dukascopy-node)
├── data/
│   ├── histdata_instruments.json      # Cached HistData catalog (66 symbols)
│   └── instruments.json               # Cached Dukascopy catalog (1,499 symbols)
├── scripts/
│   ├── export_histdata_catalog.py     # Scrapes & builds HistData catalog
│   ├── export_catalog.mjs             # Exports Dukascopy metadata & aliases
│   ├── fetch_histdata.py              # HistData chunked downloader & resampler
│   └── fetch.mjs                      # Dukascopy chunked downloader & Bid/Ask merger
└── docs/
    ├── SOURCES.md                     # Detailed comparison: HistData vs Dukascopy
    └── WORKFLOW.md                    # Backtest integration & output schemas
```

---

## Documentation

- [Data Sources & Availability](docs/SOURCES.md) — HistData vs Dukascopy comparison, earliest dates, timezone conventions, and network notes.
- [Backtest & Coding Workflow Guide](docs/WORKFLOW.md) — Output column schemas, JSON progress event protocol, and `pandas`/`polars` integration examples.

---

## Disclaimer

This tool fetches publicly accessible historical market archives from HistData.com and Dukascopy Bank for research and backtesting purposes. Always verify data quality, spreads, and broker-specific execution rules before deploying live trading strategies.
