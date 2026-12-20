#!/usr/bin/env python3
"""Shared stdlib helpers for market data fetchers: progress events, quality reports, append mode, and optional Parquet."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import sys
from pathlib import Path
from typing import TextIO

WIB_OFFSET = dt.timedelta(hours=7)

TIMEFRAME_STEP_MS: dict[str, int] = {
    "s1": 1_000,
    "m1": 60_000,
    "m5": 300_000,
    "m15": 900_000,
    "m30": 1_800_000,
    "h1": 3_600_000,
    "h4": 14_400_000,
    "d1": 86_400_000,
}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def format_num(val: str | float) -> str:
    s = str(val)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def format_ts_ms(ts_ms: int, tz_mode: str, with_ms: bool = False) -> str:
    if tz_mode == "unix":
        return str(ts_ms)
    utc_dt = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.timezone.utc)
    target = utc_dt + WIB_OFFSET if tz_mode == "wib" else utc_dt
    if with_ms:
        return target.strftime("%Y-%m-%d %H:%M:%S.") + f"{target.microsecond // 1000:03d}"
    return target.strftime("%Y-%m-%d %H:%M:%S")


def parse_ts_to_ms(ts_str: str, tz_mode: str) -> int | None:
    s = ts_str.strip()
    if not s:
        return None
    if tz_mode == "unix":
        try:
            return int(float(s))
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            parsed = dt.datetime.strptime(s, fmt).replace(tzinfo=dt.timezone.utc)
            if tz_mode == "wib":
                parsed -= WIB_OFFSET
            return int(parsed.timestamp() * 1000)
        except ValueError:
            continue
    return None


def has_parquet_support() -> str | None:
    try:
        import pyarrow  # noqa: F401
        import pyarrow.csv  # noqa: F401
        import pyarrow.parquet  # noqa: F401
        return "pyarrow"
    except ImportError:
        pass
    try:
        import polars  # noqa: F401
        return "polars"
    except ImportError:
        pass
    return None


def require_parquet_backend() -> str:
    backend = has_parquet_support()
    if backend is None:
        raise RuntimeError(
            "Parquet format requires 'pyarrow' or 'polars'. Install with: pip install pyarrow"
        )
    return backend


def read_last_timestamp_ms(path: Path, fmt: str, tz_mode: str) -> int | None:
    """Return the last row's timestamp in epoch ms for --append mode, or None if missing/empty."""
    if not path.exists() or path.stat().st_size == 0:
        return None

    if fmt == "parquet":
        backend = require_parquet_backend()
        if backend == "pyarrow":
            import pyarrow.parquet as pq
            table = pq.read_table(path, columns=["timestamp"])
            if table.num_rows == 0:
                return None
            last_val = table.column("timestamp")[-1].as_py()
            return parse_ts_to_ms(str(last_val), tz_mode)
        import polars as pl
        df = pl.read_parquet(path, columns=["timestamp"])
        if df.height == 0:
            return None
        return parse_ts_to_ms(str(df["timestamp"][-1]), tz_mode)

    last_line = ""
    if fmt == "csv.gz":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    last_line = stripped
    else:
        with path.open("rb") as f:
            f.seek(0, 2)
            pos = f.tell()
            chunk_size = 8192
            buf = b""
            while pos > 0:
                read_len = min(chunk_size, pos)
                pos -= read_len
                f.seek(pos)
                buf = f.read(read_len) + buf
                lines = [ln for ln in buf.splitlines() if ln.strip()]
                if len(lines) >= 2 or (pos == 0 and lines):
                    last_line = lines[-1].decode("utf-8", errors="replace").strip()
                    break

    if not last_line:
        return None
    if fmt == "jsonl":
        try:
            obj = json.loads(last_line)
            return parse_ts_to_ms(str(obj.get("timestamp", "")), tz_mode)
        except json.JSONDecodeError:
            return None
    if last_line.lower().startswith("timestamp,"):
        return None
    return parse_ts_to_ms(last_line.split(",", 1)[0], tz_mode)


def open_text_stream(temp_path: Path, fmt: str, append_mode: bool = False) -> TextIO:
    if fmt == "csv.gz":
        mode = "at" if append_mode else "wt"
        return gzip.open(temp_path, mode, encoding="utf-8", compresslevel=6)
    mode = "a" if append_mode else "w"
    return temp_path.open(mode, encoding="utf-8", buffering=1024 * 64)


