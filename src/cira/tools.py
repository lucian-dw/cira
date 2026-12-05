"""Standard MCP stdio export of the same owned research tool registry."""

import asyncio
import uuid

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .agent.messages import Message, ToolCall
from .agent.registry import research_registry
from .agent.session import SessionStore, SessionBusy, encode
from .experiments.service import ExperimentService
from .projects import Projects, resolve_session
from .action_policy import ActionPolicy


class ResearchMCPServer:
    def __init__(self, settings, study_id, *, read_only=False):
        self.service = ExperimentService(settings)
        self.service.store.spec(study_id)
        self.sessions = SessionStore(settings.workspace)
        self.sid = resolve_session(settings, study_id)
        self.sessions.ensure(self.sid, study_id)
        self.registry = research_registry(
            self.service, study_id, self.sessions, self.sid, read_only=read_only
        )
        self.mcp = Server(
            "cira",
            instructions="Study-scoped Python-owned tools; research policy and budgets are authoritative. Jobs require an independent worker.",
        )

        @self.mcp.list_tools()
        async def list_tools():
            return [
                types.Tool(
                    name=s.name,
                    description=s.description,
                    inputSchema=s.schema,
                    annotations=types.ToolAnnotations(readOnlyHint=s.read_only),
                )
                for s in self.registry.snapshot().values()
            ]

        @self.mcp.call_tool()
        async def call_tool(name, arguments):
            spec = self.registry.snapshot()[name]
            args = spec.prepare(arguments)
            with self.sessions.turn_gate(self.sid):
                with self.sessions.connect() as db:
                    if (
                        not spec.read_only
                        and db.execute(
                            "SELECT 1 FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval'",
                            (self.sid,),
                        ).fetchone()
                    ):
                        raise SessionBusy("Resolve the pending MCP approval first")
                self.sessions.guard_live_mutations(self.sid)
                self.sessions.recover(self.sid, self.service)
                tid = self.sessions.start_turn(
                    self.sid, "external-mcp", "external-client"
                )
                call = ToolCall("mcp-" + uuid.uuid4().hex, name, args)
                self.sessions.append(
                    self.sid,
                    tid,
                    tid,
                    Message("assistant", "External MCP tool request", [call]),
                )
                intent = self.sessions.intent(
                    self.sid, tid, tid, call, args, intent_id="mcp-" + uuid.uuid4().hex
                )
                gate = ActionPolicy(
                    self.service,
                    self.sid,
                    settings.model_copy(update={"active_study_id": study_id}),
                )
                with self.sessions.connect() as db:
                    owner = db.execute(
                        "SELECT task_id FROM session_studies WHERE study_id=?",
                        (study_id,),
                    ).fetchone()
                    if owner and owner[0]:
                        gate.task_id = owner[0]
                        db.execute(
                            "INSERT OR IGNORE INTO task_turns VALUES(?,?,?)",
                            (
                                tid,
                                owner[0],
                                encode(
                                    {
                                        "origin": "external-mcp",
                                        "settings": settings.model_dump(mode="json"),
                                    }
                                ),
                            ),
                        )
                permit = await gate.authorize(
                    {"call": call, "args": args, "spec": spec, "intent": intent}, tid
                )
                if permit["status"] == "ask":
                    self.sessions.intent_status(intent, "waiting_approval")
                    self.sessions.finish_turn(
                        tid,
                        "waiting_approval",
                        "External MCP action awaits user approval",
                        0,
                        "external-client",
                    )
                    self.sessions.append_event(
                        self.sid,
                        tid,
                        tid,
                        {
                            "type": "approval.requested",
                            "approval_id": permit["approval_id"],
                        },
                    )
                    return types.CallToolResult(
                        content=[types.TextContent(type="text", text=encode(permit))],
                        isError=True,
                    )
                if permit["status"] == "deny":
                    result = {"ok": False, "error": permit["reason"]}
                    self.sessions.intent_status(intent, "denied", result)
                    self.sessions.append(
                        self.sid,
                        tid,
                        tid,
                        Message("tool", encode(result), tool_call_id=call.id),
                    )
                    self.sessions.finish_turn(
                        tid, "tool_error", permit["reason"], 0, "external-client"
                    )
                    return types.CallToolResult(
                        content=[types.TextContent(type="text", text=encode(result))],
                        isError=True,
                    )
                self.sessions.intent_status(intent, "dispatched")
                reason = "completed"
                try:

                    def record_outcome(value, error):
                        gate.complete(intent,error is None)
                        outcome = (
                            {"ok": error is None, "value": value}
                            if error is None
                            else {"ok": False, "error": str(error)}
                        )
                        previous = self.sessions.intent_status(
                            intent, "completed" if error is None else "failed", outcome
                        )
                        if previous == "inflight_after_cancel":
                            self.sessions.append_external(
                                self.sid,
                                study_id,
                                "late-" + intent,
                                {
                                    "kind": "late_tool_outcome",
                                    "call_id": call.id,
                                    "result": outcome,
                                },
                            )

                    value = await spec.execute(
                        args, on_outcome=record_outcome if not spec.read_only else None
                    )
                    gate.complete(intent, True)
                    result = {"ok": True, "value": value}
                    self.sessions.intent_status(intent, "completed", result)
                except asyncio.CancelledError:
                    if spec.read_only:
                        self.sessions.intent_status(intent, "unknown")
                    else:
                        self.sessions.mark_inflight_cancel(intent)
                    self.sessions.recover(self.sid, self.service)
                    self.sessions.finish_turn(
                        tid,
                        "cancelled",
                        "MCP client cancelled; side effects require ledger reconciliation.",
                        0,
                        "external-client",
                    )
                    raise
                except Exception as exc:
                    gate.complete(intent, False)
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                    reason = "tool_error"
                    self.sessions.intent_status(intent, "failed", result)
                self.sessions.append(
                    self.sid,
                    tid,
                    tid,
                    Message("tool", encode(result), tool_call_id=call.id),
                )
                self.sessions.finish_turn(tid, reason, "", 0, "external-client")
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=encode(result))],
                    isError=not result["ok"],
                )

    def run(self, transport="stdio"):
        if transport != "stdio":
            raise ValueError("Only the verified stdio transport is supported")

        async def serve():
            async with stdio_server() as (read, write):
                await self.mcp.run(
                    read, write, self.mcp.create_initialization_options()
                )

        asyncio.run(serve())


