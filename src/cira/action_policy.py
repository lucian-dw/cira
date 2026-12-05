"""One action gate: deterministic rules, bounded independent review, durable approval."""

import asyncio
import fnmatch
import json
import time

from .agent.messages import Message, Usage
from .agent.session import encode
from .project_models import ActionEnvelope, ReviewDecision
from .projects import Projects, identifier


def identity(action):
    return {
        "study_id": action.get("study_id"),
        **{
            k: action[k]
            for k in (
                "tool",
                "args",
                "project_id",
                "executor_id",
                "cwd",
                "targets",
                "network",
                "file_versions",
                "policy_revision",
                "policy_rules",
                "project_instructions",
                "data_class",
                "effect",
            )
        },
    }


class ActionPolicy:
    def __init__(self, service, sid, settings=None):
        self.service, self.sid = service, sid
        self.settings = settings or service.settings
        self.projects = Projects(service.settings)
        self.sessions = self.projects.sessions

    def envelope(self, item):
        session = self.projects.session(self.sid)
        project = self.projects.project(session["project_id"])
        task_id = getattr(self, "task_id", None) or session["active_task_id"]
        task = self.projects.task(task_id) if task_id else None
        from .agent.task_context import format_action_user_request, task_instructions
        updates = task_instructions(self.sessions, self.sid, task_id) if task_id else []
        user_request = format_action_user_request(
            task_id, task["goal"] if task else "", updates
        )
        details = item["spec"].action(item["args"]) if item["spec"].action else {}
        return ActionEnvelope(
            intent_id=item["intent"],
            call_id=item["call"].id,
            tool=item["call"].name,
            args=item["args"],
            project_id=project.id,
            session_id=self.sid,
            study_id=self.settings.active_study_id,
            task_id=task_id,
            cwd=project.root_uri,
            executor_id=project.executor_id,
            effect=item["spec"].effect,
            risk="R0" if item["spec"].read_only else "R2",
            data_class=project.data_class,
            policy_revision=project.trust_revision,
            policy_rules=self.settings.action_rules,
            user_request=user_request,
            **{k: v for k, v in details.items() if k not in {"cwd", "risk", "data_class"}},
        ).model_copy(update={k: v for k, v in details.items() if k in {"cwd", "risk", "data_class"}})

    @staticmethod
    def targets(action):
        # Commands include their cwd before the files they operate on.
        return [p for p in action.targets if p != "."] or action.targets

    @staticmethod
    def matches(rule, action):
        if rule.get("tool") and not fnmatch.fnmatch(action.tool, rule["tool"]):
            return False
        if rule.get("executor_id") and rule["executor_id"] != action.executor_id:
            return False
        if rule.get("command") is not None and rule["command"] != action.args.get(
            "command"
        ):
            return False
        if rule.get("path") and not action.targets:
            return False
        if rule.get("path") and not any(
            fnmatch.fnmatch(p, rule["path"]) for p in ActionPolicy.targets(action)
        ):
            return False
        return True

    def deterministic(self, action):
        session = self.projects.session(self.sid)
        project = self.projects.project(action.project_id)
        if (
            action.tool
            in {"edit_file", "run_command", "list_files", "read_file", "search_files", "transfer_attachment"}
            and not project.trusted
        ):
            return "deny", "Project is not trusted"
        matches = [
            r
            for r in [*self.settings.action_rules, *project.rules]
            if self.matches(r, action)
        ]
        rule_decision = next(
            (
                effect
                for effect in ("deny", "ask")
                if any(r["decision"] == effect for r in matches)
            ),
            None,
        )
        if rule_decision in {"deny", "ask"}:
            return rule_decision, "Explicit " + rule_decision + " rule"
        allow_rules = [r for r in matches if r["decision"] == "allow"]
        if allow_rules and all(
            any(not r.get("path") or fnmatch.fnmatch(p, r["path"]) for r in allow_rules)
            for p in self.targets(action)
        ):
            rule_decision = "allow"
        if action.risk == "R4":
            return "deny", "Action is forbidden by project policy"
        if action.tool in {'draft_study','propose_scientific_workflow','propose_followup','request_clarification','register_attachment_dataset'}:
            return "allow", "Controlled unapproved plan save"
        if action.effect == "experiment":
            from .policy import current_approval

            study_id = self.settings.active_study_id
            approval = (
                current_approval(self.service.store, study_id) if study_id else None
            )
            # Pre-contract studies retain only their recorded scientific budget
            # and parameter authorization, not a blanket project permission.
            historical_scope = False
            if study_id and not approval:
                study = self.service.store.spec(study_id)
                historical_scope = (study.contract_id is None and study.policy.enabled
                                    and bool(study.policy.approved_by))
            if (not approval and not historical_scope) or not self.service.store.state(study_id).goal_authorized:
                return (
                    "deny",
                    "A separate scientific study approval and Goal authorization are required",
                )
            return (
                "allow",
                "Approved scientific scope; the experiment service rechecks parameters, protocol and compute budget",
            )
        if rule_decision == "allow":
            return "allow", "Explicit allow rule"
        if action.risk == "R0":
            return "allow", "Approved read scope"
        # Workspace grants never replace scientific admission checks.
        with self.sessions.connect() as db:
            grants = db.execute(
                "SELECT body FROM action_grants WHERE project_id=? AND (session_id IS NULL OR session_id=?) AND expires>?",
                (project.id, self.sid, time.time()),
            ).fetchall()
        if any(
            json.loads(g[0]) == identity(action.model_dump(mode="json")) for g in grants
        ):
            return "allow", "Matching narrow user grant"
        if action.risk == "R1" and project.grants.get("edit"):
            return "allow", "Project edit grant"
        if any(
            n != action.executor_id for n in action.network
        ) and not project.grants.get("network"):
            return "ask", "Network scope needs authorization"
        mode = session["settings"]["permission_mode"]
        if mode == "full_access" and project.grants.get("full_access"):
            return "allow", "Full access in the granted project environment"
        if (
            mode == "auto_review"
            and project.grants.get("auto_review")
            and action.risk in {"R1", "R2"}
        ):
            return "review", "Delegated action review"
        return "ask", "Explicit user authorization is required"

    @staticmethod
    def _format_approval_row(row):
        value = dict(row)
        for field in ("body", "review", "decision"):
            value[field] = json.loads(value[field]) if value[field] else None
        return value

    def get(self, approval_id, *, history=False):
        with self.sessions.connect() as db:
            row = db.execute(
                "SELECT * FROM action_approvals WHERE id=?", (approval_id,)
            ).fetchone()
            if row is None:
                raise KeyError("Unknown approval")
            value = self._format_approval_row(row)
            if history:
                value["history"] = [
                    dict(r)
                    for r in db.execute(
                        "SELECT * FROM approval_history WHERE approval_id=? ORDER BY sequence",
                        (approval_id,),
                    )
                ]
        return value

    def list(self):
        with self.sessions.connect() as db:
            rows = db.execute(
                "SELECT * FROM action_approvals WHERE session_id=? ORDER BY created DESC",
                (self.sid,),
            ).fetchall()
        return [self._format_approval_row(row) for row in rows]

    async def authorize(self, item, tid):
        # File inspection can include an SSH round trip. Keep it off the shared
        # event loop so other sessions, streaming and cancellation stay live.
        action = await asyncio.to_thread(self.envelope, item)
        body = action.model_dump(mode="json")
        decision, reason = self.deterministic(action)
        with self.sessions.connect() as db:
            existing = db.execute(
                "SELECT id FROM action_approvals WHERE intent_id=?", (item["intent"],)
            ).fetchone()
        if decision == "deny":
            if existing:
                self._update(existing[0], "denied", review={"reason": reason})
            return {"status": "deny", "reason": reason}
        if existing:
            record = self.get(existing[0])
            if record["status"] == "denied":
                return {
                    "status": "deny",
                    "approval_id": record["id"],
                    "reason": "User denied this action",
                }
            if record["status"] == "approved":
                if identity(record["body"]) != identity(body):
                    self._update(
                        record["id"],
                        "awaiting_user",
                        body=body,
                        review={
                            "reason": "File/script or policy changed; approve the current action"
                        },
                    )
                else:
                    with self.sessions.connect() as db:
                        consumed = db.execute(
                            "UPDATE action_approvals SET status='dispatching',updated=? WHERE id=? AND status='approved'",
                            (time.time(), record["id"]),
                        ).rowcount
                    if consumed:
                        return {"status": "allow", "approval_id": record["id"]}
            if record["status"] in {"completed", "failed", "dispatching"}:
                return {
                    "status": "deny",
                    "approval_id": record["id"],
                    "reason": "Action already dispatched; recover its original receipt",
                }
            return {
                "status": "ask",
                "approval_id": record["id"],
                "reason": "Awaiting current user approval",
            }
        if decision in {"allow", "deny"}:
            return {"status": decision, "reason": reason}
        if decision == "review" and tid is None:
            with self.sessions.connect() as db:
                parent = db.execute(
                    "SELECT l.turn_id FROM task_turns l JOIN agent_turns t USING(turn_id) WHERE l.task_id=? ORDER BY t.started DESC LIMIT 1",
                    (action.task_id,),
                ).fetchone()
            if parent:
                tid = parent[0]
            else:
                decision, reason = (
                    "ask",
                    "Independent review needs an owning turn; user authorization required",
                )
        aid = identifier("approval")
        now = time.time()
        with self.sessions.connect() as db:
            db.execute(
                "INSERT INTO action_approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    aid,
                    self.sid,
                    item["intent"],
                    "awaiting_review" if decision == "review" else "awaiting_user",
                    encode(body),
                    None,
                    None,
                    None,
                    now,
                    now,
                ),
            )
        if decision == "review":
            with self.sessions.connect() as db:
                cached = db.execute(
                    "SELECT id,body,review,updated FROM action_approvals WHERE session_id=? AND status='completed' AND updated>? AND review IS NOT NULL ORDER BY updated DESC LIMIT 20",
                    (self.sid, now - 300),
                ).fetchall()
            match = next(
                (
                    r
                    for r in cached
                    if identity(json.loads(r["body"])) == identity(body)
                    and json.loads(r["body"]).get("user_request") == action.user_request
                    and json.loads(r["review"]).get("decision") == "allow"
                    and json.loads(r["review"]).get("cache_expires", r["updated"] + 300)
                    > now
                ),
                None,
            )
            try:
                if match:
                    reviewed = ReviewDecision.model_validate(
                        {
                            k: v
                            for k, v in json.loads(match["review"]).items()
                            if k in ReviewDecision.model_fields
                        }
                    )
                    self.review_receipt = {
                        "cache_source": match["id"],
                        "cache_expires": json.loads(match["review"]).get(
                            "cache_expires", match["updated"] + 300
                        ),
                    }
                else:
                    reviewed = await self.review(action, tid)
            except (ValueError, RuntimeError, TimeoutError) as exc:
                reviewed = ReviewDecision(
                    decision="ask",
                    risk=action.risk,
                    reason="Reviewer unavailable; user authorization required",
                )
                self.review_receipt = {"error": str(exc)[:300]}
            permitted = (
                reviewed.decision == "allow"
                and not reviewed.facts_needed
                and reviewed.risk not in {"R3", "R4"}
            )
            updated = self._update(
                aid,
                "approved"
                if permitted
                else "denied"
                if reviewed.decision == "deny"
                else "awaiting_user",
                review={**reviewed.model_dump(mode="json"), **getattr(self, "review_receipt", {})},
                expected_status="awaiting_review",
            )
            if not updated:
                # Approval was already cancelled or resolved while review was in flight.
                return {"status": "deny", "approval_id": aid, "reason": "Approval superseded while review was running"}
            if permitted:
                return await self.authorize(item, tid)
            if reviewed.decision == "deny":
                return {"status": "deny", "approval_id": aid, "reason": reviewed.reason}
        return {"status": "ask", "approval_id": aid, "reason": reason}

    async def review(self, action, tid):
        from .agent.prompt_registry import load
        from .agent.provider import create_provider
        from .agent.token_meter import TokenMeter
        from .agent.wire import record_wire

        project = self.projects.project(action.project_id)
        messages = [
            Message("system", load("action-reviewer")),
            Message(
                "system",
                encode(
                    {
                        "project": project.model_dump(mode="json"),
                        "hard_rules": self.settings.action_rules,
                    }
                ),
            ),
            Message(
                "user",
                encode(
                    {
                        "original_user_request": action.user_request,
                        "action": {
                            k: v
                            for k, v in action.model_dump(mode="json").items()
                            if k != "user_request"
                        },
                    }
                ),
            ),
        ]
        settings = self.settings.model_copy(
            update={"model_reasoning_effort": "none", "model_output_tokens": 768}
        )
        provider = create_provider(settings)
        provider.session_id, provider.request_role = self.sid, "review"
        provider.output_schema = ReviewDecision.model_json_schema()
        if not getattr(provider, "native_schema", False):
            messages[0].text += "\nJSON schema: " + encode(provider.output_schema)
        meter = TokenMeter(sessions=self.sessions, provider=provider.provider, model=provider.model, role="review", protocol=getattr(provider, 'api_format', None))
        measured = meter.measure(
            messages,
            [],
            output_reserve=768,
            response_schema=provider.output_schema
            if getattr(provider, "native_schema", False)
            else None,
        )
        rid = None
        self.review_receipt = {
            "input": [m.as_dict() for m in messages],
            "prompt_revision": "action-reviewer-v1",
        }
        try:
            if measured["total"] > 6144:
                raise ValueError("Review facts exceed the 6K bounded input")
            rid = self.sessions.reserve_request(
                self.sid,
                tid,
                measured["total"],
                settings,
                role="review",
                source=provider.provider
                if provider.provider in {"simulated", "external"}
                else "api",
            )
            self.review_receipt["request_id"] = rid
            provider.on_payload = lambda payload: record_wire(
                self.sessions, self.sid, rid, payload, getattr(provider, "scope", {}), role="review"
            )
            reply = await asyncio.wait_for(
                provider.complete(messages, [], max_tokens=768), 20
            )
            self.review_receipt.update(
                output=reply.message.text,
                model=reply.actual_model,
                receipt=getattr(provider, "last_receipt", None),
            )
            self.sessions.settle_request(
                rid,
                reply.usage,
                {},
                actual_model=reply.actual_model,
                receipt=getattr(provider, "last_receipt", None),
            )
            rid = None
            if reply.finish_reason != "stop" or reply.message.tool_calls:
                raise ValueError("Incomplete reviewer response")
            return ReviewDecision.model_validate_json(reply.message.text)
        except (ValueError, RuntimeError, TimeoutError) as exc:
            return ReviewDecision(
                decision="ask",
                risk=action.risk,
                reason="Independent review needs user input: " + str(exc)[:200],
                facts_needed=["User authorization"],
            )
        finally:
            if rid:
                self.sessions.settle_request(rid, Usage(), {})

    def _update(self, aid, status, *, body=None, review=None, expected_status=None):
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if expected_status is not None:
                cur_row = db.execute(
                    "SELECT status FROM action_approvals WHERE id=?", (aid,)
                ).fetchone()
                if cur_row is None or cur_row[0] != expected_status:
                    return False
            db.execute(
                "INSERT INTO approval_history(approval_id,status,body,review,decision,created) SELECT id,status,body,review,decision,? FROM action_approvals WHERE id=?",
                (now, aid),
            )
            where = "WHERE id=?" + (" AND status=?" if expected_status is not None else "")
            params = [
                status,
                encode(body) if body else None,
                encode(review) if review else None,
                now,
                aid,
            ]
            if expected_status is not None:
                params.append(expected_status)
            changed = db.execute(
                f"UPDATE action_approvals SET status=?,body=COALESCE(?,body),review=COALESCE(?,review),updated=? {where}",
                params,
            ).rowcount
        return bool(changed)

    def decide(self, aid, decision, *, scope="once"):
        if decision not in {"allow", "deny"} or scope not in {
            "once",
            "session",
            "project",
        }:
            raise ValueError("Unsupported approval decision or scope")
        record = self.get(aid)
        if record["session_id"] != self.sid:
            raise PermissionError("Approval belongs to another session")
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO approval_history(approval_id,status,body,review,decision,created) SELECT id,status,body,review,decision,? FROM action_approvals WHERE id=?",
                (time.time(), aid),
            )
            changed = db.execute(
                "UPDATE action_approvals SET status=?,decision=?,scope=?,updated=? WHERE id=? AND status IN ('awaiting_user','awaiting_review')",
                (
                    "approved" if decision == "allow" else "denied",
                    encode({"actor": "user", "decision": decision}),
                    scope,
                    time.time(),
                    aid,
                ),
            ).rowcount
            if changed and decision == "allow" and scope != "once":
                db.execute(
                    "INSERT INTO action_grants VALUES(?,?,?,?,?)",
                    (
                        identifier("grant"),
                        record["body"]["project_id"],
                        self.sid if scope == "session" else None,
                        encode(identity(record["body"])),
                        time.time() + 86400,
                    ),
                )
        return {**self.get(aid), "changed": bool(changed)}

    def complete(self, intent_id, ok):
        with self.sessions.connect() as db:
            db.execute(
                "UPDATE action_approvals SET status=?,updated=? WHERE intent_id=? AND status='dispatching'",
                ("completed" if ok else "failed", time.time(), intent_id),
            )

    def cancel_intent(self, intent_id):
        """Cancel an approval for one un-dispatched intent (including a just-consumed dispatching approval)."""
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT id FROM action_approvals WHERE intent_id=? AND status IN ('awaiting_user','awaiting_review','approved','dispatching')",
                (intent_id,),
            ).fetchone()
            if row is None:
                return False
            db.execute(
                "INSERT INTO approval_history(approval_id,status,body,review,decision,created) SELECT id,status,body,review,decision,? FROM action_approvals WHERE id=?",
                (now, row[0]),
            )
            changed = db.execute(
                "UPDATE action_approvals SET status='cancelled',updated=? WHERE id=? AND status IN ('awaiting_user','awaiting_review','approved','dispatching')",
                (now, row[0]),
            ).rowcount
        return bool(changed)

    def cancel_turn(self, tid):
        with self.sessions.connect() as db:
            db.execute(
                "UPDATE action_approvals SET status='cancelled',updated=? WHERE intent_id IN (SELECT intent_id FROM agent_intents WHERE turn_id=?) AND status IN ('awaiting_user','awaiting_review','approved')",
                (time.time(), tid),
            )
