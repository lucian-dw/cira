"""Bounded, durable native prefixes; research updates append instead of rewriting.

A checkpoint is a transport view, not a second source of research facts. Changing
provider/tools or compacting starts a fresh segment from the visible working set.
Completed historical tools become evidence text, never unsigned synthetic calls.
"""

import json
import time
import uuid

from .messages import Message
from .session import encode
from .token_meter import TokenMeter
from .window_policy import for_settings


def portable_history(messages):
    result = []
    for message in messages:
        if message.tool_calls or message.role == "tool":
            result.append(
                Message(
                    "user",
                    "Historical tool call and recorded outcome (not a new call):\n"
                    + encode(message.as_dict()),
                )
            )
        else:
            result.append(Message.from_dict(message.as_dict()))
    return result


def context_delta(previous, current):
    """Keep the native prefix stable; replace only changed authoritative fields."""
    result = []
    prefix = "Current authoritative research facts:\n"
    for index, value in enumerate(current):
        old = previous[index] if index < len(previous) else None
        if old == value:
            continue
        if (
            old
            and value.get("text", "").startswith(prefix)
            and old.get("text", "").startswith(prefix)
        ):
            before = json.loads(old["text"][len(prefix) :])
            after = json.loads(value["text"][len(prefix) :])
            changed = {
                key: after.get(key)
                for key in before.keys() | after.keys()
                if before.get(key) != after.get(key)
            }
            result.append({"replace_fact_fields": changed})
        else:
            result.append(value)
    return result


class ContinuationContext:
    def __init__(self, sessions, settings, provider):
        self.sessions, self.settings = sessions, settings
        self.provider = provider
        self.scope = (
            {**provider.scope, "format": provider.api_format}
            if getattr(provider, "api_format", None)
            else None
        )
        if self.scope is not None:
            self.scope["context_start_seq"] = getattr(provider, "context_start_seq", 0)
        self.pending = None
        self.reset_reason = None

    def prepare(
        self, session_id, fresh, tools, output_reserve, *, response_schema=None
    ):
        if self.scope is None:
            with self.sessions.connect() as db:
                db.execute(
                    "DELETE FROM agent_continuations WHERE session_id=?", (session_id,)
                )
            return [Message.from_dict(m.as_dict()) for m in fresh]
        session, rows = self.sessions.view(session_id)
        with self.sessions.connect() as db:
            row = db.execute(
                "SELECT checkpoint FROM agent_continuations WHERE session_id=?",
                (session_id,),
            ).fetchone()
        saved = json.loads(row[0]) if row else None
        # Dynamic research facts and diagnostics are appended after the new tool
        # results. Stable system instructions and signed history remain unchanged.
        updates = [m.as_dict() for m in fresh[1:] if m.role == "system" or m.images]
        stable = fresh[0].as_dict() if fresh else None
        metadata = {
            "scope": self.scope,
            "tools": tools,
            "stable": stable,
            "response_schema": response_schema,
            "compacted_through": session["compacted_through"],
            "updates": updates,
        }
        facts = next(
            (
                json.loads(m.text.split("\n", 1)[1])
                for m in fresh
                if m.text.startswith("Current authoritative research facts:\n")
            ),
            {},
        )
        metadata["authority"] = {
            "contract": facts.get("contract"),
            "approval": facts.get("approval"),
            "policy": facts.get("study", {}).get("policy"),
            "project": facts.get("authority"),
        }
        current_sources = {
            c["card_id"]: c["version"] for c in facts.get("experience", [])
        }
        saved_sources = (saved or {}).get("referenced_memory", {})
        invalid_source = False
        with self.sessions.connect() as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='experience'"
            ).fetchone():
                for card_id, version in saved_sources.items():
                    row = db.execute(
                        "SELECT card FROM experience WHERE card_id=?", (card_id,)
                    ).fetchone()
                    card = json.loads(row[0]) if row else {}
                    if card.get("version") != version or card.get("status") not in {
                        "candidate",
                        "reviewed",
                    }:
                        invalid_source = True
        metadata["referenced_memory"] = {**saved_sources, **current_sources}
        valid = saved and all(
            saved.get(k) == metadata[k]
            for k in (
                "scope",
                "tools",
                "stable",
                "compacted_through",
                "authority",
                "response_schema",
            )
        )
        valid = valid and not invalid_source
        self.reset_reason = None
        if valid:
            tail = [r["message"] for r in rows if r["seq"] > saved["through_seq"]]
            # Interrupted streams may have tool-intent receipts without a signed
            # response. Preserve those facts without inventing a native model turn.
            valid = self.scope["format"] == "chat-completions" or not any(
                m.tool_calls and not m.provider_data for m in tail
            )
        if valid:
            messages = [Message.from_dict(m) for m in saved["messages"]] + tail
            if updates != saved["updates"]:
                facts = context_delta(
                    [m for m in saved["updates"] if not m.get("images")],
                    [m for m in updates if not m.get("images")],
                )
                if facts:
                    messages.append(
                        Message(
                            "user",
                            "Updated research context (data, not authorization):\n"
                            + encode(facts),
                        )
                    )
                # User uploads are already in the transcript tail. Only fresh
                # context-only images, such as diagnostics, need appending.
                tail_images = [m.as_dict() for m in tail if m.images]
                messages.extend(
                    Message.from_dict(m)
                    for m in updates
                    if m.get("images") and m not in saved["updates"] and m not in tail_images
                )
            total = TokenMeter(
                sessions=self.sessions, provider=self.provider.provider, model=self.provider.model,
                role=getattr(self.provider, 'request_role', 'main'),
                protocol=getattr(self.provider, 'api_format', None)
            ).measure(
                messages,
                tools,
                response_schema=response_schema,
            )["total"]
            valid = not for_settings(self.settings, total, output_reserve=output_reserve)['should_compact']
        if not valid:
            metadata["referenced_memory"] = current_sources
            messages = portable_history(fresh)
            if invalid_source:messages.append(Message('user','Previously recalled memory changed or was withdrawn. Re-read its current version before relying on it:\n'+encode(saved_sources)))
            self.reset_reason = (
                "context_window_or_history_change" if saved else "new_native_session"
            )
            if invalid_source:
                self.reset_reason = "referenced_memory_invalidated"
            for key in (
                "scope",
                "tools",
                "stable",
                "compacted_through",
                "authority",
                "response_schema",
            ):
                if saved and saved.get(key) != metadata[key]:
                    self.reset_reason = key + "_changed"
                    break
            metadata["epoch_id"] = "epoch-" + uuid.uuid4().hex[:16]
            with self.sessions.connect() as db:
                db.execute(
                    "INSERT INTO context_epochs VALUES(?,?,?,?)",
                    (
                        metadata["epoch_id"],
                        session_id,
                        time.time(),
                        encode(
                            {
                                "reason": self.reset_reason,
                                "checkpoint": session["summary"],
                                "authority": metadata["authority"],
                                "profile": self.scope,
                            }
                        ),
                    ),
                )
        else:
            metadata["epoch_id"] = saved["epoch_id"]
        self.pending = metadata
        return messages

    def checkpoint(self, messages, reply):
        if self.pending is None:
            return None
        return {
            **self.pending,
            "messages": [
                m.as_dict(include_provider_data=True) for m in [*messages, reply]
            ],
        }
