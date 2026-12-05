"""Manual native GUI fixture: no SSH, no credentials, no key generation.

Run from the project root with the desktop-linux optional dependencies:
  python tests/native_ssh_mock_gui.py --support-dir /tmp/inverse-ssh-ui-mock --no-worker
The fixture uses a fake manager and returns the SAME local test service on success;
it is UI evidence only, not proof of real SSH connectivity or macOS behavior.
"""
import threading
import time

from cira import native_app
from cira.remote import RemoteError


class MockRemote:
    def __init__(self):
        self.owner = None
        self.cancelled = threading.Event()
        self.state = {'phase': 'idle', 'connected': False, 'message': '模拟连接：不会访问真实 SSH 服务器'}
        self.profiles = []
    def set_cancel_event(self, event):
        self.cancelled = event
    def snapshot(self):
        return {'profiles': self.profiles, 'status': self.state}
    def pause(self):
        for _ in range(25):
            if self.cancelled.wait(.1):
                raise RemoteError('模拟连接已取消')
    def probe(self, config):
        self.state = {'phase': 'probing', 'busy': True, 'message': '正在模拟检查服务器身份…'}
        self.pause()
        self.state = {'phase': 'confirmation', 'busy': False, 'message': '模拟指纹：不是真实服务器'}
        return {'ok': True, 'fingerprint': 'SHA256:MOCK-ONLY-NO-REAL-SERVER-OR-KEY', 'known': bool(self.profiles), 'requires_confirmation': not self.profiles}
    def connect(self, config, password='', fingerprint=None):
        # Never inspect, record, return, or persist password input.
        password = ''
        self.state = {'phase': 'authenticating', 'busy': True, 'message': '正在模拟连接；不会创建密钥…'}
        self.pause()
        self.profiles = [{**config, 'id': 'mock', 'profile_id': 'mock'}]
        self.state = {'phase': 'connected', 'busy': False, 'connected': True, 'message': '模拟连接完成，仅供界面检查'}
        return {'ok': True, 'profile_id': 'mock', 'url': self.owner.url}
    def disconnect(self):
        self.cancelled.set()
        self.state = {'phase': 'disconnected', 'busy': False, 'connected': False, 'message': '模拟连接已断开'}


OriginalDesktop = native_app.Desktop
class MockDesktop(OriginalDesktop):
    def __init__(self, *args, **kwargs):
        manager = MockRemote()
        kwargs['remote'] = manager
        super().__init__(*args, **kwargs)
        manager.owner = self


if __name__ == '__main__':
    native_app.Desktop = MockDesktop
    native_app.main()
