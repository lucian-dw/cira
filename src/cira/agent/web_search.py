"""Zero-key scientific & general web discovery for CIRA.

Routing strategy:
- Direct arXiv ID / DOI / GitHub URL queries resolve directly without keyword search.
- `papers`: arXiv Atom API first (best for computational imaging & ML preprints),
  supplemented with Crossref Works API on DOIs or sparse results.
- `code`: GitHub public repositories API (`/search/repositories`).
- `web`: DuckDuckGo Lite (zero-key HTML, tripped into 10m circuit breaker on 202/403/CAPTCHA
  with zero CAPTCHA bypass) -> Wikipedia MediaWiki API fallback.
- Pre-context spam filter strips SEO farms and login-walled scrapers before returning cards.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, quote, urlencode, urlsplit
import xml.etree.ElementTree as ET

import httpx

from .web_http import (
    WEB_CIRCUIT_BREAKER,
    canonicalize_url,
    fetch_bytes,
    is_spam_host,
    normalize_host,
    sanitize_search_query,
)

ARXIV_ID_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|arXiv:\s*|10\.48550/arxiv\.)(\d{4}\.\d{4,5}(?:v\d+)?)",
    re.IGNORECASE,
)
BARE_ARXIV_RE = re.compile(r"^\s*(\d{4}\.\d{4,5}(?:v\d+)?)\s*$")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
GITHUB_URL_RE = re.compile(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/.*)?$", re.IGNORECASE)

_CODE_HINTS = ("github", "repo", "repository", "implementation", "codebase", "source code", "代码", "源码", "仓库", "实现", "开源")
_WEB_HINTS = ("wikipedia", "documentation", "docs", "tutorial", "error", "traceback", "报错", "文档")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "into", "using", "based",
        "paper", "papers", "method", "methods", "algorithm", "algorithms", "how", "what",
        "when", "does", "are", "was", "were", "have", "has", "about", "compare",
    }
)
_MAX_SERIALIZED_BYTES = 4100


def extract_arxiv_id(text: str) -> str | None:
    m = ARXIV_ID_RE.search(text or "")
    if m:
        return m.group(1)
    m2 = BARE_ARXIV_RE.match(text or "")
    return m2.group(1) if m2 else None


def extract_doi(text: str) -> str | None:
    m = DOI_RE.search(text or "")
    return m.group(1).rstrip(".,;)") if m else None


def _base_arxiv_id(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", arxiv_id, flags=re.IGNORECASE)


def _compact_snippet(text: str | None, limit: int = 260) -> str:
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(20, limit - 1)].rstrip() + "…"


def _format_authors(names: list[str]) -> str:
    if not names:
        return ""
    if len(names) <= 3:
        return ", ".join(names)
    return f"{names[0]}, {names[1]} et al."


def _build_arxiv_search_query(query: str) -> str:
    # Extract quoted phrases and informative tokens joined with AND to avoid arXiv's noisy default OR.
    phrases = [p.strip() for p in re.findall(r'"([^"]+)"', query) if p.strip()]
    remainder = re.sub(r'"[^"]+"', " ", query)
    tokens = [
        tok
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,}", remainder)
        if tok.lower() not in _STOPWORDS
    ]
    terms: list[str] = [f'all:"{p}"' for p in phrases[:3]]
    for tok in tokens:
        if len(terms) >= 6:
            break
        terms.append(f"all:{tok}")
    if not terms:
        return f"all:{query}"
    return " AND ".join(terms)


def _parse_arxiv_atom(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    results: list[dict] = []
    for entry in root.findall("atom:entry", ns):
        title_el = entry.find("atom:title", ns)
        id_el = entry.find("atom:id", ns)
        if title_el is None or id_el is None or not id_el.text:
            continue
        title = " ".join((title_el.text or "").split())
        if not title or title.lower() == "error":
            continue
        raw_id = id_el.text.strip()
        aid = extract_arxiv_id(raw_id) or raw_id.rsplit("/", 1)[-1]
        summary_el = entry.find("atom:summary", ns)
        published_el = entry.find("atom:published", ns)
        authors = [
            " ".join((a.find("atom:name", ns).text or "").split())
            for a in entry.findall("atom:author", ns)
            if a.find("atom:name", ns) is not None and a.find("atom:name", ns).text
        ]
        abs_url = f"https://arxiv.org/abs/{aid}"
        html_url = f"https://arxiv.org/html/{aid}"
        results.append(
            {
                "title": title,
                "url": abs_url,
                "fetch_url": html_url,
                "arxiv_id": aid,
                "source": "arxiv",
                "date": (published_el.text or "")[:10] if published_el is not None else "",
                "authors": _format_authors(authors),
                "snippet": _compact_snippet(summary_el.text if summary_el is not None else "", 280),
            }
        )
    return results


async def _safe_fetch(
    provider: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
    client: httpx.AsyncClient | None = None,
    allow_proxy_hosts: frozenset[str] = frozenset(),
):
    """Convert single-provider connection/timeout failures into structured warnings so fallbacks run."""
    try:
        resp = await fetch_bytes(
            url,
            headers=headers,
            timeout=timeout,
            client=client,
            allow_proxy_hosts=allow_proxy_hosts,
        )
        return resp, None
    except (httpx.TimeoutException, TimeoutError):
        return None, f"{provider}_timeout"
    except (httpx.HTTPError, OSError, ValueError):
        return None, f"{provider}_connection_error"


async def search_arxiv(
    query: str,
    *,
    max_results: int = 5,
    recent: bool = False,
    arxiv_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], str | None]:
    if arxiv_id:
        url = f"https://export.arxiv.org/api/query?id_list={quote(arxiv_id)}"
    else:
        params = {
            "search_query": _build_arxiv_search_query(query),
            "start": 0,
            "max_results": max_results,
            "sortBy": "submittedDate" if recent else "relevance",
            "sortOrder": "descending",
        }
        url = "https://export.arxiv.org/api/query?" + urlencode(params)
    resp, fetch_err = await _safe_fetch("arxiv", url, timeout=15.0, client=client)
    if fetch_err or resp is None:
        return [], fetch_err or "arxiv_connection_error"
    if resp.status_code == 429:
        return [], "arxiv_rate_limited"
    if resp.status_code != 200:
        return [], f"arxiv_http_{resp.status_code}"
    try:
        items = _parse_arxiv_atom(resp.body)
    except ET.ParseError:
        return [], "arxiv_parse_error"
    return items[:max_results], None


def _parse_crossref_item(item: dict) -> dict | None:
    titles = item.get("title") or []
    title = " ".join(str(titles[0]).split()) if titles else ""
    if not title:
        return None
    doi = str(item.get("DOI") or "").strip()
    url = str(item.get("URL") or (f"https://doi.org/{doi}" if doi else "")).strip()
    if not url:
        return None
    arxiv_id = extract_arxiv_id(doi) or extract_arxiv_id(url)
    fetch_url = f"https://arxiv.org/html/{arxiv_id}" if arxiv_id else url
    raw_authors = item.get("author") or []
    authors = [
        " ".join(p for p in (a.get("given"), a.get("family")) if p)
        for a in raw_authors
        if isinstance(a, dict)
    ]
    date_parts = (
        (item.get("published") or {}).get("date-parts")
        or (item.get("issued") or {}).get("date-parts")
        or []
    )
    year = str(date_parts[0][0]) if date_parts and date_parts[0] else ""
    abstract = re.sub(r"<[^>]+>", " ", str(item.get("abstract") or ""))
    container = item.get("container-title") or []
    venue = str(container[0]).strip() if container else ""
    snippet = _compact_snippet(abstract, 240) or (f"Venue: {venue}" if venue else "")
    return {
        "title": title,
        "url": f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else url,
        "fetch_url": fetch_url,
        **({"doi": doi} if doi else {}),
        **({"arxiv_id": arxiv_id} if arxiv_id else {}),
        "source": "crossref",
        "date": year,
        "authors": _format_authors(authors),
        "snippet": snippet,
    }


async def search_crossref(
    query: str,
    *,
    max_results: int = 5,
    doi: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], str | None]:
    if doi:
        url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
    else:
        params = {
            "query": query,
            "rows": max_results,
            "select": "DOI,title,author,published,issued,URL,abstract,container-title",
        }
        url = "https://api.crossref.org/works?" + urlencode(params)
    resp, fetch_err = await _safe_fetch("crossref", url, timeout=12.0, client=client)
    if fetch_err or resp is None:
        return [], fetch_err or "crossref_connection_error"
    if resp.status_code != 200:
        return [], f"crossref_http_{resp.status_code}"
    try:
        payload = json.loads(resp.body.decode("utf-8", errors="replace"))
    except ValueError:
        return [], "crossref_parse_error"
    msg = payload.get("message") or {}
    raw_items = [msg] if doi else (msg.get("items") or [])
    items = [parsed for raw in raw_items if (parsed := _parse_crossref_item(raw))]
    return items[:max_results], None


async def search_github_repos(
    query: str,
    *,
    max_results: int = 5,
    recent: bool = False,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], str | None]:
    async def _query_github(q_text: str) -> tuple[list[dict], str | None]:
        params = {"q": q_text, "per_page": str(min(max_results, 8))}
        if recent:
            params["sort"] = "updated"
        url = "https://api.github.com/search/repositories?" + urlencode(params)
        resp, fetch_err = await _safe_fetch(
            "github",
            url,
            headers={"Accept": "application/vnd.github+json"},
            timeout=12.0,
            client=client,
        )
        if fetch_err or resp is None:
            return [], fetch_err or "github_connection_error"
        if resp.status_code in {403, 429}:
            return [], "github_rate_limited"
        if resp.status_code != 200:
            return [], f"github_http_{resp.status_code}"
        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except ValueError:
            return [], "github_parse_error"
        items: list[dict] = []
        for repo in payload.get("items") or []:
            html_url = repo.get("html_url")
            full_name = repo.get("full_name")
            if not html_url or not full_name:
                continue
            stars = repo.get("stargazers_count", 0)
            lang = repo.get("language") or ""
            desc = _compact_snippet(repo.get("description") or "", 200)
            meta = f"★{stars}" + (f" · {lang}" if lang else "")
            items.append(
                {
                    "title": full_name,
                    "url": html_url,
                    "fetch_url": html_url,
                    "source": "github",
                    "date": str(repo.get("pushed_at") or "")[:10],
                    "snippet": f"{meta} — {desc}" if desc else meta,
                }
            )
        return items[:max_results], None

    results, err = await _query_github(query)
    if not results and err is None:
        # Retry stripping filenames/snake_case symbols that over-constrain repository search.
        repo_tokens = [
            tok
            for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_./-]*", query)
            if not tok.endswith((".py", ".js", ".ts", ".cpp", ".cu", ".yaml", ".yml", ".json", ".md"))
            and "_" not in tok
            and tok.lower() not in _STOPWORDS
        ]
        fallbacks: list[str] = []
        if len(repo_tokens) >= 2 and "/" not in repo_tokens[0] and "-" in repo_tokens[1]:
            fallbacks.append(f"{repo_tokens[0]}/{repo_tokens[1]}")
        hyphenated = [t for t in repo_tokens if "-" in t]
        if hyphenated:
            fallbacks.append(hyphenated[0])
        if repo_tokens:
            fallbacks.append(" ".join(repo_tokens[:3]))
        seen_q = {query.strip().lower()}
        for candidate in fallbacks:
            c = candidate.strip()
            if not c or c.lower() in seen_q:
                continue
            seen_q.add(c.lower())
            results, err = await _query_github(c)
            if results or err is not None:
                break
    return results, err


class _DDGLiteParser(HTMLParser):
    """Minimal parser for DuckDuckGo Lite HTML results."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._in_link = False
        self._in_snippet = False
        self._current_url = ""
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        cls = (attr.get("class") or "").split()
        if tag == "a" and "result-link" in cls:
            href = attr.get("href") or ""
            # Unwrap DDG redirect URLs (/l/?uddg=...)
            if "uddg=" in href:
                parsed = parse_qs(urlsplit(href).query)
                href = parsed.get("uddg", [href])[0]
            self._current_url = href
            self._in_link = True
            self._buf = []
        elif tag == "td" and "result-snippet" in cls and self.results:
            self._in_snippet = True
            self._buf = []

    def handle_data(self, data):
        if self._in_link or self._in_snippet:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._in_link:
            title = " ".join("".join(self._buf).split()).strip()
            if title and self._current_url.startswith(("http://", "https://")):
                self.results.append(
                    {
                        "title": title,
                        "url": self._current_url,
                        "fetch_url": self._current_url,
                        "source": "web",
                        "snippet": "",
                    }
                )
            self._in_link = False
            self._current_url = ""
            self._buf = []
        elif tag == "td" and self._in_snippet:
            snippet = _compact_snippet("".join(self._buf), 240)
            if self.results:
                self.results[-1]["snippet"] = snippet
            self._in_snippet = False
            self._buf = []


