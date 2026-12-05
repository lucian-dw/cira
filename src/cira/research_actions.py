"""Structured Workflow decisions pass the same gate without inventing model calls."""

import asyncio
import json
from .action_policy import ActionPolicy
from .agent.messages import ToolCall
from .agent.registry import ToolSpec, ProposalArgs
from .agent.provider_capabilities import session_settings
from .projects import Projects, resolve_session


def authorize(service, item, proposal):
    sid = resolve_session(service.settings, item["study_id"])
    projects = Projects(service.settings)
    session = projects.session(sid)
    settings, _, _ = session_settings(service.settings, session)
    settings.active_study_id = item["study_id"]
    gate = ActionPolicy(service, sid, settings)
    with projects.sessions.connect() as db:
        task = db.execute(
            "SELECT task_id FROM session_studies WHERE study_id=?", (item["study_id"],)
        ).fetchone()
        previous = db.execute(
            "SELECT id,status FROM action_approvals WHERE intent_id=?",
            ("workflow-" + item["analysis_id"],),
        ).fetchone()
    gate.task_id = task[0] if task else None
    arguments = {"proposal": proposal.model_dump(mode="json")}
    spec = ToolSpec(
        "submit_experiment",
        "Submit an approved Workflow proposal",
        ProposalArgs.model_json_schema(),
        lambda **_: None,
        False,
        True,
        ProposalArgs,
    )
    action = {
        "call": ToolCall(item["analysis_id"], "submit_experiment", arguments),
        "args": arguments,
        "intent": "workflow-" + item["analysis_id"],
        "spec": spec,
    }
    if previous and previous["status"] == "dispatching":
        # Numerical jobs cannot start without their durable ledger row.
        try:
            service.store.job(proposal.run_id)
        except KeyError:
            gate._update(previous["id"], "approved")
        else:
            return {
                "status": "allow",
                "approval_id": previous["id"],
                "reconciled": True,
            }, gate
    permit = asyncio.run(gate.authorize(action, item.get("turn_id")))
    if permit["status"] == "ask" and (
        not previous or previous["status"] != "awaiting_user"
    ):
        projects.sessions.append_event(
            sid,
            item.get("turn_id"),
            item["analysis_id"],
            {
                "type": "approval.requested",
                "approval_id": permit["approval_id"],
                "task_id": gate.task_id,
                "source": "workflow",
                "run_id": proposal.run_id,
            },
        )
    return permit, gate


def report_decision(service, study_id, status):
    from .task_reports import build

    projects = Projects(service.settings)
    with projects.sessions.connect() as db:
        row = db.execute(
            "SELECT owner_session_id,task_id FROM session_studies WHERE study_id=?",
            (study_id,),
        ).fetchone()
    if row and row[1]:
        build(service, row[1], status=status)
        projects.sessions.append_event(
            row[0],
            None,
            study_id,
            {
                "type": "report.ready",
                "task_id": row[1],
                "study_id": study_id,
                "status": status,
            },
        )
