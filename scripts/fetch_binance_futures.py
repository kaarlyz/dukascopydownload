#!/usr/bin/env python3
"""Downloader for Binance USD-M Futures archives (OHLCV klines, fundingRate, and daily metrics/Open Interest)."""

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

UM_BASE = "https://data.binance.vision/data/futures/um"
UA = "Mozilla/5.0 (compatible; dukascopydownload/1.0)"

KLINE_TF_MAP = {
    "m1": "1m",
    "m5": "5m",
    "m15": "15m",
    "m30": "30m",
    "h1": "1h",
    "h4": "4h",
    "d1": "1d",
}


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


def download_zip(url: str) -> zipfile.ZipFile | None:
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with net.urlopen(req, timeout=90) as resp:
                return zipfile.ZipFile(io.BytesIO(resp.read()))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            last_err = exc
        except Exception as exc:
            last_err = exc
        if attempt == 0:
            time.sleep(0.8)
    assert last_err is not None
    raise last_err


def parse_um_ts_ms(raw_ts: int) -> int:
    return raw_ts // 1000 if raw_ts >= 10**14 else raw_ts


def parse_metrics_ts_ms(ts_str: str) -> int | None:
    s = ts_str.strip()
    if s.isdigit():
        return parse_um_ts_ms(int(s))
    try:
        parsed = dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return None


def write_bar(out: TextIO, fmt: str, tz_mode: str, ts_ms: int, p: list[str]) -> None:
    ts_out = format_ts_ms(ts_ms, tz_mode)
    if fmt == "jsonl":
        out.write(json.dumps({
            "timestamp": ts_out,
            "open": float(p[1]),
            "high": float(p[2]),
            "low": float(p[3]),
            "close": float(p[4]),
            "volume": float(p[5]),
        }) + "\n")
    else:
        out.write(f"{ts_out},{format_num(p[1])},{format_num(p[2])},{format_num(p[3])},{format_num(p[4])},{format_num(p[5])}\n")


def write_funding(out: TextIO, fmt: str, tz_mode: str, ts_ms: int, interval_h: str, rate: str) -> None:
    ts_out = format_ts_ms(ts_ms, tz_mode)
    if fmt == "jsonl":
        out.write(json.dumps({
            "timestamp": ts_out,
            "funding_interval_hours": int(float(interval_h)) if interval_h else 8,
            "funding_rate": float(rate),
        }) + "\n")
    else:
        out.write(f"{ts_out},{format_num(interval_h or '8')},{format_num(rate)}\n")


