"""Stdlib-only job endpoint sent through OpenSSH; no Harness/API key on the server."""
import codecs
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def ssh_options(config_file=None):
    options = ['-F', config_file] if config_file else []
    options += ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=30',
               '-o', 'ServerAliveCountMax=2']
    if config_file:
        # Standalone desktop profiles also work without a user's ~/.ssh directory.
        options += ['-o', 'ControlMaster=no', '-o', 'ControlPath=none']
    elif os.name != 'nt':
        options += ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=600',
                    '-o', 'ControlPath=~/.ssh/inv_mux_%C']
    return options


WORKER = r'''
import json, os, shlex, signal, subprocess, sys, tempfile, time
from pathlib import Path
root = Path(sys.argv[1])
request = json.loads((root / 'request.json').read_text(encoding='utf-8'))
started = time.monotonic()
timeout = request.get('timeout_seconds')
deadline = started + timeout if timeout is not None else float('inf')
status, code, error = 'failed', None, None
gpu_lock, gpu_locked = None, False
try:
    if request.get('gpu'):
        lock_path = (Path(tempfile.gettempdir()) / 'cira_gpu.lock') if os.name == 'nt' else Path('/tmp/cira_gpu.lock')
        try: gpu_lock = lock_path.open('xb')
        except FileExistsError: gpu_lock = lock_path.open('r+b' if os.name == 'nt' else 'rb')
        while True:
            if (root / 'cancel').exists() or time.monotonic() >= deadline:
                status = 'cancelled' if (root / 'cancel').exists() else 'timed_out'
                error = 'GPU lock wait cancelled' if status == 'cancelled' else 'GPU resource wait exceeded command timeout'
                break
            try:
                if os.name == 'nt':
                    import msvcrt
                    gpu_lock.seek(0)
                    msvcrt.locking(gpu_lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(gpu_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                gpu_locked = True
                break
            except (BlockingIOError, OSError):
                (root / 'resource_wait').touch()
                status = 'resource_wait'
                time.sleep(0.2)
        (root / 'resource_wait').unlink(missing_ok=True)
    if status not in ('cancelled', 'timed_out'):
        with (root / 'output.log').open('ab') as log:
            if os.name == 'nt':
                cmd_text = request['command']
                argv = None
                if cmd_text.lstrip().startswith("'"):
                    try:
                        lex = shlex.shlex(cmd_text, posix=True, punctuation_chars='|&;<>()')
                        lex.whitespace_split = True
                        parsed = list(lex)
                        if parsed and not any(tok in {'|', '||', '&', '&&', ';', '<', '>', '>>', '(', ')'} for tok in parsed):
                            argv = parsed
                    except ValueError:
                        argv = None
                if argv is None:
                    comspec = os.environ.get('COMSPEC', 'cmd.exe')
                    if '\n' in cmd_text or '\r' in cmd_text:
                        script = root / 'command.cmd'
                        lines = cmd_text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
                        script.write_text('@echo off\r\n' + '\r\n'.join(lines) + '\r\n', encoding='utf-8')
                        argv = f'"{comspec}" /d /c "{script}"'
                    else:
                        argv = f'"{comspec}" /d /s /c "{cmd_text}"'
                popen_kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW}
            else:
                argv = ['/bin/bash', '-lc', request['command']]
                popen_kwargs = {'start_new_session': True}
            child = subprocess.Popen(argv,
                cwd=Path(request['cwd']).expanduser(), stdin=subprocess.DEVNULL,
                stdout=log, stderr=log, **popen_kwargs)
            while child.poll() is None:
                status = ('cancelled' if (root / 'cancel').exists() else
                          'timed_out' if time.monotonic() >= deadline else 'running')
                if status != 'running':
                    try:
                        if os.name == 'nt':
                            subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
                        else:
                            os.killpg(child.pid, signal.SIGTERM)
                    except ProcessLookupError: pass
                    try: child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        try: child.kill() if os.name=='nt' else os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError: pass
                        child.wait()
                    break
                time.sleep(0.2)
            code = child.returncode
            if status not in ('cancelled', 'timed_out'):
                status = 'completed' if code == 0 else 'failed'
except Exception as exc:
    status, error = 'failed', f'{type(exc).__name__}: {exc}'
finally:
    if gpu_lock is not None:
        if os.name == 'nt' and gpu_locked:
            try:
                import msvcrt
                gpu_lock.seek(0)
                msvcrt.locking(gpu_lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        gpu_lock.close()
result = {'status': status, 'exit_code': code, 'error': error,
          'elapsed_seconds': round(time.monotonic()-started, 3), 'finished_at': time.time()}
temporary = root / 'result.tmp'
temporary.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
temporary.replace(root / 'result.json')
'''


