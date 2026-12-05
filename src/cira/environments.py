"""A remote workspace is its own execution host, reached through the SSH tunnel."""

import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys

from .projects import identifier
from .scientific_store import Records

PROTOCOL = "scientific-workflow-v1"


class Environments:
    def __init__(self, settings):
        self.settings, self.records = settings, Records(settings)

    def current(self):
        row = self.records.get("environment", "service")
        if row is None:
            row = self.records.put(
                "environment",
                "service",
                {
                    "environment_id": identifier("env"),
                    "display_name": platform.node(),
                    "kind": "service_host",
                    "service_identity": identifier("service"),
                    "home": str(Path.home()),
                    "root": str(self.settings.workspace.parent),
                    "model_request_host": platform.node(),
                    "credential_host": platform.node(),
                    "protocol": PROTOCOL,
                    "capabilities": {},
                },
            )
        from .library_installer import runtime_paths
        binding = self.records.get("binding", "usct") or {}
        return {**row, "scientific_runtime": {**runtime_paths(), **binding.get("external_runtime", {})}}

    def require(self, environment_id="local"):
        env = self.current()
        if environment_id not in {"local", env["environment_id"]}:
            raise ValueError(
                "Connect to the selected remote workspace before configuring its libraries"
            )
        return env

    def probe(self):
        env = self.current()
        import psutil

        capabilities = {
            "os": platform.system(),
            "architecture": platform.machine(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "ram_mb": round(psutil.virtual_memory().total / 2**20),
            "free_disk_mb": round(
                shutil.disk_usage(self.settings.workspace).free / 2**20
            ),
            "matlab": shutil.which("matlab"),
            "git": shutil.which("git"),
            "uv": shutil.which("uv") or os.environ.get("CIRA_UV"),
            "bwrap": shutil.which("bwrap"),
            "gpu": [],
            "validation": "presence_probe",
        }
        if shutil.which("nvidia-smi"):
            try:
                result = subprocess.run(
                    [
                        "nvidia-smi",
                        "--query-gpu=name,memory.total,driver_version",
                        "--format=csv,noheader",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                )
                capabilities["gpu"] = (
                    result.stdout.strip().splitlines() if result.returncode == 0 else []
                )
            except (OSError, subprocess.SubprocessError):
                capabilities["gpu"] = []
        return self.records.put(
            "environment", "service", {**env, "capabilities": capabilities}
        )