def convert_csv_to_parquet(csv_path: Path, parquet_out: Path, append_existing: Path | None = None) -> None:
    backend = require_parquet_backend()
    if backend == "pyarrow":
        import pyarrow as pa
        import pyarrow.csv as pv
        import pyarrow.parquet as pq

        new_table = pv.read_csv(csv_path)
        if append_existing is not None and append_existing.exists():
            old_table = pq.read_table(append_existing)
            new_table = pa.concat_tables([old_table, new_table], promote_options="default")
        pq.write_table(new_table, parquet_out)
        return

    import polars as pl

    new_df = pl.read_csv(csv_path)
    if append_existing is not None and append_existing.exists():
        old_df = pl.read_parquet(append_existing)
        new_df = pl.concat([old_df, new_df], how="vertical_relaxed")
    new_df.write_parquet(parquet_out)


class OutputTarget:
    """Manages atomic writes, --append semantics, and optional Parquet conversion."""

    def __init__(self, output_path: Path, fmt: str, tz_mode: str, append: bool = False) -> None:
        self.output_path = output_path
        self.fmt = fmt
        self.tz_mode = tz_mode
        self.append_requested = append
        self.is_parquet = fmt == "parquet"
        self.last_ts_ms: int | None = None
        self.appending = False
        self.temp_path = Path(f"{output_path}.part")
        self.csv_stage_path = Path(f"{output_path}.csv.part") if self.is_parquet else self.temp_path
        self.stream: TextIO | None = None

        if self.is_parquet:
            require_parquet_backend()

        if append and output_path.exists() and output_path.stat().st_size > 0:
            self.last_ts_ms = read_last_timestamp_ms(output_path, fmt, tz_mode)
            if self.last_ts_ms is not None:
                self.appending = True

    def open(self, csv_header: str) -> TextIO:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if self.is_parquet:
            self.stream = self.csv_stage_path.open("w", encoding="utf-8", buffering=1024 * 64)
            self.stream.write(csv_header)
            return self.stream

        if self.appending:
            self.stream = open_text_stream(self.output_path, self.fmt, append_mode=True)
            return self.stream

        self.stream = open_text_stream(self.temp_path, self.fmt, append_mode=False)
        if self.fmt in ("csv", "csv.gz"):
            self.stream.write(csv_header)
        return self.stream

    def current_bytes(self) -> int:
        target = self.csv_stage_path if self.is_parquet else (self.output_path if self.appending else self.temp_path)
        return target.stat().st_size if target.exists() else 0

    def finalize(self) -> int:
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        if self.is_parquet:
            existing = self.output_path if self.appending else None
            convert_csv_to_parquet(self.csv_stage_path, self.temp_path, append_existing=existing)
            if self.csv_stage_path.exists():
                self.csv_stage_path.unlink()
            self.temp_path.replace(self.output_path)
        elif not self.appending:
            self.temp_path.replace(self.output_path)
        return self.output_path.stat().st_size if self.output_path.exists() else 0

    def cleanup_on_error(self) -> None:
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                pass
            self.stream = None
        for p in (self.temp_path, self.csv_stage_path):
            if p.exists() and p != self.output_path:
                try:
                    p.unlink()
                except OSError:
                    pass


class QualityTracker:
    """Streaming O(1)-memory data quality tracker for time-series outputs."""

    def __init__(self, expected_step_ms: int | None = None, gap_tolerance_ms: int = 0) -> None:
        self.expected_step_ms = expected_step_ms
        self.gap_tolerance_ms = gap_tolerance_ms
        self.rows = 0
        self.first_ts_ms: int | None = None
        self.last_ts_ms: int | None = None
        self.duplicates = 0
        self.out_of_order = 0
        self.gaps = 0
        self.zero_volume = 0

    def record(self, ts_ms: int, volume: float | None = None) -> None:
        if self.first_ts_ms is None:
            self.first_ts_ms = ts_ms
        elif self.last_ts_ms is not None:
            delta = ts_ms - self.last_ts_ms
            if delta == 0:
                self.duplicates += 1
            elif delta < 0:
                self.out_of_order += 1
            elif self.expected_step_ms is not None and delta > (self.expected_step_ms + self.gap_tolerance_ms):
                self.gaps += 1

        if volume is not None and volume == 0.0:
            self.zero_volume += 1
        self.last_ts_ms = ts_ms
        self.rows += 1

    def summary(self, tz_mode: str = "utc", with_ms: bool = False) -> dict:
        return {
            "type": "quality",
            "rows": self.rows,
            "firstTimestamp": format_ts_ms(self.first_ts_ms, tz_mode, with_ms) if self.first_ts_ms is not None else None,
            "lastTimestamp": format_ts_ms(self.last_ts_ms, tz_mode, with_ms) if self.last_ts_ms is not None else None,
            "duplicates": self.duplicates,
            "outOfOrder": self.out_of_order,
            "gaps": self.gaps,
            "zeroVolume": self.zero_volume,
            "expectedStepSec": (self.expected_step_ms // 1000) if self.expected_step_ms else None,
        }
