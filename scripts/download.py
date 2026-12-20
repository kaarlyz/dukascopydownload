#!/usr/bin/env python3
"""Unified CLI with --doctor connectivity health check and --source auto fallback."""

from __future__ import annotations

import argparse
import json
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
DATA_DIR = BASE_DIR / "data"
sys.path.insert(0, str(SCRIPTS_DIR))

from common import emit, has_parquet_support  # noqa: E402

UA = "Mozilla/5.0 (compatible; dukascopydownload/1.0)"

HEALTH_ENDPOINTS: dict[str, str] = {
    "histdata": "https://www.histdata.com/download-free-forex-data/?/ascii/1-minute-bar-quotes",
    "binance": "https://data-api.binance.vision/api/v3/ping",
    "binance_futures": "https://data.binance.vision/data/futures/um/monthly/klines/BTCUSDT/1d/BTCUSDT-1d-2026-11.zip.CHECKSUM",
    "yahoo": "https://query2.finance.yahoo.com/v8/finance/chart/SPY?interval=1d&range=1d",
    "dukascopy": "https://datafeed.dukascopy.com/datafeed/EURUSD/2026/10/01/BID_candles_min_1.bi5",
}


def probe_endpoint(source_id: str, url: str, timeout: int = 8) -> dict:
    started = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            resp.read(16)
        return {
            "source": source_id,
            "ok": 200 <= status < 400,
            "status": status,
            "latencyMs": int((time.time() - started) * 1000),
            "detail": "OK",
        }
    except urllib.error.URLError as exc:
        reason = exc.reason
        msg = str(reason)
        if isinstance(reason, ssl.SSLCertVerificationError) or "Hostname mismatch" in msg or "CERTIFICATE_VERIFY_FAILED" in msg:
            detail = "TLS blocked / cert mismatch (likely ISP-blocked)"
        else:
            detail = msg
        return {
            "source": source_id,
            "ok": False,
            "status": None,
            "latencyMs": int((time.time() - started) * 1000),
            "detail": detail,
        }
    except Exception as exc:
        return {
            "source": source_id,
            "ok": False,
            "status": None,
            "latencyMs": int((time.time() - started) * 1000),
            "detail": str(exc),
        }


def run_doctor(timeout: int = 8) -> dict:
    with ThreadPoolExecutor(max_workers=len(HEALTH_ENDPOINTS)) as pool:
        futs = [pool.submit(probe_endpoint, sid, url, timeout) for sid, url in HEALTH_ENDPOINTS.items()]
        checks = [fut.result() for fut in futs]
    order = list(HEALTH_ENDPOINTS.keys())
    checks.sort(key=lambda c: order.index(c["source"]))

    node_path = shutil.which("node")
    duka_installed = (BASE_DIR / "node_modules" / "dukascopy-node").exists()
    parquet_backend = has_parquet_support()
    try:
        import curses  # noqa: F401
        curses_ok = True
    except ImportError:
        curses_ok = False

    return {
        "python": sys.version.split()[0],
        "curses": curses_ok,
        "parquet": parquet_backend,
        "node": node_path,
        "dukascopyNodeInstalled": duka_installed,
        "sources": checks,
    }


def load_catalog_ids(filename: str) -> list[dict]:
    p = DATA_DIR / filename
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("instruments", [])
    except Exception:
        return []


def resolve_symbol_in_catalog(items: list[dict], query: str, id_key: str) -> str | None:
    q = query.strip().lower()
    for item in items:
        if item["id"].lower() == q:
            return item.get(id_key, item["id"])
    for item in items:
        aliases = item.get("aliases", "").lower().split()
        if q in aliases:
            return item.get(id_key, item["id"])
    return None


