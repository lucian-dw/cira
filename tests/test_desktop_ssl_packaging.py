"""Interpreter policy resources must survive freezing without TLS changes."""
import hashlib
import importlib.util
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "inverse_build_desktop_ssl_test", ROOT / "scripts/build_desktop.py"
)
BUILD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILD)


def test_optional_ssl_policy_is_included_at_bundle_root_without_modification(tmp_path):
    module_path = tmp_path / "stdlib with spaces" / "ssl.py"
    module_path.parent.mkdir()
    resource = module_path.with_name("codex-rejected-cas.pem")
    original = b"test-only policy fixture\r\nunchanged bytes\n"
    resource.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()

    assert BUILD.ssl_policy_data_arguments(module_path) == [
        "--add-data", f"{resource}{os.pathsep}."
    ]
    assert resource.read_bytes() == original
    assert hashlib.sha256(resource.read_bytes()).hexdigest() == digest


def test_standard_interpreter_without_optional_ssl_policy_needs_no_data(tmp_path):
    assert BUILD.ssl_policy_data_arguments(tmp_path / "ssl.py") == []
    assert list(tmp_path.iterdir()) == []


def test_policy_directory_is_not_treated_as_a_resource_file(tmp_path):
    (tmp_path / "codex-rejected-cas.pem").mkdir()
    assert BUILD.ssl_policy_data_arguments(tmp_path / "ssl.py") == []


def test_pyinstaller_command_collects_existing_interpreter_policy(tmp_path, monkeypatch):
    resource = tmp_path / "codex-rejected-cas.pem"
    resource.write_bytes(b"test-only policy fixture\n")
    monkeypatch.setattr(BUILD.ssl, "__file__", str(tmp_path / "ssl.py"))
    # The builder's Linux branch assigns these two non-security environment keys.
    # Restore their original values through the test's monkeypatch fixture.
    monkeypatch.setenv("QT_API", os.environ.get("QT_API", ""))
    monkeypatch.setenv("PYWEBVIEW_GUI", os.environ.get("PYWEBVIEW_GUI", ""))
    args = BUILD.pyinstaller_arguments(
        tmp_path / "dist", tmp_path / "build", tmp_path / "payload.zip", tmp_path / "knowledge"
    )
    index = args.index(f"{resource}{os.pathsep}.")
    assert args[index - 1] == "--add-data"
    assert args.count(f"{resource}{os.pathsep}.") == 1
    assert resource.read_bytes() == b"test-only policy fixture\n"


def test_desktop_includes_readable_ssh_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_API', os.environ.get('QT_API', ''))
    monkeypatch.setenv('PYWEBVIEW_GUI', os.environ.get('PYWEBVIEW_GUI', ''))
    args = BUILD.pyinstaller_arguments(tmp_path / 'dist', tmp_path / 'build',
                                      tmp_path / 'payload.zip', tmp_path / 'knowledge')
    bundled = [args[i + 1] for i, value in enumerate(args[:-1]) if value == '--add-data']
    for module in ('ssh_remote.py', 'agent/workspace_io.py', 'agent/attachment_files.py'):
        source = ROOT / 'src/cira' / module
        destination = 'cira/' + str(Path(module).parent).replace('\\', '/')
        assert f'{source}{os.pathsep}{destination}' in bundled
        compile(source.read_text(encoding='utf-8'), str(source), 'exec')
