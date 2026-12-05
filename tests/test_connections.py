import json
import os
import stat

import httpx
from starlette.testclient import TestClient

from cira.config import Settings
from cira.connections import Connections, resolve_api_key
from cira.desktop import create_app


def settings_at(tmp_path):
    config = tmp_path / 'settings.json'
    config.write_text(json.dumps({'workspace': str(tmp_path / 'workspace'),
        'data_root': str(tmp_path / 'data'), 'knowledge_root': str(tmp_path / 'knowledge')}))
    return Settings.load(config)


def draft(**changes):
    return dict(id='research-api', name='Research API', provider='deepseek-official',
        api_format='chat-completions', base_url='https://api.deepseek.com/chat/completions',
        model='deepseek-flash', api_key_env='', api_key='test-secret', **changes)


def test_profiles_keep_credentials_out_of_views_and_survive_restart(tmp_path):
    settings = settings_at(tmp_path)
    connections = Connections(settings)
    view = connections.save(draft())
    assert view['active_id'] == settings.api_profile_id == 'research-api'
    assert view['profiles'][0]['key_configured'] and resolve_api_key(settings) == 'test-secret'
    assert settings.base_url == 'https://api.deepseek.com'
    assert 'test-secret' not in json.dumps(view) + connections.path.read_text()
    if os.name != 'nt':  # Windows uses the user's directory ACL, not POSIX mode bits.
        assert stat.S_IMODE(connections.secrets_path.stat().st_mode) == 0o600
    restored = Settings.load(settings.config_path)
    assert restored.api_enabled and resolve_api_key(restored) == 'test-secret'
    connections.delete('research-api')
    restored.refresh_api()
    assert not restored.api_enabled and restored.api_profile_id is None
    assert 'test-secret' not in connections.secrets_path.read_text()


def test_switch_and_destination_change_refresh_long_lived_settings(tmp_path, monkeypatch):
    settings = settings_at(tmp_path)
    other = Settings.load(settings.config_path)
    connections = Connections(settings)
    connections.save(draft())
    monkeypatch.setenv('CUSTOM_API_KEY', 'environment-secret')
    second = draft()
    second.update(id='anthropic', provider='anthropic', api_format='anthropic-messages',
        model='claude-sonnet-4-6', base_url='https://api.anthropic.com/v1/messages',
        api_key='', api_key_env='CUSTOM_API_KEY')
    connections.save(second)
    other.refresh_api()
    assert other.provider == 'anthropic' and resolve_api_key(other) == 'environment-secret'
    connections.activate('research-api')
    other.refresh_api()
    assert resolve_api_key(other) == 'test-secret'
    changed = draft()
    changed.update(base_url='https://another.example/v1', api_key='', api_key_env='CUSTOM_API_KEY')
    assert connections.probe(changed)['ok'] is False
    connections.save(changed)
    other.refresh_api()
    assert resolve_api_key(other) is None


def test_multiple_keys_for_one_provider_are_independent(tmp_path):
    settings = settings_at(tmp_path)
    connections = Connections(settings)
    first = draft()
    second = {**draft(), 'name': 'Research API 2', 'api_key': 'second-fixture-key'}
    second.pop('id')
    connections.save(first)
    saved = connections.save(second)
    assert len(saved['profiles']) == 2 and saved['active_id'] != first['id']
    assert resolve_api_key(settings) == 'second-fixture-key'
    connections.activate(first['id'])
    assert resolve_api_key(settings) == 'test-secret'


def test_probe_only_requests_model_metadata_and_never_echoes_error_body(tmp_path):
    connections = Connections(settings_at(tmp_path))
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'data': [{'id': 'example-model'}]})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = connections.probe(draft(), client=client)
    assert result['ok'] and result['models'] == ['example-model']
    assert requests[0].method == 'GET' and requests[0].url.path == '/models'
    assert requests[0].headers['Authorization'] == 'Bearer test-secret'
    assert not connections.path.exists()  # A probe does not save a draft.
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(401, text='test-secret'))) as client:
        failed = connections.probe(draft(), client=client)
    assert not failed['ok'] and 'test-secret' not in json.dumps(failed)
    assert failed['reachable'] and failed['stage'] == 'authentication'


def test_socks_environment_and_missing_dependency_diagnostic(tmp_path, monkeypatch):
    # Client initialization reads SOCKS environment even before a request is sent.
    monkeypatch.setenv('all_proxy', 'socks5://127.0.0.1:7890')
    with httpx.Client():
        pass
    connections = Connections(settings_at(tmp_path))
    def missing_dependency(*args, **kwargs):
        raise ImportError('socksio is not installed')
    monkeypatch.setattr(httpx, 'Client', missing_dependency)
    result = connections.probe(draft())
    assert not result['ok'] and result['stage'] == 'dependency'
    assert 'httpx[socks]' in result['message']


def test_http_settings_use_same_origin_boundary_and_report_live_config(tmp_path):
    settings = settings_at(tmp_path)
    with TestClient(create_app(settings), base_url='http://localhost') as client:
        headers = {'X-Research-Client': 'desktop'}
        assert client.post('/api/connections/save', json=draft()).status_code == 403
        assert client.post('/api/connections/save', json=draft(), headers={**headers, 'Origin': 'https://foreign.example'}).status_code == 403
        response = client.post('/api/connections/save', json=draft(), headers=headers)
        assert response.status_code == 200, response.text
        status = client.get('/api/system').json()
        assert status['api_enabled'] and status['api_configured']
        assert status['api_format'] == 'chat-completions'
        invalid = draft()
        invalid['model'] = ''
        response = client.post('/api/connections/save', json=invalid, headers=headers)
        assert response.status_code == 400 and 'test-secret' not in response.text
        assert 'test-secret' not in client.get('/api/connections').text
