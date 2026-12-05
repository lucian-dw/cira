"""Linux allowlist mounts around the numeric process, not around the evaluator."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .worker import child_environment


def command(settings, argv, *, output_dir: Path, public_dir: Path, config: Path, backend_root: Path, device: str):
    if settings.execution == 'local-trusted':
        return argv
    if sys.platform != "linux" or settings.execution != "linux-bwrap" or not shutil.which("bwrap"):
        raise RuntimeError("Real experiments require Linux execution=linux-bwrap and working bwrap namespaces; Mac supports fake development only")
    output_dir.mkdir(parents=True, exist_ok=True)
    argv = [os.path.normpath(argv[0]), *argv[1:]]
    prefix = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-net", "--new-session", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    # No host root/home/data/workspace mount. Only runtime, fixed code, sanitized input, output.
    roots = [Path(p) for p in ("/usr", "/lib", "/lib64", "/bin", "/sbin") if Path(p).exists()]
    roots += [Path(sys.prefix), Path(sys.base_prefix), *settings.runtime_roots]
    for path in dict.fromkeys(roots):
        resolved = path.resolve()
        if resolved == Path("/") or settings.data_root.is_relative_to(resolved) or settings.workspace.is_relative_to(resolved):
            raise ValueError(f"Runtime mount is too broad: {path}")
        prefix += ["--ro-bind", str(path), str(path)]
    for path in (Path("/etc/ld.so.cache"), Path("/etc/alternatives")):
        if path.exists():
            prefix += ["--ro-bind", str(path), str(path)]
    prefix += ["--bind", str(output_dir), str(output_dir),
               "--ro-bind", str(backend_root), str(backend_root),
               "--ro-bind", str(public_dir), str(public_dir),
               "--ro-bind", str(config), str(config)]
    if device.startswith("cuda"):
        for path in sorted(Path("/dev").glob("nvidia*")):
            prefix += ["--dev-bind", str(path), str(path)]
    return [*prefix, "--chdir", str(backend_root), "--", *argv]


def executor(settings, *, run, public_dir, config, backend_root, device):
    """Wrap the owned Benchlab subprocess seam with the deployment sandbox."""
    def execute(argv, *, cwd, env, timeout_s, hidden_paths=None, writable_paths=None, max_memory_mb=None):
        from ..backends.command import CommandResult, CommandFailed, CommandTimeout
        actual = command(settings, argv, output_dir=Path(run.output_dir) / "numeric", public_dir=public_dir,
                         config=config, backend_root=backend_root, device=device)
        clean = child_environment()
        clean.update({"HOME": "/tmp", "MPLCONFIGDIR": "/tmp/matplotlib", "XDG_CACHE_HOME": "/tmp/cache", "TMPDIR": "/tmp",
                      "PYTHONPATH": str(backend_root / "src" if run.backend in {"usct", "fttt", "eit"} else backend_root),
                      "OMP_NUM_THREADS": str(run.inputs.get("cpu_threads", 1)), "MKL_NUM_THREADS": str(run.inputs.get("cpu_threads", 1)),
                      "OPENBLAS_NUM_THREADS": str(run.inputs.get("cpu_threads", 1)),
                      "NUMEXPR_NUM_THREADS": str(run.inputs.get("cpu_threads", 1))})
        if settings.execution == 'local-trusted':
            clean.update(env)
        else:
            dependencies = env.get('PYTHONPATH', '').split(os.pathsep)[1:]
            roots = [Path(p).resolve() for p in ('/usr', '/lib', '/lib64', sys.prefix, sys.base_prefix)] + [p.resolve() for p in settings.runtime_roots]
            for dependency in filter(None, dependencies):
                if not any(Path(dependency).resolve().is_relative_to(root) for root in roots):
                    raise ValueError('Numerical dependency path needs an explicit runtime_roots mount: ' + dependency)
            clean['PYTHONPATH'] = env.get('PYTHONPATH', clean['PYTHONPATH'])
        clean['PYTHONDONTWRITEBYTECODE'] = '1'
        clean['HF_HUB_OFFLINE'] = '1'
        clean['TRANSFORMERS_OFFLINE'] = '1'
        from ..backends.command import run_command
        return run_command(actual, cwd=cwd, env=clean, timeout_s=timeout_s,
                           log_dir=Path(run.output_dir)/'numeric/logs', max_capture_bytes=65536)
    return execute
