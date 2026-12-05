"""One explicit subprocess seam shared by discovery and the Linux sandbox."""
from dataclasses import dataclass
import subprocess
import tempfile
import time
from pathlib import Path


@dataclass
class CommandResult:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str


class CommandFailed(RuntimeError):
    def __init__(self, result):
        self.result = result
        detail=result.stderr.strip() or result.stdout.strip()
        super().__init__(f"Numerical command exited {result.returncode}: {detail[-3000:]}")


class CommandTimeout(TimeoutError):
    pass


def run_command(argv, *, cwd, env, timeout_s=30, **kwargs):
    directory = kwargs.get('log_dir')
    maximum = kwargs.get('max_capture_bytes', 1024 * 1024)
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
    from contextlib import ExitStack
    with ExitStack() as stack:
        streams = [stack.enter_context((Path(directory)/name).open('w+b') if directory else tempfile.TemporaryFile()) for name in ('stdout.log','stderr.log')]
        try:
            if kwargs.get('max_memory_mb'):
                import os
                import psutil
                from ..experiments.runner import stop_child
                completed = subprocess.Popen(argv,cwd=cwd,env=env,stdout=streams[0],stderr=streams[1],start_new_session=os.name=='posix')
                started=time.monotonic()
                while completed.poll() is None:
                    try:
                        parent=psutil.Process(completed.pid)
                        rss=sum(p.memory_info().rss for p in [parent,*parent.children(recursive=True)])
                    except psutil.NoSuchProcess:rss=0
                    if rss>kwargs['max_memory_mb']*1024**2 or time.monotonic()-started>timeout_s:
                        stop_child(completed)
                        raise CommandTimeout('Candidate command exceeded its RAM or walltime budget')
                    time.sleep(.05)
            else:
                completed = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout_s,
                                           stdout=streams[0], stderr=streams[1], check=False)
        except subprocess.TimeoutExpired as exc:
            raise CommandTimeout(f"Numerical command exceeded {timeout_s}s") from exc
        captured = []
        for stream in streams:
            length = stream.tell()
            stream.seek(max(0, length-maximum))
            captured.append(stream.read(maximum).decode('utf-8', errors='replace'))
    result = CommandResult(list(argv), completed.returncode, *captured)
    if result.returncode:
        raise CommandFailed(result)
    return result
