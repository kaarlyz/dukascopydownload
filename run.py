#!/usr/bin/env python3
"""Cross-OS isolated environment bootstrapper and launcher (Linux, macOS, Windows).

Creates/reuses ./.venv, installs requirements.txt (e.g. windows-curses on Windows),
optionally installs local node_modules/ when Node.js + npm exist, loads ./.env,
and configures process-scoped Cloudflare DoH (default: on) + optional proxy env
before launching tui.py or scripts/download.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = BASE_DIR / "scripts"
VENV_DIR = BASE_DIR / ".venv"
REQS_FILE = BASE_DIR / "requirements.txt"
REQS_STAMP = VENV_DIR / ".reqs.sha256"
ENV_FILE = BASE_DIR / ".env"
ENV_EXAMPLE = BASE_DIR / ".env.example"

sys.path.insert(0, str(SCRIPTS_DIR))
import net  # noqa: E402


def venv_python_path(venv_dir: Path = VENV_DIR, is_windows: bool | None = None) -> Path:
    win = (os.name == "nt") if is_windows is None else is_windows
    if win:
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_local_env_file() -> None:
    if not ENV_FILE.exists() and ENV_EXAMPLE.is_file():
        try:
            shutil.copyfile(ENV_EXAMPLE, ENV_FILE)
            print(f"[env] Created local config: {ENV_FILE}", file=sys.stderr)
        except OSError as exc:
            print(f"[env] Warning: could not create {ENV_FILE}: {exc}", file=sys.stderr)


def ensure_local_venv() -> tuple[Path, bool]:
    if os.environ.get("DUKA_SKIP_VENV", "0") == "1":
        return Path(sys.executable), sys.prefix != sys.base_prefix
    py_bin = venv_python_path()
    if py_bin.is_file():
        return py_bin, True
    try:
        res = subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=False)
        if res.returncode == 0 and py_bin.is_file():
            print(f"[env] Created local Python venv: {VENV_DIR}", file=sys.stderr)
            return py_bin, True
    except OSError as exc:
        print(f"[env] Warning: venv creation failed ({exc})", file=sys.stderr)
    print("[env] Warning: falling back to current Python interpreter", file=sys.stderr)
    return Path(sys.executable), sys.prefix != sys.base_prefix


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_requirements_installed(py_bin: Path, is_venv: bool, force: bool = False) -> None:
    if os.environ.get("DUKA_AUTO_PIP", "1") == "0":
        return
    if not REQS_FILE.is_file():
        return
    if not is_venv:
        # Avoid mutating system Python automatically if .venv fallback happened.
        return
    expected_hash = _file_sha256(REQS_FILE)
    if not force and REQS_STAMP.is_file():
        try:
            if REQS_STAMP.read_text(encoding="utf-8").strip() == expected_hash:
                return
        except OSError:
            pass
    print(f"[env] Installing requirements from {REQS_FILE.name} into local .venv...", file=sys.stderr)
    cmd = [
        str(py_bin),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "-r",
        str(REQS_FILE),
    ]
    res = subprocess.run(cmd, check=False)
    if res.returncode == 0:
        try:
            REQS_STAMP.write_text(expected_hash + "\n", encoding="utf-8")
        except OSError:
            pass
    else:
        print("[env] Warning: pip install returned non-zero (continuing anyway).", file=sys.stderr)


def _parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(raw))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def dukascopy_needs_npm_install(base_dir: Path = BASE_DIR) -> bool:
    """Return True if node_modules/dukascopy-node is missing or older than package.json."""
    root_pkg = base_dir / "package.json"
    if not root_pkg.is_file():
        return False
    installed_pkg = base_dir / "node_modules" / "dukascopy-node" / "package.json"
    if not installed_pkg.is_file():
        return True
    try:
        req_spec = json.loads(root_pkg.read_text(encoding="utf-8")).get("dependencies", {}).get("dukascopy-node")
        inst_ver_str = json.loads(installed_pkg.read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError):
        return True
    req_ver = _parse_semver(req_spec)
    inst_ver = _parse_semver(inst_ver_str)
    if req_ver is None:
        return False
    if inst_ver is None:
        return True
    return inst_ver < req_ver


def ensure_local_npm() -> None:
    if os.environ.get("DUKA_AUTO_NPM", "1") == "0":
        return
    if not dukascopy_needs_npm_install(BASE_DIR):
        return
    node_bin = shutil.which("node")
    npm_bin = shutil.which("npm")
    if not node_bin or not npm_bin:
        return
    print(f"[env] Installing/updating Dukascopy Node deps in {BASE_DIR / 'node_modules'}...", file=sys.stderr)
    res = subprocess.run(
        [npm_bin, "install", "--no-audit", "--no-fund"],
        cwd=str(BASE_DIR),
        check=False,
    )
    if res.returncode != 0:
        print("[env] Warning: npm install failed (Python sources still work normally).", file=sys.stderr)


def build_child_env() -> dict[str, str]:
    net.load_local_env(BASE_DIR)
    os.environ.setdefault("DUKA_DOH", "on")
    net.apply_proxy_env()
    return net.build_subprocess_env(doh_mode=net.get_doh_mode())


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    net.load_local_env(BASE_DIR)
    os.environ.setdefault("DUKA_DOH", "on")

    mode = args[0] if args else ""
    if mode == "--setup":
        rest = args[1:]
        with_parquet = "--with-parquet" in rest
        ensure_local_env_file()
        py_bin, is_venv = ensure_local_venv()
        ensure_requirements_installed(py_bin, is_venv=is_venv, force=True)
        ensure_local_npm()
        if with_parquet:
            print(f"[env] Installing pyarrow inside {VENV_DIR}...", file=sys.stderr)
            res = subprocess.run(
                [str(py_bin), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pyarrow"],
                check=False,
            )
            if res.returncode != 0:
                return res.returncode
        print(f"[env] Ready (python={py_bin}, doh={net.get_doh_mode()})", file=sys.stderr)
        return 0

    ensure_local_env_file()
    py_bin, is_venv = ensure_local_venv()
    ensure_requirements_installed(py_bin, is_venv=is_venv)
    env = build_child_env()

    if mode == "--doctor":
        cmd = [str(py_bin), str(SCRIPTS_DIR / "download.py"), "--doctor", *args[1:]]
        return subprocess.call(cmd, env=env)
    if mode == "--cli":
        ensure_local_npm()
        cmd = [str(py_bin), str(SCRIPTS_DIR / "download.py"), *args[1:]]
        return subprocess.call(cmd, env=env)

    ensure_local_npm()
    cmd = [str(py_bin), str(BASE_DIR / "tui.py"), *args]
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