def _is_utf8_trailing_prefix(tail):
    n = len(tail)
    if n == 0 or n > 3:
        return False
    b0 = tail[0]
    if n == 1:
        return 0xC2 <= b0 <= 0xF4
    b1 = tail[1]
    if b0 == 0xE0:
        valid_b1 = 0xA0 <= b1 <= 0xBF
    elif 0xE1 <= b0 <= 0xEC or 0xEE <= b0 <= 0xEF:
        valid_b1 = 0x80 <= b1 <= 0xBF
    elif b0 == 0xED:
        valid_b1 = 0x80 <= b1 <= 0x9F
    elif b0 == 0xF0:
        valid_b1 = 0x90 <= b1 <= 0xBF
    elif 0xF1 <= b0 <= 0xF3:
        valid_b1 = 0x80 <= b1 <= 0xBF
    elif b0 == 0xF4:
        valid_b1 = 0x80 <= b1 <= 0x8F
    else:
        return False
    if not valid_b1:
        return False
    if n == 2:
        return True
    return 0xF0 <= b0 <= 0xF4 and 0x80 <= tail[2] <= 0xBF


def _decode_output(content, *, offset=None):
    if not content:
        return ''
    try:
        return content.decode('utf-8')
    except UnicodeDecodeError:
        if os.name == 'nt':
            trimmed = content
            leading = 0
            if offset is None or offset > 0:
                while leading < 3 and leading < len(trimmed) and (trimmed[leading] & 0xC0) == 0x80:
                    leading += 1
                trimmed = trimmed[leading:]
            for cut in (0, 1, 2, 3):
                if cut > len(trimmed):
                    break
                if cut and not _is_utf8_trailing_prefix(trimmed[-cut:]):
                    continue
                body = trimmed[:-cut] if cut else trimmed
                try:
                    decoded = body.decode('utf-8')
                except UnicodeDecodeError:
                    continue
                if leading and offset is None and not any(ord(ch) > 127 for ch in decoded):
                    continue
                if cut == 2 and not leading and not any(ord(ch) > 127 for ch in decoded):
                    continue
                if body or leading or (offset is not None and offset > 0):
                    return content.decode('utf-8', errors='replace')
            fallback = 'mbcs'
            try:
                import ctypes
                oem = ctypes.windll.kernel32.GetOEMCP()
                if oem:
                    fallback = f'cp{oem}'
            except Exception:
                pass
            return content.decode(fallback, errors='replace')
        return content.decode('utf-8', errors='replace')


def _read_log_page(path, offset, limit, *, finished):
    """Keep byte cursors on character boundaries for UTF-8 command output."""
    with path.open('rb') as stream:
        stream.seek(offset)
        data = stream.read(limit)
        size = os.fstat(stream.fileno()).st_size
        while True:
            try:
                text, used = codecs.utf_8_decode(data, 'strict', finished and stream.tell() >= size)
            except UnicodeDecodeError:
                # Native Windows commands can write the system code page.
                text, used = _decode_output(data, offset=offset), len(data)
            if used or stream.tell() >= size:
                break
            # A page shorter than its first character needs up to three more bytes.
            extra = stream.read(1)
            if not extra:
                break
            data += extra
    end = offset + used
    return text, end, size, bool(used and end < size)


