"""Offline capability/security tests: fake windows/transports; no network or user keys."""
import json
import threading
import time
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from cira.native_connection_api import NativeConnectionCapability
from cira.native_app import Desktop
from cira import native_app, remote


@pytest.fixture
def channel():
    class Controller:
        stopped = False
        preference = {'mode': 'local'}
        window = SimpleNamespace(get_current_url=lambda: 'http://127.0.0.1:1234/')
        runtime = SimpleNamespace(socket=SimpleNamespace(getsockname=lambda: ('127.0.0.1', 1234)))
        calls = []
        operation = {'id': 1, 'kind': 'probe', 'busy': False, 'error': None,
                     'result': {'ok': True, 'fingerprint': 'SHA256:verified', 'known': False}}
        def snapshot(self):
            return {'profiles': [], 'status': {}, 'workspace': {}, 'operation': self.operation}
        def begin(self, kind, **kwargs):
            self.calls.append((kind, kwargs))
            return {'ok': True, 'operation_id': 1}
        def cancel(self, identity):
            self.calls.append(('cancel', identity))
            return {'ok': True}
    desktop = Controller()
    capability = NativeConnectionCapability(desktop, desktop.runtime)
    token = capability.activate('http://127.0.0.1:1234/')
    client = TestClient(Starlette(routes=capability.routes()), base_url='http://127.0.0.1:1234')
    headers = {'X-Cira-Connection': token, 'Origin': 'http://127.0.0.1:1234', 'Referer': 'http://127.0.0.1:1234/'}
    return desktop, capability, client, headers


@pytest.mark.parametrize('header,value', [('X-Cira-Connection','guess'), ('Origin','https://evil.example'), ('Origin','null'), ('Referer','http://127.0.0.1:1234/legacy'), ('Referer','http://127.0.0.1:1234/?token=x')])
def test_hostile_requests_rejected_even_when_same_origin(channel, header, value):
    desktop, _, client, headers = channel
    headers[header] = value
    assert client.post('/api/native/ssh/snapshot', headers=headers, json={}).status_code == 403
    assert desktop.calls == []


def test_missing_capability_navigation_revocation_and_remote_loopback(channel):
    desktop, capability, client, headers = channel
    assert client.post('/api/native/ssh/snapshot').status_code == 403
    assert client.get('/api/native/ssh/snapshot', headers=headers).status_code == 405
    assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 200
    desktop.window.get_current_url = lambda: 'http://127.0.0.1:9999/'
    assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 403
    desktop.window.get_current_url = lambda: 'http://127.0.0.1:1234/'
    capability.revoke()
    assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 403
    assert desktop.calls == []


def test_probe_confirmation_required_and_tied_to_current_config(channel):
    desktop, _, client, headers = channel
    def post(op, **body):
        return client.post('/api/native/ssh/' + op, headers=headers, json=body)
    config = {'name': 'Lab', 'host': 'lab', 'username': 'user', 'port': 22}
    assert not post('connect', config=config, password='secret').json()['ok']
    assert post('probe', config=config).json()['ok']
    assert post('snapshot').json()['operation']['result']['fingerprint'] == 'SHA256:verified'
    assert not post('connect', config=config, fingerprint='SHA256:verified').json()['ok']
    confirmed = {**config, 'enroll_key': True}
    assert not post('connect', config=confirmed, fingerprint='SHA256:wrong').json()['ok']
    assert not post('connect', config={**confirmed, 'host': 'other'}, fingerprint='SHA256:verified').json()['ok']
    assert post('connect', config=confirmed, password='secret', fingerprint='SHA256:verified').json()['ok']
    assert desktop.calls[-1][0] == 'connect'
    assert desktop.calls[-1][1]['password'] == 'secret'
    assert 'secret' not in post('snapshot').text
    assert post('connect', config={**confirmed, 'identity_file': '/private/key'}, fingerprint='SHA256:verified').status_code == 400


def wait_done(desktop):
    deadline = time.monotonic() + 2
    while desktop.snapshot()['operation']['busy'] and time.monotonic() < deadline:
        time.sleep(.005)
    assert not desktop.snapshot()['operation']['busy']