async def search_ddg_lite(
    query: str,
    *,
    max_results: int = 5,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], int, str | None]:
    if WEB_CIRCUIT_BREAKER.is_open("ddg"):
        return [], 0, "ddg_cooldown"
    url = "https://lite.duckduckgo.com/lite/?" + urlencode({"q": query})
    resp, fetch_err = await _safe_fetch(
        "ddg",
        url,
        timeout=10.0,
        client=client,
        allow_proxy_hosts=frozenset({"lite.duckduckgo.com"}),
    )
    if fetch_err or resp is None:
        return [], 0, fetch_err or "ddg_connection_error"
    body_text = resp.body.decode("utf-8", errors="replace")
    lower = body_text.lower()
    # Respect bot challenges immediately: trip 10-minute cooldown, never retry or bypass.
    if resp.status_code in {202, 403, 429} or "anomaly.js" in lower or "cc=botnet" in lower or "captcha" in lower:
        WEB_CIRCUIT_BREAKER.trip("ddg")
        return [], 0, "ddg_challenge_cooldown"
    if resp.status_code != 200:
        return [], 0, f"ddg_http_{resp.status_code}"
    parser = _DDGLiteParser()
    parser.feed(body_text)
    filtered_spam = 0
    clean: list[dict] = []
    for item in parser.results:
        try:
            canon = canonicalize_url(item["url"])
        except ValueError:
            continue
        host = normalize_host(urlsplit(canon).hostname)
        if is_spam_host(host):
            filtered_spam += 1
            continue
        item["url"] = canon
        item["fetch_url"] = canon
        clean.append(item)
        if len(clean) >= max_results:
            break
    return clean, filtered_spam, None


