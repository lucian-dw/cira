"""Root-scoped native tools; domain tools remain optional capability packs."""

import json
import os
from pathlib import Path
import shlex
import subprocess
from pydantic import Field
from ..models import Model
from ..projects import Projects, identifier
from .registry import (
    ToolSpec,
    ToolRegistry,
    ContextHistoryArgs,
    ArtifactArgs,
    AttachmentReadArgs,
    MemoryReadArgs, SourceReadArgs, SearchArgs, EvidenceArgs,
)
from .context import Artifacts
from .workspace_io import operate
from .prompt_registry import project_instructions
from ..ssh_remote import ssh_options
from .session import encode


def remote_operation(settings, host_id, root, operation, args):
    settings.refresh_ssh()
    host = settings.ssh_hosts[host_id]
    source = Path(__file__).with_name("workspace_io.py").read_text(encoding="utf-8")
    source += '\nimport json,sys\nr=json.load(sys.stdin)\ntry: print(json.dumps({"value":operate(r["root"],r["operation"],r["args"])}))\nexcept Exception as e: print(json.dumps({"error":str(e)}))\n'
    result = subprocess.run(
        [
            "ssh",
            *ssh_options(host.config_file),
            host.destination,
            shlex.join([host.python, "-c", source]),
        ],
        input=json.dumps({"root": root, "operation": operation, "args": args}),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=20,
    )
    if result.returncode:
        raise RuntimeError(
            "SSH connection failed; check campus network/VPN and key login: "
            + result.stderr[-1000:]
        )
    reply = json.loads(result.stdout)
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply["value"]


class FileArgs(Model):
    path: str = "."


class ListArgs(FileArgs):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=150, ge=1, le=300)


class ReadFileArgs(FileArgs):
    dataset: str | None = Field(default=None, description="Internal HDF5/MAT v7.3 dataset for a bounded array preview.")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=8000, ge=1, le=16000)


class SearchFilesArgs(FileArgs):
    query: str = Field(min_length=1, max_length=300)
    glob: str = "*"
    limit: int = Field(default=60, ge=1, le=100)


class PatchArgs(FileArgs):
    old_text: str = Field(max_length=200000)
    new_text: str = Field(max_length=200000)


class CommandArgs(Model):
    job_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
    command: str = Field(min_length=1, max_length=24000)
    cwd: str = "."
    timeout_seconds: int | None = Field(default=None, ge=1, description='Optional command deadline in seconds; omit for long-running work.')
    wait_seconds: float | None = Field(default=None, ge=0, le=10)
    gpu: bool = Field(default=False, description='Use the shared GPU lock for CUDA/training; busy jobs wait.')


class JobArgs(Model):
    job_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


class PlaybookArgs(Model):
    playbook_id: str


