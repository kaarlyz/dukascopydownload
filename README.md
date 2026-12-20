# Market Data Downloader TUI

An interactive terminal UI (TUI) and unified CLI toolkit for downloading historical **Forex, Metals, Indices, Commodities, Crypto (Spot & Perpetual Futures), Stocks/ETFs (US & IDX), and Bonds** from **HistData.com**, **Binance Public Data**, **Yahoo Finance**, and **Dukascopy**.

Built with zero mandatory Python third-party dependencies on Linux/macOS (`curses` + Python 3 stdlib; `windows-curses` auto-installs inside `./.venv` on Windows), built-in process-scoped Cloudflare DoH (`DUKA_DOH=on`), and optional Node.js (`dukascopy-node >= 1.52.0`) / Parquet (`pyarrow` or `polars`).

---

## Features

- **5 Integrated Data Sources (`s` to cycle)**
  - **HistData.com (Default):** `66` Forex, Metals (`XAUUSD`, `XAGUSD`), Energy (`WTIUSD`, `BCOUSD`), and Index (`NSXUSD`/NAS100, `SPXUSD`, etc.) symbols from **2000** (FX) / **2009** (`XAUUSD`). Python stdlib only.
  - **Binance Spot (`data.binance.vision` + `data-api.binance.vision`):** `849` active Spot pairs across **`USDT`, `USDC`, `EUR`, and `BTC`** quotes (e.g. `btcusd` → `BTCUSDT`). Supports native `s1`, `m1`–`mn1`, plus optional **`tick` (`aggTrades` daily ZIPs)**. Python stdlib only, ISP-friendly.
  - **Binance USD-M Futures (`data.binance.vision/data/futures/um`):** `972` perpetual contracts (`USDT`/`USDC`) exported directly from the public S3 archive (no `fapi.binance.com` dependency). Supports OHLCV (`m1`–`d1`), **`funding` (Funding Rate)**, and **`metrics` (Open Interest & Long/Short ratios)**.
  - **Yahoo Finance:** `57` curated symbols including **Indonesia IDX** (`^JKSE`/IHSG, `BBCA.JK`, `BBRI.JK`, `BMRI.JK`, `TLKM.JK`, `ASII.JK`, `GOTO.JK`, etc.), US Mega-Cap Stocks/ETFs (`SPY`, `QQQ`, `NVDA`, `AAPL`, `GLD`, `TLT`), Global Indices (`^GSPC`, `^NDX`, `^VIX`, `^N225`), and FX/Crypto fallbacks (`USDIDR=X`, `BTC-USD`). CLI also accepts any arbitrary Yahoo ticker.
  - **Dukascopy:** `1,499` instruments across FX, Metals, Commodities, Indices, Crypto, Stocks/ETFs, and Bonds/Funds, with **Bid/Ask quote ticks** back to **May 2003** for major pairs and Gold (requires Node.js 18+ and `dukascopy-node >= 1.52.0`, auto-installed/upgraded locally).
- **Unified CLI, Auto-Fallback, Cloudflare DoH & Health Check (`scripts/download.py`)**
  - Built-in process-scoped **Cloudflare DoH** (`1.1.1.1/dns-query`, default `DUKA_DOH=on`) avoids ISP DNS redirects in both Python and Node without modifying OS DNS or disabling TLS verification.
  - `--doctor` (or press **`h`** in the TUI) checks Python/venv, `curses`, `pyarrow`/`polars`, `node`, `dukascopy-node`, Cloudflare DoH, proxy/`warp-cli`/`cloudflared` status, and live reachability + latency for all 5 sources.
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
| **Bid/Ask Spread or Quote Ticks** | **Dukascopy** | True Bid/Ask quotes (`tick` and merged `both` bars). Requires Node.js 18+ (`dukascopy-node >= 1.52.0`, auto-installed locally). |
| **IDX / IHSG, US Stocks & ETFs** | **Yahoo Finance** | `^JKSE`, `BBCA.JK`, `SPY`, `QQQ`, `NVDA`, etc. Deep `d1`/`mn1`; intraday retention capped (~7d `m1`, ~59d `m5`–`m30`, ~729d `h1`). |
| **Forex, Gold (`XAUUSD`), Oil, Indices** | **HistData** / **Dukascopy** | HistData works immediately with Python 3 alone (M1 from 2000–2010; ASCII M1 volume = `0`). Use Dukascopy for Bid/Ask & 2003 history. |

