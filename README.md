# Market Data Downloader TUI

An interactive terminal UI (TUI) and unified CLI toolkit for downloading historical **Forex, Metals, Indices, Commodities, Crypto (Spot & Perpetual Futures), Stocks/ETFs (US & IDX), and Bonds** from **HistData.com**, **Binance Public Data**, **Yahoo Finance**, and **Dukascopy**.

Built with zero mandatory Python third-party dependencies (`curses` + Python 3 stdlib) and optional Node.js (`dukascopy-node`) / Parquet (`pyarrow` or `polars`).

---

## Features

- **5 Integrated Data Sources (`s` to cycle)**
  - **HistData.com (Default):** `66` Forex, Metals (`XAUUSD`, `XAGUSD`), Energy (`WTIUSD`, `BCOUSD`), and Index (`NSXUSD`/NAS100, `SPXUSD`, etc.) symbols from **2000** (FX) / **2009** (`XAUUSD`). Python stdlib only.
  - **Binance Spot (`data.binance.vision` + `data-api.binance.vision`):** `849` active Spot pairs across **`USDT`, `USDC`, `EUR`, and `BTC`** quotes (e.g. `btcusd` → `BTCUSDT`). Supports native `s1`, `m1`–`mn1`, plus optional **`tick` (`aggTrades` daily ZIPs)**. Python stdlib only, ISP-friendly.
  - **Binance USD-M Futures (`data.binance.vision/data/futures/um`):** `972` perpetual contracts (`USDT`/`USDC`) exported directly from the public S3 archive (no `fapi.binance.com` dependency). Supports OHLCV (`m1`–`d1`), **`funding` (Funding Rate)**, and **`metrics` (Open Interest & Long/Short ratios)**.
  - **Yahoo Finance:** `57` curated symbols including **Indonesia IDX** (`^JKSE`/IHSG, `BBCA.JK`, `BBRI.JK`, `BMRI.JK`, `TLKM.JK`, `ASII.JK`, `GOTO.JK`, etc.), US Mega-Cap Stocks/ETFs (`SPY`, `QQQ`, `NVDA`, `AAPL`, `GLD`, `TLT`), Global Indices (`^GSPC`, `^NDX`, `^VIX`, `^N225`), and FX/Crypto fallbacks (`USDIDR=X`, `BTC-USD`). CLI also accepts any arbitrary Yahoo ticker.
  - **Dukascopy:** `1,499` instruments across FX, Metals, Commodities, Indices, Crypto, Stocks/ETFs, and Bonds/Funds, with **Bid/Ask quote ticks** back to **May 2003** for major pairs and Gold (requires Node.js 18+ and unrestricted access to `*.dukascopy.com`).
- **Unified CLI, Auto-Fallback & Health Check (`scripts/download.py`)**
  - `--doctor` (or press **`h`** in the TUI) checks Python, `curses`, `pyarrow`/`polars`, `node`, `dukascopy-node`, and live reachability + latency for all 5 sources.
  - `--source auto` picks the best reachable source automatically (e.g. `btcusd` → `Binance Spot` if Dukascopy is blocked; `bbca.jk` → `Yahoo Finance`; `funding`/`metrics` → `Binance Futures`).
- **Incremental Updates (`--append`) & Data Quality Reports**
  - `--append` (or `Write Mode: append` in the TUI) resumes strictly after the last saved timestamp in an existing `csv`, `csv.gz`, `jsonl`, or `parquet` file with zero duplicate rows.
  - Every downloader emits a streaming O(1)-memory `quality` JSON summary right before `done` (`rows`, `firstTimestamp`, `lastTimestamp`, `duplicates`, `outOfOrder`, `gaps`, `zeroVolume`).
- **Instant Search, Category Filtering & Cross-Source Hints**
  - Ranked search (`/`) across IDs, symbols, descriptions, categories (e.g. `crypto`), and aliases (`nas100`, `gold`, `oil`, `dax`, `spx500`, `btcusd`, `ihsg`, `bbca`).
  - Category tabs (`1`–`7`): `All`, `Forex`, `Metals`, `Indices`, `Crypto`, `Stocks`, `Bonds`. Empty tabs are dimmed; zero-result searches show matching counts across the other sources and preserve category when cycling with `s`.
