"""Automatic local proxy discovery, health checking, and per-host route memory.

Stdlib-only so it can be imported safely by web tools, local command runners,
and algorithm library installers without adding any runtime dependency.

Design goals:
- Respect explicit environment proxies (`HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY`)
  and OS system proxy settings (Windows Registry / macOS SystemConfiguration).
- When a direct connection to a research/code host fails and no env/OS proxy is
  configured, probe well-known loopback proxy ports (`127.0.0.1` only, 80 ms,
  cached for 45 s) without ever scanning external/LAN addresses.
- Persist working `(host -> proxy)` routes in `<workspace>/network-routes.json`
  so subsequent requests to the same host use the proxy immediately without
  waiting for a direct timeout; degrade automatically to direct if the local
  proxy is later stopped.
- Always keep `NO_PROXY` covering `127.0.0.1,localhost,::1` so CIRA's local
  loopback server and local model endpoints are never proxied.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import threading
import time
from typing import Callable, TypeVar
from urllib.parse import urlsplit
import urllib.request

# Well-known local proxy ports (Clash/Mihomo, v2rayN, Shadowrocket/Surge, Privoxy, Shadowsocks).
COMMON_LOCAL_PROXY_PORTS: tuple[int, ...] = (
    7890,
    7897,
    10809,
    10808,
    12000,
    1087,
    1080,
    20171,
    6152,
    8118,
)

_PROXY_ENV_KEYS = ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy")
_MAX_REMEMBERED_HOSTS = 256
_PROBE_TTL_SECONDS = 45.0

_T = TypeVar("_T")
_lock = threading.RLock()
_route_file: Path | None = None
_cached_ports: tuple[float, tuple[str, ...]] = (0.0, ())


def _normalize_host(host: str | None) -> str:
    return (host or "").strip().lower().rstrip(".")


def normalize_proxy_url(raw: str | None) -> str | None:
    value = (raw or "").strip()
    if not value:
        return None
    if "://" not in value:
        value = "http://" + value
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https", "socks5", "socks5h", "socks4"}:
        return None
    if not parsed.hostname or not parsed.port:
        return None
    return value


def configure_route_store(workspace: Path | str | None) -> None:
    """Bind the workspace directory used to persist learned proxy routes."""
    global _route_file
    with _lock:
        _route_file = None if workspace is None else (Path(workspace).resolve() / "network-routes.json")


def route_store_path() -> Path | None:
    """Return the active route-memory file path, if configured."""
    with _lock:
        if _route_file is not None:
            return _route_file
    env_path = os.environ.get("CIRA_NETWORK_ROUTES")
    return Path(env_path) if env_path else None


def _load_routes() -> dict:
    path = route_store_path()
    if path is None or not path.is_file():
        return {"schema_version": 1, "proxy_url": None, "proxy_hosts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            hosts = data.get("proxy_hosts")
            return {
                "schema_version": 1,
                "proxy_url": normalize_proxy_url(data.get("proxy_url")),
                "proxy_hosts": hosts if isinstance(hosts, dict) else {},
            }
    except (OSError, ValueError, TypeError):
        pass
    return {"schema_version": 1, "proxy_url": None, "proxy_hosts": {}}


def _save_routes(data: dict) -> None:
    path = route_store_path()
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        hosts = data.get("proxy_hosts") or {}
        if len(hosts) > _MAX_REMEMBERED_HOSTS:
            ordered = sorted(
                hosts.items(),
                key=lambda item: float((item[1] or {}).get("updated_at", 0)),
                reverse=True,
            )[:_MAX_REMEMBERED_HOSTS]
            hosts = dict(ordered)
        payload = {
            "schema_version": 1,
            "proxy_url": data.get("proxy_url"),
            "proxy_hosts": hosts,
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def is_proxy_reachable(proxy_url: str | None, *, timeout: float = 0.08) -> bool:
    """Fast TCP reachability check for a proxy endpoint."""
    normalized = normalize_proxy_url(proxy_url)
    if not normalized:
        return False
    parsed = urlsplit(normalized)
    if not parsed.hostname or not parsed.port:
        return False
    try:
        with socket.create_connection((parsed.hostname, parsed.port), timeout=timeout):
            return True
    except OSError:
        return False


def _speaks_http_proxy(port: int, timeout: float = 0.08) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b"OPTIONS * HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            return sock.recv(16).startswith(b"HTTP/")
    except OSError:
        return False


def _probe_loopback_proxy(port: int, timeout: float = 0.08) -> str | None:
    """Check if 127.0.0.1:port accepts TCP and detect SOCKS5 vs HTTP proxy."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            try:
                sock.sendall(b"\x05\x01\x00")
                reply = sock.recv(16)
            except OSError:
                reply = b""
            if len(reply) >= 2 and reply[0] == 0x05 and reply[1] in (0x00, 0x02, 0xFF):
                # Mixed ports (e.g. Clash 7890/7897) speak both HTTP and SOCKS5; prefer
                # HTTP because git/pip/curl work natively without PySocks in sub-venvs.
                return f"http://127.0.0.1:{port}" if _speaks_http_proxy(port, timeout=timeout) else f"socks5h://127.0.0.1:{port}"
            if reply.startswith(b"HTTP/") or _speaks_http_proxy(port, timeout=timeout):
                return f"http://127.0.0.1:{port}"
    except OSError:
        return None
    return None


