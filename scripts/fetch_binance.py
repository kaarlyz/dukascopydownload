#!/usr/bin/env python3
"""Chunked market data downloader for Binance Spot Public Data (klines + optional aggTrades ticks)."""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import io
import json
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import TextIO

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

ARCHIVE_BASE = "https://data.binance.vision/data/spot/monthly/klines"
AGGTRADES_DAILY_BASE = "https://data.binance.vision/data/spot/daily/aggTrades"
API_BASE = "https://data-api.binance.vision/api/v3/klines"
UA = "Mozilla/5.0 (compatible; dukascopydownload/1.0)"

TF_MAP = {
    "s1": "1s",
    "m1": "1m",
    "m5": "5m",
    "m15": "15m",
    "m30": "30m",
    "h1": "1h",
    "h4": "4h",
    "d1": "1d",
    "mn1": "1M",
}


def parse_binance_ts_ms(raw_ts: int) -> int:
    # Starting Jan 2025, data.binance.vision spot archives use microseconds (16+ digits).
    if raw_ts >= 10**14:
        return raw_ts // 1000
    return raw_ts


def write_bar_record(
    out: TextIO,
    fmt: str,
    tz_mode: str,
    ts_ms: int,
    o: str,
    h: str,
    l: str,
    c: str,
    v: str,
) -> None:
    ts_out = format_ts_ms(ts_ms, tz_mode, with_ms=False)
    if fmt == "jsonl":
        out.write(json.dumps({
            "timestamp": ts_out,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": float(v),
        }) + "\n")
    else:
        out.write(f"{ts_out},{format_num(o)},{format_num(h)},{format_num(l)},{format_num(c)},{format_num(v)}\n")


def write_tick_record(
    out: TextIO,
    fmt: str,
    tz_mode: str,
    ts_ms: int,
    price: str,
    qty: str,
    is_buyer_maker: str,
) -> None:
    ts_out = format_ts_ms(ts_ms, tz_mode, with_ms=True)
    maker_flag = is_buyer_maker.strip().lower() == "true"
    if fmt == "jsonl":
        out.write(json.dumps({
            "timestamp": ts_out,
            "price": float(price),
            "quantity": float(qty),
            "is_buyer_maker": maker_flag,
        }) + "\n")
    else:
        out.write(f"{ts_out},{format_num(price)},{format_num(qty)},{str(maker_flag).lower()}\n")


def month_ranges(from_date: dt.date, to_date: dt.date) -> list[tuple[int, int, dt.date, dt.date]]:
    ranges: list[tuple[int, int, dt.date, dt.date]] = []
    cur_y, cur_m = from_date.year, from_date.month
    end_ym = (to_date.year, to_date.month)
    while (cur_y, cur_m) <= end_ym:
        last_day = calendar.monthrange(cur_y, cur_m)[1]
        r_start = max(from_date, dt.date(cur_y, cur_m, 1))
        r_end = min(to_date, dt.date(cur_y, cur_m, last_day))
        ranges.append((cur_y, cur_m, r_start, r_end))
        if cur_m == 12:
            cur_y += 1
            cur_m = 1
        else:
            cur_m += 1
    return ranges


