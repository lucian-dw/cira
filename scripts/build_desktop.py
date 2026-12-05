"""Build a CIRA desktop on its native OS, plus a cross-platform source kit."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cira.branding import DISPLAY_NAME
from cira.deployment_payload import distributable, make_server_payload, payload_files


def platform_tag() -> tuple[str, str]:
    systems = {"darwin": "macOS", "win32": "Windows", "linux": "Linux"}
    if sys.platform not in systems:
        raise RuntimeError(f"Unsupported desktop build platform: {sys.platform}")
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    return systems[sys.platform], arch


def version() -> str:
    return tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']


def make_core_package(output_dir: Path) -> Path:
    """Installable Python core, bundled UI and knowledge; no personal state."""
    output_dir.mkdir(parents=True, exist_ok=True)
    name = f'CIRA_Core_{version()}'
    paths = payload_files(ROOT) + [
        ROOT / item
        for item in ('README.md', 'README.zh-CN.md', 'CITATION.cff', 'NOTICE')
        if (ROOT / item).is_file()
    ]
    paths += [path for path in (ROOT / 'docs').rglob('*') if distributable(path, ROOT)]
    with zipfile.ZipFile(output_dir/(name+'.zip'), 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(set(paths)):
            archive.write(path, name+'/'+path.relative_to(ROOT).as_posix())
    return output_dir/(name+'.zip')


def make_source_package(output_dir: Path) -> Path:
    """Explicit file roots prevent inclusion of workspaces or secrets."""
    paths = payload_files(ROOT)
    paths += [path for path in (ROOT/'frontend').rglob('*') if distributable(path,ROOT)]
    paths += [path for path in (ROOT/'docs').rglob('*') if distributable(path, ROOT)]
    paths += [path for path in (ROOT/'scripts/native_launcher').rglob('*') if distributable(path, ROOT)]
    paths += [ROOT / name for name in (
        "README.md", "README.zh-CN.md", "CITATION.cff", "NOTICE",
        "scripts/desktop_launcher.py",
        "scripts/desktop_launcher.sh", "scripts/desktop_launcher.ps1",
        "scripts/build_desktop.py", "scripts/build_macos_app.py", "scripts/native_entry.py",
        "scripts/build_persona_prompts.py", "scripts/refresh_personas.py",
        "scripts/windows-installer.iss", "scripts/check_windows_upgrade.py",
        "Windows.cmd", "Linux.sh", "Mac.command",
    )]
    paths += [path for path in (ROOT/'tests').rglob('*.py') if distributable(path, ROOT)]
    paths += [ROOT/'examples'/name for name in ('fake-study.json', 'ct-smoke.json', 'usct-smoke.json')]
    explicit = {
        ROOT / '.github/workflows/core.yml',
        ROOT / '.github/workflows/desktop.yml',
        ROOT / '.gitignore',
    }
    paths += list(explicit)
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / "CIRA-Source.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(set(paths)):
            if path not in explicit and not distributable(path, ROOT):
                raise ValueError(f"Unsafe or missing source launch file: {path}")
            archive.write(path, "CIRA-Source/" + path.relative_to(ROOT).as_posix())
    return destination


def ssl_policy_data_arguments(ssl_module_path: Path | None = None) -> list[str]:
    """Preserve an interpreter-supplied TLS policy resource when present.

    Some Python distributions load this file beside ``ssl.__file__`` while
    constructing a context. PyInstaller relocates that module to its bundle
    root but does not automatically collect adjacent non-Python files. Include
    the original bytes at the same relative location; never replace the policy
    or relax certificate/hostname verification. Standard interpreters without
    this resource need no additional data.
    """
    module_path = ssl_module_path if ssl_module_path is not None else Path(ssl.__file__)
    resource = module_path.with_name("codex-rejected-cas.pem")
    if not resource.is_file():
        return []
    return ["--add-data", f"{resource}{os.pathsep}."]


def pyinstaller_arguments(output_dir: Path, work: Path, payload: Path, knowledge: Path) -> list[str]:
    assets = knowledge.parent / "src/cira"
    args = [
        str(ROOT / "scripts/native_entry.py"), "--noconfirm", "--windowed", "--onedir",
        "--name", "CIRA", "--distpath", str(output_dir), "--workpath", str(work),
        "--specpath", str(work), "--paths", str(ROOT / "src"),
        "--add-data", f"{assets / 'web'}{os.pathsep}cira/web",
        "--add-data", f"{assets / 'resources'}{os.pathsep}cira/resources",
        "--add-data", f"{knowledge}{os.pathsep}cira_seed/knowledge",
        "--add-data", f"{payload}{os.pathsep}cira_seed",
        "--collect-submodules", "cira", "--collect-data", "webview",
        "--hidden-import", "uvicorn.logging", "--hidden-import", "uvicorn.loops.asyncio",
        "--hidden-import", "uvicorn.protocols.http.h11_impl",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.lifespan.on", "--hidden-import", "matplotlib.backends.backend_agg",
        "--copy-metadata", "cira", "--copy-metadata", "pywebview",
    ]
    # SSH endpoints are shipped as source to machines without Harness installed.
    for module in ('ssh_remote.py', 'agent/workspace_io.py', 'agent/attachment_files.py'):
        source = ROOT / 'src/cira' / module
        destination = 'cira/' + str(Path(module).parent).replace('\\', '/')
        args += ['--add-data', f'{source}{os.pathsep}{destination}']
    args += ssl_policy_data_arguments()
    excluded = ["tkinter", "PyQt5", "PyQt6", "PySide2"]
    if sys.platform == "darwin":
        args += ["--target-architecture", platform.machine(), "--osx-bundle-identifier",
                 "org.cira.desktop", "--icon", str(ROOT / "src/cira/web/cira-icon.png"),
                 "--hidden-import", "webview.platforms.cocoa"]
        excluded += ["PySide6", "gi", "webview.platforms.qt", "webview.platforms.gtk"]
    elif sys.platform == "win32":
        args += ["--icon", str(ROOT / "src/cira/web/cira-icon.ico"),
                 "--hidden-import", "webview.platforms.winforms", "--hidden-import",
                 "webview.platforms.edgechromium", "--collect-all", "pythonnet",
                 "--collect-all", "clr_loader"]
        excluded += ["PySide6", "gi", "webview.platforms.qt", "webview.platforms.gtk"]
    else:
        os.environ["QT_API"] = "pyside6"
        os.environ["PYWEBVIEW_GUI"] = "qt"
        args += ["--hidden-import", "webview.platforms.qt", "--hidden-import", "qtpy",
                 "--hidden-import", "PySide6.QtWebEngineCore", "--hidden-import",
                 "PySide6.QtWebEngineWidgets", "--hidden-import", "PySide6.QtWebChannel"]
        excluded += ["gi", "webview.platforms.gtk"]
    for name in excluded:
        args += ["--exclude-module", name]
    return args


def native_executable(output_dir: Path) -> Path:
    if sys.platform == "darwin":
        return output_dir / "CIRA.app/Contents/MacOS/CIRA"
    return output_dir / "CIRA" / ("CIRA.exe" if sys.platform == "win32" else "CIRA")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_seed_bundle(seed_dir: Path, payload: Path) -> None:
    seed_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(payload, seed_dir / "server-payload.zip")
    (seed_dir / "payload.sha256").write_text(_sha256_file(payload) + "\n", encoding="utf-8")
    (seed_dir / "deps.sha256").write_text(_sha256_file(ROOT / "pyproject.toml") + "\n", encoding="utf-8")


def _find_msvc_vcvars() -> Path | None:
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
        r"Microsoft Visual Studio\Installer\vswhere.exe"
    )
    if not vswhere.is_file():
        return None
    out = subprocess.run(
        [str(vswhere), "-latest", "-products", "*",
         "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
         "-property", "installationPath"],
        capture_output=True, text=True, check=False,
    ).stdout.strip()
    if not out:
        return None
    arch = platform_tag()[1]
    script = "vcvarsarm64.bat" if arch == "arm64" else "vcvars64.bat"
    vcvars = Path(out) / "VC" / "Auxiliary" / "Build" / script
    return vcvars if vcvars.is_file() else None


def _compile_windows_launcher(work: Path, target_exe: Path) -> None:
    src_dir = ROOT / "scripts/native_launcher"
    c_file = src_dir / "cira_win.c"
    rc_file = src_dir / "cira_win.rc"
    res_file = work / "cira_win.res"
    obj_file = work / "cira_win.obj"
    target_exe.parent.mkdir(parents=True, exist_ok=True)

    vcvars = _find_msvc_vcvars()
    if vcvars or shutil.which("cl"):
        build_bat = work / "compile_cira_win.bat"
        lines = ["@echo off", "setlocal"]
        if vcvars:
            lines.append(f'call "{vcvars}" >nul')
            lines.append("if errorlevel 1 exit /b 1")
        lines.append(f'rc /nologo /I "{src_dir}" /fo "{res_file}" "{rc_file}"')
        lines.append("if errorlevel 1 exit /b 1")
        lines.append(
            f'cl /nologo /O1 /Os /GL /MT /W3 /utf-8 /DUNICODE /D_UNICODE /D_CRT_SECURE_NO_WARNINGS '
            f'/Fo"{obj_file}" "{c_file}" "{res_file}" /Fe:"{target_exe}" '
            f'/link /LTCG /SUBSYSTEM:WINDOWS /OPT:REF /OPT:ICF '
            f'user32.lib gdi32.lib comctl32.lib shell32.lib advapi32.lib'
        )
        lines.append("exit /b %ERRORLEVEL%")
        build_bat.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        subprocess.run(["cmd.exe", "/c", str(build_bat)], check=True, cwd=work)
        return

    gcc = shutil.which("gcc")
    windres = shutil.which("windres")
    if gcc and windres:
        res_obj = work / "cira_win_res.o"
        subprocess.run([windres, "-I", str(src_dir), str(rc_file), "-O", "coff", "-o", str(res_obj)], check=True)
        subprocess.run([
            gcc, "-Os", "-s", "-Wall", "-Wextra", "-municode", "-mwindows",
            "-static-libgcc", "-finput-charset=UTF-8", "-DUNICODE", "-D_UNICODE",
            str(c_file), str(res_obj), "-o", str(target_exe),
            "-luser32", "-lgdi32", "-lcomctl32", "-lshell32", "-ladvapi32",
        ], check=True)
        return

    raise RuntimeError("Windows native launcher build requires Visual Studio Build Tools (cl.exe) or MinGW (gcc/windres).")


def _build_macos_icns(work: Path, destination: Path) -> None:
    png = ROOT / "src/cira/web/cira-icon.png"
    iconset = work / "CIRA.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            if px > 512:
                continue
            suffix = "@2x" if scale == 2 else ""
            out = iconset / f"icon_{size}x{size}{suffix}.png"
            subprocess.run(["sips", "-z", str(px), str(px), str(png), "--out", str(out)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(destination)], check=True)


def _compile_macos_app(output_dir: Path, work: Path, payload: Path) -> Path:
    app = output_dir / "CIRA.app"
    if app.exists():
        shutil.rmtree(app)
    macos_dir = app / "Contents/MacOS"
    resources_dir = app / "Contents/Resources"
    macos_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)

    _build_macos_icns(work, resources_dir / "CIRA.icns")
    _write_seed_bundle(resources_dir / "cira_seed", payload)

    info = {
        "CFBundleDevelopmentRegion": "zh_CN",
        "CFBundleDisplayName": DISPLAY_NAME,
        "CFBundleExecutable": "CIRA",
        "CFBundleIconFile": "CIRA",
        "CFBundleIdentifier": "org.cira.desktop",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": DISPLAY_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(),
        "CFBundleVersion": version(),
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
    }
    with (app / "Contents/Info.plist").open("wb") as handle:
        plistlib.dump(info, handle)

    target_bin = macos_dir / "CIRA"
    subprocess.run([
        "clang", "-Os", "-fobjc-arc", "-Wall", "-Wextra",
        "-mmacosx-version-min=11.0",
        str(ROOT / "scripts/native_launcher/cira_macos.m"),
        "-framework", "Cocoa",
        "-o", str(target_bin),
    ], check=True)
    subprocess.run(["strip", "-x", str(target_bin)], check=True)
    sign_macos(app)
    return app


def _compile_linux_launcher(target_bin: Path) -> None:
    compiler = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not compiler:
        raise RuntimeError("Linux native launcher build requires gcc, cc, or clang.")
    target_bin.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        compiler, "-Os", "-s", "-Wall", "-Wextra",
        str(ROOT / "scripts/native_launcher/cira_linux.c"),
        "-o", str(target_bin),
    ], check=True)
    target_bin.chmod(0o755)


def build_compact_native(output_dir: Path, work: Path, payload: Path) -> Path:
    """Build the ultra-compact native thin-shell desktop bundle (~1.5 MiB)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        _compile_macos_app(output_dir, work, payload)
        return native_executable(output_dir)

    bundle = output_dir / "CIRA"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)
    executable = native_executable(output_dir)
    if sys.platform == "win32":
        _compile_windows_launcher(work, executable)
    else:
        _compile_linux_launcher(executable)
    _write_seed_bundle(bundle / "_internal/cira_seed", payload)
    shutil.copyfile(ROOT / "docs/DESKTOP_USER_GUIDE.md", bundle / "START-HERE.md")
    return executable