---

## Requirements

- **Python 3.10+** (standard library only on Linux/macOS)
- **Windows:** `windows-curses` is **auto-installed** into `./.venv` via `run.bat` / `run.ps1` / `run.py` (`requirements.txt`)
- **Node.js 18+ & npm** *(optional)* — only for Dukascopy (`fetch.mjs`); `dukascopy-node >= 1.52.0` is auto-installed/upgraded locally when present
- **`pyarrow` or `polars`** *(optional)* — only for `--format parquet` (`./run.sh --setup --with-parquet`)

---

## Installation & Isolated Cross-OS Environment

All launchers (`./run.sh` on Linux/macOS, `run.bat` / `run.ps1` on Windows, or `python3 run.py` anywhere) keep runtime setup isolated inside this repo (`.venv/`, `node_modules/`, and `.env`) without modifying system Python, global npm, or OS DNS settings:

```bash
git clone https://github.com/kaarlyz/dukascopydownload.git
cd dukascopydownload

# Linux / macOS: auto-creates ./.venv, installs requirements.txt, local node_modules, copies .env, and starts TUI
./run.sh

# Windows (CMD / PowerShell): auto-installs windows-curses into ./.venv automatically
run.bat
# or
.\run.ps1

# Optional one-step setup without launching the TUI (add --with-parquet for pyarrow in ./.venv)
./run.sh --setup
./run.sh --setup --with-parquet

# Check local environment, Cloudflare DoH, and live source reachability
./run.sh --doctor          # Linux / macOS
run.bat --doctor           # Windows CMD
.\run.ps1 --doctor         # Windows PowerShell
```

On subsequent runs (including after `git pull`), the launcher skips `pip` if `requirements.txt` is unchanged and automatically updates local `node_modules/dukascopy-node` if it is older than `package.json`.

First run creates `.env` from `.env.example` automatically (or you can pass `--doh` / `--proxy` flags to `download.py`):

- `DUKA_DOH=on` *(default)* — resolves target hosts via Cloudflare DoH (`1.1.1.1/dns-query`, fallback `1.0.0.1` and `cloudflare-dns.com`) strictly inside this process from the first request to prevent ISP DNS redirects/poisoning (TLS verification stays strictly enabled, with a 60s automatic fallback to system DNS if DoH is unreachable). Use `auto` to try direct DNS first or `off` for system DNS only.
- `DUKA_PROXY=http://127.0.0.1:40000` *(optional)* — scopes an HTTP/HTTPS proxy (e.g. an official Cloudflare WARP local proxy) strictly to this downloader process tree (`NODE_USE_ENV_PROXY=1` is exported automatically for Node 24). Note: DoH fixes ISP DNS redirects, not origin-side HTTP `403`/`429` or WAF challenges; Dukascopy also requires `dukascopy-node >= 1.52.0` (installed automatically via local `npm`).

---

## Usage

### 1. Interactive TUI

```bash
./run.sh                # Linux / macOS (recommended)
run.bat                 # Windows CMD (recommended)
.\run.ps1               # Windows PowerShell (recommended)
# or directly inside the local venv:
.venv/bin/python tui.py              # Linux / macOS
.venv\Scripts\python.exe tui.py      # Windows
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
| `←` / `→` or `Enter` | Cycle option values (`Write Mode: overwrite/append`, `CF DoH Mode: on/auto/off`) or edit dates/output dir |
| `d` | Start download |
| `c` / `Esc` | Cancel active download |
| `q` | Quit |

---

### 2. Unified CLI (`scripts/download.py`)

```bash
# Connectivity & dependency health check (add --json for scripts)
./run.sh --doctor
# or: python3 scripts/download.py --doctor

