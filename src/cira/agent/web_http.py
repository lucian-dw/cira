"""Bounded, SSRF-safe async HTTP client, domain hygiene, and rate limiting for web tools.

Zero third-party dependencies beyond CIRA's existing `httpx[socks,http2]` core requirement.
Designed for academic desktop environments (including campus HTTP/SOCKS proxies and
Clash/Mihomo TUN Fake-IP routing) while strictly blocking SSRF to private networks,
loopback services, and cloud metadata endpoints (including Alibaba Cloud 100.64.0.0/10).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import ipaddress
import re
import socket
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
import urllib.request

import httpx

from .. import net_proxy

USER_AGENT = "CIRA-Research-Agent/1.0 (+https://github.com/lucian-dw/cira)"
ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 5
MAX_HTML_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
DEFAULT_TIMEOUT = 15.0

# Explicit non-public IP ranges blocked on all connections.
# Includes RFC 6598 CGNAT (100.64.0.0/10), which covers Alibaba Cloud IMDS (100.100.100.200)
# and Tailscale internal meshes that Python's ipaddress.is_private does NOT flag.
_DENIED_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
        "2001:db8::/32",
    )
)

# RFC 2544 benchmark range used by Clash/Mihomo TUN Fake-IP in campus/proxy setups.
# Blocked for literal IP URLs, permitted only when OS DNS resolves a valid public domain.
_FAKE_IP_TUN_NET = ipaddress.ip_network("198.18.0.0/15")

_TRACKING_QUERY_PREFIXES = ("utm_",)
_TRACKING_QUERY_KEYS = frozenset({"fbclid", "gclid", "spm", "ref_src", "msclkid", "mc_cid", "mc_eid"})

# High-noise SEO farms, scraper mirrors, and login-walled aggregators filtered before context.
SPAM_DOMAINS = frozenset(
    {
        "csdn.net",
        "360doc.com",
        "wenku.baidu.com",
        "baijiahao.baidu.com",
        "jianshu.com",
        "51cto.com",
        "juejin.cn",
        "zhihu.com",
        "pinterest.com",
        "quora.com",
        "scribd.com",
        "coursehero.com",
        "chegg.com",
        "studocu.com",
        "programmersought.com",
        "gitmemory.com",
        "giters.com",
        "codegrepper.com",
        "researchgate.net",
        "academia.edu",
        "w3schools.com",
        "tutorialspoint.com",
        "javatpoint.com",
        "geeksforgeeks.org",
        "medium.com",
    }
)

# Scholarly, official documentation, and primary code hosts allowed at R0 without friction.
TRUSTED_RESEARCH_HOSTS = frozenset(
    {
        "arxiv.org",
        "export.arxiv.org",
        "ar5iv.labs.arxiv.org",
        "openreview.net",
        "api.crossref.org",
        "doi.org",
        "dx.doi.org",
        "github.com",
        "raw.githubusercontent.com",
        "api.github.com",
        "huggingface.co",
        "pytorch.org",
        "docs.pytorch.org",
        "scipy.org",
        "docs.scipy.org",
        "numpy.org",
        "scikit-image.org",
        "matplotlib.org",
        "readthedocs.io",
        "readthedocs.org",
        "wikipedia.org",
        "en.wikipedia.org",
        "zh.wikipedia.org",
        "ieee.org",
        "ieeexplore.ieee.org",
        "siam.org",
        "epubs.siam.org",
        "iopscience.iop.org",
        "nature.com",
        "science.org",
        "springer.com",
        "link.springer.com",
        "sciencedirect.com",
        "optica.org",
        "opg.optica.org",
        "pubmed.ncbi.nlm.nih.gov",
        "pmc.ncbi.nlm.nih.gov",
        "mlr.press",
        "proceedings.mlr.press",
        "thecvf.com",
        "openaccess.thecvf.com",
        "aclanthology.org",
        "pypi.org",
        "docs.python.org",
        "stackoverflow.com",
        "stackexchange.com",
        "deepinv.github.io",
        "pylops.readthedocs.io",
        "astra-toolbox.com",
    }
)

_TRUSTED_TLDS = (".edu", ".ac.uk", ".ac.cn", ".gov")

_SECRET_QUERY_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]+KEY-----"),
    re.compile(r"[A-Za-z]:\\(?:Users|Windows|Program Files)\\", re.IGNORECASE),
    re.compile(r"(?:^|\s)/(?:Users|home|etc|var|root)/[^\s]{3,}"),
)


@dataclass
class WebResponse:
    url: str
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    truncated: bool = False
    redirects: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)


def normalize_host(host: str | None) -> str:
    return (host or "").strip().lower().rstrip(".")


def _host_matches_set(host: str, domain_set: frozenset[str]) -> bool:
    host = normalize_host(host)
    if not host:
        return False
    if host in domain_set:
        return True
    parts = host.split(".")
    for i in range(1, len(parts) - 1):
        if ".".join(parts[i:]) in domain_set:
            return True
    return False


def is_spam_host(host: str | None) -> bool:
    return _host_matches_set(host or "", SPAM_DOMAINS)


def is_trusted_research_host(host: str | None) -> bool:
    h = normalize_host(host)
    if not h:
        return False
    if _host_matches_set(h, TRUSTED_RESEARCH_HOSTS):
        return True
    return any(h.endswith(suffix) for suffix in _TRUSTED_TLDS)


def sanitize_search_query(query: str) -> str:
    cleaned = " ".join((query or "").split()).strip()
    if not cleaned:
        raise ValueError("Search query must not be empty")
    if len(cleaned) > 240:
        raise ValueError("Search query exceeds 240 characters")
    for pattern in _SECRET_QUERY_PATTERNS:
        if pattern.search(cleaned):
            raise ValueError("Search query appears to contain local paths or credentials and was blocked")
    return cleaned


def _parse_ip(host: str):
    bare = host.strip("[]")
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_denied_ip(ip_obj, *, allow_fake_ip_tun: bool = False) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if any(ip_obj in net for net in _DENIED_NETWORKS):
        return True
    if ip_obj in _FAKE_IP_TUN_NET:
        return not allow_fake_ip_tun
    return not ip_obj.is_global


def canonicalize_url(raw_url: str, *, keep_fragment: bool = False) -> str:
    value = (raw_url or "").strip()
    if not value or len(value) > MAX_URL_LENGTH:
        raise ValueError("URL must be non-empty and at most 2048 characters")
    parsed = urlsplit(value)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"Unsupported URL scheme: {scheme or '(empty)'}; only http/https allowed")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not allowed")
    host = normalize_host(parsed.hostname)
    if not host:
        raise ValueError("URL is missing a hostname")
    if (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
        or ("." not in host and ":" not in host)
    ):
        raise ValueError(f"Non-public hostname is not allowed: {host}")
    port = parsed.port
    if port is not None and port not in ALLOWED_PORTS:
        raise ValueError(f"Port {port} is not allowed; only 80 and 443 are permitted")
    literal_ip = _parse_ip(host)
    if literal_ip is not None and is_denied_ip(literal_ip, allow_fake_ip_tun=False):
        raise ValueError(f"Non-public IP address is not allowed: {host}")

    # Strip pure tracking params while keeping content-selecting query parameters intact.
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_QUERY_KEYS
        and not any(k.lower().startswith(p) for p in _TRACKING_QUERY_PREFIXES)
    ]
    netloc = host if (port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443)) else f"{host}:{port}"
    fragment = parsed.fragment if keep_fragment else ""
    return urlunsplit((scheme, netloc, parsed.path or "/", urlencode(kept_params, doseq=True), fragment))


def has_outbound_proxy(url: str) -> bool:
    """Return True iff httpx(trust_env=True) would route `url` through a proxy (honoring scheme and NO_PROXY)."""
    try:
        from httpx._utils import URLPattern, get_environment_proxies

        target = httpx.URL(url)
        mounts = {URLPattern(key): val for key, val in get_environment_proxies().items()}
        for pattern, proxy_url in sorted(mounts.items()):
            if pattern.matches(target):
                return bool(proxy_url)
        return False
    except Exception:
        parsed = urlsplit(url)
        host = normalize_host(parsed.hostname)
        if host and urllib.request.proxy_bypass(host):
            return False
        proxies = urllib.request.getproxies()
        scheme = parsed.scheme.lower()
        return bool(proxies.get(scheme) or proxies.get("all"))


async def validate_url_target(
    url: str,
    *,
    check_dns: bool | None = None,
    allow_proxy_hosts: frozenset[str] | set[str] = frozenset(),
    proxy_active: bool | None = None,
) -> tuple[str, str]:
    """Validate URL syntax, port, proxy boundary, and resolved IP addresses against SSRF rules."""
    clean = canonicalize_url(url, keep_fragment=False)
    parsed = urlsplit(clean)
    host = normalize_host(parsed.hostname)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    is_proxied = has_outbound_proxy(clean) if proxy_active is None else proxy_active
    literal_ip = _parse_ip(host)
    if literal_ip is not None:
        if is_denied_ip(literal_ip, allow_fake_ip_tun=False):
            raise ValueError(f"Non-public IP address is not allowed: {host}")
        if is_proxied and host not in allow_proxy_hosts:
            raise ValueError(f"Literal IP URL {host!r} is blocked while an outbound proxy is active")
        return clean, host

    if is_proxied and not is_trusted_research_host(host) and host not in allow_proxy_hosts:
        raise ValueError(
            f"Arbitrary non-research host {host!r} cannot be SSRF-verified through an outbound proxy; "
            "only fixed trusted research hosts are permitted when a proxy is active."
        )

    should_check_dns = (not is_proxied) if check_dns is None else check_dns
    if should_check_dns:
        try:
            infos = await asyncio.to_thread(socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve hostname {host}: {exc}") from exc
        if not infos:
            raise ValueError(f"No DNS records resolved for {host}")
        for info in infos:
            ip_str = info[4][0]
            ip_obj = _parse_ip(ip_str)
            if ip_obj is None or is_denied_ip(ip_obj, allow_fake_ip_tun=True):
                raise ValueError(f"Hostname {host} resolved to disallowed non-public IP {ip_str}")
    return clean, host


class HostRateLimiter:
    """Process-wide async serial rate limiter (used for arXiv's 3-second TOU spacing)."""

    def __init__(self, min_interval_seconds: float = 3.1):
        self.min_interval = min_interval_seconds
        self._lock: asyncio.Lock | None = None
        self._last_at: float = 0.0

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def wait(self) -> None:
        async with self._get_lock():
            now = time.monotonic()
            gap = self.min_interval - (now - self._last_at)
            if gap > 0 and self._last_at > 0:
                await asyncio.sleep(gap)
            self._last_at = time.monotonic()


class CircuitBreaker:
    """Simple per-source cooldown when a zero-key endpoint returns bot challenges or 429s."""

    def __init__(self, cooldown_seconds: float = 600.0):
        self.cooldown = cooldown_seconds
        self._until: dict[str, float] = {}

    def is_open(self, key: str) -> bool:
        return time.monotonic() < self._until.get(key, 0.0)

    def trip(self, key: str, *, cooldown_seconds: float | None = None) -> None:
        self._until[key] = time.monotonic() + (cooldown_seconds or self.cooldown)

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._until.clear()
        else:
            self._until.pop(key, None)


ARXIV_RATE_LIMITER = HostRateLimiter(3.1)
WEB_CIRCUIT_BREAKER = CircuitBreaker(600.0)


def _verify_connected_peer(
    response: httpx.Response, host: str, url: str, *, proxy_active: bool | None = None
) -> None:
    """Guard against DNS rebinding on direct connections by verifying the connected peer IP."""
    if (has_outbound_proxy(url) if proxy_active is None else proxy_active):
        return
    stream = response.extensions.get("network_stream")
    if stream is None or not hasattr(stream, "get_extra_info"):
        return
    peer = None
    for key in ("server_addr", "peername"):
        try:
            peer = stream.get_extra_info(key)
        except Exception:
            peer = None
        if peer:
            break
    if not peer:
        try:
            sock = stream.get_extra_info("socket")
            if sock is not None and hasattr(sock, "getpeername"):
                peer = sock.getpeername()
        except Exception:
            peer = None
    if not peer or not isinstance(peer, tuple) or not peer[0]:
        return
    peer_ip = _parse_ip(str(peer[0]))
    if peer_ip is None or is_denied_ip(peer_ip, allow_fake_ip_tun=True):
        raise ValueError(f"Connected peer IP {peer[0]} for {host} is disallowed by SSRF policy")


async def _execute_fetch(
    url: str,
    *,
    req_headers: dict[str, str],
    timeout: float,
    max_bytes: int,
    client: httpx.AsyncClient | None,
    check_dns: bool | None,
    allow_proxy_hosts: frozenset[str] | set[str],
    proxy_url: str | None = None,
) -> WebResponse:
    proxy_flag = True if proxy_url else None
    current, host = await validate_url_target(
        url,
        check_dns=check_dns,
        allow_proxy_hosts=allow_proxy_hosts,
        proxy_active=proxy_flag,
    )
    redirects: list[str] = []
    owns_client = client is None
    if owns_client:
        client_kwargs = {
            "follow_redirects": False,
            "timeout": httpx.Timeout(timeout, connect=min(timeout, 8.0)),
            "http2": False,
            "trust_env": proxy_url is None,
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url
        client = httpx.AsyncClient(**client_kwargs)
    try:
        headers_copy = dict(req_headers)
        for _ in range(MAX_REDIRECTS + 1):
            if host == "export.arxiv.org":
                await ARXIV_RATE_LIMITER.wait()
            async with client.stream("GET", current, headers=headers_copy) as response:
                _verify_connected_peer(response, host, current, proxy_active=proxy_flag)
                if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("location"):
                    if len(redirects) >= MAX_REDIRECTS:
                        raise ValueError(f"Too many redirects (>{MAX_REDIRECTS}) fetching {url}")
                    next_raw = urljoin(current, response.headers["location"])
                    redirects.append(current)
                    current, host = await validate_url_target(
                        next_raw,
                        check_dns=check_dns,
                        allow_proxy_hosts=allow_proxy_hosts,
                        proxy_active=proxy_flag,
                    )
                    # Never forward any auth/custom headers across hosts.
                    headers_copy.pop("Authorization", None)
                    headers_copy.pop("Cookie", None)
                    continue

                content_type = response.headers.get("content-type", "")
                cap = MAX_PDF_BYTES if "application/pdf" in content_type.lower() else max_bytes
                chunks: list[bytes] = []
                total = 0
                truncated = False
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = cap - total
                    if remaining <= 0:
                        truncated = True
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        total += remaining
                        truncated = True
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                return WebResponse(
                    url=url,
                    final_url=current,
                    status_code=response.status_code,
                    content_type=content_type,
                    body=b"".join(chunks),
                    truncated=truncated,
                    redirects=redirects,
                    headers={k.lower(): v for k, v in response.headers.items()},
                )
        raise ValueError(f"Exceeded redirect limit fetching {url}")
    finally:
        if owns_client:
            await client.aclose()


async def fetch_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = MAX_HTML_BYTES,
    client: httpx.AsyncClient | None = None,
    check_dns: bool | None = None,
    allow_proxy_hosts: frozenset[str] | set[str] = frozenset(),
) -> WebResponse:
    """Fetch a public HTTP(S) resource with SSRF checks and automatic local proxy fallback."""
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/pdf,application/json,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        **(headers or {}),
    }
    if client is not None:
        return await _execute_fetch(
            url,
            req_headers=req_headers,
            timeout=timeout,
            max_bytes=max_bytes,
            client=client,
            check_dns=check_dns,
            allow_proxy_hosts=allow_proxy_hosts,
        )

    clean = canonicalize_url(url, keep_fragment=False)
    host = normalize_host(urlsplit(clean).hostname)
    proxy_eligible = is_trusted_research_host(host) or host in allow_proxy_hosts

    # Fast path for hosts previously learned to require the local proxy.
    remembered_proxy = None
    if proxy_eligible and not has_outbound_proxy(clean) and net_proxy.host_prefers_proxy(host):
        remembered_proxy = await asyncio.to_thread(net_proxy.preferred_proxy_for_host, host)
        if remembered_proxy:
            try:
                return await _execute_fetch(
                    url,
                    req_headers=req_headers,
                    timeout=timeout,
                    max_bytes=max_bytes,
                    client=None,
                    check_dns=check_dns,
                    allow_proxy_hosts=allow_proxy_hosts,
                    proxy_url=remembered_proxy,
                )
            except (httpx.ProxyError, httpx.ConnectError, httpx.TimeoutException):
                # Proxy may have been stopped; clear stale cache and fall back to direct/rediscovery.
                net_proxy.forget_proxy(remembered_proxy)

    try:
        return await _execute_fetch(
            url,
            req_headers=req_headers,
            timeout=timeout,
            max_bytes=max_bytes,
            client=None,
            check_dns=check_dns,
            allow_proxy_hosts=allow_proxy_hosts,
        )
    except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError) as direct_err:
        if not proxy_eligible or has_outbound_proxy(clean):
            raise
        candidates = await asyncio.to_thread(net_proxy.discover_candidate_proxies)
        for cand in candidates:
            if cand == remembered_proxy:
                continue
            try:
                response = await _execute_fetch(
                    url,
                    req_headers=req_headers,
                    timeout=timeout,
                    max_bytes=max_bytes,
                    client=None,
                    check_dns=check_dns,
                    allow_proxy_hosts=allow_proxy_hosts,
                    proxy_url=cand,
                )
                net_proxy.remember_proxy_host(host, cand)
                return response
            except (httpx.ProxyError, httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                continue
        raise direct_err