def sign_macos(app: Path):
    ver = version()
    info_path = app / "Contents/Info.plist"
    with info_path.open("rb") as handle:
        info = plistlib.load(handle)
    info.update(CFBundleShortVersionString=ver, CFBundleVersion=ver,
                CFBundleDisplayName=DISPLAY_NAME, NSHighResolutionCapable=True)
    with info_path.open("wb") as handle:
        plistlib.dump(info, handle)
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)


def archive_native(output_dir: Path) -> Path:
    system, arch = platform_tag()
    basename = output_dir / f"CIRA-{version()}-{system}-{arch}"
    if sys.platform == "darwin":
        target = Path(str(basename) + ".zip")
        if target.exists():
            target.unlink()
        subprocess.run(["ditto", "-c", "-k", "--norsrc", "--noextattr", "--keepParent",
                        str(output_dir / "CIRA.app"), str(target)], check=True)
    elif sys.platform == "win32":
        target = Path(str(basename) + ".zip")
        root = output_dir / "CIRA"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(root.rglob("*")):
                if not path.is_file():
                    continue
                arcname = "CIRA/" + path.relative_to(root).as_posix()
                # Avoid re-compressing already deflate-9 server-payload.zip.
                comp = zipfile.ZIP_STORED if path.suffix.lower() == ".zip" else zipfile.ZIP_DEFLATED
                archive.write(path, arcname, compress_type=comp)
    else:
        target = Path(str(basename) + ".tar.gz")
        with tarfile.open(target, "w:gz", compresslevel=9) as archive:
            archive.add(output_dir / "CIRA", arcname="CIRA")
    return target


