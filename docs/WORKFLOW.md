# Backtest & Coding Workflow Guide

This guide covers output file schemas, `--append` incremental updates, the JSON event protocol (including `quality` reports), unified `--source auto` routing, and `pandas`/`polars` integration examples.

---

## Output File Schemas

### 1. Bar Data (`s1`, `m1`, `m5`, `m15`, `m30`, `h1`, `h4`, `d1`, `mn1`)

**Single-side / Trade bars** (`HistData`, `Binance Spot`, `Binance Futures`, `Yahoo Finance`, or `Dukascopy` with `bid`/`ask`):
```csv
timestamp,open,high,low,close,volume
2026-11-02 07:00:00,3898.064,3901.615,3897.996,3901.605,0.0
```

**Merged Bid + Ask bars** (`Dukascopy` with `--price-type both`):
```csv
timestamp,bid_open,bid_high,bid_low,bid_close,bid_volume,ask_open,ask_high,ask_low,ask_close,ask_volume
```

### 2. Tick Data (`--timeframe tick`)

- **HistData:** `timestamp,bid_price,ask_price,volume`
- **Dukascopy:** `timestamp,ask_price,bid_price,ask_volume,bid_volume`
- **Binance Spot (`aggTrades`):** `timestamp,price,quantity,is_buyer_maker`

### 3. Binance USD-M Futures Datasets

- **`--timeframe funding`:** `timestamp,funding_interval_hours,funding_rate`
- **`--timeframe metrics`:** `timestamp,symbol,open_interest,open_interest_value,toptrader_ls_count_ratio,toptrader_ls_pos_ratio,global_ls_ratio,taker_ls_vol_ratio`

### 4. File Formats (`--format`)
- `csv` — Plain UTF-8 CSV with header row.
- `csv.gz` — Gzip-compressed CSV (recommended for multi-year M1/Tick datasets).
- `jsonl` — Newline-delimited JSON objects.
- `parquet` — Optional on Python fetchers when `pyarrow` or `polars` is installed (`pip install pyarrow`).

---

## Common CLI Flags

All fetchers (`scripts/fetch_histdata.py`, `scripts/fetch_binance.py`, `scripts/fetch_binance_futures.py`, `scripts/fetch_yahoo.py`, `scripts/fetch.mjs`) and the unified CLI (`scripts/download.py`) share these flags:

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--source` *(unified CLI)* | `auto` | `auto`, `histdata`, `binance`, `binance_futures`, `yahoo`, `dukascopy` |
| `--doctor` *(unified CLI)* | `false` | Check runtime dependencies, venv, Cloudflare DoH, proxy/WARP tools, and live source reachability (supports `--json`) |
| `--doh` *(unified CLI)* | `on` | Process-scoped Cloudflare DoH mode (`on`, `auto`, `off`; overrides `DUKA_DOH`) |
| `--proxy` *(unified CLI)* | *(none)* | Optional HTTP/HTTPS proxy URL strictly for this process (overrides `DUKA_PROXY`) |
| `--instrument` | *(required)* | Symbol or alias (e.g. `XAUUSD`, `btcusd`, `BTCUSDT`, `BBCA.JK`, `^JKSE`) |
| `--timeframe` | `m1` | Source-dependent (`tick`, `s1`, `m1`–`mn1`, `funding`, `metrics`) |
| `--price-type` | `bid` | `bid`, `ask`, `both` (used by Dukascopy) |
| `--from` / `--to` | *(required)* | Date range `YYYY-MM-DD` (UTC) |
| `--timezone` | `utc` | `utc`, `wib`, `unix` |
| `--format` | `csv` | `csv`, `csv.gz`, `jsonl`, `parquet` (Python fetchers) |
| `--append` | `false` | Resume strictly after the last timestamp in an existing output file |
| `--output` | *(required)* | Output file path |

---

## Progress & Quality Event Protocol (stdout)

Fetchers emit newline-delimited JSON events to `stdout`:

```json
{"type": "warning", "message": "Binance tick mode uses daily aggTrades..."}
{"type": "start", "instrument": "btcusdt", "timeframe": "h1", "append": false, "totalChunks": 2, "output": "..."}
{"type": "progress", "chunk": 1, "totalChunks": 2, "chunkFrom": "2024-12-31", "chunkTo": "2024-12-31", "rowsAdded": 24, "totalRows": 24, "bytes": 1578, "elapsedSec": 0.5}
{"type": "quality", "rows": 48, "firstTimestamp": "2024-12-31 00:00:00", "lastTimestamp": "2025-01-01 23:00:00", "duplicates": 0, "outOfOrder": 0, "gaps": 0, "zeroVolume": 0, "expectedStepSec": 3600}
{"type": "done", "totalRows": 48, "bytes": 3116, "elapsedSec": 1.0, "output": "..."}
```

When using `--source auto`, `scripts/download.py` also emits `{"type": "route", "source": "...", "instrument": "..."}` once it selects a reachable provider.

---

## Python Backtest Integration Examples

```python
import json
import subprocess
import sys

cmd = [
    sys.executable,
    "scripts/download.py",
    "--source", "auto",
    "--instrument", "btcusd",
    "--timeframe", "h1",
    "--from", "2024-01-01",
    "--to", "2026-12-20",
    "--timezone", "utc",
    "--format", "csv.gz",
    "--append",
    "--output", "data/btcusd_h1.csv.gz",
]

with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
    for line in proc.stdout:
        event = json.loads(line)
        if event["type"] == "quality":
            print("Quality:", event)
        elif event["type"] == "error":
            raise RuntimeError(event["message"])
```

### Loading into Pandas

```python
import pandas as pd

df = pd.read_csv(
    "data/btcusd_h1.csv.gz",
    parse_dates=["timestamp"],
    index_col="timestamp",
)
```
