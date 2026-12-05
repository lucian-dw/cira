"""Native OpenSSH tools: durable remote jobs, bounded output, normal agent receipts."""
import json
from pathlib import Path
import shlex
import subprocess
import time
import uuid

from pydantic import Field

from .config import write_json
from .filelock import lock_file
from .models import Model

TERMINAL = {'completed', 'failed', 'cancelled', 'timed_out'}
ACTIVE = {'running', 'resource_wait'}
JOB_ID = r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$'


class SSHRun(Model):
    host: str
    job_id: str = Field(pattern=JOB_ID)
    command: str = Field(min_length=1, max_length=24000)
    cwd: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, description='Optional command deadline in seconds; omit for long-running work.')
    wait_seconds: float | None = Field(default=None, ge=0, le=10)
    gpu: bool = Field(default=False, description='Use the shared remote GPU lock; busy jobs wait without launching CUDA.')


class SSHStatus(Model):
    job_id: str = Field(pattern=JOB_ID)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)
    wait_seconds: float = Field(default=0, ge=0, le=10)


class SSHCancel(Model):
    job_id: str = Field(pattern=JOB_ID)


class SSHJobs:
    def __init__(self, settings, study_id, session_id=None, *, namespace='ssh-jobs'):
        self.settings, self.study_id = settings, study_id
        self.session_id = session_id or 'research-' + study_id
        self.directory = settings.workspace / namespace / study_id
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock_path = settings.workspace / 'ssh-jobs.lock'

    def _path(self, job_id):
        SSHCancel(job_id=job_id)
        return self.directory / (job_id + '.json')

    def _load(self, job_id):
        return json.loads(self._path(job_id).read_text(encoding='utf-8'))

    def _update(self, job_id, **changes):
        with self.lock_path.open('a') as lock:
            lock_file(lock)
            row = self._load(job_id)
            row.update(changes)
            write_json(self._path(job_id), row)
        return row

    def _rpc(self, row, action, **options):
        self.settings.refresh_ssh()
        host = self.settings.ssh_hosts[row['host']]
        source = Path(__file__).with_name('ssh_remote.py').read_text(encoding='utf-8')
        from .ssh_remote import ssh_options
        command = ['ssh', *ssh_options(host.config_file),
                   host.destination, shlex.join([host.python, '-c', source])]
        request = {**row['request'], 'job_dir': row['remote_dir'], 'action': action, **options}
        try:
            reply = subprocess.run(command, input=json.dumps(request), text=True,
                                   encoding='utf-8', errors='replace',
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        except subprocess.TimeoutExpired:
            raise RuntimeError('SSH request timed out; check campus network/VPN and query the same job_id before retrying') from None
        if reply.returncode:
            raise RuntimeError('SSH failed; check key login, campus network/VPN and host config: ' + reply.stderr[-1000:])
        result = json.loads(reply.stdout)
        if not result['ok']:
            raise RuntimeError(result['error'])
        return result['value']

    def remote_directory(self, uid, host):
        return '~/.local/share/cira/ssh-jobs/'+uid

    def job_metadata(self):
        from .agent.session import SessionStore
        with SessionStore(self.settings.workspace).connect() as db:
            owner = db.execute(
                'SELECT l.task_id FROM agent_sessions s JOIN task_turns l ON l.turn_id=s.active_turn WHERE s.session_id=?',
                (self.session_id,),
            ).fetchone()
        return {'task_id': owner[0]} if owner else {}

    def run(self, host, job_id, command, cwd=None, timeout_seconds=None, wait_seconds=None, gpu=False):
        if host != 'local':
            self.settings.refresh_ssh()
        foreground = self.settings.command_wait_seconds
        wait_seconds = min(foreground, foreground if wait_seconds is None else wait_seconds)
        target = self.settings.ssh_hosts[host]  # Only explicitly configured destinations.
        if target.max_seconds is not None:
            if timeout_seconds is None:
                timeout_seconds = target.max_seconds
            elif timeout_seconds > target.max_seconds:
                raise ValueError(f'SSH timeout exceeds the configured host limit ({target.max_seconds}s)')
        request = {'command': command, 'cwd': cwd or target.workdir, 'timeout_seconds': timeout_seconds}
        if gpu:
            request['gpu'] = True
        with self.lock_path.open('a') as lock:
            lock_file(lock)
            path = self._path(job_id)
            if path.exists():
                row = self._load(job_id)
                if row['host'] != host or row['request'] != request:
                    raise ValueError('job_id already exists with different parameters')
            else:
                active = [json.loads(p.read_text(encoding='utf-8')) for namespace in ('ssh-jobs','command-jobs') for p in (self.settings.workspace / namespace).glob('*/*.json')]
                if sum(r['host'] == host and r['status'] not in TERMINAL for r in active) >= target.max_concurrent:
                    raise ValueError('SSH host concurrency limit reached; query existing jobs first')
                uid = uuid.uuid4().hex
                row = {'job_id': job_id, 'uid': uid, 'host': host, 'study_id': self.study_id,
                       'session_id': self.session_id, 'request': request, 'created': time.time(),
                       'remote_dir': self.remote_directory(uid,host),
                       'status': 'submitting', 'next_check': 0, 'delivered': False, 'auto_resume': False}
                from .agent.session import SessionStore
                with SessionStore(self.settings.workspace).connect() as db:
                    turn = db.execute('SELECT t.provider FROM agent_turns t JOIN agent_sessions s ON t.turn_id=s.active_turn WHERE s.session_id=?', (self.session_id,)).fetchone()
                row.update(self.job_metadata())
                row['auto_resume'] = row.get('auto_resume', False) or bool(
                    turn and turn[0] not in {'simulated', 'external', 'external-mcp'}
                    and (row.get('task_id') or self.session_id == 'research-' + self.study_id))
                write_json(path, row)  # Persist identity before dispatch; never invent a retry ID.
        result = self._rpc(row, 'start')
        self._update(job_id, status=result['status'], result=result)
        result = self.status(job_id, wait_seconds=wait_seconds)
        if result['status'] in TERMINAL:
            self._update(job_id, delivered=True)  # The current turn already owns this result.
        return result

    def status(self, job_id, offset=0, limit=4000, wait_seconds=0):
        row = self._load(job_id)
        until = time.monotonic() + wait_seconds
        while True:
            result = self._rpc(row, 'status', offset=offset, limit=limit)
            if result['status'] not in ACTIVE or time.monotonic() >= until:
                break
            time.sleep(min(.3, max(0, until-time.monotonic())))
        self._update(job_id, status=result['status'], result=result, last_error=None,
                     next_check=time.time()+self.settings.watch_interval_seconds)
        return {'job_id': job_id, 'host': row['host'], **result}

    def cancel(self, job_id):
        row = self._load(job_id)
        result = self._rpc(row, 'cancel')
        self._update(job_id, auto_resume=False)
        return {'job_id': job_id, **result, 'cancel_requested': result['status'] not in TERMINAL}

    def read_status(self, job_id, **options):
        result = self.status(job_id, **options)
        if result['status'] in TERMINAL:
            row = self._update(job_id, delivered=True)
            if row.get('task_id'):
                from .agent.session import SessionStore
                with SessionStore(self.settings.workspace).connect() as db:
                    db.execute('UPDATE session_inbox SET consumed=2 WHERE id=? AND consumed=0', ('ssh-'+row['uid'],))
        return result

    def summary(self):
        rows = sorted((json.loads(p.read_text(encoding='utf-8')) for p in self.directory.glob('*.json')), key=lambda r:r['created'])
        return [{'job_id': r['job_id'], 'host': r['host'], 'status': r['status'],
                 'command': r['request']['command'][:240], 'read_tool': 'ssh_status'}
                for r in rows if r['status'] not in TERMINAL or r in rows[-3:]]


def register(service, study_id, session_id, add, *, read_only):
    service.settings.refresh_ssh()
    if not service.settings.ssh_hosts:
        return
    jobs = SSHJobs(service.settings, study_id, session_id)
    add('ssh_status', 'Read durable SSH job status and a bounded byte range of its combined output. Use next_offset for more.', SSHStatus, jobs.read_status)
    if read_only:
        return
    def run(**arguments):
        if not service.store.spec(study_id).policy.enabled or service.store.state(study_id).paused:
            raise ValueError('Study execution is disabled or paused')
        try:
            return jobs.run(**arguments)
        finally:
            path = jobs._path(arguments['job_id'])
            if path.exists() and jobs._load(arguments['job_id'])['status'] not in TERMINAL:
                from .desktop import ensure_worker
                ensure_worker(service.settings)
    add('ssh_run', 'Execute a shell command on a researcher-configured SSH host. Choose a stable job_id; reuse it after uncertain delivery. Set gpu=true for CUDA/training: a shared server lock queues busy jobs. Short commands return output; long jobs survive disconnect. This is general remote execution, not a Benchlab evaluation.', SSHRun, run, read=False)
    add('ssh_cancel', 'Request termination of a study-owned remote job; poll ssh_status for the final receipt.', SSHCancel, jobs.cancel, read=False)


def tick(service, now):
    """Worker-only polling; no heartbeat messages or model calls until completion."""
    from .agent.session import SessionStore
    from .desktop_actions import Action, launch
    settings = service.settings.refresh_ssh()
    if not settings.ssh_hosts:
        return
    sessions = SessionStore(settings.workspace)
    for path in (settings.workspace / 'ssh-jobs').glob('*/*.json'):
        row = json.loads(path.read_text(encoding='utf-8'))
        if row['delivered'] or row['next_check'] > now or row['host'] not in settings.ssh_hosts:
            continue
        jobs = SSHJobs(settings, row['study_id'], row['session_id'])
        try:
            result = jobs.status(row['job_id']) if row['status'] not in TERMINAL else {'job_id': row['job_id'], 'host': row['host'], **row['result']}
            if result['status'] not in TERMINAL:
                continue
            # A receipt must not split an in-flight signed assistant/tool exchange.
            with sessions.turn_gate(row['session_id']):
                if jobs._load(row['job_id'])['delivered']:
                    continue
                if row['auto_resume'] and (sessions.stopped(row['session_id']) or not service.store.spec(row['study_id']).policy.enabled):
                    jobs._update(row['job_id'], auto_resume=False, delivered=True)
                    continue
                if row['auto_resume'] and service.store.state(row['study_id']).paused:
                    continue
                if row.get('task_id'):
                    with sessions.connect() as db:
                        db.execute('INSERT OR IGNORE INTO session_inbox VALUES(?,?,?,?,?,?,?)',
                            ('ssh-'+row['uid'], row['session_id'], row['task_id'], 'ssh.completed',
                             json.dumps(result), time.time(), 0 if row['auto_resume'] else 2))
                    jobs._update(row['job_id'], delivered=True)
                    continue
                sessions.append_external(row['session_id'], row['study_id'], 'ssh-' + row['uid'],
                                         {'kind': 'ssh_job_completed', 'result': result, 'evidence': 'remote process receipt; not a benchmark evaluation'})
            if row['auto_resume']:
                settings.refresh_api()
                if not settings.api_enabled:
                    continue
                launch(service, row['study_id'], Action(kind='chat', model='api', instruction=
                    f'SSH job {row["job_id"]} on {row["host"]} has finished. Read ssh_status and the current research facts, analyze the evidence, then continue the user request within the existing authorization and budget. Do not repeat the completed command.'),
                    action_id='ssh-' + row['uid'])
            jobs._update(row['job_id'], delivered=True)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            jobs._update(row['job_id'], last_error=str(exc)[:1000], next_check=now+max(30, settings.watch_interval_seconds))
