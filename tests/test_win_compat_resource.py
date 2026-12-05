"""Unit tests for the Windows `resource` compatibility shim and PYTHONPATH wiring."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from cira.experiments import worker

REPO_ROOT = Path(__file__).resolve().parents[1]
WIN_COMPAT_DIR = REPO_ROOT / "src" / "cira" / "resources" / "win_compat"
SHIM_PATH = WIN_COMPAT_DIR / "resource.py"


def _load_shim_module():
    spec = importlib.util.spec_from_file_location("inverse_test_win_compat_resource", SHIM_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestWinCompatResourceShim(unittest.TestCase):
    def test_constants_and_struct_rusage_fields(self):
        mod = _load_shim_module()
        self.assertIs(mod.error, OSError)
        self.assertEqual(mod.RUSAGE_SELF, 0)
        self.assertEqual(mod.RUSAGE_CHILDREN, -1)
        self.assertEqual(mod.RUSAGE_BOTH, -2)
        self.assertEqual(mod.RUSAGE_THREAD, 1)
        self.assertEqual(mod.RLIM_INFINITY, -1)
        for name in (
            "RLIMIT_CPU",
            "RLIMIT_FSIZE",
            "RLIMIT_DATA",
            "RLIMIT_STACK",
            "RLIMIT_CORE",
            "RLIMIT_RSS",
            "RLIMIT_NPROC",
            "RLIMIT_NOFILE",
            "RLIMIT_MEMLOCK",
            "RLIMIT_AS",
            "RLIMIT_OFILE",
        ):
            self.assertIsInstance(getattr(mod, name), int)

        expected_fields = (
            "ru_utime",
            "ru_stime",
            "ru_maxrss",
            "ru_ixrss",
            "ru_idrss",
            "ru_isrss",
            "ru_minflt",
            "ru_majflt",
            "ru_nswap",
            "ru_inblock",
            "ru_oublock",
            "ru_msgsnd",
            "ru_msgrcv",
            "ru_nsignals",
            "ru_nvcsw",
            "ru_nivcsw",
        )
        self.assertEqual(mod.struct_rusage._fields, expected_fields)
        usage = mod.getrusage(mod.RUSAGE_SELF)
        self.assertIsInstance(usage, mod.struct_rusage)
        self.assertEqual(len(usage), 16)
        self.assertEqual(usage[2], usage.ru_maxrss)

    def test_getrusage_reports_valid_metrics(self):
        mod = _load_shim_module()
        usage = mod.getrusage(mod.RUSAGE_SELF)
        self.assertIsInstance(usage.ru_maxrss, int)
        self.assertGreaterEqual(usage.ru_maxrss, 0)
        self.assertGreaterEqual(usage.ru_utime, 0.0)
        self.assertGreaterEqual(usage.ru_stime, 0.0)
        if os.name == "nt":
            self.assertGreater(usage.ru_maxrss, 0)

        children = mod.getrusage(mod.RUSAGE_CHILDREN)
        self.assertIsInstance(children, mod.struct_rusage)
        self.assertEqual(children.ru_maxrss, 0)

        with self.assertRaises(ValueError):
            mod.getrusage(9999)

    def test_getrusage_falls_back_gracefully_on_win32_failure(self):
        mod = _load_shim_module()
        with mock.patch.object(mod.ctypes, "WinDLL", side_effect=OSError("simulated failure"), create=True):
            usage = mod.getrusage(mod.RUSAGE_SELF)
        self.assertEqual(usage.ru_maxrss, 0)
        self.assertEqual(usage.ru_utime, 0.0)
        self.assertEqual(usage.ru_stime, 0.0)

    def test_getrlimit_setrlimit_and_getpagesize(self):
        mod = _load_shim_module()
        try:
            self.assertEqual(
                mod.getrlimit(mod.RLIMIT_NOFILE),
                (mod.RLIM_INFINITY, mod.RLIM_INFINITY),
            )
            mod.setrlimit(mod.RLIMIT_NOFILE, (1024, 4096))
            self.assertEqual(mod.getrlimit(mod.RLIMIT_NOFILE), (1024, 4096))
            mod.setrlimit(mod.RLIMIT_AS, (2048, mod.RLIM_INFINITY))
            self.assertEqual(mod.getrlimit(mod.RLIMIT_AS), (2048, mod.RLIM_INFINITY))
            with self.assertRaises(ValueError):
                mod.setrlimit(mod.RLIMIT_NOFILE, (4096, 1024))
            with self.assertRaises(ValueError):
                mod.setrlimit(mod.RLIMIT_NOFILE, (mod.RLIM_INFINITY, 1024))
            page_size = mod.getpagesize()
            self.assertIsInstance(page_size, int)
            self.assertGreater(page_size, 0)
        finally:
            mod._LIMITS.clear()


def worker_platform(name):
    # Exercise the worker's platform branch while pathlib keeps using the host OS.
    return mock.patch.object(worker, "os", SimpleNamespace(name=name, path=os.path, pathsep=os.pathsep, environ=os.environ))


class TestCompatPythonpathAndChildEnvironment(unittest.TestCase):
    def test_append_compat_pythonpath_windows_ordering_and_dedup(self):
        expected = str(WIN_COMPAT_DIR.resolve())
        with worker_platform("nt"):
            self.assertEqual(worker.compat_pythonpath_entries(), [expected])
            self.assertEqual(worker.append_compat_pythonpath(""), expected)

            combined = worker.append_compat_pythonpath(os.pathsep.join(["/first", "/second"]))
            self.assertEqual(combined.split(os.pathsep), ["/first", "/second", expected])

            # Existing compat entry at the front or duplicated is deduplicated and moved to the end.
            reordered = worker.append_compat_pythonpath(
                os.pathsep.join([expected, "/first", expected, "/first", "/second"])
            )
            self.assertEqual(reordered.split(os.pathsep), ["/first", "/second", expected])

            # Idempotent on repeated application.
            self.assertEqual(worker.append_compat_pythonpath(combined), combined)

    def test_append_compat_pythonpath_noop_on_posix(self):
        with worker_platform("posix"):
            self.assertEqual(worker.compat_pythonpath_entries(), [])
            self.assertEqual(worker.append_compat_pythonpath(""), "")
            self.assertEqual(
                worker.append_compat_pythonpath(os.pathsep.join(["/first", "/second"])),
                os.pathsep.join(["/first", "/second"]),
            )

    def test_child_environment_wires_compat_pythonpath_and_preserves_allowlist(self):
        expected = str(WIN_COMPAT_DIR.resolve())
        base_env = {"PATH": os.environ.get("PATH", ""), "OPENAI_API_KEY": "secret-do-not-leak"}

        with mock.patch.dict(os.environ, base_env, clear=True):
            with worker_platform("nt"):
                env = worker.child_environment()
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertEqual(env["PYTHONUNBUFFERED"], "1")
                self.assertEqual(env["PYTHONPATH"].split(os.pathsep), [expected])

            with worker_platform("posix"):
                env = worker.child_environment()
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertNotIn("PYTHONPATH", env)

        with mock.patch.dict(
            os.environ,
            {**base_env, "PYTHONPATH": "/custom/deps"},
            clear=True,
        ):
            with worker_platform("nt"):
                env = worker.child_environment()
                self.assertEqual(env["PYTHONPATH"].split(os.pathsep), ["/custom/deps", expected])

    def test_library_installer_preserves_win_compat_during_usct_discovery(self):
        from cira import capability_catalog, library_installer

        expected = str(WIN_COMPAT_DIR.resolve())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "usct-src"
            (source / "src" / "usctbench").mkdir(parents=True)
            (source / "src" / "usctbench" / "__init__.py").write_text("", encoding="utf-8")
            (source / "pyproject.toml").write_text(
                '[project]\nname = "usctbench"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            deps = root / "deps"
            deps.mkdir()
            plan = {
                "mode": "attach",
                "environment_mode": "reuse",
                "python_executable": sys.executable,
                "source_path": str(source),
                "environment_path": str(root / "envs" / "usct" / "base"),
                "library_id": "usct",
                "repository_url": "fixture://offline",
                "adapter_id": "usct",
                "profile": "base",
                "target_device": "cpu",
            }
            captured_calls = []

            def fake_capture(argv, **kwargs):
                captured_calls.append((argv, kwargs))
                return json.dumps([{"algorithm_id": "straight_cgls", "variants": ["cgls"]}])

            def fake_generate(binding, **kwargs):
                return {
                    "id": capability_catalog.snapshot_id(binding),
                    "provider_id": "usct",
                    "source_revision": binding["source_revision"],
                    "adapter_version": capability_catalog.ADAPTER_VERSION,
                    "algorithms": [],
                }

            with (
                mock.patch.dict(
                    os.environ,
                    {"PYTHONPATH": str(deps), "OPENAI_API_KEY": "secret"},
                    clear=False,
                ),
                worker_platform("nt"),
                mock.patch.object(
                    library_installer,
                    "runtime_info",
                    return_value={"runtime_roots": [sys.prefix], "packages": {}},
                ),
                mock.patch.object(library_installer, "prepare_wave_runtime", return_value={}),
                mock.patch.object(library_installer, "capture", side_effect=fake_capture),
                mock.patch.object(capability_catalog, "generate", side_effect=fake_generate),
            ):
                binding = library_installer.install(plan, lambda _phase: None)

            self.assertEqual(len(captured_calls), 1)
            argv, kwargs = captured_calls[0]
            self.assertIn("usctbench.cli", argv)
            self.assertIn("list-algorithms", argv)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            py_entries = kwargs["env"]["PYTHONPATH"].split(os.pathsep)
            self.assertEqual(py_entries[0], str(Path(binding["source_path"]) / "src"))
            self.assertEqual(py_entries[1], str(deps))
            self.assertEqual(py_entries[-1], expected)

    @unittest.skipUnless(os.name == "nt", "Windows subprocess resource shim check")
    def test_windows_subprocess_can_import_resource_via_child_environment(self):
        env = worker.child_environment()
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import resource; print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertGreater(int(result.stdout.strip()), 0)

    def test_benchlab_environment_inherits_win_compat_at_end_on_windows(self):
        from cira.backends.adapters import Benchlab

        expected = str(WIN_COMPAT_DIR.resolve())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "usct"
            (root / "src" / "usctbench").mkdir(parents=True)
            (root / "src" / "usctbench" / "cli.py").write_text("", encoding="utf-8")
            backend = Benchlab(root, "usct", python_executable=sys.executable)
            with mock.patch.dict(os.environ, {"PATH": os.environ.get("PATH", "")}, clear=True):
                with worker_platform("nt"):
                    py_entries = backend.environment()["PYTHONPATH"].split(os.pathsep)
                    self.assertEqual(py_entries[0], str((root / "src").resolve()))
                    self.assertEqual(py_entries[-1], expected)
                with worker_platform("posix"):
                    py_entries = backend.environment()["PYTHONPATH"].split(os.pathsep)
                    self.assertEqual(py_entries, [str((root / "src").resolve())])


if __name__ == "__main__":
    unittest.main()