def _probe_all_loopback_proxies(*, verify_live: bool = True) -> tuple[str, ...]:
    global _cached_ports
    with _lock:
        ts, cached = _cached_ports
        if time.monotonic() - ts < _PROBE_TTL_SECONDS:
            if not verify_live:
                return cached
            return tuple(url for url in cached if is_proxy_reachable(url, timeout=0.08))

    found = tuple(
        url for port in COMMON_LOCAL_PROXY_PORTS if (url := _probe_loopback_proxy(port))
    )
    with _lock:
        _cached_ports = (time.monotonic(), found)
    return found


def env_or_system_proxy() -> str | None:
    """Return explicit environment proxy or active OS system proxy (Windows/macOS)."""
    for key in _PROXY_ENV_KEYS:
        normalized = normalize_proxy_url(os.environ.get(key))
        if normalized:
            return normalized
    try:
        proxies = urllib.request.getproxies()
    except Exception:
        proxies = {}
    for key in ("https", "all", "http"):
        normalized = normalize_proxy_url(proxies.get(key))
        if normalized:
            return normalized
    return None


def discover_candidate_proxies(*, probe_ports: bool = True, verify_live: bool = True) -> list[str]:
    """Return ordered unique candidate local proxy URLs: env/OS -> remembered -> loopback ports."""
    candidates: list[str] = []
    seen: set[str] = set()

    def add(url: str | None) -> None:
        norm = normalize_proxy_url(url)
        if norm and norm not in seen:
            seen.add(norm)
            candidates.append(norm)

    direct = env_or_system_proxy()
    if direct and (not verify_live or is_proxy_reachable(direct, timeout=0.15)):
        add(direct)

    saved = _load_routes().get("proxy_url")
    if saved and (not verify_live or is_proxy_reachable(saved, timeout=0.08)):
        add(saved)

    if probe_ports:
        for url in _probe_all_loopback_proxies(verify_live=verify_live):
            add(url)
    return candidates


def discover_local_proxy(*, probe_ports: bool = True, verify_live: bool = True) -> str | None:
    """Return the highest-priority live local proxy URL, short-circuiting before port scan."""
    direct = env_or_system_proxy()
    if direct and (not verify_live or is_proxy_reachable(direct, timeout=0.15)):
        return direct
    saved = _load_routes().get("proxy_url")
    if saved and (not verify_live or is_proxy_reachable(saved, timeout=0.08)):
        return saved
    if not probe_ports:
        return None
    probed = _probe_all_loopback_proxies(verify_live=verify_live)
    return probed[0] if probed else None


def _is_no_proxy_host(host: str) -> bool:
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    for entry in raw.split(","):
        token = entry.strip().lower().lstrip(".")
        if not token:
            continue
        if token == "*" or host == token or host.endswith("." + token):
            return True
    return urllib.request.proxy_bypass(host)


def host_prefers_proxy(host: str) -> bool:
    h = _normalize_host(host)
    if not h:
        return False
    hosts = _load_routes().get("proxy_hosts") or {}
    if h in hosts:
        return True
    parts = h.split(".")
    return any(".".join(parts[i:]) in hosts for i in range(1, len(parts) - 1))


def preferred_proxy_for_host(host: str) -> str | None:
    """Return a live proxy for `host` if env/OS proxy is active or `host` was previously learned."""
    h = _normalize_host(host)
    if not h or h in {"localhost", "127.0.0.1", "::1"} or h.endswith(".localhost"):
        return None
    if _is_no_proxy_host(h):
        return None
    direct = env_or_system_proxy()
    if direct:
        return direct if is_proxy_reachable(direct, timeout=0.15) else None
    if host_prefers_proxy(h):
        return discover_local_proxy(probe_ports=True, verify_live=True)
    return None


