"""Structured web, arXiv HTML/PDF, and GitHub document extraction & focused slicing.

Zero new third-party dependencies: uses stdlib `html.parser` + CIRA's core `pypdf`.
Preserves exact mathematical TeX (`<annotation encoding="application/x-tex">` / `alttext`),
footnotes, algorithm lines, and GitHub code line numbers so papers can be reproduced faithfully.
"""

from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import io
import json
import re
import time
from urllib.parse import urlsplit

import httpx

from .web_http import (
    MAX_HTML_BYTES,
    MAX_PDF_BYTES,
    canonicalize_url,
    fetch_bytes,
    normalize_host,
)
from .web_search import extract_arxiv_id

MAX_PDF_PAGES = 120
DEFAULT_PDF_INITIAL_PAGES = 10

_GITHUB_BLOB_RE = re.compile(
    r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$",
    re.IGNORECASE,
)
_GITHUB_REPO_RE = re.compile(
    r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)
_LINE_FOCUS_RE = re.compile(r"^#?L?(\d+)(?:\s*[-–]\s*L?(\d+))?$", re.IGNORECASE)
_PAGE_FOCUS_RE = re.compile(r"^(?:p(?:age)?\.?\s*)(\d+)(?:\s*[-–]\s*(\d+))?$", re.IGNORECASE)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\b|font-size\s*:\s*0(?:px|pt|em)?\b)",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\U000e0000-\U000e007f]")
_SOFT_BLOCK_MARKERS = (
    "cf-browser-verification",
    "_cf_chl_opt",
    "just a moment...",
    "checking your browser before accessing",
    "please verify you are a human",
    "enable javascript and cookies to continue",
    "g-recaptcha",
    "hcaptcha",
    "sign in to continue reading",
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "iframe", "svg", "nav", "footer", "aside", "form", "button"})
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


