"""Zero-dependency smoke tests for catalogs, routing, append/quality helpers, and TUI rendering."""

from __future__ import annotations

import curses
import datetime as dt
import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import download  # noqa: E402
import fetch_binance  # noqa: E402
import fetch_binance_futures  # noqa: E402
import tui  # noqa: E402


class TestCatalogsAndSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalogs = tui.load_catalogs()

    def test_all_five_catalogs_present(self) -> None:
        for sid in ("histdata", "binance", "binance_futures", "yahoo", "dukascopy"):
            self.assertGreater(len(self.catalogs[sid]), 0, f"Empty catalog: {sid}")

    def test_catalog_entries_have_valid_dates(self) -> None:
        for src_id, items in self.catalogs.items():
            for item in items:
                for key in ("id", "name", "description", "category", "startDates"):
                    self.assertIn(key, item, f"{src_id}: missing {key} in {item}")
                for iso_str in item["startDates"].values():
                    if iso_str:
                        dt.date.fromisoformat(tui.parse_iso_date(iso_str))

    def test_btcusd_and_crypto_discovery(self) -> None:
        self.assertEqual(len(tui.filter_instruments(self.catalogs["histdata"], "Crypto", "")), 0)
        # USDT pair must rank first ahead of USDC even though alphabetically btcusdc < btcusdt
        self.assertEqual(tui.filter_instruments(self.catalogs["binance"], "All", "btcusd")[0]["id"], "btcusdt")
        self.assertEqual(tui.filter_instruments(self.catalogs["dukascopy"], "All", "btcusd")[0]["id"], "btcusd")
        self.assertTrue(any(x["id"] == "btcusdt_perp" for x in self.catalogs["binance_futures"]))
        self.assertTrue(any(x["id"] == "bbca.jk" for x in self.catalogs["yahoo"]))
        self.assertTrue(any(x["id"] == "^jkse" for x in self.catalogs["yahoo"]))
        self.assertGreater(len(tui.filter_instruments(self.catalogs["binance"], "All", "crypto")), 500)

    def test_binance_spot_multi_quote_present(self) -> None:
        quotes = {x["name"].split("/")[1] for x in self.catalogs["binance"]}
        for q in ("USDT", "USDC", "EUR", "BTC"):
            self.assertIn(q, quotes)

    def test_cross_source_hints_and_switching(self) -> None:
        t = tui.MarketTUI.__new__(tui.MarketTUI)
        t.catalogs = self.catalogs
        t.config = tui.DownloadConfig()
        t.all_instruments = self.catalogs["histdata"]
        t.filtered = []
        t.cat_idx = 0
        t.search_query = "btcusd"
        t.list_cursor = 0
        t.list_scroll = 0
        t.status_msg = ""

        t._apply_filter()
        self.assertEqual(t.filtered, [])
        hints = t._find_other_source_matches()
        self.assertEqual(len(hints), 4)
        self.assertTrue(hints[0][0].startswith("Binance Spot"))

        # Cycle through all 5 sources
        t._switch_source(1)
        self.assertEqual(t.config.source_id, "binance")
        self.assertEqual(t.current_instrument()["id"], "btcusdt")

        t._switch_source(1)
        self.assertEqual(t.config.source_id, "binance_futures")
        self.assertEqual(t.current_instrument()["id"], "btcusdt_perp")

        t._switch_source(1)
        self.assertEqual(t.config.source_id, "yahoo")
        self.assertEqual(t.current_instrument()["id"], "btc-usd")

        t._switch_source(1)
        self.assertEqual(t.config.source_id, "dukascopy")
        self.assertEqual(t.current_instrument()["id"], "btcusd")

        # Crypto category preserved on crypto-capable sources, falls back to All on HistData
        t._switch_source(1)  # HistData
        t.search_query = ""
        t.cat_idx = 4  # Crypto
        t._apply_filter()
        self.assertEqual(t.filtered, [])
        t._switch_source(1)  # Binance Spot
        self.assertEqual(t.cat_idx, 4)
        self.assertGreater(len(t.filtered), 500)
        t._switch_source(1)  # Binance Futures
        self.assertEqual(t.cat_idx, 4)
        self.assertGreater(len(t.filtered), 100)
        t._switch_source(1)  # Yahoo
        self.assertEqual(t.cat_idx, 4)
        self.assertGreaterEqual(len(t.filtered), 3)
        t._switch_source(1)  # Dukascopy
        self.assertEqual(t.cat_idx, 4)
        t._switch_source(1)  # HistData -> fallback All
        self.assertEqual(t.cat_idx, 0)
        self.assertGreater(len(t.filtered), 50)

    def test_apply_preset_uses_utc_date(self) -> None:
        cfg = tui.DownloadConfig(source_idx=1, timeframe="m1", preset="Last 30D")
        inst = {"startDates": {"m1": "2017-08-17T00:00:00.000Z"}}

        class FakeDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 12, 20, 18, 25, 0, tzinfo=dt.timezone.utc)

        with mock.patch.object(tui.dt, "datetime", FakeDateTime):
            cfg.apply_preset(inst)
        self.assertEqual(cfg.date_to, "2026-12-20")
        self.assertEqual(cfg.date_from, "2026-11-20")

    def test_missing_node_guard(self) -> None:
        t = tui.MarketTUI.__new__(tui.MarketTUI)
        t.catalogs = self.catalogs
        t.config = tui.DownloadConfig(source_idx=4, date_from="2026-01-01", date_to="2026-01-02")
        t.filtered = [self.catalogs["dukascopy"][0]]
        t.list_cursor = 0
        t.status_msg = ""
        t.job = None

        with mock.patch.object(shutil, "which", return_value=None):
            t._start_download()
        self.assertIsNone(t.job)
        self.assertIn("Node.js not found", t.status_msg)

    def test_parquet_missing_backend_guard(self) -> None:
        t = tui.MarketTUI.__new__(tui.MarketTUI)
        t.catalogs = self.catalogs
        t.config = tui.DownloadConfig(
            source_idx=1,
            format_idx=tui.FORMATS.index("parquet"),
            date_from="2026-01-01",
            date_to="2026-01-02",
        )
        t.filtered = [self.catalogs["binance"][0]]
        t.list_cursor = 0
        t.status_msg = ""
        t.job = None

        with mock.patch.object(tui, "has_parquet_support", return_value=None):
            t._start_download()
        self.assertIsNone(t.job)
        self.assertIn("pyarrow", t.status_msg)

    def test_auto_routing_candidates(self) -> None:
        btc_cands = [s for s, _ in download.resolve_auto_candidates("btcusd", "h1", "bid", "2025-01-01")]
        self.assertEqual(btc_cands[0], "binance")
        self.assertIn("yahoo", btc_cands)

        idx_cands = download.resolve_auto_candidates("BBCA.JK", "d1", "bid", "2024-01-01")
        self.assertEqual(idx_cands[0], ("yahoo", "BBCA.JK"))

        fund_cands = download.resolve_auto_candidates("BTCUSDT", "funding", "bid", "2024-01-01")
        self.assertEqual(fund_cands, [("binance_futures", "BTCUSDT")])

        arb_cands = download.resolve_auto_candidates("UNKN.JK", "d1", "bid", "2024-01-01")
        self.assertEqual(arb_cands, [("yahoo", "UNKN.JK")])


