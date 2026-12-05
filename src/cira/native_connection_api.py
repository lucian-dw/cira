"""Desktop-only SSH capability. Never installed by the generic HTTP service.

The application document receives an ephemeral closure, not a Python bridge.
Navigation revokes its capability; even a loopback/forwarded remote page cannot
use these routes. No credential is accepted by a scientific/provider endpoint.
"""
import json
import secrets
import threading
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.routing import Route


class NativeConnectionCapability:
    def __init__(self, desktop, runtime):
        self.desktop = desktop
        self.runtime = runtime
        self._token = None
        self._url = None
        self._lock = threading.RLock()
        self._probe = None

    def revoke(self):
        with self._lock:
            self._token = None
            self._probe = None

    def activate(self, url):
        self.revoke()
        if not self._local_document(url):
            raise PermissionError("Local desktop document required")
        with self._lock:
            parsed = urlsplit(url)
            self._url = f'{parsed.scheme}://{parsed.netloc}/'
            self._token = secrets.token_urlsafe(32)
            return self._token

    def _local_document(self, url):
        desktop, runtime = self.desktop, self.runtime
        if (desktop.stopped or desktop.runtime is not runtime
                or desktop.preference.get('mode') != 'local' or not desktop.window):
            return False
        parsed = urlsplit(url or '')
        expected = f'127.0.0.1:{runtime.socket.getsockname()[1]}'
        return (parsed.scheme == 'http' and parsed.netloc == expected
                and parsed.path in {'', '/'} and not parsed.query
                and (not parsed.fragment or parsed.fragment.startswith('session/')))

    def authorize(self, request):
        with self._lock:
            token = request.headers.get('x-cira-connection', '')
            if not self._token or not secrets.compare_digest(token, self._token):
                raise PermissionError('Native connection capability unavailable')
            if not self._local_document(self.desktop.window.get_current_url()):
                raise PermissionError('Untrusted desktop document')
            expected = self._url.rstrip('/')
            if (request.headers.get('origin') != expected
                    or request.headers.get('referer') not in {expected, expected + '/'}
                    or str(request.base_url).rstrip('/') != expected):
                raise PermissionError('Untrusted connection request')

    async def dispatch(self, request):
        try:
            self.authorize(request)
        except PermissionError:
            return JSONResponse({'ok': False, 'message': '此连接操作仅供本地桌面设置页面使用。'}, status_code=403)
        operation = request.path_params['operation']
        if operation not in {'snapshot', 'probe', 'connect', 'check', 'cancel', 'local'}:
            return JSONResponse({'ok': False, 'message': '未知连接操作。'}, status_code=404)
        # Bounded request bodies; do not echo validation input or exception text.
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 16384:
                return JSONResponse({'ok': False, 'message': '连接参数过长。'}, status_code=413)
        try:
            body = json.loads(raw or b'{}')
            if not isinstance(body, dict):
                raise ValueError()
            self.authorize(request)  # Navigation may have happened while reading.
            if operation == 'snapshot':
                snapshot = self.desktop.snapshot()
                pending = snapshot['operation']
                if pending['kind'] == 'probe' and not pending['busy']:
                    result = pending.get('result') or {}
                    if self._probe and self._probe[0] == pending['id'] and result.get('ok'):
                        self._probe = (pending['id'], self._probe[1], result.get('fingerprint'))
                return JSONResponse(snapshot, headers={'Cache-Control': 'no-store'})
            if operation == 'cancel':
                return JSONResponse(self.desktop.cancel(body.get('operation_id')))
            if operation == 'local':
                return JSONResponse(self.desktop.begin('local'))
            if operation == 'check':
                return JSONResponse(self.desktop.begin('check'))
            config = body.get('config')
            if not isinstance(config, dict):
                raise ValueError()
            # UI has no authority to inject filesystem paths/proxy commands.
            allowed = {'name', 'host', 'username', 'port', 'mode', 'enroll_key'}
            if set(config) - allowed:
                raise ValueError()
            safe = {key: config[key] for key in ('name', 'host', 'username', 'port', 'mode') if key in config}
            if safe.get('mode', 'managed') not in {'compute', 'managed'}:
                raise ValueError()
            identity = json.dumps(safe, sort_keys=True)
            if operation == 'probe':
                receipt = self.desktop.begin('probe', config=safe)
                if receipt['ok']:
                    self._probe = (receipt['operation_id'], identity, None)
                return JSONResponse(receipt)
            password = body.get('password') or ''
            pin = body.get('fingerprint')
            if not isinstance(password, str) or len(password) > 4096:
                raise ValueError()
            if (not self._probe or self._probe[1] != identity
                    or not pin or self._probe[2] != pin):
                return JSONResponse({'ok': False, 'message': '请先检查并确认当前服务器指纹。'})
            if config.get('enroll_key') is not True:
                return JSONResponse({'ok': False, 'message': '请确认使用 CIRA 专用密钥。'})
            receipt = self.desktop.begin('connect', config=safe, password=password, fingerprint=pin)
            password = ''
            return JSONResponse(receipt)
        except (ValueError, TypeError, PermissionError):
            return JSONResponse({'ok': False, 'message': '连接参数无效或本地页面已关闭，请重新检查。'}, status_code=400)
        finally:
            raw.clear()

    def script(self, token):
        return """(()=>{const token=TOKEN;const call=async(op,body={})=>{
          const r=await fetch('/api/native/ssh/'+op,{method:'POST',cache:'no-store',
          headers:{'Content-Type':'application/json','X-Cira-Connection':token},body:JSON.stringify(body)});
          const v=await r.json();if(!r.ok)throw new Error(v.message||'连接设置不可用');return v;};
          window.ciraNative=Object.assign(window.ciraNative||{},{connection:{
          snapshot:()=>call('snapshot'),probe:config=>call('probe',{config}),
          connect:(config,password='',fingerprint)=>call('connect',{config,password,fingerprint}),
          check:()=>call('check'),cancel:operation_id=>call('cancel',{operation_id}),useLocal:()=>call('local')}});
          window.dispatchEvent(new Event('cira-native-ready'));})();""".replace('TOKEN', json.dumps(token))

    def routes(self):
        return [Route('/api/native/ssh/{operation}', self.dispatch, methods=['POST'])]