# Download btcusd from Dukascopy (with built-in Cloudflare DoH enabled by default)
./run.sh --cli \
  --source dukascopy \
  --instrument btcusd \
  --timeframe h1 \
  --from 2026-12-18 \
  --to 2026-12-19 \
  --timezone wib \
  --format csv \
  --output ~/Downloads/market_data/btcusd_duka_h1.csv

# Auto-route btcusd (falls back automatically if a source is unreachable) and append incrementally
./run.sh --cli \
  --source auto \
  --instrument btcusd \
  --timeframe h1 \
  --from 2025-01-01 \
  --to 2026-12-20 \
  --timezone wib \
  --format csv.gz \
  --append \
  --output ~/Downloads/market_data/btcusd_h1.csv.gz

# Optional: override DoH mode or scope an HTTP proxy for a single run
./run.sh --cli --doh auto --proxy http://127.0.0.1:40000 \
  --source yahoo --instrument BBCA.JK --timeframe d1 \
  --from 2024-01-01 --to 2026-12-20 --format csv --output ./bbca_d1.csv

# Download Indonesian IDX stock daily data via Yahoo Finance
./run.sh --cli \
  --source yahoo \
  --instrument BBCA.JK \
  --timeframe d1 \
  --from 2015-01-01 \
  --to 2026-12-20 \
  --format csv \
  --output ~/Downloads/market_data/bbca_d1.csv

# Download Binance Futures Funding Rate & Open Interest metrics
./run.sh --cli \
  --source binance_futures \
  --instrument BTCUSDT \
  --timeframe funding \
  --from 2024-01-01 \
  --to 2026-12-20 \
  --format csv \
  --output ~/Downloads/market_data/btcusdt_funding.csv

./run.sh --cli \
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
├── .gitattributes                     # Cross-OS line endings (LF for .sh/.py/.mjs, CRLF for .bat/.ps1)
├── .github/workflows/ci.yml           # GitHub Actions CI (Python 3.10/3.12 + Node 20)
├── tui.py                             # Interactive curses TUI (5 sources + doctor modal + DoH toggle)
├── run.py                             # Cross-OS bootstrapper (auto ./.venv, requirements.txt, ./.env, local npm)
├── run.sh                             # Linux/macOS launcher -> run.py
├── run.bat                            # Windows CMD launcher -> run.py
├── run.ps1                            # Windows PowerShell launcher -> run.py
├── requirements.txt                   # Auto-installed into ./.venv (windows-curses on win32 only)
├── .env.example                       # Per-project network config template (DUKA_DOH, DUKA_PROXY)
├── package.json                       # Node dependencies (optional, for Dukascopy)
├── data/
│   ├── histdata_instruments.json      # Cached HistData metadata (66 symbols)
│   ├── binance_instruments.json       # Cached Binance Spot metadata (849 symbols)
│   ├── binance_futures_instruments.json # Cached Binance USD-M Futures metadata (972 symbols)
│   ├── yahoo_instruments.json         # Cached Yahoo Finance metadata (57 curated symbols)
│   └── instruments.json               # Cached Dukascopy metadata (1,499 symbols)
├── scripts/
│   ├── common.py                      # Shared helpers (append, quality tracker, optional parquet)
│   ├── net.py                         # Process-scoped .env loader, proxy wiring, Cloudflare DoH
│   ├── doh_hook.mjs                   # Process-scoped Node Cloudflare DoH lookup hook
│   ├── download.py                    # Unified CLI (--doctor, --doh, --proxy, --source auto)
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