def remember_proxy_host(host: str, proxy_url: str) -> None:
    """Persist that `host` succeeded via `proxy_url` so future calls skip direct timeouts."""
    h = _normalize_host(host)
    normalized = normalize_proxy_url(proxy_url)
    if not h or not normalized:
        return
    with _lock:
        routes = _load_routes()
        routes["proxy_url"] = normalized
        routes.setdefault("proxy_hosts", {})[h] = {
            "via": "proxy",
            "updated_at": round(time.time(), 3),
        }
        _save_routes(routes)


def forget_proxy(proxy_url: str | None = None) -> None:
    """Clear stale cached proxy endpoint if it stops responding."""
    global _cached_ports
    with _lock:
        _cached_ports = (0.0, ())
        routes = _load_routes()
        if proxy_url is None or routes.get("proxy_url") == normalize_proxy_url(proxy_url):
            routes["proxy_url"] = None
            _save_routes(routes)


def merge_no_proxy(existing: str | None) -> str:
    """Ensure loopback addresses remain excluded from outbound proxying."""
    items = [p.strip() for p in (existing or "").split(",") if p.strip()]
    for required in ("127.0.0.1", "localhost", "::1"):
        if required not in items:
            items.append(required)
    return ",".join(items)


def proxy_env_overlay(base_env: dict[str, str] | None = None, *, probe_ports: bool = False) -> dict[str, str]:
    """Return proxy env vars to merge into local subprocesses (git/pip/curl/uv)."""
    env = base_env if base_env is not None else os.environ
    existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy")
    if any(normalize_proxy_url(env.get(k)) for k in _PROXY_ENV_KEYS):
        no_proxy = merge_no_proxy(existing_no_proxy)
        return {"NO_PROXY": no_proxy, "no_proxy": no_proxy}

    proxy = discover_local_proxy(probe_ports=probe_ports, verify_live=True)
    if not proxy:
        return {}
    no_proxy = merge_no_proxy(existing_no_proxy)
    return {
        "HTTP_PROXY": proxy,
        "HTTPS_PROXY": proxy,
        "http_proxy": proxy,
        "https_proxy": proxy,
        "NO_PROXY": no_proxy,
        "no_proxy": no_proxy,
    }


def build_proxy_env(
    base_env: dict[str, str] | None = None,
    *,
    proxy_url: str | None = None,
    probe_ports: bool = False,
) -> dict[str, str]:
    """Build a complete subprocess env with optional explicit proxy or live overlay."""
    env = dict(os.environ if base_env is None else base_env)
    if proxy_url:
        no_proxy = merge_no_proxy(env.get("NO_PROXY") or env.get("no_proxy"))
        env.update(
            HTTP_PROXY=proxy_url,
            HTTPS_PROXY=proxy_url,
            http_proxy=proxy_url,
            https_proxy=proxy_url,
            NO_PROXY=no_proxy,
            no_proxy=no_proxy,
        )
    else:
        env.update(proxy_env_overlay(env, probe_ports=probe_ports))
    return env


def run_with_proxy_fallback(
    host: str,
    attempt: Callable[[str | None], _T],
    *,
    is_success: Callable[[_T], bool] | None = None,
) -> _T:
    """Run `attempt(proxy_url)` with remembered-proxy preference and candidate fallback.

    On success via a proxy, remembers `(host -> proxy)` persistently. Re-raises the
    initial exception (or returns the last result when `is_success` is given) if all
    attempts fail.
    """
    preferred = preferred_proxy_for_host(host)
    tried: set[str | None] = {preferred}
    first_error: Exception | None = None
    last_result = None

    try:
        result = attempt(preferred)
        if is_success is None or is_success(result):
            if preferred:
                remember_proxy_host(host, preferred)
            return result
        last_result = result
    except Exception as exc:
        first_error = exc

    for cand in discover_candidate_proxies():
        if cand in tried:
            continue
        tried.add(cand)
        try:
            result = attempt(cand)
            if is_success is None or is_success(result):
                remember_proxy_host(host, cand)
                return result
            last_result = result
        except Exception:
            continue

    if is_success is not None and last_result is not None:
        return last_result
    assert first_error is not None
    raise first_error