def day_ranges(from_date: dt.date, to_date: dt.date) -> list[dt.date]:
    days: list[dt.date] = []
    cur = from_date
    while cur <= to_date:
        days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def http_get_bytes(url: str, timeout: int = 60, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with net.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            last_err = exc
        except Exception as exc:
            last_err = exc
        if attempt + 1 < retries:
            time.sleep(0.8 * (attempt + 1))
    assert last_err is not None
    raise last_err


def download_zip(url: str) -> zipfile.ZipFile | None:
    try:
        blob = http_get_bytes(url, timeout=120, retries=2)
        return zipfile.ZipFile(io.BytesIO(blob))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def fetch_api_klines(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    is_cancelled,
) -> list[list]:
    rows: list[list] = []
    cur = start_ms
    while cur <= end_ms:
        if is_cancelled():
            raise RuntimeError("Download cancelled by user")
        params = urllib.parse.urlencode({
            "symbol": symbol,
            "interval": interval,
            "startTime": cur,
            "endTime": end_ms,
            "limit": 1000,
        })
        blob = http_get_bytes(f"{API_BASE}?{params}", timeout=30, retries=3)
        batch = json.loads(blob.decode("utf-8"))
        if not batch:
            break
        rows.extend(batch)
        last_open_ms = int(batch[-1][0])
        if len(batch) < 1000 or last_open_ms >= end_ms:
            break
        cur = last_open_ms + 1
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Download crypto data from Binance Spot Public Data")
    parser.add_argument("--instrument", required=True)
    parser.add_argument("--timeframe", default="m1", choices=["tick", *TF_MAP.keys()])
    parser.add_argument("--from", dest="date_from", required=True)
    parser.add_argument("--to", dest="date_to", required=True)
    parser.add_argument("--timezone", default="utc", choices=["utc", "wib", "unix"])
    parser.add_argument("--format", default="csv", choices=["csv", "csv.gz", "jsonl", "parquet"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--append", action="store_true", help="Resume after last timestamp in existing output file")
    parser.add_argument("--price-type", default="trade", help="Accepted for CLI parity (Binance spot is trade data)")
    args = parser.parse_args()

    symbol = args.instrument.upper()
    is_tick = args.timeframe == "tick"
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

        from_utc = dt.datetime(from_date.year, from_date.month, from_date.day, 0, 0, 0, tzinfo=dt.timezone.utc)
        to_utc = dt.datetime(to_date.year, to_date.month, to_date.day, 23, 59, 59, 999000, tzinfo=dt.timezone.utc)
        now_ms = int(time.time() * 1000)
        from_ms = int(from_utc.timestamp() * 1000)
        to_ms = min(int(to_utc.timestamp() * 1000), now_ms)

        if from_date > to_date or from_ms > to_ms:
            if target.appending:
                emit({"type": "warning", "message": "Output file is already up to date."})
                emit({"type": "done", "totalRows": 0, "bytes": output_path.stat().st_size, "elapsedSec": 0.1, "output": str(output_path)})
                return
            emit({"type": "error", "message": f"Invalid date range: {from_date} is in the future"})
            sys.exit(1)

        if is_tick:
            days = day_ranges(from_date, to_date)
            total_chunks = len(days)
            emit({
                "type": "warning",
                "message": "Binance tick mode uses daily aggTrades (trade tape, no Bid/Ask). BTCUSDT can be ~6 MB/day (~470 MB/month).",
            })
        elif args.timeframe == "mn1":
            chunks = [(from_date.year, from_date.month, from_date, to_date)]
            total_chunks = len(chunks)
        else:
            chunks = month_ranges(from_date, to_date)
            total_chunks = len(chunks)

        emit({
            "type": "start",
            "instrument": symbol.lower(),
            "timeframe": args.timeframe,
            "priceType": "tick" if is_tick else "trade",
            "append": target.appending,
            "totalChunks": total_chunks,
            "from": from_utc.isoformat(),
            "to": dt.datetime.fromtimestamp(to_ms / 1000.0, tz=dt.timezone.utc).isoformat(),
            "output": str(output_path),
        })

        header = "timestamp,price,quantity,is_buyer_maker\n" if is_tick else "timestamp,open,high,low,close,volume\n"
        out = target.open(header)
        quality = QualityTracker(None if is_tick else TIMEFRAME_STEP_MS.get(args.timeframe))
        started_at = time.time()
        total_rows = 0

        if is_tick:
            for idx, day in enumerate(days, start=1):
                if cancelled:
                    raise RuntimeError("Download cancelled by user")
                rows_added = 0
                url = f"{AGGTRADES_DAILY_BASE}/{symbol}/{symbol}-aggTrades-{day.isoformat()}.zip"
                zf = download_zip(url)
                if zf is not None:
                    with zf:
                        csv_names = sorted(n for n in zf.namelist() if n.lower().endswith(".csv"))
                        for csv_name in csv_names:
                            with zf.open(csv_name) as zf_stream:
                                reader = io.TextIOWrapper(zf_stream, encoding="utf-8", errors="replace")
                                for raw in reader:
                                    if cancelled:
                                        raise RuntimeError("Download cancelled by user")
                                    line = raw.strip()
                                    if not line:
                                        continue
                                    parts = line.split(",")
                                    if len(parts) < 7 or not parts[5].isdigit():
                                        continue
                                    ts_ms = parse_binance_ts_ms(int(parts[5]))
                                    if ts_ms < from_ms or ts_ms > to_ms:
                                        continue
                                    if skip_until_ms is not None and ts_ms <= skip_until_ms:
                                        continue
                                    write_tick_record(out, fmt, tz_mode, ts_ms, parts[1], parts[2], parts[6])
                                    quality.record(ts_ms, float(parts[2]))
                                    rows_added += 1
                total_rows += rows_added
                out.flush()
                emit({
                    "type": "progress",
                    "chunk": idx,
                    "totalChunks": total_chunks,
                    "chunkFrom": day.isoformat(),
                    "chunkTo": day.isoformat(),
                    "rowsAdded": rows_added,
                    "totalRows": total_rows,
                    "bytes": target.current_bytes(),
                    "elapsedSec": round(max(0.1, time.time() - started_at), 1),
                })
        else:
            interval = TF_MAP[args.timeframe]
            now_utc = dt.datetime.now(dt.timezone.utc)
            cur_ym = (now_utc.year, now_utc.month)

            for idx, (year, month, r_start, r_end) in enumerate(chunks, start=1):
                if cancelled:
                    raise RuntimeError("Download cancelled by user")

                rows_added = 0
                c_start_ms = max(from_ms, int(dt.datetime(r_start.year, r_start.month, r_start.day, 0, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
                c_end_ms = min(to_ms, int(dt.datetime(r_end.year, r_end.month, r_end.day, 23, 59, 59, 999000, tzinfo=dt.timezone.utc).timestamp() * 1000))

                zf = None
                if args.timeframe != "mn1" and (year, month) < cur_ym:
                    url = f"{ARCHIVE_BASE}/{symbol}/{interval}/{symbol}-{interval}-{year:04d}-{month:02d}.zip"
                    zf = download_zip(url)

                if zf is not None:
                    with zf:
                        csv_names = sorted(n for n in zf.namelist() if n.lower().endswith(".csv"))
                        for csv_name in csv_names:
                            with zf.open(csv_name) as zf_stream:
                                reader = io.TextIOWrapper(zf_stream, encoding="utf-8", errors="replace")
                                for raw in reader:
                                    if cancelled:
                                        raise RuntimeError("Download cancelled by user")
                                    line = raw.strip()
                                    if not line:
                                        continue
                                    parts = line.split(",")
                                    if len(parts) < 6 or not parts[0].isdigit():
                                        continue
                                    ts_ms = parse_binance_ts_ms(int(parts[0]))
                                    if ts_ms < c_start_ms or ts_ms > c_end_ms:
                                        continue
                                    if skip_until_ms is not None and ts_ms <= skip_until_ms:
                                        continue
                                    write_bar_record(out, fmt, tz_mode, ts_ms, parts[1], parts[2], parts[3], parts[4], parts[5])
                                    quality.record(ts_ms, float(parts[5]))
                                    rows_added += 1
                else:
                    api_rows = fetch_api_klines(symbol, interval, c_start_ms, c_end_ms, lambda: cancelled)
                    for row in api_rows:
                        ts_ms = int(row[0])
                        if ts_ms < c_start_ms or ts_ms > c_end_ms:
                            continue
                        if skip_until_ms is not None and ts_ms <= skip_until_ms:
                            continue
                        write_bar_record(out, fmt, tz_mode, ts_ms, row[1], row[2], row[3], row[4], row[5])
                        quality.record(ts_ms, float(row[5]))
                        rows_added += 1

                total_rows += rows_added
                out.flush()
                emit({
                    "type": "progress",
                    "chunk": idx,
                    "totalChunks": total_chunks,
                    "chunkFrom": r_start.isoformat(),
                    "chunkTo": r_end.isoformat(),
                    "rowsAdded": rows_added,
                    "totalRows": total_rows,
                    "bytes": target.current_bytes(),
                    "elapsedSec": round(max(0.1, time.time() - started_at), 1),
                })

        final_bytes = target.finalize()
        emit(quality.summary(tz_mode=tz_mode, with_ms=is_tick))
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