class Workspace:
    def __init__(self, settings, sid, task_id=None):
        self.settings, self.sid = settings, sid
        self.projects = Projects(settings)
        self.session = self.projects.session(sid)
        self.task_id = task_id or self.session["active_task_id"]
        self.project = self.projects.project(self.session["project_id"])

    def operation(self, name, args):
        project = self.projects.project(self.project.id)
        if not project.trusted:
            raise PermissionError("Project trust is required for file access")
        if project.executor_id == "local":
            return operate(project.root_uri, name, args)
        return remote_operation(
            self.settings, project.executor_id, project.root_uri, name, args
        )

    def action(self, args, *, risk="R0", command=False, content=True):
        paths = [args.get("cwd", ".") if command else args.get("path", ".")]
        instructions = (
            project_instructions(self.project, Path(self.project.root_uri) / paths[0])
            if self.project.executor_id == "local"
            else []
        )
        if command:
            is_windows_local = os.name == "nt" and self.project.executor_id == "local"
            try:
                raw_tokens = shlex.split(args["command"], posix=not is_windows_local)
            except ValueError:
                try:
                    raw_tokens = shlex.split(args["command"], posix=False)
                except ValueError:
                    import re
                    raw_tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', args["command"])
            tokens = [
                t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in {'"', "'"} else t
                for t in raw_tokens
            ]
            sensitive = {".env", "provider-secrets.json", "id_ed25519", "id_rsa"}
            if any(
                Path(t).name in sensitive
                or any(part in sensitive for part in t.replace("\\", "/").split("/"))
                for t in tokens
            ):
                raise PermissionError("Credentials are outside project command inputs")
            for token in tokens:
                if token.endswith(
                    (".py", ".sh", ".js", ".ts")
                ) and not token.startswith("-"):
                    paths.append(token)
            if tokens and Path(tokens[0]).name.lower().startswith("python") and "-c" in tokens:
                code_index = tokens.index("-c") + 1
                if code_index < len(tokens):
                    import ast
                    try:
                        code = ast.parse(tokens[code_index])
                    except SyntaxError:
                        code = None
                    if code is not None:
                        for node in ast.walk(code):
                            modules = (
                                [a.name for a in node.names]
                                if isinstance(node, ast.Import)
                                else [node.module]
                                if isinstance(node, ast.ImportFrom) and node.module
                                else []
                            )
                            paths.extend(
                                str(
                                    Path(args.get("cwd", "."))
                                    / (name.replace(".", "/") + ".py")
                                )
                                for name in modules
                            )
            if any(
                word in args["command"]
                for word in (
                    "rm ",
                    "git push",
                    "git reset",
                    "git clean",
                    "sudo ",
                    "chmod ",
                    "rsync --delete",
                )
            ):
                risk = "R3"
        paths.extend(rule["path"] for rule in instructions)
        versions = self.operation("versions", {"paths": paths, "content": content})
        network = (
            [self.project.executor_id] if self.project.executor_id != "local" else []
        )
        if command and any(
            w in args["command"]
            for w in ("curl ", "wget ", "pip ", "npm ", "ssh ", "http://", "https://")
        ):
            network.append("command network")
        import posixpath

        cwd = (
            (
                str(Path(self.project.root_uri) / versions[0]["path"])
                if self.project.executor_id == "local"
                else posixpath.join(self.project.root_uri, versions[0]["path"])
            )
            if command
            else self.project.root_uri
        )
        return {
            "targets": [v["path"] for v in versions],
            "file_versions": versions,
            "risk": risk,
            "network": network,
            "cwd": cwd,
            "project_instructions": instructions,
        }

    def patch(self, **args):
        result = self.operation("patch", args)
        body = {k: result[k] for k in ("path", "version")}
        with self.projects.sessions.connect() as db:
            import time

            db.execute(
                "INSERT INTO task_changes VALUES(?,?,?,?,?,?,?,?)",
                (
                    identifier("change"),
                    self.task_id,
                    self.sid,
                    result["path"],
                    result["before"],
                    result["after"],
                    json.dumps(body),
                    time.time(),
                ),
            )
        return {**body, "change_recorded": True}

    def read(self, **args):
        current = self.operation('read', args)
        if 'text' not in current:
            return current
        instructions = project_instructions(self.project, Path(self.project.root_uri)/args['path']) if self.project.executor_id == 'local' else []
        with self.projects.sessions.connect() as db:
            row = db.execute("""SELECT m.seq,i.result FROM agent_messages m
                JOIN agent_intents i ON i.turn_id=m.turn_id AND i.call_id=json_extract(m.message,'$.tool_call_id')
                JOIN agent_sessions s ON s.session_id=m.session_id
                LEFT JOIN context_observations o ON o.session_id=m.session_id AND o.seq=m.seq
                WHERE m.session_id=? AND i.tool='read_file' AND m.seq>s.compacted_through AND o.seq IS NULL
                  AND m.created>=COALESCE((SELECT MAX(created) FROM context_epochs WHERE session_id=?),0)
                  AND json_extract(i.result,'$.value.text') IS NOT NULL
                  AND json_extract(i.arguments,'$.path')=?
                  AND json_extract(i.arguments,'$.offset')=? AND json_extract(i.arguments,'$.limit')=?
                ORDER BY m.seq DESC LIMIT 1""",
                (self.sid,self.sid,args['path'],args['offset'],args['limit'])).fetchone()
        if row:
            value = json.loads(row['result'])['value']
            if (all(value.get(key) == current.get(key) for key in ('text', 'offset', 'offset_unit', 'next_offset', 'has_more'))
                    and value.get('project_instructions') == instructions):
                return {'path':current['path'], 'unchanged':True,
                        'reference':{'kind':'history','id':f"{self.sid}:{row['seq']}"},
                        'message':'Requested range is unchanged; use the content already loaded in this context.'}
        return {**current, 'project_instructions':instructions}