def status(root, request):
    result_path = root / 'result.json'
    if result_path.exists():
        result = json.loads(result_path.read_text(encoding='utf-8'))
    else:
        state = 'unknown'
        try:
            pid = (root / 'pid').read_text(encoding='utf-8').strip()
            if os.name == 'nt':
                check = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                                       capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                stdout = check.stdout.decode('ascii', errors='ignore') if isinstance(check.stdout, bytes) else (check.stdout or '')
                alive = f'"{pid}"' in stdout
            else:
                check = subprocess.run(['ps', '-p', pid, '-o', 'stat='], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
                alive = bool(check.stdout.strip()) and not check.stdout.strip().startswith('Z')
            if alive:
                state = 'resource_wait' if (root / 'resource_wait').exists() else 'running'
            else:
                state = 'failed'
        except (FileNotFoundError, ProcessLookupError):
            pass  # No final receipt means unknown, never permission to resubmit.
        result = {'status': state, 'exit_code': None}
        # Missing worker identity is a dispatch failure, independent of the command deadline.
        expired = time.time() - (root / 'request.json').stat().st_mtime >= 20
        if state == 'failed' or (state == 'unknown' and expired):
            # The worker may have committed its receipt while ps was running.
            if result_path.exists():
                return status(root, request)
            log = root / 'worker.log'
            detail = log.read_text(encoding='utf-8', errors='replace')[-1500:] if log.exists() else ''
            result.update(status='failed', error='Command worker exited without a receipt; execution outcome is unknown. Do not resubmit automatically.' + ('\n'+detail if detail else ''))
            temporary = root / 'result.tmp'
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
            temporary.replace(result_path)
        if state == 'resource_wait':
            lock_label = 'cira_gpu.lock' if os.name == 'nt' else '/tmp/cira_gpu.lock'
            result['reason'] = f'GPU resource busy: waiting for {lock_label}; command has not started'
    offset, limit = request.get('offset', 0), request.get('limit', 4000)
    path = root / 'output.log'
    text, end, size, more = '', offset, 0, False
    if path.exists():
        text, end, size, more = _read_log_page(path, offset, limit, finished=result_path.exists())
    return {**result, 'output': text,
            'offset': offset, 'next_offset': end, 'has_more': more,
            'log_bytes': size, 'remote_log': str(path)}


def handle(request):
    root = Path(request['job_dir']).expanduser()
    action = request['action']
    if action == 'start':
        root.mkdir(parents=True, exist_ok=True)
        spec = {key: request[key] for key in ('command', 'cwd', 'timeout_seconds')}
        if request.get('gpu'):
            spec['gpu'] = True
        try:
            with (root / 'request.json').open('x', encoding='utf-8') as stream:
                json.dump(spec, stream, ensure_ascii=False)
        except FileExistsError:
            if json.loads((root / 'request.json').read_text(encoding='utf-8')) != spec:
                raise ValueError('job_id already exists with different parameters')
            return status(root, request)
        (root / 'worker.py').write_text(WORKER, encoding='utf-8')
        environment = None
        if request.get('local'):
            allowed = {
                'PATH', 'HOME', 'USER', 'LANG', 'LC_ALL', 'TMPDIR', 'TEMP', 'TMP',
                'SYSTEMROOT', 'COMSPEC', 'WINDIR', 'SYSTEMDRIVE', 'PATHEXT',
                'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
                'PROGRAMFILES', 'PROGRAMFILES(X86)', 'VIRTUAL_ENV', 'CONDA_PREFIX',
                'CUDA_VISIBLE_DEVICES', 'PYTHONPATH',
                'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
                'CIRA_NETWORK_ROUTES',
            }
            environment = {k: v for k, v in os.environ.items() if k.upper() in allowed}
            environment.setdefault('PYTHONUTF8', '1')
            environment.setdefault('PYTHONIOENCODING', 'utf-8')
            try:
                from . import net_proxy
                route_path = net_proxy.route_store_path()
                if route_path is not None:
                    environment.setdefault('CIRA_NETWORK_ROUTES', str(route_path))
                environment = net_proxy.build_proxy_env(environment, probe_ports=True)
            except Exception:
                pass
        argv = [sys.executable, str(root / 'worker.py'), str(root)]
        if request.get('local'):
            from .runtime import python_command
            argv = python_command('cira.ssh_remote', '--worker', root)
        popen_kwargs = (
            {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == 'nt'
            else {'start_new_session': True}
        )
        with (root / 'worker.log').open('ab') as log:
            child = subprocess.Popen(argv, env=environment, stdin=subprocess.DEVNULL,
                stdout=log, stderr=log, **popen_kwargs)
        (root / 'pid').write_text(str(child.pid), encoding='utf-8')
    elif not (root / 'request.json').exists():
        raise ValueError('Remote job is not recorded; inspect before resubmitting')
    elif action == 'cancel' and not (root / 'result.json').exists():
        (root / 'cancel').touch()
    return status(root, request)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        sys.argv = [sys.argv[0], sys.argv[2]]
        exec(WORKER, {'__name__':'__main__'})
    else:
        try:
            print(json.dumps({'ok': True, 'value': handle(json.load(sys.stdin))}))
        except Exception as exc:
            print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {exc}'}))
