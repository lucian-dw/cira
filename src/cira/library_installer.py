"""Fixed, user-confirmed install recipe, executed outside the UI process."""

import json
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
import zipfile


def run(argv, **options):
    return subprocess.run([str(v) for v in argv], check=True, **options)


def _network_env(extra: dict[str, str] | None = None, *, proxy_url: str | None = None) -> dict[str, str]:
    from . import net_proxy

    base = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(extra or {})}
    return net_proxy.build_proxy_env(base, proxy_url=proxy_url, probe_ports=False)


def _run_network(argv, *, host: str = "github.com", check: bool = True, env: dict[str, str] | None = None, **options):
    """Run a network-facing CLI command with automatic local proxy fallback and route memory."""
    from . import net_proxy

    cmd = [str(v) for v in argv]
    result = net_proxy.run_with_proxy_fallback(
        host,
        lambda proxy: subprocess.run(cmd, env=_network_env(env, proxy_url=proxy), **options),
        is_success=lambda proc: proc.returncode == 0,
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, cmd)
    return result


def _pip_install(executable, targets: list[str], *, upgrade_only_if_needed: bool = False) -> None:
    """Install Python requirements via pip with proxy fallback and Tsinghua PyPI fallback."""
    args = [executable, "-m", "pip", "install"]
    if upgrade_only_if_needed:
        args += ["--upgrade-strategy", "only-if-needed"]
    args += list(targets)
    res = _run_network(args, host="pypi.org", check=False)
    if res.returncode == 0:
        return
    mirror_args = [
        executable, "-m", "pip", "install",
        "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
        *(["--upgrade-strategy", "only-if-needed"] if upgrade_only_if_needed else []),
        *targets,
    ]
    run(mirror_args, env=_network_env())


