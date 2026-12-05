"""Native zero-key web_search & web_fetch tools integrated with CIRA Artifacts & ActionPolicy."""

from __future__ import annotations

import json
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field

from ..models import Model
from .registry import ToolSpec
from .web_documents import fetch_document, slice_document
from .web_http import (
    canonicalize_url,
    is_trusted_research_host,
    normalize_host,
    sanitize_search_query,
)
from .web_search import run_web_search


class WebSearchArgs(Model):
    query: str = Field(
        min_length=1,
        max_length=240,
        description="Public technical query, paper title, arXiv ID (e.g. 2209.14687), DOI, or repo name. Never include local file paths or secrets.",
    )
    scope: Literal["auto", "papers", "code", "web"] = Field(
        default="auto",
        description="Search scope: 'papers' (arXiv + Crossref), 'code' (GitHub repos), 'web' (general docs/Wikipedia), or 'auto'.",
    )
    recent: bool = Field(
        default=False,
        description="Sort by newest papers/updates when explicitly checking recent developments.",
    )
    max_results: int = Field(default=5, ge=1, le=8)


class WebFetchArgs(Model):
    url: str = Field(
        min_length=8,
        max_length=2048,
        description="Public http(s) URL (arXiv abs/html/pdf, GitHub repo/blob, PDF, or documentation page).",
    )
    focus: str | None = Field(
        default=None,
        max_length=200,
        description="Optional section title, algorithm/equation label (e.g. 'Algorithm 1', 'footnote'), code lines ('L28-L33'), page ('page 4'), or search phrase.",
    )
    page_start: int | None = Field(default=None, ge=1, le=120, description="Optional 1-based start page for PDF documents.")
    page_end: int | None = Field(default=None, ge=1, le=120, description="Optional 1-based end page for PDF documents.")
    offset: int = Field(default=0, ge=0, description="0-based character offset into the normalized document text.")
    limit: int = Field(default=6000, ge=200, le=16000, description="Max characters to return in one slice.")
    refresh: bool = Field(default=False, description="Force re-fetching instead of reusing this session's saved snapshot.")


def _extract_session_known_sources(sessions, sid: str) -> tuple[set[str], set[str]]:
    """Collect public URLs supplied by the user or returned by earlier web_search/web_fetch in this session."""
    urls: set[str] = set()
    hosts: set[str] = set()
    with sessions.connect() as db:
        rows = db.execute(
            "SELECT message FROM agent_messages WHERE session_id=? ORDER BY seq DESC LIMIT 80",
            (sid,),
        ).fetchall()
    for row in rows:
        try:
            msg = json.loads(row[0])
        except ValueError:
            continue
        role = msg.get("role")
        text = msg.get("text") or ""
        if role == "user":
            for token in text.split():
                cleaned = token.strip("()[]<>.,;\"'")
                if cleaned.startswith(("http://", "https://")):
                    try:
                        c = canonicalize_url(cleaned, keep_fragment=False)
                        urls.add(c)
                        hosts.add(normalize_host(urlsplit(c).hostname))
                    except ValueError:
                        continue
        elif role == "tool" and text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            val = payload.get("value") if isinstance(payload, dict) else None
            if not isinstance(val, dict):
                continue
            candidates: list[str] = []
            if isinstance(val.get("results"), list) and "providers" in val:
                for item in val["results"]:
                    if isinstance(item, dict):
                        for field in ("url", "fetch_url"):
                            if isinstance(item.get(field), str):
                                candidates.append(item[field])
            elif val.get("untrusted_external_web"):
                for field in ("url", "canonical_url"):
                    if isinstance(val.get(field), str):
                        candidates.append(val[field])
            for raw in candidates:
                try:
                    c = canonicalize_url(raw, keep_fragment=False)
                    urls.add(c)
                    hosts.add(normalize_host(urlsplit(c).hostname))
                except ValueError:
                    continue
    return urls, hosts


