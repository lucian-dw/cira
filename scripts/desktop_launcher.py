"""Prepare an isolated source install, then open the native CIRA window."""
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]


def main():
    if sys.version_info < (3, 11):
        raise RuntimeError("CIRA needs Python 3.11 or newer. Install it from https://www.python.org/downloads/ and run this launcher again.")
    environment = ROOT / ".cira-desktop-venv"
    python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    uv = os.environ.get("CIRA_UV")
    if not python.is_file():
        print("Preparing an isolated Python environment for CIRA...", flush=True)
        try:
            if uv:
                subprocess.run([uv, "venv", "--python", sys.executable, str(environment)], check=True)
            else:
                venv.EnvBuilder(with_pip=True).create(environment)
        except Exception as exc:
            raise RuntimeError("Could not create the isolated Python environment. On Debian/Ubuntu install python3-venv; on other systems install Python 3.11+ with pip, then run this launcher again.") from exc
    extra = "desktop-linux" if sys.platform.startswith("linux") else "desktop"
    requested = f"{sys.platform}\n{extra}\n" + (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    stamp = environment / "cira-install.txt"
    if not stamp.exists() or stamp.read_text(encoding="utf-8") != requested:
        print("Installing CIRA and its window dependencies (first launch needs internet)...", flush=True)
        install = ([uv, "pip", "install", "--python", str(python)] if uv else
                   [str(python), "-m", "pip", "install", "--disable-pip-version-check"])
        subprocess.run([*install, "-e", f"{ROOT}[{extra}]"], check=True)
        stamp.write_text(requested, encoding="utf-8")
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if sys.platform.startswith("linux"):
        env["QT_API"] = "pyside6"
        env["PYWEBVIEW_GUI"] = "qt"
    raise SystemExit(subprocess.call([str(python), "-m", "cira.native_app", *sys.argv[1:]], cwd=ROOT, env=env))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f"\nCIRA could not start: {exc}", file=sys.stderr)
        print("See docs/NATIVE_DESKTOP.md for platform requirements. No workspace was removed.", file=sys.stderr)
        raise SystemExit(1)
