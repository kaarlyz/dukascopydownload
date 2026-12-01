#!/usr/bin/env python3
"""Chunked market data downloader for HistData.com (M1, resampled bars, and Tick)."""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import gzip
import io
import json
import re
import signal
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import TextIO

BASE_URL = "https://www.histdata.com"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"

# HistData ASCII timestamps are fixed EST (UTC-5, no DST)
EST_TO_UTC = dt.timedelta(hours=5)
WIB_OFFSET = dt.timedelta(hours=7)

TF_MINUTES = {
    "m1": 1,
    "m5": 5,
    "m15": 15,
    "m30": 30,
    "h1": 60,
    "h4": 240,
}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def http_get_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_archive_list(
    symbol: str,
    is_tick: bool,
    from_date: dt.date,
    to_date: dt.date,
) -> list[tuple[int, int | None, str, dt.date, dt.date]]:
    """Return sorted list of (year, month_or_None, url, range_start, range_end)."""
    mode = "tick-data-quotes" if is_tick else "1-minute-bar-quotes"
    sym_lower = symbol.lower()
    index_url = f"{BASE_URL}/download-free-forex-data/?/ascii/{mode}/{sym_lower}"
    html = http_get_text(index_url)

    min_date = from_date - dt.timedelta(days=1)
    max_date = to_date + dt.timedelta(days=1)

    if is_tick:
        # Tick index lists year subpages; each year subpage lists monthly ZIPs
        year_pattern = re.compile(
            rf'href="(/download-free-forex-historical-data/\?/ascii/{mode}/{sym_lower}/(\d{{4}}))"',
            re.IGNORECASE,
        )
        years_seen = set()
        month_pattern = re.compile(
            rf'href="(/download-free-forex-historical-data/\?/ascii/{mode}/{sym_lower}/(\d{{4}})/(\d{{1,2}}))"',
            re.IGNORECASE,
        )
        items: list[tuple[int, int | None, str, dt.date, dt.date]] = []
        months_seen = set()

        for rel_year_url, y_str in year_pattern.findall(html):
            year = int(y_str)
            if year in years_seen:
                continue
            years_seen.add(year)
            if dt.date(year, 12, 31) < min_date or dt.date(year, 1, 1) > max_date:
                continue

            sub_html = http_get_text(f"{BASE_URL}{rel_year_url}")
            for rel_m_url, my_str, m_str in month_pattern.findall(sub_html):
                my = int(my_str)
                month = int(m_str)
                if (my, month) in months_seen:
                    continue
                months_seen.add((my, month))
                last_day = calendar.monthrange(my, month)[1]
                r_start = dt.date(my, month, 1)
                r_end = dt.date(my, month, last_day)
                if r_end >= min_date and r_start <= max_date:
                    items.append((my, month, f"{BASE_URL}{rel_m_url}", r_start, r_end))

        items.sort(key=lambda x: (x[0], x[1] or 0))
        return items

    pattern = re.compile(
        rf'href="(/download-free-forex-historical-data/\?/ascii/{mode}/{sym_lower}/(\d{{4}})(?:/(\d{{1,2}}))?)"',
        re.IGNORECASE,
    )
    items = []
    seen = set()
    for rel_url, y_str, m_str in pattern.findall(html):
        year = int(y_str)
        month = int(m_str) if m_str else None
        key = (year, month)
        if key in seen:
            continue
        seen.add(key)

        if month is None:
            r_start = dt.date(year, 1, 1)
            r_end = dt.date(year, 12, 31)
        else:
            last_day = calendar.monthrange(year, month)[1]
            r_start = dt.date(year, month, 1)
            r_end = dt.date(year, month, last_day)

        if r_end >= min_date and r_start <= max_date:
            items.append((year, month, f"{BASE_URL}{rel_url}", r_start, r_end))

    items.sort(key=lambda x: (x[0], x[1] or 0))
    return items