def test_cancel_while_busy_fences_late_success_and_allows_reconnect(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    class Manager:
        disconnects = 0
        def snapshot(self):
            return {'profiles': [], 'status': {}}
        def connect(self, *args, **kwargs):
            entered.set()
            assert release.wait(2)
            return {'url': 'http://127.0.0.1:43210', 'profile_id': 'lab'}
        def probe(self, config):
            return {'ok': True, 'fingerprint': 'SHA256:next'}
        def disconnect(self):
            self.disconnects += 1
    manager = Manager()
    desktop = Desktop(tmp_path, tmp_path/'config.json', remote=manager)
    shown = []
    monkeypatch.setattr(desktop, '_show', lambda *args: shown.append(args))
    monkeypatch.setattr(native_app, 'inspect_server', lambda _: {})
    receipt = desktop.begin('connect', config={'host': 'lab'})
    assert entered.wait(1)
    assert desktop.cancel(receipt['operation_id'])['ok']
    assert desktop.snapshot()['operation']['cancel_requested']
    assert not desktop.cancel(999)['ok']
    release.set()
    wait_done(desktop)
    assert shown == [] and desktop.preference == {}
    assert not (tmp_path/'desktop.json').exists()
    assert '取消' in desktop.snapshot()['operation']['error']
    assert desktop.begin('probe', config={'host': 'lab'})['ok']
    wait_done(desktop)
    assert desktop.snapshot()['operation']['result']['fingerprint'] == 'SHA256:next'
    assert manager.disconnects >= 1


def test_exception_cannot_return_or_persist_password(tmp_path):
    class Manager:
        def snapshot(self):
            return {'profiles': [], 'status': {}}
        def connect(self, config, password='', **kwargs):
            raise remote.RemoteError('bad auth: ' + password)
    desktop = Desktop(tmp_path, tmp_path/'config.json', remote=Manager())
    desktop.begin('connect', config={}, password='temporary-secret')
    wait_done(desktop)
    assert 'temporary-secret' not in json.dumps(desktop.snapshot())
    assert 'temporary-secret' not in repr(desktop.__dict__)
    assert list(tmp_path.iterdir()) == []


def test_cancel_before_remote_worker_start_cannot_be_cleared(tmp_path, monkeypatch):
    manager = remote.RemoteManager(tmp_path)
    cancelled = threading.Event()
    cancelled.set()
    manager.set_cancel_event(cancelled)
    monkeypatch.setattr(manager, '_open_transport', lambda _: pytest.fail('must not connect'))
    assert not manager.probe({'host': 'lab', 'username': 'user'})['ok']
    with pytest.raises(remote.RemoteError, match='取消'):
        manager.connect({'host': 'lab', 'username': 'user'})
    assert not list(manager.directory.iterdir())


def test_arbitrary_ssh_exception_text_is_not_diagnostic(tmp_path):
    manager = remote.RemoteManager(tmp_path)
    assert 'sensitive-input' not in str(manager._error(RuntimeError('sensitive-input')))
    assert 'sensitive-input' not in str(manager._error(TimeoutError('sensitive-input')))


def test_handoff_only_whitelisted_nonsecret_fields_after_verification(tmp_path, monkeypatch):
    from cira import personas
    import io
    desktop = Desktop(tmp_path, tmp_path/'config.json')
    desktop.runtime = SimpleNamespace(settings=object())
    monkeypatch.setattr(personas, 'onboarding', lambda _: {'status': 'in_progress'})
    monkeypatch.setattr(personas, 'preference', lambda _: {'persona_id': 'researcher', 'language': 'zh', 'password': 'not-transferable', 'api_key': 'not-transferable'})
    requests = []
    def open_request(request, **kwargs):
        requests.append(request)
        return io.BytesIO(b'{"status":"not_started"}')
    monkeypatch.setattr(native_app, 'build_opener', lambda *_: SimpleNamespace(open=open_request))
    desktop._handoff_setup('http://127.0.0.1:1234')
    assert len(requests) == 3
    assert requests[0] == 'http://127.0.0.1:1234/api/onboarding'
    assert json.loads(requests[1].data) == {'persona_id': 'researcher', 'language': 'zh'}
    assert json.loads(requests[2].data) == {'step': 2, 'status': 'in_progress'}
    cancelled = threading.Event(); cancelled.set()
    desktop._handoff_setup('http://127.0.0.1:1234', cancelled)
    assert len(requests) == 3


def test_handoff_failure_keeps_local_workspace(tmp_path, monkeypatch):
    class Manager:
        def snapshot(self):
            return {'profiles': [], 'status': {}}
        def connect(self, *args, **kwargs):
            return {'url': 'http://127.0.0.1:1234', 'profile_id': 'lab'}
    desktop = Desktop(tmp_path, tmp_path/'config.json', remote=Manager())
    desktop.preference = {'mode': 'local'}
    monkeypatch.setattr(native_app, 'inspect_server', lambda _: {})
    def failed_handoff(*args):
        raise RuntimeError('failed remote write with sensitive details')
    monkeypatch.setattr(desktop, '_handoff_setup', failed_handoff)
    monkeypatch.setattr(desktop, '_show', lambda *args: pytest.fail('must not navigate'))
    desktop.begin('connect', config={'host': 'lab'})
    wait_done(desktop)
    assert desktop.preference == {'mode': 'local'}
    assert desktop.snapshot()['operation']['error']
    assert 'sensitive' not in desktop.snapshot()['operation']['error']


def test_generic_web_application_has_no_ssh_capability_routes(tmp_path):
    from cira.config import Settings
    from cira.desktop import create_app
    config = native_app.bootstrap(tmp_path/'support')
    app = create_app(Settings.load(config))
    client = TestClient(app, base_url='http://127.0.0.1')
    response = client.post('/api/native/ssh/connect', json={'password': 'mock-only'})
    assert response.status_code == 404
    assert 'mock-only' not in response.text
    assert not (tmp_path/'support/remote').exists()


def test_unknown_operation_and_oversize_body_are_not_dispatched(channel):
    desktop, _, client, headers = channel
    assert client.post('/api/native/ssh/execute', headers=headers, json={}).status_code == 404
    assert client.post('/api/native/ssh/connect', headers=headers, content='x' * 16385).status_code == 413
    assert desktop.calls == []


def test_reconnect_uses_existing_key_without_password_or_install(tmp_path, monkeypatch):
    manager = remote.RemoteManager(tmp_path)
    calls = []
    transport = SimpleNamespace(
        get_remote_server_key=lambda: SimpleNamespace(asbytes=lambda: b'fake-public-key'),
        auth_publickey=lambda username, key: calls.append(('key', username)),
        is_authenticated=lambda: True,
    )
    monkeypatch.setattr(manager, '_pending', lambda _: transport)
    monkeypatch.setattr(manager, '_check_host', lambda *args, **kwargs: True)
    monkeypatch.setattr(manager, '_key', lambda: ('existing-test-key', 'ssh-ed25519 fake'))
    monkeypatch.setattr(manager, '_install_key', lambda *args: pytest.fail('must not install again'))
    result = manager._authenticate({'username': 'scientist'}, '', 'SHA256:known')
    assert result is transport and calls == [('key', 'scientist')]
    assert not list(manager.directory.iterdir())


def test_local_session_hash_retains_document_capability_without_weakening_origin(channel):
    desktop, capability, client, headers = channel
    desktop.window.get_current_url = lambda: 'http://127.0.0.1:1234/#session/research%20one'
    assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 200
    headers['X-Cira-Connection'] = capability.activate(desktop.window.get_current_url())
    assert capability._url == 'http://127.0.0.1:1234/'
    assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 200
    for url in ('http://127.0.0.1:1234/legacy#session/one', 'http://127.0.0.1:1234/?redirect=evil#session/one',
                'http://evil.example/#session/one', 'http://127.0.0.1:9999/#session/one',
                'http://127.0.0.1:1234/#unrecognized'):
        desktop.window.get_current_url = lambda url=url: url
        assert client.post('/api/native/ssh/snapshot', headers=headers).status_code == 403
        with pytest.raises(PermissionError):
            capability.activate(url)
