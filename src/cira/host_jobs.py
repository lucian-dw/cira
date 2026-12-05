"""Durable jobs on the service host, shared by installers and data preparation."""

import os
import shlex
import subprocess

from .config import SSHHost
from .ssh_jobs import SSHJobs


def command(argv):
    return (
        subprocess.list2cmdline([str(v) for v in argv])
        if os.name == "nt"
        else shlex.join([str(v) for v in argv])
    )


class HostJobs(SSHJobs):
    def __init__(self, settings, scope):
        super().__init__(
            settings.model_copy(
                update={
                    "ssh_hosts": {
                        "local": SSHHost(
                            destination="local", max_concurrent=4
                        )
                    }
                }
            ),
            scope,
            namespace="host-jobs",
        )

    def remote_directory(self, uid, host):
        return str(self.settings.workspace / "host-processes" / uid)

    def _rpc(self, row, action, **options):
        from .ssh_remote import handle

        return handle(
            {
                **row["request"],
                "job_dir": row["remote_dir"],
                "action": action,
                "local": True,
                **options,
            }
        )