def macos_installer(output_dir: Path) -> Path:
    target = output_dir / f"CIRA-{version()}-macOS-{platform_tag()[1]}.dmg"
    if target.exists():
        target.unlink()
    with tempfile.TemporaryDirectory(prefix="cira-dmg-") as temporary:
        contents = Path(temporary)
        subprocess.run(["ditto", str(output_dir / "CIRA.app"), str(contents / "CIRA.app")], check=True)
        (contents / "Applications").symlink_to("/Applications")
        subprocess.run(["hdiutil", "create", "-volname", DISPLAY_NAME, "-srcfolder", str(contents),
                        "-format", "ULMO", "-o", str(target)], check=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--zip", "--archive", action="store_true", help="Compatibility option; archives are created by default")
    parser.add_argument("--no-archive", action="store_true", help="Skip native and source delivery archives")
    parser.add_argument("--source-only", action="store_true", help="Create the source launch archive without building a binary")
    parser.add_argument("--core-only", action="store_true", help="Create the installable Python core source archive")
    parser.add_argument("--payload-only", action="store_true", help="Create only build/desktop/server-payload.zip")
    parser.add_argument("--frozen", action="store_true", help="Build a large self-contained PyInstaller offline bundle instead of the compact native shell")
    parser.add_argument("--smoke", action="store_true", help="Run the bundled CLI without a display after building")
    args = parser.parse_args()
    output_dir = args.output_dir.expanduser().resolve()
    if args.core_only:
        print(make_core_package(output_dir))
        return
    payload = make_server_payload(ROOT / "build/desktop/server-payload.zip", ROOT)
    if args.payload_only:
        print(payload)
        return
    if args.source_only:
        print(make_source_package(output_dir))
        return
    system, arch = platform_tag()
    work = ROOT / "build" / f"desktop-{system}-{arch}"
    work.mkdir(parents=True, exist_ok=True)
    if args.frozen:
        for dependency in ["PyInstaller", "webview"] + (["PySide6", "qtpy"] if sys.platform == "linux" else []):
            if importlib.util.find_spec(dependency) is None:
                extra = "desktop-build,desktop-linux" if sys.platform == "linux" else "desktop-build"
                parser.error(f"Missing {dependency}. Install this checkout with: python -m pip install -e '.[{extra}]'")
        from PyInstaller.__main__ import run
        with tempfile.TemporaryDirectory(prefix="cira-seed-", dir=work) as temporary:
            seed = Path(temporary)
            with zipfile.ZipFile(payload) as archive:
                for name in archive.namelist():
                    if name.startswith(("knowledge/", "src/cira/resources/", "src/cira/web/")):
                        archive.extract(name, seed)
            run(pyinstaller_arguments(output_dir, work, payload, seed / "knowledge"))
        if sys.platform == "darwin":
            sign_macos(output_dir / "CIRA.app")
        else:
            shutil.copyfile(ROOT / "docs/DESKTOP_USER_GUIDE.md", output_dir / "CIRA/START-HERE.md")
        executable = native_executable(output_dir)
    else:
        executable = build_compact_native(output_dir, work, payload)

    if args.smoke:
        smoke_res = subprocess.run(
            [str(executable), "--module", "cira.cli", "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
        if smoke_res.returncode != 0:
            if smoke_res.stdout:
                print(smoke_res.stdout, file=sys.stderr)
            if smoke_res.stderr:
                print(smoke_res.stderr, file=sys.stderr)
            rt_env = os.environ.get("CIRA_RUNTIME_DIR")
            rt_default = (
                Path(os.environ.get("LOCALAPPDATA", "")) / "CIRA/runtime" if sys.platform == "win32"
                else Path.home() / "Library/Caches/CIRA/runtime" if sys.platform == "darwin"
                else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "cira/runtime"
            )
            setup_log = Path(rt_env) / "setup.log" if rt_env else rt_default / "setup.log"
            if setup_log.is_file():
                print(f"=== {setup_log} ===", file=sys.stderr)
                print(setup_log.read_text(encoding="utf-8", errors="replace")[-8000:], file=sys.stderr)
            raise subprocess.CalledProcessError(smoke_res.returncode, smoke_res.args)
        # Exercise the bundled command worker, not just the GUI/CLI boot path.
        with tempfile.TemporaryDirectory(prefix='cira-command-') as temporary:
            job = Path(temporary)
            (job/'request.json').write_text(json.dumps({'command':'echo frozen-command-ready',
                'cwd':temporary, 'timeout_seconds':10}))
            subprocess.run([str(executable), '--module', 'cira.ssh_remote', '--worker', temporary], check=True, timeout=60)
            result = json.loads((job/'result.json').read_text())
            if result['status'] != 'completed' or 'frozen-command-ready' not in (job/'output.log').read_text():
                raise RuntimeError(f'Bundled command worker failed: {result}')
    artifacts = [str(executable)]
    if not args.no_archive:
        artifacts += [str(archive_native(output_dir))]
        if sys.platform == "darwin":
            artifacts += [str(macos_installer(output_dir))]
    print(json.dumps({"host": system, "architecture": arch, "mode": "frozen" if args.frozen else "compact-native",
                      "artifacts": artifacts, "cli_smoke": "passed" if args.smoke else "not run"}, indent=2))


if __name__ == "__main__":
    main()