def write_metrics(out: TextIO, fmt: str, tz_mode: str, ts_ms: int, p: list[str]) -> None:
    ts_out = format_ts_ms(ts_ms, tz_mode)
    if fmt == "jsonl":
        out.write(json.dumps({
            "timestamp": ts_out,
            "symbol": p[1],
            "open_interest": float(p[2]),
            "open_interest_value": float(p[3]),
            "toptrader_ls_count_ratio": float(p[4]) if p[4] else None,
            "toptrader_ls_pos_ratio": float(p[5]) if p[5] else None,
            "global_ls_ratio": float(p[6]) if p[6] else None,
            "taker_ls_vol_ratio": float(p[7]) if p[7] else None,
        }) + "\n")
    else:
        cols = [format_num(c) if c else "" for c in p[2:8]]
        out.write(f"{ts_out},{p[1]},{','.join(cols)}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Download Binance USD-M Futures klines, fundingRate, or metrics/Open Interest")
    parser.add_argument("--instrument", required=True, help="e.g. BTCUSDT or btcusdt_perp")
    parser.add_argument("--timeframe", default="h1", choices=[*KLINE_TF_MAP.keys(), "funding", "metrics"])
    parser.add_argument("--from", dest="date_from", required=True)
    parser.add_argument("--to", dest="date_to", required=True)
    parser.add_argument("--timezone", default="utc", choices=["utc", "wib", "unix"])
    parser.add_argument("--format", default="csv", choices=["csv", "csv.gz", "jsonl", "parquet"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--append", action="store_true", help="Resume after last timestamp in existing output file")
    parser.add_argument("--price-type", default="trade", help="Accepted for CLI parity")
    args = parser.parse_args()

    symbol = args.instrument.upper()
    if symbol.endswith("_PERP"):
        symbol = symbol[:-5]
    tf = args.timeframe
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
        if from_date > to_date:
            if target.appending:
                emit({"type": "warning", "message": "Output file is already up to date."})
                emit({"type": "done", "totalRows": 0, "bytes": output_path.stat().st_size, "elapsedSec": 0.1, "output": str(output_path)})
                return
            emit({"type": "error", "message": f"Invalid date range: {from_date} > {to_date}"})
            sys.exit(1)

        from_ms = int(dt.datetime(from_date.year, from_date.month, from_date.day, 0, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        to_ms = int(dt.datetime(to_date.year, to_date.month, to_date.day, 23, 59, 59, 999000, tzinfo=dt.timezone.utc).timestamp() * 1000)

        if tf == "funding":
            header = "timestamp,funding_interval_hours,funding_rate\n"
            chunks = month_ranges(from_date, to_date)
            # Binance settlement timestamps can jitter by a few milliseconds.
            quality = QualityTracker(8 * 3_600_000, gap_tolerance_ms=1_000)
        elif tf == "metrics":
            header = "timestamp,symbol,open_interest,open_interest_value,toptrader_ls_count_ratio,toptrader_ls_pos_ratio,global_ls_ratio,taker_ls_vol_ratio\n"
            chunks = [(d.year, d.month, d, d) for d in day_ranges(from_date, to_date)]
            quality = QualityTracker(5 * 60_000)
        else:
            header = "timestamp,open,high,low,close,volume\n"
            chunks = month_ranges(from_date, to_date)
            quality = QualityTracker(TIMEFRAME_STEP_MS.get(tf))

        emit({
            "type": "start",
            "instrument": symbol.lower(),
            "timeframe": tf,
            "priceType": tf if tf in ("funding", "metrics") else "trade",
            "append": target.appending,
            "totalChunks": len(chunks),
            "from": f"{from_date.isoformat()}T00:00:00+00:00",
            "to": f"{to_date.isoformat()}T23:59:59+00:00",
            "output": str(output_path),
        })

        out = target.open(header)
        started_at = time.time()
        total_rows = 0
        cur_ym = (today_utc.year, today_utc.month)

        def ingest_kline_zip(zf: zipfile.ZipFile) -> int:
            added = 0
            for name in sorted(n for n in zf.namelist() if n.lower().endswith(".csv")):
                with zf.open(name) as stream:
                    for raw in io.TextIOWrapper(stream, encoding="utf-8", errors="replace"):
                        if cancelled:
                            raise RuntimeError("Download cancelled by user")
                        parts = raw.strip().split(",")
                        if len(parts) < 6 or not parts[0].isdigit():
                            continue
                        ts_ms = parse_um_ts_ms(int(parts[0]))
                        if ts_ms < from_ms or ts_ms > to_ms:
                            continue
                        if skip_until_ms is not None and ts_ms <= skip_until_ms:
                            continue
                        write_bar(out, fmt, tz_mode, ts_ms, parts)
                        quality.record(ts_ms, float(parts[5]))
                        added += 1
            return added

        for idx, (year, month, r_start, r_end) in enumerate(chunks, start=1):
            if cancelled:
                raise RuntimeError("Download cancelled by user")
            rows_added = 0

            if tf == "funding":
                url = f"{UM_BASE}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{year:04d}-{month:02d}.zip"
                zf = download_zip(url)
                if zf is not None:
                    with zf:
                        for name in sorted(n for n in zf.namelist() if n.lower().endswith(".csv")):
                            with zf.open(name) as stream:
                                for raw in io.TextIOWrapper(stream, encoding="utf-8", errors="replace"):
                                    if cancelled:
                                        raise RuntimeError("Download cancelled by user")
                                    parts = raw.strip().split(",")
                                    if len(parts) < 3 or not parts[0].isdigit():
                                        continue
                                    ts_ms = parse_um_ts_ms(int(parts[0]))
                                    if ts_ms < from_ms or ts_ms > to_ms:
                                        continue
                                    if skip_until_ms is not None and ts_ms <= skip_until_ms:
                                        continue
                                    write_funding(out, fmt, tz_mode, ts_ms, parts[1], parts[2])
                                    quality.record(ts_ms)
                                    rows_added += 1
            elif tf == "metrics":
                url = f"{UM_BASE}/daily/metrics/{symbol}/{symbol}-metrics-{r_start.isoformat()}.zip"
                zf = download_zip(url)
                if zf is not None:
                    day_rows: list[tuple[int, list[str]]] = []
                    with zf:
                        for name in sorted(n for n in zf.namelist() if n.lower().endswith(".csv")):
                            with zf.open(name) as stream:
                                for raw in io.TextIOWrapper(stream, encoding="utf-8", errors="replace"):
                                    if cancelled:
                                        raise RuntimeError("Download cancelled by user")
                                    parts = raw.strip().split(",")
                                    if len(parts) < 8 or parts[0].lower() == "create_time":
                                        continue
                                    ts_ms = parse_metrics_ts_ms(parts[0])
                                    if ts_ms is None or ts_ms < from_ms or ts_ms > to_ms:
                                        continue
                                    day_rows.append((ts_ms, parts))
                    # Raw Binance daily metrics ZIPs are not always sorted chronologically.
                    day_rows.sort(key=lambda pair: pair[0])
                    for ts_ms, parts in day_rows:
                        if skip_until_ms is not None and ts_ms <= skip_until_ms:
                            continue
                        write_metrics(out, fmt, tz_mode, ts_ms, parts)
                        quality.record(ts_ms, float(parts[2]) if parts[2] else None)
                        rows_added += 1
            else:
                interval = KLINE_TF_MAP[tf]
                zf = None
                if (year, month) < cur_ym:
                    zf = download_zip(f"{UM_BASE}/monthly/klines/{symbol}/{interval}/{symbol}-{interval}-{year:04d}-{month:02d}.zip")
                if zf is not None:
                    with zf:
                        rows_added += ingest_kline_zip(zf)
                else:
                    for d in day_ranges(r_start, r_end):
                        if cancelled:
                            raise RuntimeError("Download cancelled by user")
                        dzf = download_zip(f"{UM_BASE}/daily/klines/{symbol}/{interval}/{symbol}-{interval}-{d.isoformat()}.zip")
                        if dzf is not None:
                            with dzf:
                                rows_added += ingest_kline_zip(dzf)

            total_rows += rows_added
            out.flush()
            emit({
                "type": "progress",
                "chunk": idx,
                "totalChunks": len(chunks),
                "chunkFrom": r_start.isoformat(),
                "chunkTo": r_end.isoformat(),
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