def server(settings, study_id: str, *, read_only=False):
    return ResearchMCPServer(settings, study_id, read_only=read_only)


async def resume_approval(service, record):
    """Resume an external call without starting a model or inventing a new call ID."""
    sid = record["session_id"]
    study_id = record["body"]["study_id"]
    sessions = SessionStore(service.settings.workspace)
    with sessions.turn_gate(sid):
        with sessions.connect() as db:
            row = db.execute(
                "SELECT * FROM agent_intents WHERE intent_id=?", (record["intent_id"],)
            ).fetchone()
        spec = research_registry(
            service, study_id, sessions, sid, read_only=False
        ).snapshot()[row["tool"]]
        import json

        args = spec.prepare(json.loads(row["arguments"]))
        call = ToolCall(row["call_id"], row["tool"], args)
        gate = ActionPolicy(
            service,
            sid,
            service.settings.model_copy(update={"active_study_id": study_id}),
        )
        permit = await gate.authorize(
            {"call": call, "args": args, "spec": spec, "intent": row["intent_id"]},
            row["turn_id"],
        )
        if permit["status"] == "ask":
            return permit
        result = {"ok": False, "error": permit.get("reason")}
        if permit["status"] == "allow":
            sessions.intent_status(row["intent_id"], "dispatched")
            try:
                result = {"ok": True, "value": await spec.execute(args)}
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            gate.complete(row["intent_id"], result["ok"])
        sessions.intent_status(
            row["intent_id"], "completed" if result["ok"] else "denied", result
        )
        sessions.append(
            sid,
            row["turn_id"],
            row["group_id"],
            Message("tool", encode(result), tool_call_id=row["call_id"]),
        )
        sessions.finish_turn(
            row["turn_id"],
            "completed" if result["ok"] else "tool_error",
            encode(result),
            0,
            "external-client",
        )
        sessions.append_event(
            sid,
            row["turn_id"],
            row["group_id"],
            {
                "type": "tool.completed",
                "name": row["tool"],
                "source": "external-mcp",
                "ok": result["ok"],
            },
        )
        return result
