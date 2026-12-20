#!/usr/bin/env python3
"""Per-project network helpers: .env loader, proxy env wiring, and Cloudflare DNS-over-HTTPS (DoH).

Strictly scoped to the current Python process and child processes it spawns.
Never modifies system DNS or disables TLS certificate verification.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_DOH_ENDPOINTS: tuple[str, ...] = (
    "https://1.1.1.1/dns-query",
    "https://1.0.0.1/dns-query",
    "https://cloudflare-dns.com/dns-query",
)

_HOST_RE = re.compile(r"not valid for ['\"]?([A-Za-z0-9.\-]+)['\"]?", re.IGNORECASE)
_CACHE_LOCK = threading.Lock()
_HOOK_LOCK = threading.Lock()
_TLS_STATE = threading.local()

_ORIG_GETADDRINFO = socket.getaddrinfo
_HOOK_INSTALLED = False
_GLOBAL_DOH = False
_PINNED_HOSTS: set[str] = set()
# (hostname, qtype) -> (expires_at_monotonic, list_of_ips)
_DNS_CACHE: dict[tuple[str, str], tuple[float, list[str]]] = {}
_DOH_COOLDOWN_UNTIL = 0.0
_DOH_COOLDOWN_SEC = 60.0


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_local_env(base_dir: Path | None = None) -> list[str]:
    """Load simple KEY=VALUE pairs from <repo>/.env without overriding existing env vars."""
    env_path = (base_dir or _repo_root()) / ".env"
    if not env_path.is_file():
        return []
    loaded: list[str] = []
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key not in os.environ:
            os.environ[key] = val
            loaded.append(key)
    return loaded


def get_doh_mode() -> str:
    raw = os.environ.get("DUKA_DOH", "on").strip().lower()
    if raw in ("auto",):
        return "auto"
    if raw in ("0", "false", "off", "no"):
        return "off"
    return "on"


def get_doh_endpoints() -> list[str]:
    endpoints: list[str] = []
    custom = os.environ.get("DUKA_DOH_URL", "").strip()
    if custom:
        for item in custom.split(","):
            url = item.strip()
            if url.startswith("https://") and url not in endpoints:
                endpoints.append(url)
    for url in DEFAULT_DOH_ENDPOINTS:
        if url not in endpoints:
            endpoints.append(url)
    return endpoints


def _doh_hostnames() -> set[str]:
    hosts: set[str] = set()
    for url in get_doh_endpoints():
        h = urllib.parse.urlparse(url).hostname
        if h:
            hosts.add(h.lower().rstrip("."))
    return hosts


def get_proxy_url() -> str | None:
    for key in (
        "DUKA_PROXY",
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return None


def is_socks_proxy(proxy_url: str | None) -> bool:
    if not proxy_url:
        return False
    return urllib.parse.urlparse(proxy_url).scheme.lower().startswith("socks")


def has_socks_support() -> bool:
    try:
        import socks  # noqa: F401
        return True
    except ImportError:
        return False


def redact_proxy_url(proxy_url: str | None) -> str | None:
    if not proxy_url:
        return None
    parsed = urllib.parse.urlparse(proxy_url)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
        return urllib.parse.urlunparse((
            parsed.scheme,
            f"***:***@{host}{port}",
            parsed.path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        ))
    return proxy_url


def apply_proxy_env(explicit_proxy: str | None = None) -> str | None:
    """Propagate DUKA_PROXY / --proxy to standard HTTP(S)_PROXY env vars for this process tree."""
    proxy = explicit_proxy.strip() if explicit_proxy else os.environ.get("DUKA_PROXY", "").strip()
    if explicit_proxy:
        os.environ["DUKA_PROXY"] = proxy
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ[key] = proxy
    elif proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ.setdefault(key, proxy)
    effective = get_proxy_url()
    if effective:
        os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
        os.environ.setdefault("no_proxy", "localhost,127.0.0.1,::1")
    return effective


def build_subprocess_env(doh_mode: str | None = None, proxy_url: str | None = None) -> dict[str, str]:
    """Return an env dict for child Python/Node fetchers with per-project settings."""
    env = os.environ.copy()
    mode = (doh_mode or get_doh_mode()).strip().lower()
    env["DUKA_DOH"] = mode
    if proxy_url:
        env["DUKA_PROXY"] = proxy_url
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env[key] = proxy_url
        env.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
        env.setdefault("no_proxy", "localhost,127.0.0.1,::1")
    effective_proxy = (
        env.get("DUKA_PROXY")
        or env.get("HTTPS_PROXY")
        or env.get("https_proxy")
        or env.get("HTTP_PROXY")
        or env.get("http_proxy")
        or env.get("ALL_PROXY")
        or env.get("all_proxy")
    )
    if effective_proxy:
        env["NODE_USE_ENV_PROXY"] = "1"
    return env


def _is_bypass_host(hostname: str) -> bool:
    h = hostname.strip().lower().rstrip(".")
    if not h or h == "localhost" or h.endswith(".local"):
        return True
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    if h in _doh_hostnames():
        return True
    return False


def _has_active_proxy_for_url(url: str) -> bool:
    if is_socks_proxy(get_proxy_url()):
        return True
    parsed = urllib.parse.urlparse(url)
    proxies = urllib.request.getproxies()
    scheme = (parsed.scheme or "https").lower()
    if scheme not in proxies and "all" not in proxies:
        return False
    host = parsed.hostname or ""
    if host and urllib.request.proxy_bypass(host):
        return False
    return True


def is_dns_or_tls_block_error(exc: BaseException) -> bool:
    """Return True for DNS lookup or TLS hostname/certificate mismatch errors (never HTTP 4xx/5xx)."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, (socket.gaierror, ssl.SSLCertVerificationError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (socket.gaierror, ssl.SSLCertVerificationError)):
            return True
        msg = str(reason)
    else:
        msg = str(exc)
    markers = (
        "Hostname mismatch",
        "CERTIFICATE_VERIFY_FAILED",
        "ERR_TLS_CERT_ALTNAME_INVALID",
        "Name or service not known",
        "Temporary failure in name resolution",
        "nodename nor servname provided",
    )
    return any(m in msg for m in markers)