def download_archive_zip(page_url: str, symbol: str, year: int, month: int | None, is_tick: bool) -> zipfile.ZipFile:
    html = http_get_text(page_url)
    m_tk = re.search(r'id="tk"\s+value="([a-f0-9]+)"', html)
    if not m_tk:
        raise RuntimeError(f"Could not find HistData token on {page_url}")
    tk = m_tk.group(1)

    datemonth = f"{year}{month:02d}" if month is not None else str(year)
    payload = urllib.parse.urlencode({
        "tk": tk,
        "date": str(year),
        "datemonth": datemonth,
        "platform": "ASCII",
        "timeframe": "T" if is_tick else "M1",
        "fxpair": symbol.upper(),
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{BASE_URL}/get.php",
        data=payload,
        headers={
            "User-Agent": UA,
            "Referer": page_url,
            "Origin": BASE_URL,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        blob = resp.read()
    return zipfile.ZipFile(io.BytesIO(blob))


def est_str_to_utc(ts_str: str, is_tick: bool) -> dt.datetime:
    # M1: "YYYYMMDD HHMMSS", Tick: "YYYYMMDD HHMMSSmmm"
    y = int(ts_str[0:4])
    mo = int(ts_str[4:6])
    d = int(ts_str[6:8])
    h = int(ts_str[9:11])
    mi = int(ts_str[11:13])
    s = int(ts_str[13:15])
    us = int(ts_str[15:18]) * 1000 if is_tick and len(ts_str) >= 18 else 0
    return dt.datetime(y, mo, d, h, mi, s, us, tzinfo=dt.timezone.utc) + EST_TO_UTC


def format_utc_dt(utc_dt: dt.datetime, tz_mode: str, is_tick: bool) -> str:
    if tz_mode == "unix":
        return str(int(utc_dt.timestamp() * 1000))
    target = utc_dt + WIB_OFFSET if tz_mode == "wib" else utc_dt
    if is_tick:
        return target.strftime("%Y-%m-%d %H:%M:%S.") + f"{target.microsecond // 1000:03d}"
    return target.strftime("%Y-%m-%d %H:%M:%S")


def bucket_start_utc(utc_dt: dt.datetime, timeframe: str, tz_mode: str) -> dt.datetime:
    if timeframe in TF_MINUTES:
        mins = TF_MINUTES[timeframe]
        if mins == 1:
            return utc_dt
        epoch_sec = int(utc_dt.timestamp())
        step_sec = mins * 60
        floored = (epoch_sec // step_sec) * step_sec
        return dt.datetime.fromtimestamp(floored, tz=dt.timezone.utc)

    # d1 / mn1 align in output display timezone (or UTC for unix)
    shift = WIB_OFFSET if tz_mode == "wib" else dt.timedelta(0)
    local = utc_dt + shift
    if timeframe == "d1":
        floored_local = dt.datetime(local.year, local.month, local.day, tzinfo=dt.timezone.utc)
    else:  # mn1
        floored_local = dt.datetime(local.year, local.month, 1, tzinfo=dt.timezone.utc)
    return floored_local - shift


def write_bar_record(out: TextIO, fmt: str, tz_mode: str, bar: list) -> None:
    b_dt, o, h, l, c, v = bar
    ts_out = format_utc_dt(b_dt, tz_mode, False)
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
        out.write(f"{ts_out},{o},{h},{l},{c},{v}\n")


def open_output(path: Path, fmt: str) -> TextIO:
    if fmt == "csv.gz":
        return gzip.open(path, "wt", encoding="utf-8", compresslevel=6)
    return path.open("w", encoding="utf-8", buffering=1024 * 64)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download market data from HistData.com")
    parser.add_argument("--instrument", required=True)
    parser.add_argument("--timeframe", default="m1", choices=["tick", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"])
    parser.add_argument("--from", dest="date_from", required=True)
    parser.add_argument("--to", dest="date_to", required=True)
    parser.add_argument("--timezone", default="utc", choices=["utc", "wib", "unix"])
    parser.add_argument("--format", default="csv", choices=["csv", "csv.gz", "jsonl"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--price-type", default="bid", help="Accepted for CLI parity (HistData bars are bid)")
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

    from_utc = dt.datetime(from_date.year, from_date.month, from_date.day, 0, 0, 0, tzinfo=dt.timezone.utc)
    to_utc = dt.datetime(to_date.year, to_date.month, to_date.day, 23, 59, 59, 999999, tzinfo=dt.timezone.utc)

    cancelled = False

    def handle_sig(_signum, _frame):
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    try:
        archives = fetch_archive_list(symbol, is_tick, from_date, to_date)
        if not archives:
            emit({"type": "error", "message": f"No HistData archives found for {symbol} in {from_date}..{to_date}"})
            sys.exit(1)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = Path(f"{output_path}.part")

        emit({
            "type": "start",
            "instrument": symbol.lower(),
            "timeframe": args.timeframe,
            "priceType": "tick" if is_tick else "bid",
            "totalChunks": len(archives),
            "from": from_utc.isoformat(),
            "to": to_utc.isoformat(),
            "output": str(output_path),
        })

        started_at = time.time()
        total_rows = 0
        current_bar: list | None = None

        with open_output(temp_path, fmt) as out:
            if fmt in ("csv", "csv.gz"):
                if is_tick:
                    out.write("timestamp,bid_price,ask_price,volume\n")
                else:
                    out.write("timestamp,open,high,low,close,volume\n")

            for idx, (year, month, page_url, r_start, r_end) in enumerate(archives, start=1):
                if cancelled:
                    raise RuntimeError("Download cancelled by user")

                zf = download_archive_zip(page_url, symbol, year, month, is_tick)
                csv_names = sorted(n for n in zf.namelist() if n.lower().endswith(".csv"))
                rows_added = 0

                for csv_name in csv_names:
                    with zf.open(csv_name) as zf_stream:
                        reader = io.TextIOWrapper(zf_stream, encoding="utf-8", errors="replace")
                        if is_tick:
                            for raw in reader:
                                if cancelled:
                                    raise RuntimeError("Download cancelled by user")
                                line = raw.strip()
                                if not line:
                                    continue
                                parts = line.split(",")
                                if len(parts) < 4:
                                    continue
                                utc_dt = est_str_to_utc(parts[0], True)
                                if utc_dt < from_utc or utc_dt > to_utc:
                                    continue
                                ts_out = format_utc_dt(utc_dt, tz_mode, True)
                                if fmt == "jsonl":
                                    out.write(json.dumps({
                                        "timestamp": ts_out,
                                        "bid_price": float(parts[1]),
                                        "ask_price": float(parts[2]),
                                        "volume": float(parts[3]),
                                    }) + "\n")
                                else:
                                    out.write(f"{ts_out},{parts[1]},{parts[2]},{parts[3]}\n")
                                rows_added += 1
                        else:
                            for raw in reader:
                                if cancelled:
                                    raise RuntimeError("Download cancelled by user")
                                line = raw.strip()
                                if not line:
                                    continue
                                parts = line.split(";")
                                if len(parts) < 6:
                                    continue
                                utc_dt = est_str_to_utc(parts[0], False)
                                if utc_dt < from_utc or utc_dt > to_utc:
                                    continue
                                o = float(parts[1])
                                h = float(parts[2])
                                l = float(parts[3])
                                c = float(parts[4])
                                v = float(parts[5])

                                if args.timeframe == "m1":
                                    write_bar_record(out, fmt, tz_mode, [utc_dt, o, h, l, c, v])
                                    rows_added += 1
                                else:
                                    b_dt = bucket_start_utc(utc_dt, args.timeframe, tz_mode)
                                    if current_bar is None:
                                        current_bar = [b_dt, o, h, l, c, v]
                                    elif current_bar[0] == b_dt:
                                        if h > current_bar[2]:
                                            current_bar[2] = h
                                        if l < current_bar[3]:
                                            current_bar[3] = l
                                        current_bar[4] = c
                                        current_bar[5] += v
                                    else:
                                        write_bar_record(out, fmt, tz_mode, current_bar)
                                        rows_added += 1
                                        current_bar = [b_dt, o, h, l, c, v]

                total_rows += rows_added
                out.flush()
                file_bytes = temp_path.stat().st_size if temp_path.exists() else 0
                elapsed = round(max(0.1, time.time() - started_at), 1)
                emit({
                    "type": "progress",
                    "chunk": idx,
                    "totalChunks": len(archives),
                    "chunkFrom": r_start.isoformat(),
                    "chunkTo": r_end.isoformat(),
                    "rowsAdded": rows_added,
                    "totalRows": total_rows,
                    "bytes": file_bytes,
                    "elapsedSec": elapsed,
                })

            if not is_tick and current_bar is not None:
                write_bar_record(out, fmt, tz_mode, current_bar)
                total_rows += 1

        temp_path.replace(output_path)
        final_bytes = output_path.stat().st_size
        elapsed = round(max(0.1, time.time() - started_at), 1)
        emit({
            "type": "done",
            "totalRows": total_rows,
            "bytes": final_bytes,
            "elapsedSec": elapsed,
            "output": str(output_path),
        })
    except Exception as exc:
        try:
            temp_path = Path(f"{output_path}.part")
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        emit({"type": "error", "message": str(exc)})
        sys.exit(1)


if __name__ == "__main__":
    main()