def resolve_auto_candidates(
    instrument: str,
    timeframe: str,
    price_type: str,
    date_from: str,
) -> list[tuple[str, str]]:
    """Return ordered [(source_id, resolved_symbol), ...] candidates for --source auto."""
    q = instrument.strip().lower()
    if timeframe in ("funding", "metrics") or q.endswith("_perp"):
        sym = instrument.upper()[:-5] if q.endswith("_perp") else instrument.upper()
        return [("binance_futures", sym)]

    hist = load_catalog_ids("histdata_instruments.json")
    spot = load_catalog_ids("binance_instruments.json")
    fut = load_catalog_ids("binance_futures_instruments.json")
    yahoo = load_catalog_ids("yahoo_instruments.json")
    duka = load_catalog_ids("instruments.json")

    candidates: list[tuple[str, str]] = []
    hist_sym = resolve_symbol_in_catalog(hist, q, "histdataSymbol")
    spot_sym = resolve_symbol_in_catalog(spot, q, "binanceSymbol")
    fut_sym = resolve_symbol_in_catalog(fut, q, "binanceSymbol")
    yahoo_sym = resolve_symbol_in_catalog(yahoo, q, "yahooSymbol")
    duka_sym = resolve_symbol_in_catalog(duka, q, "id")

    need_duka_first = price_type in ("ask", "both") or (date_from and date_from < "2009-01-01" and hist_sym is not None)
    if need_duka_first and duka_sym:
        candidates.append(("dukascopy", duka_sym))

    if hist_sym and timeframe in ("tick", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"):
        candidates.append(("histdata", hist_sym))
    if spot_sym and timeframe in ("tick", "s1", "m1", "m5", "m15", "m30", "h1", "h4", "d1", "mn1"):
        candidates.append(("binance", spot_sym))
    if yahoo_sym and timeframe in ("m1", "m5", "m15", "m30", "h1", "d1", "mn1"):
        candidates.append(("yahoo", yahoo_sym))
    if duka_sym and ("dukascopy", duka_sym) not in candidates:
        candidates.append(("dukascopy", duka_sym))
    if fut_sym and timeframe in ("m1", "m5", "m15", "m30", "h1", "h4", "d1"):
        candidates.append(("binance_futures", fut_sym))

    # Allow arbitrary Yahoo tickers (e.g. BRIS.JK, ^GSPC, BTC-USD) even if not curated.
    if not candidates and (".jk" in q or q.startswith("^") or "=x" in q or "=f" in q or "-" in q):
        candidates.append(("yahoo", instrument.upper()))
    if not candidates:
        candidates.append(("binance", instrument.upper()))
    return candidates


def build_command(source_id: str, symbol: str, args: argparse.Namespace) -> list[str]:
    if source_id == "histdata":
        cmd = [sys.executable, str(SCRIPTS_DIR / "fetch_histdata.py")]
    elif source_id == "binance":
        cmd = [sys.executable, str(SCRIPTS_DIR / "fetch_binance.py")]
    elif source_id == "binance_futures":
        cmd = [sys.executable, str(SCRIPTS_DIR / "fetch_binance_futures.py")]
    elif source_id == "yahoo":
        cmd = [sys.executable, str(SCRIPTS_DIR / "fetch_yahoo.py")]
    elif source_id == "dukascopy":
        if not shutil.which("node") or not (BASE_DIR / "node_modules" / "dukascopy-node").exists():
            raise RuntimeError("Dukascopy requires Node.js 18+ and 'npm install'")
        cmd = ["node", str(SCRIPTS_DIR / "fetch.mjs")]
    else:
        raise RuntimeError(f"Unknown source: {source_id}")

    cmd.extend([
        "--instrument", symbol,
        "--timeframe", args.timeframe,
        "--from", args.date_from,
        "--to", args.date_to,
        "--timezone", args.timezone,
        "--format", args.format,
        "--output", args.output,
        "--price-type", args.price_type,
    ])
    if args.append:
        cmd.append("--append")
    return cmd


def print_doctor_report(report: dict) -> None:
    print(f"Python  : {report['python']}")
    print(f"curses  : {'OK' if report['curses'] else 'MISSING (Windows: pip install windows-curses)'}")
    print(f"parquet : {report['parquet'] or 'NOT installed (optional: pip install pyarrow)'}")
    print(f"node    : {report['node'] or 'NOT installed (optional, Dukascopy only)'}")
    print(f"duka-npm: {'OK' if report['dukascopyNodeInstalled'] else 'NOT installed (run npm install for Dukascopy)'}")
    print()
    print(f"{'SOURCE':<18} {'STATUS':<8} {'LATENCY':<9} DETAIL")
    print("-" * 78)
    for row in report["sources"]:
        st = "OK" if row["ok"] else "FAIL"
        print(f"{row['source']:<18} {st:<8} {row['latencyMs']:>5} ms  {row['detail']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Unified market data CLI with --doctor and --source auto fallback")
    parser.add_argument("--doctor", action="store_true", help="Check runtime dependencies and live source reachability")
    parser.add_argument("--json", action="store_true", help="Emit JSON output for --doctor")
    parser.add_argument(
        "--source",
        default="auto",
        choices=["auto", "histdata", "binance", "binance_futures", "yahoo", "dukascopy"],
    )
    parser.add_argument("--instrument")
    parser.add_argument("--timeframe", default="m1")
    parser.add_argument("--price-type", default="bid")
    parser.add_argument("--from", dest="date_from")
    parser.add_argument("--to", dest="date_to")
    parser.add_argument("--timezone", default="utc", choices=["utc", "wib", "unix"])
    parser.add_argument("--format", default="csv", choices=["csv", "csv.gz", "jsonl", "parquet"])
    parser.add_argument("--output")
    parser.add_argument("--append", action="store_true", help="Resume incrementally after last timestamp in output")
    args = parser.parse_args()

    if args.doctor:
        report = run_doctor()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print_doctor_report(report)
        return

    if not args.instrument or not args.date_from or not args.date_to or not args.output:
        parser.error("--instrument, --from, --to, and --output are required unless using --doctor")

    if args.source == "auto":
        candidates = resolve_auto_candidates(args.instrument, args.timeframe, args.price_type, args.date_from)
    else:
        candidates = [(args.source, args.instrument)]

    errors: list[str] = []
    for src_id, sym in candidates:
        if args.source == "auto":
            health = probe_endpoint(src_id, HEALTH_ENDPOINTS[src_id], timeout=6)
            if not health["ok"]:
                msg = f"Skipping {src_id} ({health['detail']})"
                emit({"type": "warning", "message": msg})
                errors.append(f"{src_id}: {health['detail']}")
                continue

        if src_id == "dukascopy" and args.format == "parquet":
            emit({"type": "error", "message": "Dukascopy fetcher does not write parquet directly; use csv/csv.gz/jsonl."})
            sys.exit(1)

        try:
            cmd = build_command(src_id, sym, args)
        except RuntimeError as exc:
            emit({"type": "warning", "message": str(exc)})
            errors.append(f"{src_id}: {exc}")
            if args.source != "auto":
                emit({"type": "error", "message": str(exc)})
                sys.exit(1)
            continue

        if args.source == "auto":
            emit({"type": "route", "source": src_id, "instrument": sym})

        proc = subprocess.run(cmd)
        if proc.returncode == 0:
            return
        errors.append(f"{src_id} ({sym}): exited with code {proc.returncode}")
        if args.source != "auto":
            sys.exit(proc.returncode)

    emit({"type": "error", "message": "All candidate sources failed: " + " | ".join(errors)})
    sys.exit(1)


if __name__ == "__main__":
    main()