class TestCommonAndFetchHelpers(unittest.TestCase):
    def test_binance_timestamps_and_metrics_parser(self) -> None:
        self.assertEqual(fetch_binance.parse_binance_ts_ms(1733011200000), 1733011200000)
        self.assertEqual(fetch_binance.parse_binance_ts_ms(1735689600000000), 1735689600000)
        self.assertEqual(common.format_ts_ms(1735689600000, "utc"), "2025-01-01 00:00:00")
        self.assertEqual(common.format_ts_ms(1735689600000, "wib"), "2025-01-01 07:00:00")
        self.assertEqual(common.format_ts_ms(1735689600000, "unix"), "1735689600000")
        self.assertEqual(fetch_binance_futures.parse_metrics_ts_ms("2026-11-01 02:40:00"), 1793500800000)

    def test_quality_tracker(self) -> None:
        qt = common.QualityTracker(expected_step_ms=3_600_000)
        qt.record(1_000_000, 1.5)
        qt.record(1_000_000 + 3_600_000, 0.0)
        qt.record(1_000_000 + 3_600_000, 2.0)  # dup
        qt.record(1_000_000 + 10_800_000, 3.0)  # gap
        qt.record(1_000_000 + 7_200_000, 1.0)  # out-of-order
        s = qt.summary("unix")
        self.assertEqual(s["rows"], 5)
        self.assertEqual(s["duplicates"], 1)
        self.assertEqual(s["gaps"], 1)
        self.assertEqual(s["outOfOrder"], 1)
        self.assertEqual(s["zeroVolume"], 1)

    def test_append_last_timestamp_reader(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            csv_p = d / "a.csv"
            csv_p.write_text("timestamp,open,high,low,close,volume\n2025-01-01 00:00:00,1,2,1,2,3\n", encoding="utf-8")
            self.assertEqual(common.read_last_timestamp_ms(csv_p, "csv", "utc"), 1735689600000)

            gz_p = d / "a.csv.gz"
            with gzip.open(gz_p, "wt", encoding="utf-8") as f:
                f.write("timestamp,open,high,low,close,volume\n2025-01-01 07:00:00,1,2,1,2,3\n")
            self.assertEqual(common.read_last_timestamp_ms(gz_p, "csv.gz", "wib"), 1735689600000)

            jl_p = d / "a.jsonl"
            jl_p.write_text(json.dumps({"timestamp": "1735689600000"}) + "\n", encoding="utf-8")
            self.assertEqual(common.read_last_timestamp_ms(jl_p, "jsonl", "unix"), 1735689600000)

    def test_parquet_raises_cleanly_without_backend(self) -> None:
        with mock.patch.object(common, "has_parquet_support", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "pip install pyarrow"):
                common.require_parquet_backend()


class TestHeadlessRender(unittest.TestCase):
    def test_min_width_tabs_hints_and_doctor_modal(self) -> None:
        catalogs = tui.load_catalogs()
        for h, w in [(19, 72), (30, 100)]:
            drawn: list[tuple[int, int, str]] = []

            class FakeScr:
                def getmaxyx(self):
                    return (h, w)

                def addnstr(self, y, x, text, n, attr=0):
                    assert 0 <= y < h and 0 <= x < w
                    drawn.append((y, x, text[:n]))

            t = tui.MarketTUI.__new__(tui.MarketTUI)
            t.stdscr = FakeScr()
            t.catalogs = catalogs
            t.config = tui.DownloadConfig()
            t.all_instruments = catalogs["histdata"]
            t.filtered = []
            t.cat_idx = 4
            t.search_query = ""
            t.search_mode = False
            t.focus_pane = "left"
            t.list_cursor = 0
            t.list_scroll = 0
            t.doctor_lock = __import__("threading").Lock()
            t.doctor_loading = False
            t.doctor_report = {
                "python": "3.12.0",
                "parquet": None,
                "node": "/usr/bin/node",
                "dukascopyNodeInstalled": True,
                "sources": [
                    {"source": "histdata", "ok": True, "latencyMs": 120, "detail": "OK"},
                    {"source": "dukascopy", "ok": False, "latencyMs": 90, "detail": "TLS blocked"},
                ],
            }

            with (
                mock.patch.object(curses, "color_pair", side_effect=lambda n: n),
                mock.patch.object(curses, "A_BOLD", 16),
                mock.patch.object(curses, "A_DIM", 32),
                mock.patch.object(curses, "A_REVERSE", 64),
                mock.patch.object(curses, "A_UNDERLINE", 128),
            ):
                t._draw_header(w)
                t._draw_left_pane(2, 0, h - 3, max(36, int(w * 0.50)))
                t._draw_doctor_modal(h, w)

            tab_texts = "".join(txt for y, _, txt in drawn if y == 1)
            self.assertIn("[7:Bonds]", tab_texts, f"Bonds tab clipped at {w}x{h}: {tab_texts!r}")
            left_texts = "\n".join(txt for y, x, txt in drawn if y >= 5 and x == 3)
            self.assertIn("Binance Spot", left_texts)
            self.assertIn("Yahoo Finance", left_texts)
            all_texts = "\n".join(txt for _, _, txt in drawn)
            self.assertIn("Source Health Check", all_texts)
            self.assertIn("TLS blocked", all_texts)


if __name__ == "__main__":
    unittest.main()
