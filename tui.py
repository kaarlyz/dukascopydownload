#!/usr/bin/env python3
"""Interactive TUI downloader for HistData & Dukascopy historical market data."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import curses
except ImportError as exc:  # pragma: no cover - platform guard
    print(
        "This TUI requires 'curses'. On Windows, install it with: pip install windows-curses",
        file=sys.stderr,
    )
    print(
        "Alternatively, use the CLI fetchers directly (scripts/fetch_histdata.py, scripts/fetch_binance.py).",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR / "scripts"))
from common import has_parquet_support  # noqa: E402
import net  # noqa: E402

HISTDATA_CATALOG_PATH = BASE_DIR / "data" / "histdata_instruments.json"
BINANCE_CATALOG_PATH = BASE_DIR / "data" / "binance_instruments.json"
BINANCE_FUTURES_CATALOG_PATH = BASE_DIR / "data" / "binance_futures_instruments.json"
YAHOO_CATALOG_PATH = BASE_DIR / "data" / "yahoo_instruments.json"
DUKASCOPY_CATALOG_PATH = BASE_DIR / "data" / "instruments.json"

FETCH_HISTDATA_SCRIPT = BASE_DIR / "scripts" / "fetch_histdata.py"
FETCH_BINANCE_SCRIPT = BASE_DIR / "scripts" / "fetch_binance.py"
FETCH_BINANCE_FUTURES_SCRIPT = BASE_DIR / "scripts" / "fetch_binance_futures.py"
FETCH_YAHOO_SCRIPT = BASE_DIR / "scripts" / "fetch_yahoo.py"
FETCH_DUKA_SCRIPT = BASE_DIR / "scripts" / "fetch.mjs"

SOURCES = [
    ("histdata", "HistData"),
    ("binance", "Binance Spot"),
    ("binance_futures", "Binance Futures"),
    ("yahoo", "Yahoo Finance"),
    ("dukascopy", "Dukascopy"),
]

CATEGORIES = [
    ("All", "All"),
    ("Forex", "Forex"),
    ("Metals/Cmdty", "Metals"),
    ("Indices", "Indices"),
    ("Crypto", "Crypto"),
    ("Stocks/ETFs", "Stocks"),
    ("Bonds/Funds", "Bonds"),
]

HISTDATA_TIMEFRAMES = ["tick", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"]
BINANCE_TIMEFRAMES = ["tick", "s1", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"]
BINANCE_FUTURES_TIMEFRAMES = ["m1", "m5", "m15", "m30", "h1", "h4", "d1", "funding", "metrics"]
YAHOO_TIMEFRAMES = ["m1", "m5", "m15", "m30", "h1", "d1", "mn1"]
DUKASCOPY_TIMEFRAMES = ["tick", "s1", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"]
PRICE_TYPES = ["bid", "ask", "both"]
PRESETS = ["Max", "Last 5Y", "Last 1Y", "Last 30D", "YTD", "Custom"]
TIMEZONES = [("utc", "UTC"), ("wib", "WIB (UTC+7)"), ("unix", "Unix ms")]
FORMATS = ["csv", "csv.gz", "jsonl", "parquet"]
WRITE_MODES = ["overwrite", "append"]
DOH_MODES = ["auto", "on", "off"]


def format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def format_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def parse_iso_date(iso_str: str | None) -> str:
    if not iso_str:
        return "2010-01-01"
    return iso_str[:10]


def filter_instruments(
    items: list[dict[str, Any]],
    cat_key: str,
    query: str,
) -> list[dict[str, Any]]:
    q = query.strip().lower()
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in items:
        if cat_key != "All" and item["category"] != cat_key:
            continue
        if not q:
            scored.append((0, item))
            continue

        iid = item["id"].lower()
        name = item["name"].lower()
        desc = item["description"].lower()
        aliases = item.get("aliases", "").lower()
        category = item["category"].lower()

        if iid == q:
            score = 0
        elif q in aliases.split():
            score = 1
        elif iid.startswith(q) or name.startswith(q):
            score = 2
        elif q in aliases:
            score = 3
        elif q in iid or q in name:
            score = 4
        elif q in desc:
            score = 5
        elif q in category:
            score = 6
        else:
            continue
        scored.append((score, item))

    if q:
        scored.sort(key=lambda pair: (pair[0], pair[1]["id"]))
    return [pair[1] for pair in scored]


@dataclass
class DownloadConfig:
    source_idx: int = 0  # 0=histdata, 1=binance, 2=binance_futures, 3=yahoo, 4=dukascopy
    timeframe: str = "m1"
    price_type: str = "bid"
    preset: str = "Last 1Y"
    date_from: str = ""
    date_to: str = ""
    tz_idx: int = 1  # WIB default
    format_idx: int = 0  # csv
    write_mode_idx: int = 0  # overwrite | append
    doh_idx: int = field(default_factory=lambda: DOH_MODES.index(net.get_doh_mode()))
    output_dir: str = field(default_factory=lambda: str(Path.home() / "Downloads" / "market_data"))

    @property
    def source_id(self) -> str:
        return SOURCES[self.source_idx][0]

    @property
    def append_mode(self) -> bool:
        return WRITE_MODES[self.write_mode_idx] == "append"

    def allowed_timeframes(self) -> list[str]:
        return {
            "histdata": HISTDATA_TIMEFRAMES,
            "binance": BINANCE_TIMEFRAMES,
            "binance_futures": BINANCE_FUTURES_TIMEFRAMES,
            "yahoo": YAHOO_TIMEFRAMES,
            "dukascopy": DUKASCOPY_TIMEFRAMES,
        }[self.source_id]

    def apply_preset(self, instrument: dict[str, Any]) -> None:
        today = dt.datetime.now(dt.timezone.utc).date()
        self.date_to = today.isoformat()
        earliest_iso = instrument.get("startDates", {}).get(self.timeframe)
        earliest_str = parse_iso_date(earliest_iso)
        earliest = dt.date.fromisoformat(earliest_str)

        if self.preset == "Max":
            target = earliest
        elif self.preset == "Last 5Y":
            target = today - dt.timedelta(days=365 * 5)
        elif self.preset == "Last 1Y":
            target = today - dt.timedelta(days=365)
        elif self.preset == "Last 30D":
            target = today - dt.timedelta(days=30)
        elif self.preset == "YTD":
            target = dt.date(today.year, 1, 1)
        else:
            return

        if target < earliest:
            target = earliest
        self.date_from = target.isoformat()

    def build_output_path(self, instrument_id: str) -> Path:
        if self.timeframe in ("tick", "funding", "metrics"):
            effective_price = self.timeframe
        elif self.source_id == "histdata":
            effective_price = "bid"
        elif self.source_id in ("binance", "binance_futures", "yahoo"):
            effective_price = "trade"
        else:
            effective_price = self.price_type
        tz_code = TIMEZONES[self.tz_idx][0]
        fmt = FORMATS[self.format_idx]
        safe_id = instrument_id.replace("^", "").replace("=", "-")
        filename = (
            f"{safe_id}_{self.source_id}_{self.timeframe}_{effective_price}_"
            f"{tz_code}_{self.date_from}_{self.date_to}.{fmt}"
        )
        return Path(self.output_dir).expanduser() / filename


class DownloadJob:
    """Manages the downloader subprocess and streams JSON progress events."""

    def __init__(self, cmd: list[str], output_path: Path, env: dict[str, str] | None = None) -> None:
        self.cmd = cmd
        self.output_path = output_path
        self.env = env
        self.lock = threading.Lock()
        self.status = "starting"  # starting | running | done | error | cancelled
        self.chunk = 0
        self.total_chunks = 0
        self.chunk_from = ""
        self.chunk_to = ""
        self.total_rows = 0
        self.bytes = 0
        self.elapsed_sec = 0.0
        self.error_msg = ""
        self.quality: dict[str, Any] | None = None
        self.logs: list[str] = []
        self.proc: subprocess.Popen[str] | None = None
        self._cancel_requested = False

    def start(self) -> None:
        thread = threading.Thread(target=self._run, daemon=True)
        thread.start()

    def cancel(self) -> None:
        with self.lock:
            self._cancel_requested = True
            proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()

    def _append_log(self, line: str) -> None:
        self.logs.append(line)
        if len(self.logs) > 12:
            self.logs = self.logs[-12:]

    def _run(self) -> None:
        try:
            proc = subprocess.Popen(
                self.cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=self.env,
            )
            with self.lock:
                self.proc = proc
                self.status = "running"

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    with self.lock:
                        self._append_log(line)
                    continue

                ev_type = ev.get("type")
                with self.lock:
                    if ev_type == "start":
                        self.total_chunks = int(ev.get("totalChunks", 0))
                        self._append_log(
                            f"Started {ev.get('instrument')} ({ev.get('timeframe')}) - {self.total_chunks} chunks"
                        )
                    elif ev_type == "progress":
                        self.chunk = int(ev.get("chunk", 0))
                        self.total_chunks = int(ev.get("totalChunks", self.total_chunks))
                        self.chunk_from = ev.get("chunkFrom", "")
                        self.chunk_to = ev.get("chunkTo", "")
                        self.total_rows = int(ev.get("totalRows", 0))
                        self.bytes = int(ev.get("bytes", 0))
                        self.elapsed_sec = float(ev.get("elapsedSec", 0.0))
                        self._append_log(
                            f"[{self.chunk}/{self.total_chunks}] {self.chunk_from}..{self.chunk_to} (+{ev.get('rowsAdded', 0):,} rows)"
                        )
                    elif ev_type == "warning":
                        self._append_log(f"WARN: {ev.get('message', '')}")
                    elif ev_type == "quality":
                        self.quality = ev
                        self._append_log(
                            f"Quality: {ev.get('rows', 0):,} rows | gaps={ev.get('gaps', 0)} dup={ev.get('duplicates', 0)} zeroVol={ev.get('zeroVolume', 0)}"
                        )
                    elif ev_type == "done":
                        self.total_rows = int(ev.get("totalRows", self.total_rows))
                        self.bytes = int(ev.get("bytes", self.bytes))
                        self.elapsed_sec = float(ev.get("elapsedSec", self.elapsed_sec))
                        self.status = "done"
                        self._append_log(f"Completed! {self.total_rows:,} rows saved.")
                    elif ev_type == "error":
                        self.error_msg = ev.get("message", "Unknown error")
                        self.status = "cancelled" if self._cancel_requested else "error"
                        self._append_log(f"Error: {self.error_msg}")

            stderr_text = proc.stderr.read().strip() if proc.stderr else ""
            rc = proc.wait()
            with self.lock:
                if self.status not in ("done", "error", "cancelled"):
                    if self._cancel_requested:
                        self.status = "cancelled"
                    elif rc == 0:
                        self.status = "done"
                    else:
                        self.status = "error"
                        self.error_msg = stderr_text or f"Exited with code {rc}"
                        self._append_log(self.error_msg)
        except Exception as exc:
            with self.lock:
                self.status = "error"
                self.error_msg = str(exc)
                self._append_log(f"Exception: {exc}")


class MarketTUI:
    def __init__(self, stdscr: curses.window, catalogs: dict[str, list[dict[str, Any]]]) -> None:
        self.stdscr = stdscr
        self.catalogs = catalogs
        self.config = DownloadConfig()
        self.all_instruments = self.catalogs[self.config.source_id]
        self.filtered: list[dict[str, Any]] = []

        self.cat_idx = 0
        self.search_query = ""
        self.search_mode = False
        self.focus_pane = "left"  # left | right

        self.list_cursor = 0
        self.list_scroll = 0
        self.right_cursor = 0
        self.status_msg = "Press '/' search, 's' source, 'h' health, 'd' download"

        self._init_colors()
        self._apply_filter(select_id="xauusd")
        if self.filtered:
            self.config.apply_preset(self.current_instrument())

        self.job: DownloadJob | None = None
        self.doctor_open = False
        self.doctor_loading = False
        self.doctor_report: dict[str, Any] | None = None
        self.doctor_lock = threading.Lock()

    def _init_colors(self) -> None:
        curses.curs_set(0)
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_CYAN, -1)
        curses.init_pair(2, curses.COLOR_GREEN, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        curses.init_pair(4, curses.COLOR_WHITE, -1)
        curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_CYAN)
        curses.init_pair(6, curses.COLOR_RED, -1)
        curses.init_pair(7, curses.COLOR_BLACK, curses.COLOR_GREEN)

    def current_instrument(self) -> dict[str, Any]:
        if not self.filtered:
            return {
                "id": "-",
                "name": "No match",
                "description": "Try another search query",
                "category": "-",
                "startDates": {},
            }
        idx = max(0, min(self.list_cursor, len(self.filtered) - 1))
        return self.filtered[idx]

    def _source_label(self, idx: int | None = None) -> str:
        src_idx = self.config.source_idx if idx is None else idx
        src_id, name = SOURCES[src_idx]
        count = len(self.catalogs.get(src_id, []))
        return f"{name} ({count:,} pairs)"

    def _switch_source(self, direction: int) -> None:
        prev_id = self.current_instrument()["id"]
        self.config.source_idx = (self.config.source_idx + direction) % len(SOURCES)
        self.all_instruments = self.catalogs[self.config.source_id]
        if self.config.timeframe not in self.config.allowed_timeframes():
            self.config.timeframe = "m1"
        self._apply_filter(select_id=prev_id)
        if not self.filtered and self.cat_idx != 0:
            if filter_instruments(self.all_instruments, "All", self.search_query):
                self.cat_idx = 0
                self._apply_filter(select_id=prev_id)
        if self.filtered and self.config.preset != "Custom":
            self.config.apply_preset(self.current_instrument())
        self.status_msg = f"Source: {self._source_label()}"

    def _find_other_source_matches(self) -> list[tuple[str, int, str, list[str]]]:
        cat_key = CATEGORIES[self.cat_idx][0]
        matches: list[tuple[str, int, str, list[str]]] = []
        for idx, (src_id, _) in enumerate(SOURCES):
            if idx == self.config.source_idx:
                continue
            items = self.catalogs.get(src_id, [])
            found = filter_instruments(items, cat_key, self.search_query)
            scope_note = ""
            if not found and cat_key != "All" and self.search_query.strip():
                found = filter_instruments(items, "All", self.search_query)
                scope_note = " (in All)"
            if found:
                matches.append((self._source_label(idx), len(found), scope_note, [x["id"] for x in found[:4]]))
        return matches

    def _update_empty_status(self) -> None:
        other = self._find_other_source_matches()
        if other:
            label, count, scope_note, _ = other[0]
            self.status_msg = (
                f"0 in {SOURCES[self.config.source_idx][0]}; {count} in {label}{scope_note} - press 's'"
            )
        else:
            self.status_msg = "No matching instruments in any source."

    def _apply_filter(self, select_id: str | None = None) -> None:
        cat_key = CATEGORIES[self.cat_idx][0]
        self.filtered = filter_instruments(self.all_instruments, cat_key, self.search_query)

        if select_id:
            for idx, item in enumerate(self.filtered):
                if item["id"] == select_id:
                    self.list_cursor = idx
                    break
            else:
                self.list_cursor = 0
        else:
            self.list_cursor = 0
        self.list_scroll = 0

    def _safe_add(self, y: int, x: int, text: str, attr: int = 0) -> None:
        h, w = self.stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        max_len = w - x - (1 if y == h - 1 else 0)
        if max_len <= 0:
            return
        try:
            self.stdscr.addnstr(y, x, text, max_len, attr)
        except curses.error:
            pass

    def _draw_box(self, y: int, x: int, h: int, w: int, title: str, active: bool) -> None:
        if h < 3 or w < 4:
            return
        color = curses.color_pair(1) | curses.A_BOLD if active else curses.color_pair(4) | curses.A_DIM
        horiz = "-" * (w - 2)
        self._safe_add(y, x, "+" + horiz + "+", color)
        for row in range(y + 1, y + h - 1):
            self._safe_add(row, x, "|", color)
            self._safe_add(row, x + w - 1, "|", color)
        self._safe_add(y + h - 1, x, "+" + horiz + "+", color)
        if title and w > 6:
            t = f" {title} "
            self._safe_add(y, x + 2, t[: w - 4], color)

    def _prompt_text(self, label: str, initial: str) -> str | None:
        h, w = self.stdscr.getmaxyx()
        buf = list(initial)
        curses.curs_set(1)
        self.stdscr.nodelay(False)
        try:
            while True:
                self._safe_add(h - 1, 0, " " * (w - 1), curses.color_pair(5))
                prompt = f"{label}: " + "".join(buf)
                self._safe_add(h - 1, 1, prompt, curses.color_pair(5) | curses.A_BOLD)
                cursor_x = min(w - 2, 1 + len(label) + 2 + len(buf))
                try:
                    self.stdscr.move(h - 1, cursor_x)
                except curses.error:
                    pass
                self.stdscr.refresh()
                ch = self.stdscr.getch()
                if ch in (10, 13):
                    return "".join(buf).strip()
                if ch == 27:
                    return None
                if ch in (curses.KEY_BACKSPACE, 127, 8):
                    if buf:
                        buf.pop()
                elif ch == 21:
                    buf.clear()
                elif 32 <= ch <= 126:
                    buf.append(chr(ch))
        finally:
            curses.curs_set(0)

    def _draw_header(self, w: int) -> None:
        try:
            free_str = format_bytes(shutil.disk_usage(Path.home()).free)
        except OSError:
            free_str = "N/A"
        src_label = self._source_label()
        header = f" MARKET DATA DOWNLOADER | Source: {src_label} | Free Disk: {free_str} "
        self._safe_add(0, 0, header.ljust(w), curses.color_pair(5) | curses.A_BOLD)

        cat_counts: dict[str, int] = {}
        for item in self.all_instruments:
            c = item["category"]
            cat_counts[c] = cat_counts.get(c, 0) + 1

        tab_x = 0 if w < 74 else 1
        gap = 0 if w < 74 else 1
        for idx, (cat_key, label) in enumerate(CATEGORIES):
            tag = f"[{idx + 1}:{label}]"
            has_items = cat_key == "All" or cat_counts.get(cat_key, 0) > 0
            if idx == self.cat_idx:
                attr = curses.color_pair(3) | curses.A_BOLD | curses.A_REVERSE
            elif has_items:
                attr = curses.color_pair(4)
            else:
                attr = curses.color_pair(4) | curses.A_DIM
            self._safe_add(1, tab_x, tag, attr)
            tab_x += len(tag) + gap

    def _draw_left_pane(self, y: int, x: int, h: int, w: int) -> None:
        active = self.focus_pane == "left"
        title = f"Instruments ({len(self.filtered):,})"
        self._draw_box(y, x, h, w, title, active)

        search_label = "Search (/): "
        search_attr = curses.color_pair(3) | curses.A_BOLD if self.search_mode else curses.color_pair(1)
        self._safe_add(y + 1, x + 2, search_label, search_attr)
        q_display = self.search_query + ("_" if self.search_mode else "")
        box_w = max(8, w - len(search_label) - 4)
        self._safe_add(
            y + 1,
            x + 2 + len(search_label),
            q_display[:box_w].ljust(box_w),
            curses.color_pair(3) | curses.A_UNDERLINE if self.search_mode else curses.color_pair(4),
        )
        self._safe_add(y + 2, x + 1, "-" * (w - 2), curses.color_pair(4) | curses.A_DIM)

        list_top = y + 3
        list_h = max(1, h - 4)

        if self.list_cursor < self.list_scroll:
            self.list_scroll = self.list_cursor
        elif self.list_cursor >= self.list_scroll + list_h:
            self.list_scroll = self.list_cursor - list_h + 1

        if not self.filtered:
            inner_w = max(4, w - 5)
            src_label = self._source_label()
            self._safe_add(
                list_top + 1,
                x + 3,
                f"No matches in {src_label}."[:inner_w],
                curses.color_pair(3),
            )
            other = self._find_other_source_matches()
            row = list_top + 3
            for other_label, count, scope_note, samples in other:
                if row >= list_top + list_h - 1:
                    break
                self._safe_add(
                    row,
                    x + 3,
                    f"{count} in {other_label}{scope_note}"[:inner_w],
                    curses.color_pair(1) | curses.A_BOLD,
                )
                row += 1
                if row < list_top + list_h - 1:
                    suffix = ", ..." if count > len(samples) else ""
                    self._safe_add(
                        row,
                        x + 3,
                        ("  " + ", ".join(samples) + suffix)[:inner_w],
                        curses.color_pair(4),
                    )
                    row += 1
            if other and row < list_top + list_h:
                self._safe_add(
                    row,
                    x + 3,
                    "Press 's' to cycle sources."[:inner_w],
                    curses.color_pair(2) | curses.A_BOLD,
                )
            return

        for row_idx in range(list_h):
            item_idx = self.list_scroll + row_idx
            if item_idx >= len(self.filtered):
                break
            item = self.filtered[item_idx]
            selected = item_idx == self.list_cursor
            id_col = item["id"][:15].ljust(15)
            name_col = item["name"][:18].ljust(18)
            desc_w = max(4, w - 4 - 16 - 19)
            desc_col = item["description"][:desc_w]
            line = f" {id_col} {name_col} {desc_col}"
            line = line[: w - 2].ljust(w - 2)
            attr = curses.color_pair(5) | curses.A_BOLD if selected else curses.color_pair(4)
            self._safe_add(list_top + row_idx, x + 1, line, attr)

    def _config_rows(self, inst: dict[str, Any]) -> list[tuple[str, str, str]]:
        if self.config.timeframe == "tick":
            price_disp = "trade (aggTrades)" if self.config.source_id == "binance" else "bid+ask (tick)"
        elif self.config.timeframe in ("funding", "metrics"):
            price_disp = self.config.timeframe
        elif self.config.source_id == "histdata":
            price_disp = "bid (histdata)"
        elif self.config.source_id in ("binance", "binance_futures", "yahoo"):
            price_disp = f"trade ({self.config.source_id})"
        elif self.config.price_type == "both":
            price_disp = "both (bid+ask)"
        else:
            price_disp = self.config.price_type

        return [
            ("source", "Data Source", f"< {self._source_label()} >"),
            ("timeframe", "Timeframe", f"< {self.config.timeframe} >"),
            ("price_type", "Price Side", f"< {price_disp} >"),
            ("preset", "Date Preset", f"< {self.config.preset} >"),
            ("date_from", "From (UTC)", f"{self.config.date_from}  [Enter edit]"),
            ("date_to", "To (UTC)", f"{self.config.date_to}  [Enter edit]"),
            ("tz", "Output TZ", f"< {TIMEZONES[self.config.tz_idx][1]} >"),
            ("format", "File Format", f"< {FORMATS[self.config.format_idx]} >"),
            ("write_mode", "Write Mode", f"< {WRITE_MODES[self.config.write_mode_idx]} >"),
            ("doh", "CF DoH Mode", f"< {DOH_MODES[self.config.doh_idx]} >"),
            ("output_dir", "Output Dir", f"{self.config.output_dir}"),
            ("start", "Action", "[ START DOWNLOAD ]"),
        ]

    def _draw_right_pane(self, y: int, x: int, h: int, w: int) -> None:
        active = self.focus_pane == "right"
        inst = self.current_instrument()
        self._draw_box(y, x, h, w, "Configuration & Details", active)

        self._safe_add(y + 1, x + 2, f"{inst['name']}  ({inst['id']})", curses.color_pair(1) | curses.A_BOLD)
        self._safe_add(y + 2, x + 2, f"{inst['description']} [{inst['category']}]"[: w - 4], curses.color_pair(4))

        sd = inst.get("startDates", {})
        if self.config.source_id == "binance_futures":
            avail_line = (
                f"Earliest: m1={parse_iso_date(sd.get('m1'))} | "
                f"funding={parse_iso_date(sd.get('funding'))} | "
                f"metrics={parse_iso_date(sd.get('metrics'))}"
            )
        elif self.config.source_id == "yahoo":
            avail_line = (
                f"Earliest: m1={parse_iso_date(sd.get('m1'))} | "
                f"h1={parse_iso_date(sd.get('h1'))} | "
                f"d1={parse_iso_date(sd.get('d1'))}"
            )
        else:
            fine_key = "s1" if self.config.source_id == "binance" else "tick"
            avail_line = (
                f"Earliest: {fine_key}={parse_iso_date(sd.get(fine_key))} | "
                f"m1={parse_iso_date(sd.get('m1'))} | "
                f"d1={parse_iso_date(sd.get('d1'))}"
            )
        self._safe_add(y + 3, x + 2, avail_line[: w - 4], curses.color_pair(3))
        self._safe_add(y + 4, x + 1, "-" * (w - 2), curses.color_pair(4) | curses.A_DIM)

        rows = self._config_rows(inst)
        for idx, (key, label, value) in enumerate(rows):
            ry = y + 5 + idx
            if ry >= y + h - 3:
                break
            is_sel = active and idx == self.right_cursor
            if key == "start":
                btn = "  >>> [ START DOWNLOAD ] (or press 'd') <<<  "
                attr = (
                    curses.color_pair(7) | curses.A_BOLD
                    if is_sel
                    else curses.color_pair(2) | curses.A_BOLD
                )
                self._safe_add(ry + 1, x + 2, btn[: w - 4], attr)
            else:
                lbl = f"{label:<13}: "
                self._safe_add(ry, x + 2, lbl, curses.color_pair(4) | curses.A_DIM)
                val_w = max(5, w - 4 - len(lbl))
                attr = curses.color_pair(5) | curses.A_BOLD if is_sel else curses.color_pair(4)
                self._safe_add(ry, x + 2 + len(lbl), value[:val_w].ljust(val_w), attr)

        if h > 18:
            out_preview = str(self.config.build_output_path(inst["id"]))
            self._safe_add(y + h - 3, x + 2, "Output File:", curses.color_pair(4) | curses.A_DIM)
            self._safe_add(y + h - 2, x + 2, out_preview[: w - 4], curses.color_pair(1))

    def _draw_download_modal(self, h: int, w: int) -> None:
        assert self.job is not None
        mw = min(w - 4, 86)
        mh = min(h - 4, 22)
        my = max(1, (h - mh) // 2)
        mx = max(2, (w - mw) // 2)

        for r in range(my, my + mh):
            self._safe_add(r, mx, " " * mw, curses.color_pair(4))

        with self.job.lock:
            status = self.job.status
            chunk = self.job.chunk
            total_chunks = max(1, self.job.total_chunks)
            c_from = self.job.chunk_from
            c_to = self.job.chunk_to
            total_rows = self.job.total_rows
            nbytes = self.job.bytes
            elapsed = self.job.elapsed_sec
            err_msg = self.job.error_msg
            quality = self.job.quality
            logs = list(self.job.logs)

        title = f"Download Status: {status.upper()}"
        self._draw_box(my, mx, mh, mw, title, True)

        pct = (chunk / total_chunks) * 100.0 if self.job.total_chunks > 0 else 0.0
        if status == "done":
            pct = 100.0
        bar_w = max(10, mw - 24)
        filled = int((pct / 100.0) * bar_w)
        bar = "#" * filled + "-" * (bar_w - filled)

        self._safe_add(my + 2, mx + 2, f"File: {str(self.job.output_path)[: mw - 10]}", curses.color_pair(1))
        self._safe_add(
            my + 4,
            mx + 2,
            f"[{bar}] {pct:5.1f}% ({chunk}/{self.job.total_chunks})",
            curses.color_pair(2) | curses.A_BOLD,
        )

        eta_str = "-"
        if 0 < chunk < total_chunks and elapsed > 0:
            est_total = elapsed * (total_chunks / chunk)
            eta_str = format_duration(est_total - elapsed)

        self._safe_add(
            my + 6,
            mx + 2,
            f"Chunk: {c_from or '...'} -> {c_to or '...'}  |  Rows: {total_rows:,}  |  Size: {format_bytes(nbytes)}",
            curses.color_pair(4),
        )
        self._safe_add(
            my + 7,
            mx + 2,
            f"Elapsed: {format_duration(elapsed)}  |  ETA: {eta_str}",
            curses.color_pair(3),
        )

        if err_msg:
            self._safe_add(my + 9, mx + 2, f"Error: {err_msg[: mw - 11]}", curses.color_pair(6) | curses.A_BOLD)
        elif quality:
            q_line = (
                f"Quality: {quality.get('rows', 0):,} rows | gaps={quality.get('gaps', 0)} "
                f"| dup={quality.get('duplicates', 0)} | zeroVol={quality.get('zeroVolume', 0)}"
            )
            self._safe_add(my + 9, mx + 2, q_line[: mw - 4], curses.color_pair(2) | curses.A_BOLD)

        log_top = my + 10
        max_logs = max(1, mh - 13)
        for i, line in enumerate(logs[-max_logs:]):
            self._safe_add(log_top + i, mx + 2, line[: mw - 4], curses.color_pair(4) | curses.A_DIM)

        footer = " Press 'c' or Esc to CANCEL download " if status in ("starting", "running") else " Press Enter or Esc to return "
        self._safe_add(my + mh - 2, mx + 2, footer, curses.color_pair(5) | curses.A_BOLD)

    def _start_doctor(self) -> None:
        self.doctor_open = True
        with self.doctor_lock:
            self.doctor_loading = True
            self.doctor_report = None

        def worker() -> None:
            try:
                import download as dl_cli
                report = dl_cli.run_doctor(timeout=6)
            except Exception as exc:
                report = {"error": str(exc), "sources": []}
            with self.doctor_lock:
                self.doctor_report = report
                self.doctor_loading = False

        threading.Thread(target=worker, daemon=True).start()

    def _draw_doctor_modal(self, h: int, w: int) -> None:
        mw = min(w - 4, 80)
        mh = min(h - 4, 18)
        my = max(1, (h - mh) // 2)
        mx = max(2, (w - mw) // 2)

        for r in range(my, my + mh):
            self._safe_add(r, mx, " " * mw, curses.color_pair(4))
        self._draw_box(my, mx, mh, mw, "Source Health Check (--doctor)", True)

        with self.doctor_lock:
            loading = self.doctor_loading
            report = self.doctor_report

        if loading or report is None:
            self._safe_add(my + 2, mx + 2, "Checking live connectivity to all 5 sources...", curses.color_pair(3))
        elif "error" in report:
            self._safe_add(my + 2, mx + 2, f"Error: {report['error']}"[: mw - 4], curses.color_pair(6))
        else:
            venv_tag = "venv" if report.get("venv") else "sys"
            env_line = (
                f"Py {report['python']}({venv_tag}) | pq={report['parquet'] or 'no'} | "
                f"node={'ok' if report['node'] else 'no'} | duka={'ok' if report['dukascopyNodeInstalled'] else 'no'}"
            )
            self._safe_add(my + 2, mx + 2, env_line[: mw - 4], curses.color_pair(1))
            row = my + 4
            doh = report.get("doh")
            if doh:
                doh_st = "ok" if doh.get("ok") else doh.get("mode", "off")
                proxy_st = "set" if report.get("proxy") else "none"
                warp_st = "ok" if report.get("warpCli") else "no"
                net_line = f"CF DoH: {doh.get('mode', '?')}({doh_st}) | proxy={proxy_st} | warp={warp_st}"
                self._safe_add(my + 3, mx + 2, net_line[: mw - 4], curses.color_pair(3))
                row = my + 5
            for src in report.get("sources", []):
                if row >= my + mh - 3:
                    break
                st = "OK  " if src["ok"] else "FAIL"
                color = curses.color_pair(2) if src["ok"] else curses.color_pair(6)
                line = f"{src['source']:<16} {st} {src['latencyMs']:>4}ms  {src['detail']}"
                self._safe_add(row, mx + 2, line[: mw - 4], color)
                row += 1

        self._safe_add(my + mh - 2, mx + 2, " Press Enter, Esc, or 'q' to close ", curses.color_pair(5) | curses.A_BOLD)

    def _start_download(self) -> None:
        inst = self.current_instrument()
        if inst["id"] == "-":
            self.status_msg = "No instrument selected."
            return
        try:
            d_from = dt.date.fromisoformat(self.config.date_from)
            d_to = dt.date.fromisoformat(self.config.date_to)
            if d_from > d_to:
                self.status_msg = "Invalid range: From date must be <= To date."
                return
        except ValueError:
            self.status_msg = "Invalid date format. Use YYYY-MM-DD."
            return

        fmt = FORMATS[self.config.format_idx]
        if fmt == "parquet":
            if self.config.source_id == "dukascopy":
                self.status_msg = "Dukascopy supports csv/csv.gz/jsonl (parquet works on Python sources)."
                return
            if has_parquet_support() is None:
                self.status_msg = "Parquet needs 'pyarrow' or 'polars' (pip install pyarrow)."
                return

        output_path = self.config.build_output_path(inst["id"])
        common_args = [
            "--timeframe",
            self.config.timeframe,
            "--from",
            self.config.date_from,
            "--to",
            self.config.date_to,
            "--timezone",
            TIMEZONES[self.config.tz_idx][0],
            "--format",
            fmt,
            "--output",
            str(output_path),
        ]
        if self.config.append_mode:
            common_args.append("--append")

        if self.config.source_id == "histdata":
            cmd = [sys.executable, str(FETCH_HISTDATA_SCRIPT), "--instrument", inst.get("histdataSymbol", inst["id"]), *common_args]
        elif self.config.source_id == "binance":
            cmd = [sys.executable, str(FETCH_BINANCE_SCRIPT), "--instrument", inst.get("binanceSymbol", inst["id"]), *common_args]
        elif self.config.source_id == "binance_futures":
            cmd = [sys.executable, str(FETCH_BINANCE_FUTURES_SCRIPT), "--instrument", inst.get("binanceSymbol", inst["id"]), *common_args]
        elif self.config.source_id == "yahoo":
            cmd = [sys.executable, str(FETCH_YAHOO_SCRIPT), "--instrument", inst.get("yahooSymbol", inst["id"]), *common_args]
        else:
            if not shutil.which("node"):
                self.status_msg = "Node.js not found. Install Node.js 18+ for Dukascopy (or press 's')."
                return
            if not (BASE_DIR / "node_modules" / "dukascopy-node").exists():
                self.status_msg = "Run 'npm install' for Dukascopy (or press 's' for Python sources)."
                return
            cmd = [
                "node",
                str(FETCH_DUKA_SCRIPT),
                "--instrument",
                inst["id"],
                "--price-type",
                self.config.price_type,
                *common_args,
            ]
        child_env = net.build_subprocess_env(doh_mode=DOH_MODES[self.config.doh_idx])
        self.job = DownloadJob(cmd, output_path, env=child_env)
        self.job.start()

    def _cycle_option(self, direction: int) -> None:
        inst = self.current_instrument()
        rows = self._config_rows(inst)
        key = rows[self.right_cursor][0]

        if key == "source":
            self._switch_source(direction)
        elif key == "timeframe":
            tfs = self.config.allowed_timeframes()
            idx = (tfs.index(self.config.timeframe) + direction) % len(tfs)
            self.config.timeframe = tfs[idx]
            if self.config.preset != "Custom":
                self.config.apply_preset(inst)
        elif key == "price_type":
            if self.config.source_id == "dukascopy" and self.config.timeframe != "tick":
                idx = (PRICE_TYPES.index(self.config.price_type) + direction) % len(PRICE_TYPES)
                self.config.price_type = PRICE_TYPES[idx]
        elif key == "preset":
            idx = (PRESETS.index(self.config.preset) + direction) % len(PRESETS)
            self.config.preset = PRESETS[idx]
            if self.config.preset != "Custom":
                self.config.apply_preset(inst)
        elif key == "tz":
            self.config.tz_idx = (self.config.tz_idx + direction) % len(TIMEZONES)
        elif key == "format":
            self.config.format_idx = (self.config.format_idx + direction) % len(FORMATS)
        elif key == "write_mode":
            self.config.write_mode_idx = (self.config.write_mode_idx + direction) % len(WRITE_MODES)
        elif key == "doh":
            self.config.doh_idx = (self.config.doh_idx + direction) % len(DOH_MODES)
            os.environ["DUKA_DOH"] = DOH_MODES[self.config.doh_idx]

    def _activate_right_row(self) -> None:
        inst = self.current_instrument()
        rows = self._config_rows(inst)
        key = rows[self.right_cursor][0]

        if key in ("source", "timeframe", "price_type", "preset", "tz", "format", "write_mode", "doh"):
            self._cycle_option(1)
        elif key == "date_from":
            val = self._prompt_text("From Date (YYYY-MM-DD)", self.config.date_from)
            if val:
                try:
                    dt.date.fromisoformat(val)
                    self.config.date_from = val
                    self.config.preset = "Custom"
                except ValueError:
                    self.status_msg = "Invalid date. Expected YYYY-MM-DD."
        elif key == "date_to":
            val = self._prompt_text("To Date (YYYY-MM-DD)", self.config.date_to)
            if val:
                try:
                    dt.date.fromisoformat(val)
                    self.config.date_to = val
                    self.config.preset = "Custom"
                except ValueError:
                    self.status_msg = "Invalid date. Expected YYYY-MM-DD."
        elif key == "output_dir":
            val = self._prompt_text("Output Directory", self.config.output_dir)
            if val:
                self.config.output_dir = val
        elif key == "start":
            self._start_download()

    def _on_instrument_changed(self) -> None:
        if self.config.preset != "Custom":
            self.config.apply_preset(self.current_instrument())

    def _handle_download_key(self, ch: int) -> None:
        assert self.job is not None
        with self.job.lock:
            status = self.job.status
        if status in ("starting", "running"):
            if ch in (ord("c"), ord("C"), 27):
                self.job.cancel()
        else:
            if ch in (10, 13, 27, ord("q"), ord(" ")):
                self.job = None

    def _handle_search_key(self, ch: int) -> None:
        if ch in (10, 13, 27):
            self.search_mode = False
            if self.filtered:
                self.status_msg = "Search applied. Up/Down to pick, Enter/Tab to configure."
            else:
                self._update_empty_status()
        elif ch == curses.KEY_DOWN:
            self.search_mode = False
            if self.filtered:
                self.list_cursor = min(len(self.filtered) - 1, self.list_cursor + 1)
                self._on_instrument_changed()
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            if self.search_query:
                self.search_query = self.search_query[:-1]
                self._apply_filter()
                self._on_instrument_changed()
                if self.filtered:
                    self.status_msg = "Typing search... (Enter/Esc done, Ctrl+U clear)"
                else:
                    self._update_empty_status()
        elif ch == 21:
            self.search_query = ""
            self._apply_filter()
            self._on_instrument_changed()
            if self.filtered:
                self.status_msg = "Typing search... (Enter/Esc done, Ctrl+U clear)"
            else:
                self._update_empty_status()
        elif 32 <= ch <= 126:
            self.search_query += chr(ch)
            self._apply_filter()
            self._on_instrument_changed()
            if self.filtered:
                self.status_msg = "Typing search... (Enter/Esc done, Ctrl+U clear)"
            else:
                self._update_empty_status()

    def run(self) -> None:
        while True:
            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()

            if h < 19 or w < 72:
                self._safe_add(1, 2, f"Terminal too small ({w}x{h}). Resize to at least 72x19.", curses.color_pair(3))
                self.stdscr.refresh()
                self.stdscr.nodelay(False)
                ch = self.stdscr.getch()
                if ch in (ord("q"), 3):
                    break
                continue

            self._draw_header(w)
            body_y = 2
            body_h = h - 3
            left_w = max(36, int(w * 0.50))
            right_w = w - left_w

            self._draw_left_pane(body_y, 0, body_h, left_w)
            self._draw_right_pane(body_y, left_w, body_h, right_w)

            footer = f" {self.status_msg} | [/] Search  [s] Source  [h] Health  [1-7] Cat  [d] Download  [q] Quit"
            self._safe_add(h - 1, 0, footer[: w - 1].ljust(w - 1), curses.color_pair(4) | curses.A_REVERSE)

            if self.job is not None:
                self._draw_download_modal(h, w)
                self.stdscr.timeout(120)
            elif self.doctor_open:
                self._draw_doctor_modal(h, w)
                self.stdscr.timeout(120)
            else:
                self.stdscr.timeout(-1)

            self.stdscr.refresh()
            ch = self.stdscr.getch()
            if ch == -1:
                continue

            if self.job is not None:
                self._handle_download_key(ch)
                continue

            if self.doctor_open:
                if ch in (10, 13, 27, ord("q"), ord("Q"), ord("h"), ord("H"), ord(" ")):
                    self.doctor_open = False
                continue

            if self.search_mode:
                self._handle_search_key(ch)
                continue

            if ch in (ord("q"), ord("Q")):
                break
            elif ch == ord("/"):
                self.focus_pane = "left"
                self.search_mode = True
                self.status_msg = "Typing search... (Enter/Esc done, Ctrl+U clear)"
            elif ch in (ord("s"), ord("S")):
                self._switch_source(1)
            elif ch in (ord("h"), ord("H")):
                self._start_doctor()
            elif ch == 9:
                self.focus_pane = "right" if self.focus_pane == "left" else "left"
            elif ord("1") <= ch <= ord("7"):
                self.cat_idx = ch - ord("1")
                self._apply_filter()
                self._on_instrument_changed()
                if self.filtered:
                    self.status_msg = f"Category: {CATEGORIES[self.cat_idx][1]}"
                else:
                    self._update_empty_status()
            elif ch in (ord("d"), ord("D")):
                self._start_download()
            elif self.focus_pane == "left":
                if ch in (curses.KEY_UP, ord("k")):
                    if self.list_cursor > 0:
                        self.list_cursor -= 1
                        self._on_instrument_changed()
                elif ch in (curses.KEY_DOWN, ord("j")):
                    if self.list_cursor < len(self.filtered) - 1:
                        self.list_cursor += 1
                        self._on_instrument_changed()
                elif ch == curses.KEY_PPAGE:
                    self.list_cursor = max(0, self.list_cursor - 15)
                    self._on_instrument_changed()
                elif ch == curses.KEY_NPAGE:
                    if self.filtered:
                        self.list_cursor = min(len(self.filtered) - 1, self.list_cursor + 15)
                        self._on_instrument_changed()
                elif ch == curses.KEY_HOME:
                    self.list_cursor = 0
                    self._on_instrument_changed()
                elif ch == curses.KEY_END and self.filtered:
                    self.list_cursor = len(self.filtered) - 1
                    self._on_instrument_changed()
                elif ch in (10, 13, curses.KEY_RIGHT):
                    self.focus_pane = "right"
                elif ch == 27 and self.search_query:
                    self.search_query = ""
                    self._apply_filter()
                    self._on_instrument_changed()
            else:
                rows_len = len(self._config_rows(self.current_instrument()))
                if ch in (curses.KEY_UP, ord("k")):
                    self.right_cursor = (self.right_cursor - 1) % rows_len
                elif ch in (curses.KEY_DOWN, ord("j")):
                    self.right_cursor = (self.right_cursor + 1) % rows_len
                elif ch == curses.KEY_LEFT:
                    self._cycle_option(-1)
                elif ch == curses.KEY_RIGHT:
                    self._cycle_option(1)
                elif ch in (10, 13, ord(" ")):
                    self._activate_right_row()
                elif ch == 27:
                    self.focus_pane = "left"


def _load_json_catalog(path: Path, generator_cmd: list[str] | None = None) -> list[dict[str, Any]]:
    if not path.exists() and generator_cmd is not None:
        try:
            subprocess.run(generator_cmd, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Warning: could not generate {path.name}: {exc}", file=sys.stderr)
            return []
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)["instruments"]


def load_catalogs() -> dict[str, list[dict[str, Any]]]:
    histdata = _load_json_catalog(
        HISTDATA_CATALOG_PATH,
        [sys.executable, str(BASE_DIR / "scripts" / "export_histdata_catalog.py")],
    )
    binance = _load_json_catalog(
        BINANCE_CATALOG_PATH,
        [sys.executable, str(BASE_DIR / "scripts" / "export_binance_catalog.py")],
    )
    binance_futures = _load_json_catalog(
        BINANCE_FUTURES_CATALOG_PATH,
        [sys.executable, str(BASE_DIR / "scripts" / "export_binance_futures_catalog.py")],
    )
    yahoo = _load_json_catalog(
        YAHOO_CATALOG_PATH,
        [sys.executable, str(BASE_DIR / "scripts" / "export_yahoo_catalog.py")],
    )
    duka_cmd: list[str] | None = None
    if shutil.which("node") and (BASE_DIR / "node_modules" / "dukascopy-node").exists():
        duka_cmd = ["node", str(BASE_DIR / "scripts" / "export_catalog.mjs")]
    dukascopy = _load_json_catalog(DUKASCOPY_CATALOG_PATH, duka_cmd)
    return {
        "histdata": histdata,
        "binance": binance,
        "binance_futures": binance_futures,
        "yahoo": yahoo,
        "dukascopy": dukascopy,
    }


def main() -> None:
    os.environ.setdefault("ESCDELAY", "25")
    net.bootstrap_runtime()
    catalogs = load_catalogs()
    curses.wrapper(lambda stdscr: MarketTUI(stdscr, catalogs).run())


if __name__ == "__main__":
    main()
