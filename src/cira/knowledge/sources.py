"""Bounded local reads of evidence explicitly published by experience cards.

No URL is fetched. Known pinned Benchlab URLs resolve via the local Git object or
an exported pinned document under knowledge_root/sources. Other local references
must remain within knowledge_root or a configured Benchlab docs directory.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlparse

from .cards import Knowledge

PINNED_DOCUMENT = re.compile(r"^/(?:lucian-dw|apricity093)/(usct-benchlab|ct-benchlab|agent_CT|imaging-lab)/blob/([0-9a-f]{40})/(docs/[^?#]+|README\.md)$")
TEXT_SUFFIXES = {".md", ".txt", ".rst", ".json", ".yaml", ".yml"}
MAX_DOCUMENT_BYTES = 2_000_000


class SourceLibrary:
    def __init__(self, store, settings=None):
        self.store, self.settings = store, settings
        self.knowledge_root = (Path(settings.knowledge_root).resolve() if settings else
                               Path(__file__).resolve().parents[3] / "knowledge")
        defaults = Path(__file__).resolve().parents[3] / "external"
        self.backends = {name: Path(path).resolve() for name, path in
                         (settings.backend_roots if settings else {"usct": defaults / "usct-benchlab", "ct": defaults / "ct-benchlab"}).items()
                         if name in {"usct", "ct"}}
        Knowledge(store, settings)  # Additive legacy migration before history lookup.

    def _registry(self):
        with self.store.connect() as db:
            cards = [json.loads(row[0]) for row in db.execute("SELECT card FROM experience_versions ORDER BY card_id,version")]
        entries = {}
        for card in cards:
            for value in card.get("evidence", []):
                if value.startswith(("https://", "http://")) or Path(value).is_absolute():
                    entry = entries.setdefault(value, {"source_id": value, "source_url": value if "://" in value else None, "cards": []})
                    entry["cards"].append({"card_id": card["card_id"], "version": card.get("version", 1)})
            for ref in card.get("references", []):
                if ref.get("kind") != "source" or not ref.get("id"):
                    continue
                identifier = str(ref["id"])
                entry = entries.setdefault(identifier, {"source_id": identifier, "cards": []})
                for key in ("path", "local_path", "source_url", "version", "title"):
                    if ref.get(key) is not None:
                        # First publication is stable; revisions retain old source provenance.
                        entry.setdefault(key, ref[key])
                entry["cards"].append({"card_id": card["card_id"], "version": card.get("version", 1)})
        for entry in entries.values():
            entry["cards"] = list({(ref["card_id"], ref["version"]): ref for ref in entry["cards"]}.values())
        return entries

    def list(self) -> list[dict]:
        return [entry for _, entry in sorted(self._registry().items())]

    def manifest(self) -> list[dict]:
        return self.list()

    @staticmethod
    def _safe_file(path, roots):
        path = Path(path).resolve()
        if not any(path.is_relative_to(root.resolve()) for root in roots):
            raise ValueError("Source path is outside allowlisted documentation roots")
        if path.suffix.lower() not in TEXT_SUFFIXES:
            raise ValueError("Only registered text documentation can be read")
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.stat().st_size > MAX_DOCUMENT_BYTES:
            raise ValueError("Source document exceeds the bounded-reader size limit")
        return path

    def _document(self, entry):
        source_url = entry.get("source_url") or entry["source_id"]
        parsed = urlparse(source_url)
        match = PINNED_DOCUMENT.fullmatch(unquote(parsed.path)) if parsed.scheme == "https" and parsed.netloc == "github.com" and not parsed.query and not parsed.fragment else None
        if match:
            repository, revision, relative = match.groups()
            if ".." in Path(relative).parts or Path(relative).suffix.lower() not in TEXT_SUFFIXES:
                raise ValueError("Invalid pinned documentation path")
            backend = self.backends.get("usct" if repository == "usct-benchlab" else "ct")
            if backend and (backend / ".git").exists():
                # Read the named immutable revision, never an uncommitted/newer checkout file.
                result = subprocess.run(["git", "-C", str(backend), "show", f"{revision}:{relative}"], capture_output=True, timeout=10)
                if result.returncode == 0:
                    if len(result.stdout) > MAX_DOCUMENT_BYTES:
                        raise ValueError("Source document exceeds the bounded-reader size limit")
                    return result.stdout.decode("utf-8"), {"source_url": source_url, "version": revision,
                           "location": f"{backend}@{revision}:{relative}", "resolution": "pinned_git_object"}
            exported = self.knowledge_root / "sources" / ('agent-ct' if repository=='agent_CT' else repository) / revision / relative
            path = self._safe_file(exported, [self.knowledge_root])
            return path.read_text(encoding="utf-8"), {"source_url": source_url, "version": revision, "location": str(path), "resolution": "pinned_local_export"}
        if parsed.scheme or parsed.netloc:
            raise ValueError("Source URL has no registered pinned local document; network retrieval is disabled")
        declared = entry.get("local_path") or entry.get("path") or entry["source_id"]
        path = Path(declared)
        if not path.is_absolute():
            path = self.knowledge_root / path
        roots = [self.knowledge_root, *(root / "docs" for root in self.backends.values())]
        path = self._safe_file(path, roots)
        return path.read_text(encoding="utf-8"), {"source_url": entry.get("source_url"), "version": entry.get("version"),
                                 "location": str(path), "resolution": "registered_local_document"}

    def read(self, source_id: str, offset: int = 0, limit: int = 4000) -> dict:
        if type(offset) is not int or type(limit) is not int or offset < 0 or limit < 1:
            raise ValueError("Source offset must be nonnegative and limit positive integers")
        entry = self._registry().get(source_id)
        if entry is None:
            raise KeyError("Source is not published by an experience card")
        content, metadata = self._document(entry)
        limit = min(limit, 16000)
        stop = min(len(content), offset + limit)
        return {"source_id": source_id, **metadata, "cards": entry["cards"], "offset": offset,
                "content": content[offset:stop], "total_chars": len(content), "truncated": stop < len(content),
                "next_offset": stop if stop < len(content) else None, "range_unit": "unicode_characters"}
