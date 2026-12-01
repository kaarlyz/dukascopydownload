# Backtest & Coding Workflow Guide

This guide covers output file schemas, the JSON progress protocol, and examples for integrating the downloaders directly into Python backtesting scripts.

---

## Output File Schemas

### 1. Bar Data (`m1`, `m5`, `m15`, `m30`, `h1`, `h4`, `d1`, `mn1`, `s1`)

**Single-side bars** (`HistData` or `Dukascopy` with `--price-type bid` / `ask`):
```csv
timestamp,open,high,low,close,volume
2026-11-02 07:00:00,3898.064,3901.615,3897.996,3901.605,0.0
```

**Merged Bid + Ask bars** (`Dukascopy` with `--price-type both`):
```csv
timestamp,bid_open,bid_high,bid_low,bid_close,bid_volume,ask_open,ask_high,ask_low,ask_close,ask_volume
```

### 2. Tick Data (`--timeframe tick`)

**HistData:**
```csv
timestamp,bid_price,ask_price,volume
2026-11-02 00:00:00.000,3898.064,3898.688,0.0
```

**Dukascopy:**
```csv
timestamp,ask_price,bid_price,ask_volume,bid_volume
```

### 3. File Formats (`--format`)
- `csv` — Plain UTF-8 CSV with header row.
- `csv.gz` — Gzip-compressed CSV (recommended for multi-year M1 or Tick archives).
- `jsonl` — Newline-delimited JSON objects (one JSON record per line, stream-friendly).

---

## CLI Reference

### `scripts/fetch_histdata.py`

| Flag | Default | Options / Description |
| :--- | :--- | :--- |
| `--instrument` | *(required)* | Symbol ID, e.g. `XAUUSD`, `NSXUSD`, `EURUSD` |
| `--timeframe` | `m1` | `tick`, `m1`, `m5`, `m15`, `m30`, `h1`, `h4`, `d1`, `mn1` |
| `--from` | *(required)* | Start date `YYYY-MM-DD` (inclusive, UTC) |
| `--to` | *(required)* | End date `YYYY-MM-DD` (inclusive, UTC) |
| `--timezone` | `utc` | `utc`, `wib`, `unix` |
| `--format` | `csv` | `csv`, `csv.gz`, `jsonl` |
| `--output` | *(required)* | Output file path |

### `scripts/fetch.mjs` (Dukascopy)

| Flag | Default | Options / Description |
| :--- | :--- | :--- |
| `--instrument` | *(required)* | Dukascopy ID, e.g. `xauusd`, `usatechidxusd`, `btcusd` |
| `--timeframe` | `m1` | `tick`, `s1`, `m1`, `m5`, `m15`, `m30`, `h1`, `h4`, `d1`, `mn1` |
| `--price-type` | `bid` | `bid`, `ask`, `both` (ignored for `tick`) |
| `--from` | *(required)* | Start date `YYYY-MM-DD` (UTC) |
| `--to` | *(required)* | End date `YYYY-MM-DD` (UTC) |
| `--timezone` | `utc` | `utc`, `wib`, `unix` |
| `--format` | `csv` | `csv`, `csv.gz`, `jsonl` |
| `--output` | *(required)* | Output file path |
| `--batch-size` | `10` | Concurrent `.bi5` HTTP requests per batch |
| `--pause-ms` | `250` | Pause in ms between batches |

---

## Progress Event Protocol (stdout)

Both `fetch_histdata.py` and `fetch.mjs` write one JSON object per line to `stdout` and write data atomically to `<output>.part` before renaming to `<output>` upon completion:

```json
{"type": "start", "instrument": "xauusd", "timeframe": "m1", "totalChunks": 12, "output": "..."}
{"type": "progress", "chunk": 1, "totalChunks": 12, "chunkFrom": "2026-01-01", "chunkTo": "2026-01-31", "rowsAdded": 29140, "totalRows": 29140, "bytes": 1742000, "elapsedSec": 2.4}
{"type": "done", "totalRows": 325100, "bytes": 19504100, "elapsedSec": 28.1, "output": "..."}
```

---

## Python Backtest Integration Examples

### Triggering a Download from Python

```python
import json
import subprocess
import sys

cmd = [
    sys.executable,
    "/home/vallencia/project/dukascopy-tui/scripts/fetch_histdata.py",
    "--instrument", "XAUUSD",
    "--timeframe", "m1",
    "--from", "2020-01-01",
    "--to", "2026-11-30",
    "--timezone", "utc",
    "--format", "csv.gz",
    "--output", "data/xauusd_m1_2020_2026.csv.gz",
]

with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
    for line in proc.stdout:
        event = json.loads(line)
        if event["type"] == "progress":
            print(f"Chunk {event['chunk']}/{event['totalChunks']} -> {event['totalRows']:,} rows")
        elif event["type"] == "error":
            raise RuntimeError(event["message"])
```

### Loading into Pandas / Polars

```python
import pandas as pd

df = pd.read_csv(
    "data/xauusd_m1_2020_2026.csv.gz",
    parse_dates=["timestamp"],
    index_col="timestamp",
)

# Example: resample M1 to H1 in Pandas
h1 = df.resample("1h").agg({
    "open": "first",
    "high": "max",
    "low": "min",
    "close": "last",
    "volume": "sum",
}).dropna()
```