- **Streamed, Memory-Safe Outputs & Dynamic UTC Dates**
  - Writes atomically via `.part` temp files in **`csv`**, **`csv.gz`**, **`jsonl`**, or optional **`parquet`** (via `pyarrow`/`polars` on Python sources) in **UTC**, **WIB (UTC+7)**, or **Unix ms**.
  - Presets (`Max`, `Last 5Y`, `Last 1Y`, `Last 30D`, `YTD`) are computed dynamically from `datetime.now(timezone.utc).date()` — never hardcoded. Only catalog metadata is cached in `data/*.json`; price data is always fetched live.

---

## Which Source Should I Use?

| Use Case | Recommended Source | Notes |
| :--- | :--- | :--- |
| **Crypto Spot OHLCV (`s1`, `m1`–`mn1`)** | **Binance Spot** | 849 pairs (`USDT`/`USDC`/`EUR`/`BTC`), deep history (`BTCUSDT` since Aug 2017), real base volume, 24/7, no Node.js needed. |
| **Crypto Perpetuals, Funding Rate & Open Interest** | **Binance Futures** | 972 USD-M perps (`m1`–`d1`, `funding`, `metrics`) from `data.binance.vision` — no `fapi` blocking issues. |
| **Crypto Trade Tape (`aggTrades`)** | **Binance Spot (`tick`)** | Execution trades (`price`, `quantity`, `is_buyer_maker`), **no Bid/Ask spread**; large (~6 MB/day for `BTCUSDT`). |
| **Bid/Ask Spread or Quote Ticks** | **Dukascopy** | True Bid/Ask quotes (`tick` and merged `both` bars). Requires Node.js 18+ and unrestricted `*.dukascopy.com`. |
| **IDX / IHSG, US Stocks & ETFs** | **Yahoo Finance** | `^JKSE`, `BBCA.JK`, `SPY`, `QQQ`, `NVDA`, etc. Deep `d1`/`mn1`; intraday retention capped (~7d `m1`, ~59d `m5`–`m30`, ~729d `h1`). |
| **Forex, Gold (`XAUUSD`), Oil, Indices** | **HistData** / **Dukascopy** | HistData works immediately with Python 3 alone (M1 from 2000–2010; ASCII M1 volume = `0`). Use Dukascopy for Bid/Ask & 2003 history. |

---

## Requirements

- **Python 3.10+** (standard library only for CLI & Linux/macOS TUI)
- **Windows:** `pip install windows-curses` for the interactive TUI (CLI fetchers work without it)
- **Node.js 18+ & npm** *(optional)* — only for Dukascopy (`fetch.mjs`)
- **`pyarrow` or `polars`** *(optional)* — only for `--format parquet`

---

## Installation

```bash
git clone https://github.com/kaarlyz/dukascopydownload.git
cd dukascopydownload

# Check runtime dependencies & live source reachability
python3 scripts/download.py --doctor

# Optional: Node dependencies for Dukascopy
npm install

# Optional: Parquet output support
pip install pyarrow

# Make scripts executable (Linux/macOS)
chmod +x run.sh tui.py scripts/*.py
```

---

## Usage

### 1. Interactive TUI

```bash
./run.sh
# or
python3 tui.py
```

#### Keybindings

| Key | Action |
| :--- | :--- |
| `/` | Focus search box (`Enter`/`Esc` apply, `Ctrl+U` clear) |
| `s` | Cycle source (`HistData` → `Binance Spot` → `Binance Futures` → `Yahoo Finance` → `Dukascopy`) |
| `h` | Open live Source Health Check (`--doctor`) modal |
| `1` – `7` | Filter by asset category |
| `Tab` | Switch focus between instrument list and configuration pane |
| `↑` / `↓` or `j` / `k` | Navigate list or config fields (`PgUp`/`PgDn`, `Home`/`End` supported) |
| `←` / `→` or `Enter` | Cycle option values (including `Write Mode: overwrite/append`) or edit dates/output dir |
| `d` | Start download |
| `c` / `Esc` | Cancel active download |
| `q` | Quit |

---

### 2. Unified CLI (`scripts/download.py`)

