"""On-demand project input copies; upload storage and scientific assets stay separate."""

import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess

from ..models import Model
from ..ssh_remote import ssh_options
from .attachments import session_attachment_store
from .attachment_files import existing, fingerprint, receive
from .registry import ToolSpec


class TransferAttachmentArgs(Model):
    attachment_id: str


class AttachmentTransfer:
    def __init__(self, workspace):
        self.workspace = workspace

    def inputs(self, attachment_id):
        workspace = self.workspace
        project = workspace.projects.project(workspace.project.id)
        if not project.trusted:
            raise PermissionError('Project trust is required for attachment transfer')
        store = session_attachment_store(workspace.settings, workspace.sid, attachment_id)
        source, name, _ = store.original(attachment_id)
        if not re.fullmatch(r'attachment-[A-Za-z0-9_-]+', attachment_id):
            raise ValueError('Invalid attachment ID')
        if (not name or name in {'.', '..'} or '/' in name or '\\' in name
                or any(ord(c) < 32 for c in name)):
            raise ValueError('Invalid attachment filename')
        relative = str(PurePosixPath('data', 'attachments', attachment_id, name))
        return project, source, relative

    def action(self, args):
        project, source, relative = self.inputs(args['attachment_id'])
        action = self.workspace.action({'path': relative}, risk='R2', content=False)
        # Include the exact source identity in the existing approval/grant identity.
        action['file_versions'].append({'path': 'attachment:' + args['attachment_id'], **fingerprint(source)})
        action['targets'] = [relative]
        return action

    def remote(self, project, relative, expected, source=None):
        settings = self.workspace.settings
        settings.refresh_ssh()
        host = settings.ssh_hosts[project.executor_id]
        code = Path(__file__).with_name('attachment_files.py').read_text(encoding='utf-8')
        request = json.dumps({'root': project.root_uri, 'relative': relative, 'expected': expected})
        operation = 'receive(r["root"],r["relative"],sys.stdin.buffer,r["expected"])' if source else 'existing(r["root"],r["relative"],r["expected"])'
        code += '\nimport json,sys\nr=json.loads(sys.argv[1])\nprint(json.dumps(' + operation + '))\n'
        command = ['ssh', *ssh_options(host.config_file), host.destination,
                   shlex.join([host.python, '-c', code, request])]
        result = subprocess.run(command, stdin=source if source is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=300 if source else 30)
        if result.returncode:
            raise RuntimeError('Attachment SSH transfer failed: ' + result.stderr.decode('utf-8', errors='replace')[-1500:])
        return json.loads(result.stdout)

    def transfer(self, attachment_id):
        project, source, relative = self.inputs(attachment_id)
        expected = fingerprint(source)
        if project.executor_id == 'local':
            result = existing(project.root_uri, relative, expected)
            if result is None:
                with source.open('rb') as stream:
                    result = receive(project.root_uri, relative, stream, expected)
        else:
            result = self.remote(project, relative, expected)
            if result is None:
                with source.open('rb') as stream:
                    result = self.remote(project, relative, expected, stream)
        return {**result, 'attachment_id': attachment_id, 'executor_id': project.executor_id,
                'relative_path': relative, 'original_preserved': True}


def register_attachment_transfer(registry, workspace):
    transfer = AttachmentTransfer(workspace)
    registry.register(ToolSpec(
        'transfer_attachment',
        'Copy a session attachment on demand to this project executor at data/attachments/<attachment-id>/<original-name>. '
        'Use before remote commands when the source_path belongs to the Harness host. '
        'Returns the executor path and SHA-256; reuses identical copies, preserves originals, and refuses conflicting files. '
        'Does not extract archives or register a scientific dataset.',
        TransferAttachmentArgs.model_json_schema, transfer.transfer, False, False,
        TransferAttachmentArgs, action=transfer.action,
    ))