def workspace_registry(service, sid, *, task_id=None, study_id=None):
    from ..command_jobs import ProjectCommands
    from .attachments import AttachmentStore, read_session_attachment

    workspace = Workspace(service.settings, sid, task_id)
    sessions = workspace.projects.sessions
    artifacts = Artifacts(sessions, sid, study_id)
    registry = ToolRegistry()
    from .attachment_transfer import register_attachment_transfer
    register_attachment_transfer(registry, workspace)

    def add(
        name,
        description,
        model,
        handler,
        *,
        read=True,
        risk="R0",
        command=False,
        action=True,
        deferred=False,
        group="workspace",
    ):
        registry.register(
            ToolSpec(
                name,
                description,
                model.model_json_schema,
                handler,
                read,
                False,
                model,
                action=(lambda args: workspace.action(args, risk=risk, command=command, content=not read))
                if action
                else None,
                deferred=deferred,
                group=group,
            )
        )

    add(
        "list_files",
        "List a project directory; paged and rooted.",
        ListArgs,
        lambda **a: workspace.operation("list", a),
    )
    add(
        "read_file",
        "Read bounded UTF-8 text at a byte offset, or structured NPY/MAT/HDF5 metadata and array values at an element offset. Use next_offset to continue. Nested AGENTS.md rules apply.",
        ReadFileArgs,
        workspace.read,
    )
    add(
        "search_files",
        "Search literal text in bounded project files. Returns paths and line numbers.",
        SearchFilesArgs,
        lambda **a: workspace.operation("search", a),
    )
    add(
        "edit_file",
        "Replace one exact block, or create a new text file with empty old_text. Records task-owned diff.",
        PatchArgs,
        workspace.patch,
        read=False,
        risk="R1",
    )
    jobs = ProjectCommands(service.settings, sid, task_id=workspace.task_id)
    add(
        "run_command",
        "Run a project command; stable job_id, bounded wait, durable receipt. Set gpu=true for CUDA/training to queue on the shared GPU lock. Poll status instead of resubmitting.",
        CommandArgs,
        lambda **a: jobs.run(
            workspace.project.executor_id,
            **{**a, "cwd": workspace.action(a, command=True, content=False)["cwd"]},
        ),
        read=False,
        risk="R2",
        command=True,
    )
    add(
        "command_status",
        "Read this session command status and paged output.",
        JobArgs,
        jobs.read_status,
        action=False,
    )
    add(
        "cancel_command",
        "Request cancellation of a session-owned command.",
        JobArgs,
        lambda job_id, **_: jobs.cancel(job_id),
        read=False,
        risk="R2",
        action=False,
    )
    add(
        "read_context_artifact",
        "Read a published tool-output reference.",
        ArtifactArgs,
        lambda **args: artifacts.read(**args, allowed_classes=service.settings.model_external_classes),
        action=False,
    )
    add(
        "read_attachment",
        "Read document text or inspect NPY/MAT/HDF5 variables and bounded values. Offsets are characters for text, elements for arrays; use next_offset. Images are separate model inputs.",
        AttachmentReadArgs,
        lambda **args: read_session_attachment(service.settings, sid, **args),
        action=False,
    )

    def history(seq, offset=0, limit=4000):
        from .messages import Message

        with sessions.connect() as db:
            row = db.execute(
                "SELECT message FROM agent_messages WHERE session_id=? AND seq=?",
                (sid, seq),
            ).fetchone()
        if row is None:
            raise KeyError("History reference not in this session. Use search_chat_history for a matching sequence.")
        text = encode(Message.from_dict(json.loads(row[0])).as_dict(include_image_data=False))
        return {
            "text": text[offset : offset + limit],
            "next_offset": offset + limit,
            "has_more": len(text) > offset + limit,
            "reference": {"kind": "history", "id": sid + ":" + str(seq)},
        }

    add(
        "read_context_history",
        "Read a retained history source by sequence.",
        ContextHistoryArgs,
        history,
        action=False,
    )
    from .project_memory import HistorySearch, ProtocolMemory, search_history, save_protocol
    add('search_chat_history', 'Find a user or assistant phrase in this conversation, including older turns. Returns valid sequences for read_context_history.',
        HistorySearch, lambda query: search_history(sessions, sid, query), action=False, deferred=True, group='knowledge')
    add('save_project_protocol', 'When the user asks to remember research conventions across sessions, save verbatim user quotes as a project memory. To update, pass card_id and expected_version.',
        ProtocolMemory, lambda **args: save_protocol(service, workspace, **args), read=False, risk='R1', deferred=True, group='knowledge')
    from ..knowledge.providers import recall, MemoryQuery
    from ..knowledge.cards import Knowledge
    from ..evidence import EvidenceResolver

    async def search_experience(query='', conditions=None):
        return await recall(service, MemoryQuery(
            query=query, project_id=workspace.project.id, session_id=sid,
            conditions={**(conditions or {}), 'project_id':workspace.project.id},
            allowed_classes=service.settings.model_external_classes,
            max_tokens=service.settings.context_memory_tokens,
        ))

    resolver = EvidenceResolver(service, project_id=workspace.project.id, session_id=sid,
                                allowed_classes=service.settings.model_external_classes)

    def read_memory(card_id, version=None):
        resolver.require([{'kind':'memory','id':card_id}])
        card = Knowledge(service.store, service.settings).read(card_id, version)
        if card['data_class'] not in service.settings.model_external_classes or not Knowledge(service.store, service.settings).allowed_in_project(card, workspace.project.id):
            raise PermissionError('Memory is outside the model data scope')
        return card

    def read_source(source_id, offset=0, limit=4000):
        result = resolver.resolve({'kind':'source','id':source_id}, offset=offset, limit=limit)
        if result['status'] != 'resolved':
            raise PermissionError(str(result.get('reason')))
        return result['value']

    add('search_experience', 'Recall project experience and research playbooks, preserving their applicability.', SearchArgs, search_experience, action=False, deferred=True, group='knowledge')
    add('read_memory', 'Read a published experience card and its source references.', MemoryReadArgs, read_memory, action=False, deferred=True, group='knowledge')
    add('read_source', 'Read a registered scientific source document by character range.', SourceReadArgs, read_source, action=False, deferred=True, group='knowledge')
    add('read_playbook', 'Read a project research procedure; this does not execute it.', PlaybookArgs,
        lambda playbook_id: resolver.require([{'kind':'playbook','id':playbook_id}])[0]['value'], action=False, deferred=True, group='knowledge')
    add('read_evidence', 'Read a published project run, history, source or artifact by reference.', EvidenceArgs,
        lambda reference,offset,limit: resolver.resolve(reference,offset=offset,limit=limit), action=False, deferred=True, group='knowledge')
    from ..sessions_tools import register_studies

    register_studies(service, workspace, registry)
    from ..scientific_tools import register as register_science
    register_science(service,workspace,registry)
    from .web_tools import register_web_tools
    register_web_tools(service, workspace, registry, sessions, artifacts, study_id=study_id)
    return registry