```bash
# Connectivity & dependency health check (add --json for scripts)
python3 scripts/download.py --doctor

# Auto-route btcusd (uses Binance Spot if Dukascopy is blocked) and append incrementally
python3 scripts/download.py \
  --source auto \
  --instrument btcusd \
  --timeframe h1 \
  --from 2025-01-01 \
  --to 2026-12-20 \
  --timezone wib \
  --format csv.gz \
  --append \
  --output ~/Downloads/market_data/btcusd_h1.csv.gz

# Download Indonesian IDX stock daily data via Yahoo Finance
python3 scripts/download.py \
  --source yahoo \
  --instrument BBCA.JK \
  --timeframe d1 \
  --from 2015-01-01 \
  --to 2026-12-20 \
  --format csv \
  --output ~/Downloads/market_data/bbca_d1.csv

# Download Binance Futures Funding Rate & Open Interest metrics
python3 scripts/download.py \
  --source binance_futures \
  --instrument BTCUSDT \
  --timeframe funding \
  --from 2024-01-01 \
  --to 2026-12-20 \
  --format csv \
  --output ~/Downloads/market_data/btcusdt_funding.csv

python3 scripts/download.py \
  --source binance_futures \
  --instrument BTCUSDT \
  --timeframe metrics \
  --from 2026-11-01 \
  --to 2026-11-07 \
  --format csv \
  --output ~/Downloads/market_data/btcusdt_oi_metrics.csv
```

Direct fetcher scripts (`fetch_histdata.py`, `fetch_binance.py`, `fetch_binance_futures.py`, `fetch_yahoo.py`, `fetch.mjs`) also remain usable standalone — see [docs/WORKFLOW.md](docs/WORKFLOW.md).

---

## Project Structure

```text
.
├── .github/workflows/ci.yml           # GitHub Actions CI (Python 3.10/3.12 + Node 20)
├── tui.py                             # Interactive curses TUI (5 sources + doctor modal)
├── run.sh                             # Shell launcher
├── package.json                       # Node dependencies (optional, for Dukascopy)
├── data/
│   ├── histdata_instruments.json      # Cached HistData metadata (66 symbols)
│   ├── binance_instruments.json       # Cached Binance Spot metadata (849 symbols)
│   ├── binance_futures_instruments.json # Cached Binance USD-M Futures metadata (972 symbols)
│   ├── yahoo_instruments.json         # Cached Yahoo Finance metadata (57 curated symbols)
│   └── instruments.json               # Cached Dukascopy metadata (1,499 symbols)
├── scripts/
│   ├── common.py                      # Shared helpers (append, quality tracker, optional parquet)
│   ├── download.py                    # Unified CLI (--doctor & --source auto fallback)
│   ├── export_histdata_catalog.py     # Builds HistData catalog
│   ├── export_binance_catalog.py      # Builds Binance Spot catalog (USDT/USDC/EUR/BTC)
│   ├── export_binance_futures_catalog.py # Builds Binance USD-M catalog via S3 index
│   ├── export_yahoo_catalog.py        # Builds curated Yahoo Finance catalog
│   ├── export_catalog.mjs             # Exports Dukascopy metadata & aliases
│   ├── fetch_histdata.py              # HistData chunked downloader & resampler
│   ├── fetch_binance.py               # Binance Spot klines + aggTrades downloader
│   ├── fetch_binance_futures.py       # Binance USD-M klines, fundingRate & metrics downloader
│   ├── fetch_yahoo.py                 # Yahoo Finance chart downloader
│   └── fetch.mjs                      # Dukascopy chunked downloader & Bid/Ask merger
├── tests/
│   └── test_smoke.py                  # Zero-dependency smoke tests
└── docs/
    ├── SOURCES.md                     # Detailed 5-source comparison & network notes
    └── WORKFLOW.md                    # Schemas, JSON event protocol & backtest examples
```

---

## Refreshing Catalogs & Running Tests

```bash
# Refresh metadata catalogs (only needed for newly listed symbols)
python3 scripts/export_histdata_catalog.py
python3 scripts/export_binance_catalog.py
python3 scripts/export_binance_futures_catalog.py
python3 scripts/export_yahoo_catalog.py
node scripts/export_catalog.mjs

# Run smoke tests (same suite executed in GitHub Actions CI)
python3 -m unittest -v tests/test_smoke.py
```

---

## Documentation

- [Data Sources & Availability](docs/SOURCES.md) — 5-source comparison, earliest dates, timeframe limits, and ISP/network notes.
- [Backtest & Coding Workflow Guide](docs/WORKFLOW.md) — Output column schemas, `--append`, `quality` event protocol, and `pandas`/`polars` examples.

---

## Disclaimer

This tool fetches publicly accessible historical market data from HistData.com, Binance Public Data (`data.binance.vision` / `data-api.binance.vision`), Yahoo Finance, and Dukascopy Bank for research and backtesting purposes. Always verify data quality, spreads, corporate actions, and broker/exchange execution rules before deploying live trading strategies.
