"""Install over the last Windows build and check the retained research workspace."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

import httpx

from cira import __version__
from cira.native_app import bootstrap
from cira.config import Settings
from cira.projects import Projects

ROOT = Path(__file__).resolve().parents[1]
REPO = os.environ['GITHUB_REPOSITORY']
API = f'https://api.github.com/repos/{REPO}'


def previous_installer(destination):
    with httpx.Client(headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN']},
                      follow_redirects=True, timeout=120) as client:
        response = client.get(API + '/actions/runs', params={'status': 'success', 'per_page': 10})
        response.raise_for_status()
        for run in response.json()['workflow_runs']:
            response = client.get(run['artifacts_url'])
            response.raise_for_status()
            artifact = next((a for a in response.json()['artifacts']
                             if a['name'] == 'CIRA-Windows-X64' and not a['expired']), None)
            if not artifact:
                continue
            archive = destination / 'previous.zip'
            with client.stream('GET', artifact['archive_download_url']) as download:
                download.raise_for_status()
                with archive.open('wb') as handle:
                    for chunk in download.iter_bytes():
                        handle.write(chunk)
            with zipfile.ZipFile(archive) as bundle:
                current = f'CIRA-{__version__}-Windows-x86_64-Setup.exe'
                name = next((n for n in bundle.namelist()
                             if n.endswith('-Setup.exe') and Path(n).name != current), None)
                if name:
                    bundle.extract(name, destination)
                    return destination / name
    return None  # First release: installing twice still exercises replacement.


def install(setup):
    subprocess.run([str(setup), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'],
                   check=True, timeout=180)


def window(executable, support, receipt):
    subprocess.run([str(executable), '--support-dir', str(support), '--no-worker',
                    '--smoke-test', str(receipt)], check=True, timeout=240)
    result = json.loads(receipt.read_text(encoding='utf-8'))
    assert result['ok'], result
    return result


def main():
    setup = next((ROOT / 'dist').glob('*-Setup.exe'))
    executable = Path(os.environ['LOCALAPPDATA']) / 'Programs/CIRA/CIRA.exe'
    with tempfile.TemporaryDirectory(prefix='cira-upgrade-') as temporary:
        temporary = Path(temporary)
        old = previous_installer(temporary)
        install(old or setup)
        support = temporary / 'support'
        config = bootstrap(support)
        projects = Projects(Settings.load(config))
        project = projects.open(str(temporary), trusted=True)
        sid = projects.create_session(project['id'])['id']
        before = window(executable, support, ROOT / 'dist/windows-before-upgrade-window.json')
        private = support / 'workspace/provider-secrets.json'
        private.write_text('{"upgrade-fixture":"retained"}', encoding='utf-8')
        retained = {p: p.read_bytes() for p in [config, private]}
        stale = executable.parent / '_internal/obsolete-upgrade-fixture.txt'
        stale.write_text('old bundled resource')
        # A remembered protected directory must not override the per-user update.
        import winreg
        key = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\org.cira.desktop_is1'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as registry:
            winreg.SetValueEx(registry, 'Inno Setup: App Path', 0, winreg.REG_SZ,
                             str(Path(os.environ['ProgramFiles']) / 'CIRA'))
        install(setup)
        current = window(executable, support, ROOT / 'dist/windows-after-upgrade-window.json')
        assert current['system']['version'] == __version__
        assert all(p.read_bytes() == value for p, value in retained.items())
        assert projects.session(sid)['project_id'] == project['id']
        assert not stale.exists(), 'Obsolete bundled resources survived replacement'
        receipt = {'ok': True, 'previous_installer': old.name if old else setup.name,
                   'previous_version': before['system']['version'], 'current_version': __version__,
                   'current_installer': setup.name, 'workspace_retained': True,
                   'protected_previous_path_ignored': True,
                   'old_resources_removed': True, 'install_path': str(executable.parent)}
        (ROOT / 'dist/windows-upgrade.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
        print(json.dumps(receipt))


if __name__ == '__main__':
    main()