def source_inventory(root):
    """Hash the exported bytes, not a checkout label or filesystem timestamp."""
    paths = sorted(root.rglob("*"))
    if any(p.is_symlink() for p in paths):
        raise ValueError("Source snapshot must not contain symlinks")
    return [
        {"path": p.relative_to(root).as_posix(), "bytes": p.stat().st_size,
         "sha256": file_digest(p),
         "executable": bool(p.stat().st_mode & 0o111)}
        for p in paths
        if p.is_file() and p.relative_to(root).as_posix() not in
        {"source-manifest.json", "UPSTREAM_VERSION", "candidate-manifest.json", "candidate.patch"}
        and "__pycache__" not in p.relative_to(root).parts and p.suffix != ".pyc"
    ]


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_source_snapshot(export, expected_digest=None):
    """Verify a new-format frozen binding at an authorization/dispatch boundary."""
    export = Path(export)
    try:
        manifest = json.loads((export / "source-manifest.json").read_text(encoding="utf-8"))
        files = source_inventory(export)
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        valid = (manifest.get("schema_version") == "irh.source-snapshot.v1"
                 and manifest.get("files") == files and manifest.get("sha256") == digest
                 and (expected_digest is None or expected_digest == digest)
                 and (export / "UPSTREAM_VERSION").read_text(encoding="utf-8").strip() == "sha256-" + digest)
    except (OSError, ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("Source snapshot failed integrity verification: " + str(export))
    return manifest


def export_source(source, destination, library_id):
    """Publish a new complete snapshot atomically; never merge into an old one.

    Existing content-addressed exports are verified before reuse. The checkout
    may be dirty or lack Git entirely: its exported bytes are the identity.
    """
    from .backends.imaging import provider_id
    library_id = provider_id(library_id)
    source = Path(source).resolve()
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=destination))
    try:
        names = ["inv_framework" if library_id == "ct" else "src"]
        if library_id == "ct":
            names += ["configs", "LICENSES", "docs/algorithms"]
        if library_id in {"fttt", "eit"}:
            names += ["configs"]
        names += ["scripts", "pyproject.toml", "README.md", "uv.lock", "poetry.lock",
                  "setup.py", "setup.cfg", "LICENSE", "LICENSE.md", "LICENSE.txt", "NOTICE", "THIRD_PARTY_NOTICES.md"]
        names += [p.name for p in source.glob("requirements*.txt")]
        for name in names:
            path = source / name
            if not path.exists():
                if name == names[0]:
                    raise FileNotFoundError(path)
                continue
            # Do not silently import executable content from outside the approved
            # checkout, or recurse through directory symlinks.
            for entry in [path, *path.rglob("*")] if path.is_dir() else [path]:
                if entry.is_symlink() and (entry.is_dir() or not entry.resolve().is_relative_to(source)):
                    raise ValueError("Source snapshot contains an unsafe symlink: " + str(entry))
            if path.is_dir():
                shutil.copytree(path, stage / name,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"))
            else:
                shutil.copy2(path, stage / name)
        files = source_inventory(stage)
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        revision = "sha256-" + digest
        manifest = {"schema_version": "irh.source-snapshot.v1", "sha256": digest, "files": files}
        (stage / "source-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (stage / "UPSTREAM_VERSION").write_text(revision + "\n", encoding="utf-8")
        export = destination / revision
        if export.exists():
            verify_source_snapshot(export, digest)
        else:
            try:
                stage.rename(export)
            except OSError:
                if not export.is_dir():
                    raise
                verify_source_snapshot(export, digest)
        return export, revision, manifest
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def python(plan):
    if plan["python_executable"]:
        return plan["python_executable"]
    version = plan.get("python_version", plan.get("python_min", "3.12"))
    candidates = [shutil.which(n) for n in ("python" + version, "python3", "python")]
    if not getattr(sys, "frozen", False):
        candidates.insert(0, sys.executable)
    for candidate in filter(None, candidates):
        check = subprocess.run(
            [
                candidate,
                "-c",
                f"import sys;exit(sys.version_info[:2] != {tuple(map(int, version.split('.')))!r})",
            ],
            capture_output=True,
        )
        if check.returncode == 0:
            return candidate
    uv = shutil.which("uv")
    if not uv:
        arch = {"arm64": "aarch64", "AMD64": "x86_64"}.get(
            platform.machine(), platform.machine()
        )
        target = {
            "Darwin": f"{arch}-apple-darwin",
            "Linux": f"{arch}-unknown-linux-gnu",
            "Windows": f"{arch}-pc-windows-msvc",
        }[platform.system()]
        tools = Path(plan["environment_path"]).parents[2] / "tools"
        tools.mkdir(parents=True, exist_ok=True)
        archive = tools / ("uv.zip" if os.name == "nt" else "uv.tar.gz")
        uv_url = (
            f"https://github.com/astral-sh/uv/releases/latest/download/uv-{target}."
            + ("zip" if os.name == "nt" else "tar.gz")
        )
        _download_file(uv_url, archive, host="github.com")
        if os.name == "nt":
            with zipfile.ZipFile(archive) as z:
                z.extractall(tools)
        else:
            with tarfile.open(archive) as t:
                t.extractall(tools, filter="data")
        uv = str(next(tools.rglob("uv.exe" if os.name == "nt" else "uv")))
    _run_network([uv, "python", "install", version], host="github.com")
    return subprocess.check_output([uv, "python", "find", version], text=True, encoding="utf-8", errors="replace").strip()


def _download_file(url: str, destination: Path, *, host: str = "github.com") -> None:
    from . import net_proxy

    def fetch_with(proxy: str | None) -> None:
        handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
        opener = urllib.request.build_opener(*handlers)
        with opener.open(url, timeout=60) as resp, destination.open("wb") as out:
            shutil.copyfileobj(resp, out)

    net_proxy.run_with_proxy_fallback(host, fetch_with)


def capture(argv, **options):
    return subprocess.check_output(
        [str(v) for v in argv],
        text=True,
        encoding="utf-8",
        stderr=subprocess.STDOUT,
        **options,
    )


def _inspect_runtime(executable):
    return json.loads(
        capture(
            [
                executable,
                "-c",
                """
import importlib.metadata as metadata
import json, platform, sys
from pathlib import Path
# Virtualenv executables can target a stable alias of a versioned Python root.
# The sandbox needs both paths so the original symlink still resolves.
roots = list(dict.fromkeys([sys.prefix, sys.base_prefix,
                           str(Path(sys._base_executable).parent.parent)]))
packages = {}
for d in metadata.distributions():
    if d.metadata["Name"]:
        packages.setdefault(d.metadata["Name"], d.version)
print(json.dumps({"python_version": platform.python_version(),
                  "runtime_roots": roots,
                  "dependency_paths": sys.path, "packages": packages}))
""",
            ]
        )
    )


def _evaluate_requirements(value, source, profile) -> tuple[list[str], list[str], list[str]]:
    """Compare source pyproject.toml requirements against an inspected runtime."""
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.utils import canonicalize_name

    metadata_path = source / "pyproject.toml"
    project = (
        tomllib.loads(metadata_path.read_text(encoding="utf-8")).get("project", {})
        if metadata_path.exists()
        else {}
    )
    required_python = project.get("requires-python", "")
    if required_python and value["python_version"] not in SpecifierSet(required_python):
        raise ValueError(
            f"Python {value['python_version']} 与源码要求 {required_python} 不兼容"
        )
    if profile != "base" and profile not in project.get("optional-dependencies", {}):
        raise ValueError("Selected source does not declare installation profile: " + profile)
    requirements = project.get("dependencies", []) + project.get(
        "optional-dependencies", {}
    ).get(profile, [])
    versions = {canonicalize_name(k): v for k, v in value["packages"].items()}
    marker_env = {
        "python_version": ".".join(value["python_version"].split(".")[:2]),
        "python_full_version": value["python_version"],
        "extra": profile,
    }
    missing: list[str] = []
    conflicts: list[str] = []
    for text in requirements:
        requirement = Requirement(text)
        if requirement.marker and not requirement.marker.evaluate(marker_env):
            continue
        installed = versions.get(canonicalize_name(requirement.name))
        if installed is None or (
            requirement.specifier and installed not in requirement.specifier
        ):
            missing.append(text)
            conflicts.append(
                f"{requirement.name}: 已安装 {installed or '未安装'}，源码要求 {requirement.specifier or '安装此依赖'}"
            )
    return requirements, missing, conflicts


def delta_requirements(executable, source, profile) -> list[str]:
    """Return ONLY missing or incompatible requirements vs an existing environment."""
    _, missing, _ = _evaluate_requirements(_inspect_runtime(executable), source, profile)
    return missing


def runtime_info(executable, source, profile):
    """Check this source's requirements against the selected, unmodified runtime."""
    value = _inspect_runtime(executable)
    requirements, _, conflicts = _evaluate_requirements(value, source, profile)
    if conflicts:
        raise ValueError("；".join(conflicts))
    value["requirements"] = requirements
    return value


def runtime_paths():
    """Discover conventional locations; explicit library bindings take precedence."""
    matlab = shutil.which("matlab") or os.environ.get("WUST_MATLAB_EXECUTABLE", "")
    if not matlab:
        candidates = sorted(Path("/usr/local/MATLAB").glob("*/bin/matlab"))
        candidates += sorted(Path("/Applications").glob("MATLAB_*.app/bin/matlab"))
        matlab = str(candidates[-1]) if candidates else ""
    return {
        "matlab_executable": matlab,
        "kwave_path": os.environ.get("KWAVE_PATH", str(Path.home() / "k-Wave") if (Path.home() / "k-Wave/kWaveGrid.m").is_file() else ""),
        "runtime_root": os.environ.get("WUST_RUNTIME_ROOT", ""),
    }


def prepare_wave_runtime(plan, executable, phase):
    paths = dict(plan.get("external_runtime", {}))
    if plan.get("install_wust"):
        phase("install_wust")
        recipe = plan["wust_recipe"]
        target = Path(paths["runtime_root"])
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            _run_network(["git", "clone", recipe["repository_url"], target], host="github.com")
            run(["git", "-C", target, "checkout", "--detach", recipe["revision"]])
    phase("verify_wave_runtime")
    if paths.get("kwave_path") and not (Path(paths["kwave_path"]) / "kWaveGrid.m").is_file():
        raise ValueError("k-Wave 目录中未找到 kWaveGrid.m")
    if paths.get("matlab_executable"):
        matlab = shutil.which(paths["matlab_executable"])
        if not matlab:
            raise ValueError("MATLAB 可执行文件不存在：" + paths["matlab_executable"])
        paths["matlab_executable"] = str(Path(matlab).resolve())
    if paths.get("runtime_root"):
        description = json.loads(capture([executable, str(Path(paths["runtime_root"]) / "Runtime/python/wust_runtime.py"), "describe"]))
        if description.get("schema_version") != 2:
            raise ValueError("USCT 需要协议 v2 的 WUST 运行时")
        paths["wust_version"] = description["runtime_version"]
    return paths


def _clone_or_fetch(source: Path, url: str, revision: str, *, fetch_existing: bool = False) -> None:
    if not (source / ".git").exists():
        source.parent.mkdir(parents=True, exist_ok=True)
        result = _run_network(["git", "clone", url, str(source)], host="github.com", check=False)
        if result.returncode and url.startswith("https://github.com/"):
            run(["git", "clone", "git@github.com:" + url.removeprefix("https://github.com/"), source])
        elif result.returncode:
            raise RuntimeError(
                "Cannot access the library repository; connect an authorized checkout instead"
            )
    elif fetch_existing:
        # Try fast targeted fetch first; fall back to full origin fetch if server disallows SHA fetch.
        fetched = _run_network(
            ["git", "-C", str(source), "fetch", "--depth", "1", "origin", revision],
            host="github.com",
            check=False,
        )
        if fetched.returncode != 0:
            _run_network(["git", "-C", str(source), "fetch", "origin"], host="github.com")
    run(["git", "-C", source, "checkout", "--detach", revision])


def install(plan, phase):
    source = Path(plan["source_path"])
    if plan["mode"] == "install":
        phase("download_source")
        _clone_or_fetch(source, plan["repository_url"], plan["source_revision"], fetch_existing=False)
    elif plan["mode"] == "update":
        phase("update_source")
        _clone_or_fetch(source, plan["repository_url"], plan["source_revision"], fetch_existing=True)
    else:
        phase("connect_existing")
    phase("snapshot_source")
    export, revision, manifest = export_source(
        source,
        Path(
            plan.get("source_export_root")
            or Path(plan["environment_path"]).parent / "sources"
        ),
        plan["library_id"],
    )
    metadata_path = export / 'pyproject.toml'
    project = tomllib.loads(metadata_path.read_text(encoding='utf-8')).get('project', {}) if metadata_path.is_file() else {}
    if plan['profile'] != 'base' and plan['profile'] not in project.get('optional-dependencies', {}):
        raise ValueError('Selected source does not declare installation profile: ' + plan['profile'])
    environment_mode = plan.get(
        "environment_mode", "new" if plan["mode"] == "install" else "reuse"
    )
    installed_packages: list[str] = []
    if environment_mode == "new":
        phase("prepare_python")
        base_python = python(plan)
        phase("create_environment")
        environment = Path(plan["environment_path"])
        if not (environment / "pyvenv.cfg").is_file():
            run([base_python, "-m", "venv", environment])
        executable = str(
            environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        )
        phase("install_dependencies")
        # Build the exact exported revision without writing build metadata into it.
        with tempfile.TemporaryDirectory(prefix="inverse-build-") as directory:
            build_source = shutil.copytree(export, Path(directory) / "source")
            extras = "" if plan["profile"] == "base" else f"[{plan['profile']}]"
            _pip_install(executable, [str(build_source) + extras])
    else:
        executable = plan["python_executable"]
        if not executable:
            raise ValueError("Select the Python executable of the existing environment")
        if plan["mode"] == "update":
            phase("sync_dependencies")
            missing = delta_requirements(executable, export, plan["profile"])
            if missing:
                _pip_install(executable, missing, upgrade_only_if_needed=True)
                installed_packages = list(missing)
    phase("verify_dependencies")
    runtime = runtime_info(executable, export, plan["profile"])
    external = prepare_wave_runtime(plan, executable, phase) if plan["library_id"] == "usct" else {}
    phase("discover_algorithms")
    module = {"usct": "usctbench.cli", "fttt": "ftttbench", "eit": "eitbench", "ct": "inv_framework.cli"}[plan["library_id"]]
    from .experiments.worker import append_compat_pythonpath, child_environment
    base_env = child_environment()
    env = {
        **base_env,
        "PYTHONPATH": append_compat_pythonpath(
            os.pathsep.join(
                filter(
                    None,
                    [
                        str(export if plan["library_id"] == "ct" else export / "src"),
                        base_env.get("PYTHONPATH", ""),
                    ],
                )
            )
        ),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if plan["library_id"] == "ct" and (export / "inv_framework/capabilities.py").is_file():
        script = (
            "import json; from inv_framework.capabilities import list_capabilities; "
            "print(json.dumps([dict(row, modality=domain) "
            "for domain, value in list_capabilities().items() for row in value['algorithms']]))"
        )
        discovery = [executable, "-c", script]
    else:
        discovery = [executable, "-m", module,
                     "list-solvers" if plan["library_id"] == "ct" else "list-algorithms", "--json"]
    algorithms = json.loads(capture(discovery, env=env, cwd=export))
    if plan["library_id"] == "fttt":
        for row in algorithms:
            row["dependencies"] = {"required": {"torch": "torch" in runtime["packages"]}}
    if not algorithms:
        raise ValueError("算法发现返回空清单，请检查源码和解释器")
    phase("check_device")
    target = plan.get(
        "target_device", "cuda" if plan["profile"] in {"cuda11", "cuda12", "nasn"} else "cpu"
    )
    gpu = {}
    if target == "cuda":
        script = (
            "import json,torch; x=torch.zeros(1,device='cuda'); print(json.dumps({'devices':torch.cuda.device_count(),'runtime':torch.version.cuda}))"
            if plan["library_id"] != "usct"
            else "import json,cupy as cp; x=cp.zeros(1); print(json.dumps({'devices':cp.cuda.runtime.getDeviceCount(),'driver':cp.cuda.runtime.driverGetVersion(),'runtime':cp.cuda.runtime.runtimeGetVersion()}))"
        )
        gpu = json.loads(capture([executable, "-c", script], timeout=60))
    upstream_revision = (
        capture(["git", "-C", source, "rev-parse", "HEAD"]).strip()
        if (source / ".git").exists()
        else (
            (source / "UPSTREAM_VERSION").read_text(encoding="utf-8").strip()
            if (source / "UPSTREAM_VERSION").is_file()
            else "local-source"
        )
    )
    roots = [*runtime["runtime_roots"]]
    roots += [external[key] for key in ("kwave_path", "runtime_root") if external.get(key)]
    if external.get("matlab_executable"):
        roots.append(str(Path(external["matlab_executable"]).parent.parent))
    from .capability_catalog import discovery_receipt, generate

    binding = {
        "external_runtime": external,
        **{
            k: plan[k]
            for k in ("library_id", "repository_url", "adapter_id", "profile")
        },
        "source_checkout": str(source),
        "source_path": str(export),
        "python_executable": executable,
        "source_revision": revision,
        "upstream_revision": upstream_revision,
        "source_manifest": {
            "path": str(export / "source-manifest.json"),
            "sha256": manifest["sha256"],
        },
        "checked_at": time.time(),
        "runtime": runtime,
        "runtime_roots": list(dict.fromkeys(roots)),
        "target_device": target,
        "gpu_status": "ready" if target == "cuda" else "unverified",
        "gpu_probe": gpu,
        "algorithms": [discovery_receipt(row) for row in algorithms],
        "installed_packages": installed_packages,
        "reused_environment": environment_mode == "reuse",
        "validation": "requirements, native_catalog_import, target_device",
    }

    phase("generate_catalog")
    binding["catalog_snapshot"] = generate(binding, native_algorithms=algorithms)
    binding["catalog_snapshot_id"] = binding["catalog_snapshot"]["id"]
    return binding


def main():
    from .config import write_json

    file = Path(sys.argv[1])
    plan = json.loads(file.read_text(encoding="utf-8"))
    progress = {"started_at": time.time()}

    def phase(name):
        progress.update(phase=name, phase_started_at=time.time())
        write_json(file.with_suffix(".progress.json"), progress)
        print(json.dumps({"phase": name}), flush=True)

    try:
        binding = install(plan, phase)
        write_json(file.with_suffix(".binding.json"), binding)
        phase("completed")
    except Exception as exc:
        detail = (
            exc.output.strip().splitlines()[-1]
            if isinstance(exc, subprocess.CalledProcessError) and exc.output
            else str(exc)
        )
        progress.update(error=detail, finished_at=time.time())
        write_json(file.with_suffix(".progress.json"), progress)
        raise


if __name__ == "__main__":
    main()