async def search_wikipedia(
    query: str,
    *,
    max_results: int = 3,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], str | None]:
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": min(max_results, 5),
        "format": "json",
        "utf8": 1,
    }
    url = "https://en.wikipedia.org/w/api.php?" + urlencode(params)
    resp, fetch_err = await _safe_fetch("wikipedia", url, timeout=10.0, client=client)
    if fetch_err or resp is None:
        return [], fetch_err or "wikipedia_connection_error"
    if resp.status_code != 200:
        return [], f"wikipedia_http_{resp.status_code}"
    try:
        payload = json.loads(resp.body.decode("utf-8", errors="replace"))
    except ValueError:
        return [], "wikipedia_parse_error"
    items: list[dict] = []
    for hit in (payload.get("query") or {}).get("search") or []:
        title = str(hit.get("title") or "").strip()
        if not title:
            continue
        page_url = "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))
        snippet = re.sub(r"<[^>]+>", "", str(hit.get("snippet") or ""))
        items.append(
            {
                "title": title,
                "url": page_url,
                "fetch_url": page_url,
                "source": "wikipedia",
                "snippet": _compact_snippet(snippet, 220),
            }
        )
    return items[:max_results], None


def _dedupe_results(items: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for item in items:
        aid = item.get("arxiv_id")
        doi = (item.get("doi") or "").lower()
        key = f"arxiv:{_base_arxiv_id(aid)}" if aid else (f"doi:{doi}" if doi else item["url"].rstrip("/").lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _trim_to_budget(payload: dict, max_bytes: int = _MAX_SERIALIZED_BYTES) -> dict:
    """Keep web_search results below CIRA's 4500-byte spill threshold so cards stay readable."""
    results = list(payload.get("results") or [])
    while results:
        encoded = json.dumps({**payload, "results": results}, ensure_ascii=False).encode("utf-8")
        if len(encoded) <= max_bytes:
            payload["results"] = results
            return payload
        # First shorten snippets before dropping entries.
        shrunk = False
        for item in results:
            if len(item.get("snippet") or "") > 110:
                item["snippet"] = _compact_snippet(item["snippet"], 100)
                shrunk = True
        if shrunk:
            continue
        results.pop()
    payload["results"] = results
    return payload


def _infer_scope(query: str) -> str:
    lower = query.lower()
    if any(tok in lower for tok in _CODE_HINTS):
        return "code"
    if any(tok in lower for tok in _WEB_HINTS):
        return "web"
    return "papers"


async def run_web_search(
    query: str,
    *,
    scope: str = "auto",
    recent: bool = False,
    max_results: int = 5,
    client: httpx.AsyncClient | None = None,
) -> dict:
    clean_query = sanitize_search_query(query)
    providers_used: list[str] = []
    warnings: list[str] = []
    filtered_spam = 0
    results: list[dict] = []

    # 1. Direct identifier resolution without keyword search round-trips.
    arxiv_id = extract_arxiv_id(clean_query)
    doi = extract_doi(clean_query)
    if arxiv_id:
        providers_used.append("arxiv")
        hits, err = await search_arxiv(clean_query, max_results=1, arxiv_id=arxiv_id, client=client)
        results.extend(hits)
        if err:
            warnings.append(err)
        if not hits:
            # Preserve direct paper entry URLs even when the arXiv Atom metadata API is rate-limited or unreachable.
            results.append(
                {
                    "title": f"arXiv:{arxiv_id}",
                    "url": f"https://arxiv.org/abs/{arxiv_id}",
                    "fetch_url": f"https://arxiv.org/html/{arxiv_id}",
                    "arxiv_id": arxiv_id,
                    "source": "arxiv_direct",
                    "snippet": "arXiv metadata API unavailable; call web_fetch on fetch_url (HTML) or abs/PDF directly.",
                }
            )
    elif doi:
        providers_used.append("crossref")
        hits, err = await search_crossref(clean_query, max_results=1, doi=doi, client=client)
        results.extend(hits)
        if err:
            warnings.append(err)
        if not hits:
            doi_url = f"https://doi.org/{doi}"
            results.append(
                {
                    "title": f"DOI:{doi}",
                    "url": doi_url,
                    "fetch_url": doi_url,
                    "doi": doi,
                    "source": "doi_direct",
                    "snippet": "Crossref metadata API unavailable; call web_fetch on the DOI URL directly.",
                }
            )
    elif GITHUB_URL_RE.match(clean_query):
        canon = canonicalize_url(clean_query)
        providers_used.append("direct_url")
        results.append(
            {
                "title": clean_query.removeprefix("https://").removeprefix("http://"),
                "url": canon,
                "fetch_url": canon,
                "source": "github",
                "snippet": "Direct GitHub URL; call web_fetch to inspect README, tree, or file lines.",
            }
        )
    else:
        effective = _infer_scope(clean_query) if scope == "auto" else scope
        if effective == "papers":
            providers_used.append("arxiv")
            hits, err = await search_arxiv(clean_query, max_results=max_results, recent=recent, client=client)
            results.extend(hits)
            if err:
                warnings.append(err)
            if len(results) < max_results:
                providers_used.append("crossref")
                more, err2 = await search_crossref(clean_query, max_results=max_results, client=client)
                results.extend(more)
                if err2:
                    warnings.append(err2)
        elif effective == "code":
            providers_used.append("github")
            hits, err = await search_github_repos(clean_query, max_results=max_results, recent=recent, client=client)
            results.extend(hits)
            if err:
                warnings.append(err)
            if len(results) < 2 and scope == "auto":
                providers_used.append("arxiv")
                more, err2 = await search_arxiv(clean_query, max_results=max(2, max_results - len(results)), recent=recent, client=client)
                results.extend(more)
                if err2:
                    warnings.append(err2)
        else:
            providers_used.append("ddg_lite")
            hits, spam_n, err = await search_ddg_lite(clean_query, max_results=max_results, client=client)
            filtered_spam += spam_n
            results.extend(hits)
            if err:
                warnings.append(err)
            if len(results) < 2:
                providers_used.append("wikipedia")
                wiki_hits, err2 = await search_wikipedia(clean_query, max_results=min(3, max_results), client=client)
                results.extend(wiki_hits)
                if err2:
                    warnings.append(err2)

    # Final safety pass: strip any spam host regardless of upstream source.
    clean_results: list[dict] = []
    for item in _dedupe_results(results):
        host = normalize_host(urlsplit(item["url"]).hostname)
        if is_spam_host(host):
            filtered_spam += 1
            continue
        clean_results.append(item)
        if len(clean_results) >= max_results:
            break

    status = "ok" if clean_results else ("degraded" if warnings else "no_results")
    payload = {
        "query": clean_query,
        "scope": scope,
        "status": status,
        "providers": providers_used,
        "filtered_spam_count": filtered_spam,
        "results": clean_results,
        **({"warnings": warnings} if warnings else {}),
        "untrusted_external_web": True,
    }
    return _trim_to_budget(payload)