def extract_failed_hostname(exc: BaseException, fallback_url: str) -> str | None:
    msg = str(getattr(exc, "reason", exc))
    match = _HOST_RE.search(msg)
    if match:
        return match.group(1).strip().lower().rstrip(".")
    host = urllib.parse.urlparse(fallback_url).hostname
    return host.lower().rstrip(".") if host else None


def resolve_doh(hostname: str, qtype: str = "A", timeout: float = 3.0) -> list[str]:
    """Resolve hostname via Cloudflare DoH JSON API using strict TLS verification."""
    global _DOH_COOLDOWN_UNTIL
    host = hostname.strip().lower().rstrip(".")
    if not host or _is_bypass_host(host):
        return []
    key = (host, qtype)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _DNS_CACHE.get(key)
        if cached and cached[0] > now:
            return list(cached[1])
        if _DOH_COOLDOWN_UNTIL > now:
            return []

    type_code = 1 if qtype == "A" else 28
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    if _has_active_proxy_for_url("https://1.1.1.1/dns-query") and get_doh_mode() != "on":
        return []

    prev_guard = getattr(_TLS_STATE, "in_doh", False)
    _TLS_STATE.in_doh = True
    try:
        for endpoint in get_doh_endpoints():
            params = urllib.parse.urlencode({"name": host, "type": qtype})
            sep = "&" if "?" in endpoint else "?"
            req = urllib.request.Request(
                f"{endpoint}{sep}{params}",
                headers={
                    "Accept": "application/dns-json",
                    "User-Agent": "dukascopydownload/1.0",
                },
            )
            try:
                with opener.open(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
            if payload.get("Status") != 0:
                continue
            ips: list[str] = []
            min_ttl = 300
            for ans in payload.get("Answer") or []:
                if ans.get("type") != type_code:
                    continue
                data = str(ans.get("data", "")).strip()
                try:
                    ip_obj = ipaddress.ip_address(data)
                except ValueError:
                    continue
                if (qtype == "A" and ip_obj.version == 4) or (qtype == "AAAA" and ip_obj.version == 6):
                    if data not in ips:
                        ips.append(data)
                    try:
                        ttl = int(ans.get("TTL", 300))
                        if ttl > 0:
                            min_ttl = min(min_ttl, ttl)
                    except (TypeError, ValueError):
                        pass
            if ips:
                ttl_clamped = max(30, min(600, min_ttl))
                with _CACHE_LOCK:
                    _DOH_COOLDOWN_UNTIL = 0.0
                    _DNS_CACHE[key] = (time.monotonic() + ttl_clamped, ips)
                return list(ips)
        with _CACHE_LOCK:
            _DOH_COOLDOWN_UNTIL = time.monotonic() + _DOH_COOLDOWN_SEC
    finally:
        _TLS_STATE.in_doh = prev_guard
    return []


def _doh_getaddrinfo(
    host: Any,
    port: Any,
    family: int = 0,
    type: int = 0,  # noqa: A002
    proto: int = 0,
    flags: int = 0,
) -> list[Any]:
    if getattr(_TLS_STATE, "in_doh", False) or host is None:
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    host_str = host.decode("idna") if isinstance(host, (bytes, bytearray)) else str(host)
    norm_host = host_str.strip().lower().rstrip(".")
    should_use = _GLOBAL_DOH or (norm_host in _PINNED_HOSTS)
    if not should_use or _is_bypass_host(norm_host):
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)

    results: list[Any] = []
    if family in (0, socket.AF_UNSPEC, socket.AF_INET):
        for ip in resolve_doh(norm_host, qtype="A"):
            results.extend(
                _ORIG_GETADDRINFO(ip, port, socket.AF_INET, type, proto, flags | socket.AI_NUMERICHOST)
            )
    if family == socket.AF_INET6 or (not results and family in (0, socket.AF_UNSPEC)):
        for ip in resolve_doh(norm_host, qtype="AAAA"):
            results.extend(
                _ORIG_GETADDRINFO(ip, port, socket.AF_INET6, type, proto, flags | socket.AI_NUMERICHOST)
            )
    if results:
        return results
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