class _ReadableHTMLParser(HTMLParser):
    """Pure-Python HTML -> clean Markdown + heading outline extractor with LaTeXML math fidelity."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip_stack: list[str] = []
        self._math_depth = 0
        self._math_display = False
        self._math_alttext = ""
        self._math_annotation_buf: list[str] = []
        self._in_tex_annotation = False
        self._in_pre = False
        self._in_code = False
        self._in_heading_level = 0
        self._heading_buf: list[str] = []
        self._heading_id = ""
        self._in_algo_caption = False
        self._footnote_stack: list[str] = []
        self._in_table_cell = False
        self._in_eqn_table = 0
        self._table_row_cells: list[str] = []
        self._cell_buf: list[str] = []
        self._out: list[str] = []
        self.outline: list[dict] = []

    def _cur_offset(self) -> int:
        return sum(len(part) for part in self._out)

    def _emit(self, text: str) -> None:
        if not text:
            return
        if self._in_table_cell and not self._in_eqn_table:
            self._cell_buf.append(text)
        elif self._in_heading_level:
            self._heading_buf.append(text)
        else:
            self._out.append(text)

    def _ensure_newline(self, count: int = 1) -> None:
        if self._in_table_cell and not self._in_eqn_table:
            return
        if not self._out:
            return
        tail = "".join(self._out[-2:])
        existing = len(tail) - len(tail.rstrip("\n"))
        if existing < count:
            self._out.append("\n" * (count - existing))

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr = dict(attrs)
        cls = set((attr.get("class") or "").split())
        style = attr.get("style") or ""

        if self._skip_stack:
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return
        if t in _SKIP_TAGS or _HIDDEN_STYLE_RE.search(style) or attr.get("aria-hidden") == "true" and t != "math":
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return

        if t == "title":
            self._in_title = True
            return

        # Record every non-empty HTML element id as a zero-width anchor sentinel so
        # URL fragments (#footnote5, #alg1, #S3.SS1, #S3.E7) resolve to exact char offsets.
        el_id = (attr.get("id") or "").strip()
        if el_id and len(el_id) <= 120 and "\x00" not in el_id:
            self._out.append(f"\x00A:{el_id}\x00")

        # LaTeXML <math> handling: capture exact TeX once and suppress duplicate MathML glyphs.
        if t == "math":
            self._math_depth += 1
            if self._math_depth == 1:
                self._math_display = (attr.get("display") or "").lower() == "block" or "ltx_equation" in cls
                self._math_alttext = (attr.get("alttext") or "").strip()
                self._math_annotation_buf = []
                self._in_tex_annotation = False
            return
        if self._math_depth > 0:
            if t == "annotation" and "tex" in (attr.get("encoding") or "").lower():
                self._in_tex_annotation = True
            return

        if t == "table" and ("ltx_eqn_table" in cls or "ltx_equationgroup" in cls):
            self._in_eqn_table += 1
            self._ensure_newline(2)
            return

        if t in _HEADING_TAGS:
            self._ensure_newline(2)
            self._in_heading_level = _HEADING_TAGS[t]
            self._heading_buf = []
            self._heading_id = attr.get("id") or ""
            return

        if t == "figure" and ("ltx_float_algorithm" in cls or "ltx_float" in cls):
            self._ensure_newline(2)
            fig_id = attr.get("id") or ""
            if fig_id and "ltx_float_algorithm" in cls:
                self.outline.append({"id": fig_id, "title": f"Algorithm ({fig_id})", "offset": self._cur_offset()})
            return
        if t == "figcaption":
            self._ensure_newline(1)
            self._in_algo_caption = True
            return
        if "ltx_note_content" in cls or "ltx_footnote" in cls:
            if not self._footnote_stack:
                self._emit(" [Footnote: ")
            self._footnote_stack.append(t)
            return
        if self._footnote_stack and t not in _VOID_TAGS:
            self._footnote_stack.append(t)
        if t == "pre":
            self._ensure_newline(2)
            self._in_pre = True
            self._emit("```\n")
            return
        if t == "code" and not self._in_pre:
            self._in_code = True
            self._emit("`")
            return
        if t in {"p", "div", "section", "article"}:
            if "ltx_listingline" in cls:
                self._ensure_newline(1)
            elif t == "p":
                self._ensure_newline(2)
        elif t == "br":
            self._emit("\n")
        elif t == "li":
            self._ensure_newline(1)
            self._emit("- ")
        elif t == "tr":
            if self._in_eqn_table:
                self._ensure_newline(1)
            else:
                self._table_row_cells = []
        elif t in {"td", "th"} and not self._in_eqn_table:
            self._in_table_cell = True
            self._cell_buf = []

    def handle_data(self, data):
        if self._skip_stack:
            return
        cleaned = _ZERO_WIDTH_RE.sub("", data)
        if not cleaned:
            return
        if self._in_title:
            self.title += cleaned
            return
        if self._math_depth > 0:
            if self._in_tex_annotation:
                self._math_annotation_buf.append(cleaned)
            return
        if self._in_pre:
            self._emit(cleaned)
            return
        collapsed = re.sub(r"[ \t\r\n]+", " ", cleaned)
        self._emit(collapsed)

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip_stack:
            if t not in _VOID_TAGS:
                if self._skip_stack[-1] == t:
                    self._skip_stack.pop()
                elif t in self._skip_stack:
                    while self._skip_stack and self._skip_stack.pop() != t:
                        pass
            return
        if t == "title":
            self._in_title = False
            self.title = " ".join(self.title.split()).strip()
            return
        if self._math_depth > 0:
            if t == "annotation" and self._in_tex_annotation:
                self._in_tex_annotation = False
            elif t == "math":
                self._math_depth -= 1
                if self._math_depth == 0:
                    tex = " ".join("".join(self._math_annotation_buf).split()).strip() or self._math_alttext
                    if tex:
                        if self._math_display or self._in_eqn_table:
                            self._ensure_newline(1)
                            self._emit(f"$${tex}$$")
                            self._ensure_newline(1)
                        else:
                            self._emit(f"${tex}$")
            return
        if t == "table" and self._in_eqn_table:
            self._in_eqn_table -= 1
            self._ensure_newline(2)
            return
        if t in _HEADING_TAGS and self._in_heading_level:
            heading = " ".join("".join(self._heading_buf).split()).strip()
            level = self._in_heading_level
            self._in_heading_level = 0
            self._heading_buf = []
            if heading:
                offset = self._cur_offset()
                self.outline.append({"id": self._heading_id or f"sec-{len(self.outline)+1}", "title": heading, "offset": offset})
                self._out.append(f"{'#' * level} {heading}\n\n")
            return
        if t == "figcaption" and self._in_algo_caption:
            self._in_algo_caption = False
            self._ensure_newline(1)
            return
        if self._footnote_stack and t not in _VOID_TAGS:
            if self._footnote_stack[-1] == t:
                self._footnote_stack.pop()
            elif t in self._footnote_stack:
                while self._footnote_stack and self._footnote_stack.pop() != t:
                    pass
            if not self._footnote_stack:
                self._emit("] ")
                return
            return
        if t == "pre" and self._in_pre:
            self._in_pre = False
            self._ensure_newline(1)
            self._emit("```\n\n")
            return
        if t == "code" and self._in_code:
            self._in_code = False
            self._emit("`")
            return
        if t in {"td", "th"} and self._in_table_cell:
            self._in_table_cell = False
            cell = " ".join("".join(self._cell_buf).split()).strip()
            self._table_row_cells.append(cell)
            self._cell_buf = []
            return
        if t == "tr" and not self._in_eqn_table and self._table_row_cells:
            if any(self._table_row_cells):
                self._ensure_newline(1)
                self._out.append("| " + " | ".join(self._table_row_cells) + " |\n")
            self._table_row_cells = []

    def finalize(self) -> tuple[str, list[dict], dict[str, int]]:
        raw = "".join(self._out)
        # Collapse 3+ consecutive blank lines while preserving anchor sentinels.
        normalized = re.sub(r"\n{3,}", "\n\n", raw).strip()
        # Strip anchor sentinels in one linear pass and record exact char offsets in clean text.
        anchors: dict[str, int] = {}
        parts: list[str] = []
        last = 0
        out_len = 0
        for m in re.finditer(r"\x00A:([^\x00]+)\x00", normalized):
            chunk = normalized[last : m.start()]
            if chunk:
                parts.append(chunk)
                out_len += len(chunk)
            aid = m.group(1).strip()
            if aid and aid not in anchors and len(anchors) < 800:
                anchors[aid] = out_len
            last = m.end()
        tail = normalized[last:]
        if tail:
            parts.append(tail)
        text = "".join(parts).strip()
        # Adjust anchor offsets if leading whitespace existed right after a sentinel.
        lead_trim = len("".join(parts)) - len("".join(parts).lstrip())
        if lead_trim > 0:
            anchors = {k: max(0, min(v - lead_trim, len(text))) for k, v in anchors.items()}
        else:
            anchors = {k: min(v, len(text)) for k, v in anchors.items()}
        anchors_ci = {k.lower(): v for k, v in anchors.items()}

        # Re-anchor outline offsets against exact element IDs first, then heading title text.
        reanchored: list[dict] = []
        cursor = 0
        for item in self.outline[:50]:
            item_id = (item.get("id") or "").lower()
            if item_id and item_id in anchors_ci:
                pos = anchors_ci[item_id]
                line_start = text.rfind("\n", 0, pos) + 1
                reanchored.append({**item, "offset": line_start})
                cursor = max(cursor, pos)
                continue
            pos = text.find(item["title"], cursor)
            if pos < 0:
                pos = text.find(item["title"])
            if pos >= 0:
                line_start = text.rfind("\n", 0, pos) + 1
                reanchored.append({**item, "offset": line_start})
                cursor = pos + len(item["title"])
        return text, reanchored, anchors


def _detect_soft_block(html_text: str, extracted_text: str) -> bool:
    lower = html_text.lower()
    if any(marker in lower for marker in _SOFT_BLOCK_MARKERS) and len(extracted_text) < 1200:
        return True
    if len(extracted_text.strip()) < 140 and "<script" in lower:
        return True
    return False


def _sanitize_utf8(text: str) -> str:
    """Strip lone UTF-16 surrogates (common in malformed PDF math font CMaps) so UTF-8 disk writes never fail."""
    return text.encode("utf-8", errors="ignore").decode("utf-8")


def parse_html_document(html_bytes: bytes, *, url: str, final_url: str, version: str | None = None) -> dict:
    html_text = _sanitize_utf8(html_bytes.decode("utf-8", errors="replace"))
    parser = _ReadableHTMLParser()
    parser.feed(html_text)
    text, outline, anchors = parser.finalize()
    text = _sanitize_utf8(text)
    blocked = _detect_soft_block(html_text, text)
    warnings: list[str] = []
    if blocked:
        warnings.append("Page appears login-walled, anti-bot gated, or JavaScript-only; readable text is unavailable.")
    return {
        "url": url,
        "canonical_url": final_url,
        "version": version,
        "title": _sanitize_utf8(parser.title or final_url),
        "source_kind": "arxiv_html" if "arxiv.org/html/" in final_url else "html",
        "fetched_at": time.time(),
        "fetch_status": "blocked_or_paywalled" if blocked else "ok",
        "outline": outline,
        "anchors": {} if blocked else anchors,
        "text": "" if blocked else text,
        "warnings": warnings,
    }


def parse_pdf_document(
    pdf_bytes: bytes,
    *,
    url: str,
    final_url: str,
    page_start: int | None = None,
    page_end: int | None = None,
    version: str | None = None,
) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    if reader.is_encrypted:
        raise ValueError("Encrypted PDF is not supported")
    total_pages = len(reader.pages)
    if total_pages == 0:
        raise ValueError("PDF contains zero pages")

    start = max(1, page_start or 1)
    if page_end is not None:
        end = min(total_pages, max(start, page_end))
    elif page_start is not None:
        end = min(total_pages, start + DEFAULT_PDF_INITIAL_PAGES - 1)
    else:
        end = min(total_pages, min(MAX_PDF_PAGES, DEFAULT_PDF_INITIAL_PAGES))

    parts: list[str] = []
    outline: list[dict] = []
    cur = 0
    for idx in range(start, end + 1):
        raw_page = _sanitize_utf8(reader.pages[idx - 1].extract_text() or "")
        cleaned = _ZERO_WIDTH_RE.sub("", raw_page).strip()
        header = f"[Page {idx}]\n"
        block = header + cleaned + "\n\n"
        outline.append({"id": f"page-{idx}", "title": f"Page {idx}", "offset": cur})
        parts.append(block)
        cur += len(block)

    text = "".join(parts).strip()
    warnings: list[str] = [
        "PDF text extraction may drop subscripts, superscripts, or symbols; cross-check equations with arXiv HTML or author code when available."
    ]
    if total_pages > end:
        warnings.append(f"Extracted pages {start}-{end} of {total_pages}; pass page_start/page_end to read later pages.")
    if not text.replace("[Page ", "").strip() or len(text) < 40:
        warnings.append("No extractable text found (likely a scanned PDF); provide a screenshot or text-layer PDF.")
        fetch_status = "scanned_or_empty_pdf"
    else:
        fetch_status = "ok"

    meta_title = ""
    try:
        meta_title = _sanitize_utf8(str((reader.metadata or {}).get("/Title") or "")).strip()
    except Exception:
        meta_title = ""
    return {
        "url": url,
        "canonical_url": final_url,
        "version": version,
        "title": meta_title or final_url.rsplit("/", 1)[-1],
        "source_kind": "pdf",
        "fetched_at": time.time(),
        "fetch_status": fetch_status,
        "total_pages": total_pages,
        "extracted_pages": [start, end],
        "outline": outline,
        "text": text,
        "warnings": warnings,
    }


def _number_code_lines(raw_text: str) -> str:
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))


async def _fetch_github_blob(
    url: str,
    owner: str,
    repo: str,
    ref: str,
    path: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
    resp = await fetch_bytes(raw_url, max_bytes=MAX_HTML_BYTES, client=client)
    if resp.status_code != 200:
        raise ValueError(f"GitHub raw file fetch failed with HTTP {resp.status_code}: {raw_url}")
    raw_text = resp.body.decode("utf-8", errors="replace")
    numbered = _number_code_lines(raw_text)
    outline: list[dict] = []
    offset = 0
    for line in numbered.split("\n"):
        stripped = line.split(": ", 1)[1].lstrip() if ": " in line else line
        if stripped.startswith(("def ", "async def ", "class ")):
            outline.append({"id": line.split(":", 1)[0], "title": stripped[:80], "offset": offset})
            if len(outline) >= 40:
                break
        offset += len(line) + 1
    return {
        "url": url,
        "canonical_url": f"https://github.com/{owner}/{repo}/blob/{ref}/{path}",
        "version": ref,
        "title": f"{owner}/{repo}:{path}",
        "source_kind": "github_code",
        "fetched_at": time.time(),
        "fetch_status": "ok",
        "outline": outline,
        "text": numbered,
        "warnings": [],
    }


async def _fetch_github_repo(
    url: str,
    owner: str,
    repo: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    meta_resp = await fetch_bytes(
        f"https://api.github.com/repos/{owner}/{repo}",
        headers={"Accept": "application/vnd.github+json"},
        timeout=12.0,
        client=client,
    )
    default_branch = "main"
    description = ""
    if meta_resp.status_code == 200:
        meta = json.loads(meta_resp.body.decode("utf-8", errors="replace"))
        default_branch = meta.get("default_branch") or "main"
        description = meta.get("description") or ""

    tree_lines: list[str] = []
    tree_resp = await fetch_bytes(
        f"https://api.github.com/repos/{owner}/{repo}/contents",
        headers={"Accept": "application/vnd.github+json"},
        timeout=12.0,
        client=client,
    )
    if tree_resp.status_code == 200:
        entries = json.loads(tree_resp.body.decode("utf-8", errors="replace"))
        if isinstance(entries, list):
            for entry in entries[:60]:
                kind = "dir" if entry.get("type") == "dir" else "file"
                tree_lines.append(f"- [{kind}] {entry.get('path')}")

    readme_text = ""
    for candidate in ("README.md", "readme.md", "README.rst", "README.txt"):
        r = await fetch_bytes(
            f"https://raw.githubusercontent.com/{owner}/{repo}/{default_branch}/{candidate}",
            max_bytes=MAX_HTML_BYTES,
            client=client,
        )
        if r.status_code == 200:
            readme_text = r.body.decode("utf-8", errors="replace").strip()
            break

    sections = [f"# {owner}/{repo} ({default_branch})"]
    if description:
        sections.append(description)
    if tree_lines:
        sections.append("## Top-level files\n" + "\n".join(tree_lines))
    if readme_text:
        sections.append("## README\n" + readme_text)
    full_text = "\n\n".join(sections)
    outline: list[dict] = []
    for m in re.finditer(r"^(#{1,4})\s+(.+)$", full_text, re.MULTILINE):
        outline.append({"id": f"h-{len(outline)+1}", "title": m.group(2).strip(), "offset": m.start()})
        if len(outline) >= 40:
            break
    return {
        "url": url,
        "canonical_url": f"https://github.com/{owner}/{repo}",
        "version": default_branch,
        "title": f"{owner}/{repo}",
        "source_kind": "github_repo",
        "fetched_at": time.time(),
        "fetch_status": "ok",
        "outline": outline,
        "text": full_text,
        "warnings": [],
    }


async def fetch_document(
    url: str,
    *,
    page_start: int | None = None,
    page_end: int | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict:
    """Fetch and parse a public paper, GitHub repo/file, PDF, or HTML page."""
    clean_url = canonicalize_url(url, keep_fragment=False)
    host = normalize_host(urlsplit(clean_url).hostname)

    # 1. GitHub blob or repo root direct fast-path
    blob = _GITHUB_BLOB_RE.match(clean_url)
    if blob:
        return await _fetch_github_blob(clean_url, blob.group(1), blob.group(2), blob.group(3), blob.group(4), client=client)
    repo = _GITHUB_REPO_RE.match(clean_url)
    if repo and repo.group(1).lower() not in {"search", "topics", "explore", "settings", "notifications"}:
        return await _fetch_github_repo(clean_url, repo.group(1), repo.group(2), client=client)

    # 2. arXiv smart route: try LaTeXML HTML first (exact TeX math + footnotes + algorithms), fallback PDF.
    arxiv_id = extract_arxiv_id(clean_url)
    if arxiv_id and host in {"arxiv.org", "export.arxiv.org", "doi.org", "dx.doi.org"}:
        version_match = re.search(r"(v\d+)$", arxiv_id, re.IGNORECASE)
        version = version_match.group(1) if version_match else None
        if page_start is None and page_end is None:
            html_url = f"https://arxiv.org/html/{arxiv_id}"
            resp = await fetch_bytes(html_url, max_bytes=MAX_HTML_BYTES, client=client)
            if resp.status_code == 200 and "text/html" in resp.content_type.lower():
                final_aid = extract_arxiv_id(resp.final_url) or arxiv_id
                final_ver = re.search(r"(v\d+)$", final_aid, re.IGNORECASE)
                doc = await asyncio.to_thread(
                    parse_html_document,
                    resp.body,
                    url=clean_url,
                    final_url=resp.final_url,
                    version=final_ver.group(1) if final_ver else version,
                )
                if doc["fetch_status"] == "ok" and len(doc["text"]) >= 300:
                    return doc
        # Fallback to PDF (or explicit page_start/page_end)
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        resp = await fetch_bytes(pdf_url, max_bytes=MAX_PDF_BYTES, client=client)
        if resp.status_code == 200 and "pdf" in resp.content_type.lower():
            return await asyncio.to_thread(
                parse_pdf_document,
                resp.body,
                url=clean_url,
                final_url=resp.final_url,
                page_start=page_start,
                page_end=page_end,
                version=version,
            )
        raise ValueError(f"Could not fetch arXiv HTML or PDF for {arxiv_id} (HTTP {resp.status_code})")

    # 3. Generic public URL (PDF, plain text/markdown/code, or HTML)
    resp = await fetch_bytes(clean_url, max_bytes=MAX_HTML_BYTES, client=client)
    if resp.status_code != 200:
        raise ValueError(f"HTTP {resp.status_code} fetching {clean_url}")
    ctype = resp.content_type.lower()
    if "application/pdf" in ctype or clean_url.lower().endswith(".pdf"):
        return await asyncio.to_thread(
            parse_pdf_document,
            resp.body,
            url=clean_url,
            final_url=resp.final_url,
            page_start=page_start,
            page_end=page_end,
        )
    if "text/plain" in ctype or "text/markdown" in ctype or "application/json" in ctype or host == "raw.githubusercontent.com":
        raw_text = resp.body.decode("utf-8", errors="replace")
        is_code = host == "raw.githubusercontent.com"
        text = _number_code_lines(raw_text) if is_code else raw_text.replace("\r\n", "\n")
        return {
            "url": clean_url,
            "canonical_url": resp.final_url,
            "version": None,
            "title": resp.final_url.rsplit("/", 1)[-1] or resp.final_url,
            "source_kind": "code" if is_code else "text",
            "fetched_at": time.time(),
            "fetch_status": "ok",
            "outline": [],
            "text": text,
            "warnings": ["Response exceeded byte cap and was truncated."] if resp.truncated else [],
        }
    doc = await asyncio.to_thread(parse_html_document, resp.body, url=clean_url, final_url=resp.final_url)
    if resp.truncated:
        doc["warnings"].append("HTML exceeded 5 MiB byte cap and was truncated.")
    return doc


def slice_document(
    doc: dict,
    *,
    focus: str | None = None,
    offset: int = 0,
    limit: int = 6000,
) -> dict:
    """Slice one contiguous Unicode range from a normalized document snapshot."""
    text: str = doc.get("text") or ""
    total = len(text)
    outline: list[dict] = doc.get("outline") or []
    warnings = list(doc.get("warnings") or [])
    locator: str | None = None
    effective_focus = (focus or doc.get("url_fragment") or "").strip()

    start = max(0, min(offset, total))
    if effective_focus and offset == 0 and total > 0:
        # 1. Exact code line range (e.g. L28-L33)
        lm = _LINE_FOCUS_RE.match(effective_focus)
        if lm and doc.get("source_kind") in {"github_code", "code"}:
            l_start = int(lm.group(1))
            l_end = int(lm.group(2) or (l_start + 60))
            m_start = re.search(rf"(?m)^L{l_start}:", text)
            if m_start:
                start = m_start.start()
                m_end = re.search(rf"(?m)^L{l_end + 1}:", text[start:])
                if m_end:
                    end = min(total, start + m_end.start())
                    end = min(end, start + limit)
                    locator = f"L{l_start}-L{l_end}"
                    return {
                        "text": text[start:end],
                        "offset": start,
                        "next_offset": end,
                        "has_more": end < total,
                        "total_chars": total,
                        "locator": locator,
                        "warnings": warnings,
                    }
        # 2. Exact page marker (e.g. "page 4" or "p. 4")
        pm = _PAGE_FOCUS_RE.match(effective_focus)
        if pm:
            pnum = int(pm.group(1))
            pos = text.find(f"[Page {pnum}]")
            if pos >= 0:
                start = pos
                locator = f"Page {pnum}"
        # 2b. Exact HTML element anchor ID match (e.g. #footnote5, #alg1, #S3.SS1)
        if locator is None:
            anchors: dict[str, int] = doc.get("anchors") or {}
            anchor_needle = effective_focus.lstrip("#").lower()
            if anchor_needle and anchors:
                matched_id = next((k for k in anchors if k.lower() == anchor_needle), None)
                if matched_id is not None:
                    pos = max(0, min(int(anchors[matched_id]), total))
                    # Step back cleanly to the nearest line start within 160 chars for readable context.
                    line_start = text.rfind("\n", max(0, pos - 160), pos)
                    start = line_start + 1 if line_start >= 0 else max(0, pos - 80)
                    locator = f"#{matched_id}"
        # 3. Outline heading or ID match (e.g. "Algorithm 1", "alg1", "footnote", "3.2")
        if locator is None:
            needle = effective_focus.lstrip("#").lower()
            for item in outline:
                if needle == (item.get("id") or "").lower() or needle in (item.get("title") or "").lower():
                    start = max(0, min(int(item.get("offset") or 0), total))
                    locator = item.get("title")
                    break
        # 4. Literal phrase or multi-token fallback match
        if locator is None:
            idx = text.lower().find(effective_focus.lower())
            if idx < 0:
                tokens = [t for t in re.findall(r"[A-Za-z0-9_\\-]{3,}", effective_focus.lower()) if len(t) >= 3]
                if tokens:
                    best_pos = -1
                    best_hits = 0
                    # Scan coarse 800-char windows for highest token overlap.
                    step = 400
                    for w_start in range(0, total, step):
                        window = text[w_start : w_start + 1200].lower()
                        hits = sum(1 for tok in tokens if tok in window)
                        if hits > best_hits:
                            best_hits = hits
                            best_pos = w_start
                    if best_hits >= max(1, (len(tokens) + 1) // 2):
                        idx = best_pos
            if idx >= 0:
                lead = max(0, idx - 320)
                para = text.rfind("\n\n", 0, lead)
                start = para + 2 if para >= 0 else lead
                locator = f"match:{effective_focus[:48]}"
            else:
                warnings.append(f"Focus '{effective_focus}' was not found; returning opening excerpt and outline.")

    end = min(total, start + limit)
    if end < total and end - start > 600:
        # Prefer ending cleanly at a paragraph or newline boundary while guaranteeing progress.
        para_break = text.rfind("\n\n", start + limit // 2, end)
        if para_break > start:
            end = para_break
        else:
            nl = text.rfind("\n", start + (limit * 3) // 4, end)
            if nl > start:
                end = nl
    if end <= start and start < total:
        end = min(total, start + limit)

    return {
        "text": text[start:end],
        "offset": start,
        "next_offset": end,
        "has_more": end < total,
        "total_chars": total,
        "locator": locator,
        "warnings": warnings,
    }
