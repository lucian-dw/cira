"""Installed scientific capability bindings. Unknown domains remain discussion-only."""

from dataclasses import dataclass
from typing import Callable

from .imaging import provider_id


@dataclass(frozen=True)
class Backend:
    id: str
    factory: Callable | None
    prepare: Callable | None
    execute: Callable
    capabilities: tuple[str, ...]
    verified: str


class BackendRegistry:
    def __init__(self):
        self.bindings = {}

    def register(self, backend):
        self.bindings[backend.id] = backend

    def get(self, name):
        if name not in self.bindings:
            raise ValueError("Backend not installed: " + name)
        return self.bindings[name]

    def describe(self, settings):
        return [
            {
                "id": b.id,
                "capabilities": b.capabilities,
                "verified": b.verified,
                "configured": b.id == "fake" or provider_id(b.id) in settings.backend_roots,
            }
            for b in self.bindings.values()
        ]


registry = BackendRegistry()


def benchlab(settings, name):
    from .adapters import Benchlab

    return Benchlab(settings.backend_roots[provider_id(name)], name, settings=settings)


def prepare(settings, study, run, *, input_cache=None):
    from ..experiments.native import resolve_native

    return resolve_native(settings, study, run, input_cache=input_cache)


def execute(settings, run):
    from ..experiments.native import execute

    return execute(settings, run)


def fake_execute(settings, run):
    from ..experiments.fake import execute

    return execute(run)


registry.register(
    Backend(
        "fake",
        None,
        None,
        fake_execute,
        ("prepare", "execute", "evaluate", "diagnostics"),
        "mock",
    )
)
for name in ("ct", "mri", "deconvolution", "usct", "fttt", "eit"):
    registry.register(
        Backend(
            name,
            lambda settings, n=name: benchlab(settings, n),
            prepare,
            execute,
            ("describe", "prepare", "execute", "evaluate", "diagnostics", "validators"),
            "CPU/GPU profiles require deployment-specific acceptance",
        )
    )
