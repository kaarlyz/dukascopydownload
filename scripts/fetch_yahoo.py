#!/usr/bin/env python3
"""Downloader for Yahoo Finance chart OHLCV data (Stocks, ETFs, IDX/^JKSE, Indices, FX, Crypto)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    TIMEFRAME_STEP_MS,
    OutputTarget,
    QualityTracker,
    emit,
    format_num,
    format_ts_ms,
)
import net  # noqa: E402

CHART_HOSTS = (
    "https://query1.finance.yahoo.com/v8/finance/chart",
    "https://query2.finance.yahoo.com/v8/finance/chart",
)
UA = "Mozilla/5.0"

TF_MAP = {
    "m1": "1m",
    "m5": "5m",
    "m15": "15m",
    "m30": "30m",
    "h1": "1h",
    "d1": "1d",
    "mn1": "1mo",
}

MAX_LOOKBACK_DAYS = {
    "m1": 7,
    "m5": 59,
    "m15": 59,
    "m30": 59,
    "h1": 729,
}


def fetch_chunk(symbol: str, interval: str, p1_sec: int, p2_sec: int) -> list[tuple[int, float, float, float, float, float]]:
    enc = urllib.parse.quote(symbol, safe="")
    params = urllib.parse.urlencode({
        "interval": interval,
        "period1": str(p1_sec),
        "period2": str(p2_sec),
        "includePrePost": "false",
        "events": "div,splits",
    })
    last_err: Exception | None = None
    payload = None
    for attempt in range(4):
        base = CHART_HOSTS[attempt % len(CHART_HOSTS)]
        url = f"{base}/{enc}?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with net.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 429 or exc.code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_err = exc
            time.sleep(1.0 * (attempt + 1))
    if payload is None:
        assert last_err is not None
        raise last_err

    chart = payload.get("chart", {})
    err = chart.get("error")
    if err:
        raise RuntimeError(err.get("description") or str(err))
    results = chart.get("result") or []
    if not results:
        return []
    res = results[0]
    timestamps = res.get("timestamp") or []
    quote_list = (res.get("indicators") or {}).get("quote") or [{}]
    q = quote_list[0]
    opens = q.get("open") or []
    highs = q.get("high") or []
    lows = q.get("low") or []
    closes = q.get("close") or []
    vols = q.get("volume") or []

    rows: list[tuple[int, float, float, float, float, float]] = []
    for i, ts_sec in enumerate(timestamps):
        if i >= len(opens) or i >= len(highs) or i >= len(lows) or i >= len(closes):
            continue
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if None in (o, h, l, c):
            continue
        v = vols[i] if i < len(vols) and vols[i] is not None else 0.0
        rows.append((int(ts_sec) * 1000, float(o), float(h), float(l), float(c), float(v)))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Download OHLCV market data from Yahoo Finance")
    parser.add_argument("--instrument", required=True, help="Yahoo ticker, e.g. SPY, ^JKSE, BBCA.JK, BTC-USD")
    parser.add_argument("--timeframe", default="d1", choices=list(TF_MAP.keys()))
    parser.add_argument("--from", dest="date_from", required=True)
    parser.add_argument("--to", dest="date_to", required=True)
    parser.add_argument("--timezone", default="utc", choices=["utc", "wib", "unix"])
    parser.add_argument("--format", default="csv", choices=["csv", "csv.gz", "jsonl", "parquet"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--append", action="store_true", help="Resume after last timestamp in existing output file")
    parser.add_argument("--price-type", default="trade", help="Accepted for CLI parity")
    args = parser.parse_args()

    symbol = args.instrument.upper()
    tf = args.timeframe
    interval = TF_MAP[tf]
    tz_mode = args.timezone
    fmt = args.format
    output_path = Path(args.output).expanduser()

    try:
        from_date = dt.date.fromisoformat(args.date_from)
        to_date = dt.date.fromisoformat(args.date_to)
    except ValueError as exc:
        emit({"type": "error", "message": f"Invalid date: {exc}"})
        sys.exit(1)

    if from_date > to_date:
        emit({"type": "error", "message": f"Invalid date range: {from_date} > {to_date}"})
        sys.exit(1)

    cancelled = False

    def handle_sig(_signum, _frame):
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    target: OutputTarget | None = None
    try:
        target = OutputTarget(output_path, fmt, tz_mode, append=args.append)
        skip_until_ms = target.last_ts_ms
        if skip_until_ms is not None:
            last_dt = dt.datetime.fromtimestamp(skip_until_ms / 1000.0, tz=dt.timezone.utc).date()
            from_date = max(from_date, last_dt)

        today_utc = dt.datetime.now(dt.timezone.utc).date()
        to_date = min(to_date, today_utc)

        if tf in MAX_LOOKBACK_DAYS:
            floor_date = today_utc - dt.timedelta(days=MAX_LOOKBACK_DAYS[tf])
            if from_date < floor_date:
                emit({
                    "type": "warning",
                    "message": f"Yahoo {tf} retention is limited to ~{MAX_LOOKBACK_DAYS[tf]}d; clamping start date to {floor_date.isoformat()}.",
                })
                from_date = floor_date

        if from_date > to_date:
            if target.appending:
                emit({"type": "warning", "message": "Output file is already up to date."})
                emit({"type": "done", "totalRows": 0, "bytes": output_path.stat().st_size, "elapsedSec": 0.1, "output": str(output_path)})
                return
            emit({"type": "error", "message": f"Invalid date range after retention clamp: {from_date} > {to_date}"})
            sys.exit(1)

        from_sec = int(dt.datetime(from_date.year, from_date.month, from_date.day, 0, 0, 0, tzinfo=dt.timezone.utc).timestamp())
        to_sec = min(
            int(dt.datetime(to_date.year, to_date.month, to_date.day, 23, 59, 59, tzinfo=dt.timezone.utc).timestamp()),
            int(time.time()),
        )

        # Yahoo supports wide single-request spans for d1/mn1; chunk smaller intraday ranges cleanly.
        if tf == "m1":
            step_sec = 7 * 86400
        elif tf in ("m5", "m15", "m30"):
            step_sec = 30 * 86400
        elif tf == "h1":
            step_sec = 365 * 86400
        else:
            step_sec = max(1, (to_sec - from_sec) + 1)

        chunks: list[tuple[int, int]] = []
        cur = from_sec
        while cur < to_sec:
            nxt = min(cur + step_sec, to_sec)
            chunks.append((cur, nxt))
            cur = nxt + 1
        if not chunks:
            chunks = [(from_sec, to_sec)]

        emit({
            "type": "start",
            "instrument": symbol.lower(),
            "timeframe": tf,
            "priceType": "trade",
            "append": target.appending,
            "totalChunks": len(chunks),
            "from": f"{from_date.isoformat()}T00:00:00+00:00",
            "to": dt.datetime.fromtimestamp(to_sec, tz=dt.timezone.utc).isoformat(),
            "output": str(output_path),
        })

        out = target.open("timestamp,open,high,low,close,volume\n")
        quality = QualityTracker(TIMEFRAME_STEP_MS.get(tf))
        started_at = time.time()
        total_rows = 0
        seen_last_ms = skip_until_ms

        for idx, (c1, c2) in enumerate(chunks, start=1):
            if cancelled:
                raise RuntimeError("Download cancelled by user")
            rows = fetch_chunk(symbol, interval, c1, c2)
            rows_added = 0
            for ts_ms, o, h, l, c, v in rows:
                if seen_last_ms is not None and ts_ms <= seen_last_ms:
                    continue
                seen_last_ms = ts_ms
                ts_out = format_ts_ms(ts_ms, tz_mode)
                if fmt == "jsonl":
                    out.write(json.dumps({
                        "timestamp": ts_out,
                        "open": o,
                        "high": h,
                        "low": l,
                        "close": c,
                        "volume": v,
                    }) + "\n")
                else:
                    out.write(f"{ts_out},{format_num(round(o, 6))},{format_num(round(h, 6))},{format_num(round(l, 6))},{format_num(round(c, 6))},{format_num(v)}\n")
                quality.record(ts_ms, v)
                rows_added += 1

            total_rows += rows_added
            out.flush()
            emit({
                "type": "progress",
                "chunk": idx,
                "totalChunks": len(chunks),
                "chunkFrom": dt.datetime.fromtimestamp(c1, tz=dt.timezone.utc).date().isoformat(),
                "chunkTo": dt.datetime.fromtimestamp(c2, tz=dt.timezone.utc).date().isoformat(),
                "rowsAdded": rows_added,
                "totalRows": total_rows,
                "bytes": target.current_bytes(),
                "elapsedSec": round(max(0.1, time.time() - started_at), 1),
            })

        final_bytes = target.finalize()
        emit(quality.summary(tz_mode=tz_mode))
        emit({
            "type": "done",
            "totalRows": total_rows,
            "bytes": final_bytes,
            "elapsedSec": round(max(0.1, time.time() - started_at), 1),
            "output": str(output_path),
        })
    except Exception as exc:
        if target is not None:
            target.cleanup_on_error()
        emit({"type": "error", "message": str(exc)})
        sys.exit(1)


if __name__ == "__main__":
    main()