def install_doh_hook(global_enabled: bool = False) -> None:
    """Install the thread-safe process-local socket.getaddrinfo DoH wrapper."""
    global _HOOK_INSTALLED, _GLOBAL_DOH
    with _HOOK_LOCK:
        if global_enabled:
            _GLOBAL_DOH = True
        if not _HOOK_INSTALLED:
            socket.getaddrinfo = _doh_getaddrinfo  # type: ignore[assignment]
            _HOOK_INSTALLED = True


def enable_doh_for_host(hostname: str) -> bool:
    """Resolve hostname via Cloudflare DoH and pin it for future requests in this process."""
    norm = hostname.strip().lower().rstrip(".")
    if not norm or _is_bypass_host(norm):
        return False
    ips = resolve_doh(norm, qtype="A")
    if not ips:
        ips = resolve_doh(norm, qtype="AAAA")
    if not ips:
        return False
    with _HOOK_LOCK:
        _PINNED_HOSTS.add(norm)
    install_doh_hook(global_enabled=False)
    return True


def is_host_using_doh(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    if not host or _is_bypass_host(host):
        return False
    mode = get_doh_mode()
    if mode == "off" or _has_active_proxy_for_url(url):
        return False
    return mode == "on" or (host in _PINNED_HOSTS)


def bootstrap_runtime(base_dir: Path | None = None) -> None:
    """Load local .env, propagate proxy env, and activate DoH if DUKA_DOH=on."""
    load_local_env(base_dir)
    apply_proxy_env()
    if get_doh_mode() == "on" and not get_proxy_url():
        install_doh_hook(global_enabled=True)


def urlopen_with_meta(
    req: urllib.request.Request | str,
    timeout: float = 30,
) -> tuple[Any, bool]:
    """Open URL with strict TLS, retrying once via Cloudflare DoH on DNS/TLS cert mismatch."""
    bootstrap_runtime()
    mode = get_doh_mode()
    full_url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    req_host = (urllib.parse.urlparse(full_url).hostname or "").lower().rstrip(".")
    already_doh = (mode == "on" and not _has_active_proxy_for_url(full_url)) or (req_host in _PINNED_HOSTS)

    try:
        return urllib.request.urlopen(req, timeout=timeout), already_doh
    except Exception as exc:
        if mode == "off" or _has_active_proxy_for_url(full_url) or not is_dns_or_tls_block_error(exc):
            raise
        if isinstance(req, urllib.request.Request) and req.data is not None and hasattr(req.data, "read"):
            raise
        target_host = extract_failed_hostname(exc, full_url)
        if not target_host or target_host in _PINNED_HOSTS:
            raise
        if not enable_doh_for_host(target_host):
            raise
        return urllib.request.urlopen(req, timeout=timeout), True


def urlopen(req: urllib.request.Request | str, timeout: float = 30) -> Any:
    """Drop-in replacement for urllib.request.urlopen with opt-in/auto Cloudflare DoH."""
    resp, _ = urlopen_with_meta(req, timeout=timeout)
    return resp


def probe_doh(timeout: float = 4.0) -> dict[str, Any]:
    """Check Cloudflare DoH endpoint reachability for --doctor."""
    global _DOH_COOLDOWN_UNTIL
    mode = get_doh_mode()
    if mode == "off":
        return {"mode": mode, "ok": False, "endpoint": None, "latencyMs": 0, "detail": "disabled (DUKA_DOH=off)"}
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    last_err = "no DoH endpoint reachable"
    started_all = time.time()
    prev_guard = getattr(_TLS_STATE, "in_doh", False)
    _TLS_STATE.in_doh = True
    try:
        for endpoint in get_doh_endpoints():
            started = time.time()
            params = urllib.parse.urlencode({"name": "data.binance.vision", "type": "A"})
            sep = "&" if "?" in endpoint else "?"
            req = urllib.request.Request(
                f"{endpoint}{sep}{params}",
                headers={"Accept": "application/dns-json", "User-Agent": "dukascopydownload/1.0"},
            )
            try:
                with opener.open(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("Status") == 0 and payload.get("Answer"):
                    with _CACHE_LOCK:
                        _DOH_COOLDOWN_UNTIL = 0.0
                    return {
                        "mode": mode,
                        "ok": True,
                        "endpoint": endpoint,
                        "latencyMs": int((time.time() - started) * 1000),
                        "detail": "OK",
                    }
                last_err = f"{endpoint}: empty DNS answer"
            except Exception as exc:
                last_err = f"{endpoint}: {exc}"
    finally:
        _TLS_STATE.in_doh = prev_guard
    return {
        "mode": mode,
        "ok": False,
        "endpoint": None,
        "latencyMs": int((time.time() - started_all) * 1000),
        "detail": last_err,
    }
