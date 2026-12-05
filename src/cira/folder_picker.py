"""Directory browsing on the service host and native desktop selection."""

import shutil
import os
from pathlib import Path
import socket
import subprocess
import sys


def list_folders(roots: list[Path], path: str | None = None, show_hidden: bool = False):
    roots = [root.expanduser().resolve() for root in roots]
    if not roots:
        raise PermissionError("请在工作台配置的 project_roots 中设置项目根目录")
    root = Path(path).expanduser().resolve() if path else roots[0]
    if not any(root.is_relative_to(allowed) for allowed in roots):
        raise PermissionError("请选择项目根目录内的文件夹")
    if not root.is_dir():
        raise ValueError(f"文件夹不存在：{root}")
    return {
        "path": str(root),
        "parent": str(root.parent) if any(root.parent.is_relative_to(p) for p in roots) else None,
        "roots": [str(p) for p in roots],
        "directories": sorted(
            (p.name for p in root.iterdir() if p.is_dir() and (show_hidden or not p.name.startswith("."))),
            key=str.casefold,
        ),
        "host": socket.gethostname(),
    }


def choose_folder() -> str | None:
    if sys.platform == "darwin":
        script = (
            'tell application "Finder"\nactivate\n'
            'POSIX path of (choose folder with prompt "打开项目")\nend tell'
        )
        command = ["osascript", "-e", script]
    elif sys.platform == "win32":
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new();"
            "$picker=New-Object System.Windows.Forms.FolderBrowserDialog;"
            "$picker.Description='打开项目';"
            "if($picker.ShowDialog() -eq 'OK'){$picker.SelectedPath}"
        )
        command = ["powershell", "-NoProfile", "-STA", "-Command", script]
    elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError("请使用工作台内的目录浏览器选择服务器文件夹")
    elif shutil.which("zenity"):
        command = ["zenity", "--file-selection", "--directory", "--title=打开项目"]
    elif shutil.which("kdialog"):
        command = ["kdialog", "--getexistingdirectory"]
    else:
        raise RuntimeError("系统文件夹选择器不可用；请使用桌面应用，或安装 zenity / kdialog")
    selected = subprocess.run(command, capture_output=True, encoding="utf-8")
    if selected.returncode:
        if "(-128)" in selected.stderr or selected.returncode == 1 and not selected.stderr.strip():
            return None
        raise RuntimeError(selected.stderr.strip() or "无法打开系统文件夹选择器")
    return selected.stdout.strip() or None


def show_folder(path):
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