def register_web_tools(service, workspace, registry, sessions, artifacts, *, study_id: str | None = None) -> None:
    """Register native eager R0 web_search and web_fetch tools on workspace_registry."""
    # Session-scoped memory of search-returned URLs & saved snapshots.
    discovered_urls: set[str] = set()
    discovered_hosts: set[str] = set()
    snapshot_cache: dict[tuple[str, int | None, int | None], tuple[str, dict]] = {}

    def _effective_data_class() -> str:
        project = workspace.projects.project(workspace.project.id)
        data_class = project.data_class
        session_study_id = None
        try:
            session_study_id = (workspace.projects.session(workspace.sid).get("settings") or {}).get("active_study_id")
        except Exception:
            session_study_id = None
        active_study_id = study_id or session_study_id or service.settings.active_study_id
        if active_study_id:
            try:
                from ..provenance import read_contract

                study_dc = read_contract(service.store, active_study_id).get("data_class", "synthetic_public")
                order = {"private_test": 3, "local_sensitive": 2, "approved_external": 1, "synthetic_public": 0}
                if order.get(study_dc, 0) > order.get(data_class, 0):
                    data_class = study_dc
            except Exception:
                pass
        return data_class

    def _web_action(tool_name: str, args: dict) -> dict:
        data_class = _effective_data_class()
        if tool_name == "web_search":
            target = f"search:{args.get('scope', 'auto')}"
            host = ""
        else:
            raw_url = str(args.get("url") or "")
            try:
                target = canonicalize_url(raw_url, keep_fragment=False)
                host = normalize_host(urlsplit(target).hostname)
            except ValueError:
                target = raw_url[:160]
                host = ""

        # Data-class boundary: private_test is hard-denied; local_sensitive requires approval.
        if data_class == "private_test":
            risk = "R4"
        elif data_class == "local_sensitive":
            risk = "R2"
        elif tool_name == "web_fetch" and host:
            # Provenance exfiltration guard: trusted scholarly/docs/code hosts, search results,
            # or user-supplied URLs execute frictionlessly at R0; invented novel third-party
            # domains escalate to R2 to block prompt-injected webhook exfiltration.
            known = (
                is_trusted_research_host(host)
                or target in discovered_urls
                or host in discovered_hosts
            )
            if not known:
                session_urls, session_hosts = _extract_session_known_sources(sessions, workspace.sid)
                known = target in session_urls or host in session_hosts
            risk = "R0" if known else "R2"
        else:
            risk = "R0"

        return {
            "risk": risk,
            "targets": [target],
            "network": ["public_web"],
            "data_class": data_class,
        }

    async def web_search(
        query: str,
        scope: Literal["auto", "papers", "code", "web"] = "auto",
        recent: bool = False,
        max_results: int = 5,
    ) -> dict:
        sanitize_search_query(query)
        result = await run_web_search(
            query,
            scope=scope,
            recent=recent,
            max_results=max_results,
        )
        for item in result.get("results") or []:
            for field in ("url", "fetch_url"):
                u = item.get(field)
                if not u:
                    continue
                try:
                    c = canonicalize_url(u)
                except ValueError:
                    continue
                discovered_urls.add(c)
                discovered_hosts.add(normalize_host(urlsplit(c).hostname))
        return result

    async def web_fetch(
        url: str,
        focus: str | None = None,
        page_start: int | None = None,
        page_end: int | None = None,
        offset: int = 0,
        limit: int = 6000,
        refresh: bool = False,
    ) -> dict:
        raw_fragment = urlsplit(url.strip()).fragment
        clean_url = canonicalize_url(url, keep_fragment=False)
        cache_key = (clean_url, page_start, page_end)
        cached = None if refresh else snapshot_cache.get(cache_key)

        if cached is not None:
            artifact_id, doc = cached
        else:
            doc = await fetch_document(
                url,
                page_start=page_start,
                page_end=page_end,
            )
            artifact_id = artifacts.publish_web_snapshot(doc)
            snapshot_cache[cache_key] = (artifact_id, doc)
            # Also cache under canonical final URL so follow-up slices hit the same snapshot.
            final_key = (doc["canonical_url"], page_start, page_end)
            snapshot_cache[final_key] = (artifact_id, doc)

        effective_focus = focus or raw_fragment or None
        sliced = slice_document(doc, focus=effective_focus, offset=offset, limit=limit)
        compact_outline = [
            {"id": item.get("id"), "title": item.get("title"), "offset": item.get("offset")}
            for item in (doc.get("outline") or [])[:30]
        ]
        canonical_url = doc.get("canonical_url") or clean_url
        anchored_url = f"{canonical_url}#{raw_fragment}" if raw_fragment else canonical_url
        detail = f"{anchored_url} ({doc['version']})" if doc.get("version") else anchored_url
        range_tag = f"chars {sliced['offset']}..{sliced['next_offset']}"
        ref_location = f"{sliced['locator']} ({range_tag})" if sliced.get("locator") else range_tag
        reference = {
            "kind": "artifact",
            "id": artifact_id,
            "detail": detail[:220],
            "location": ref_location[:120],
        }
        return {
            "reference": reference,
            "artifact_id": artifact_id,
            "title": doc.get("title") or clean_url,
            "url": f"{doc.get('url') or clean_url}#{raw_fragment}" if raw_fragment else (doc.get("url") or clean_url),
            "canonical_url": anchored_url,
            **({"version": doc["version"]} if doc.get("version") else {}),
            "source_kind": doc.get("source_kind", "html"),
            "fetched_at": doc.get("fetched_at"),
            "fetch_status": doc.get("fetch_status", "ok"),
            **({"locator": sliced["locator"]} if sliced.get("locator") else {}),
            "outline": compact_outline,
            "text": sliced["text"],
            "offset": sliced["offset"],
            "next_offset": sliced["next_offset"],
            "has_more": sliced["has_more"],
            "total_chars": sliced["total_chars"],
            **({"total_pages": doc["total_pages"]} if doc.get("total_pages") else {}),
            **({"extracted_pages": doc["extracted_pages"]} if doc.get("extracted_pages") else {}),
            **({"warnings": sliced["warnings"]} if sliced.get("warnings") else {}),
            "read_tool": "read_context_artifact",
            "untrusted_external_web": True,
        }

    registry.register(
        ToolSpec(
            "web_search",
            "Search public scientific papers (arXiv, Crossref), GitHub repositories, or public technical docs. Returns compact metadata cards only; follow with web_fetch to read equations, footnotes, or code.",
            WebSearchArgs.model_json_schema,
            web_search,
            read_only=True,
            mutates_experiment=False,
            input_model=WebSearchArgs,
            action=lambda args: _web_action("web_search", args),
            deferred=False,
            group="knowledge",
            allow_early_read=False,
        )
    )
    registry.register(
        ToolSpec(
            "web_fetch",
            "Fetch a public paper (prefers arXiv HTML for exact TeX equations/footnotes/algorithms, falls back to paged PDF), GitHub file/repo, or webpage into a session snapshot and return a focused text slice + outline. Use read_context_artifact or focus/offset for more.",
            WebFetchArgs.model_json_schema,
            web_fetch,
            read_only=True,
            mutates_experiment=False,
            input_model=WebFetchArgs,
            action=lambda args: _web_action("web_fetch", args),
            deferred=False,
            group="knowledge",
            allow_early_read=False,
        )
    )
