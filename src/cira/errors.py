"""Small, shared error contract for model transports, tools and the desktop UI."""
import json
import re
import socket
import sqlite3
import ssl
from urllib.error import URLError
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import ValidationError


class ModelRequestError(ValueError):
    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(diagnostic['detail'])


def redact(text, secret=''):
    text = str(text)
    if secret:
        text = text.replace(secret, '[redacted]')
    text = re.sub(r'(?i)(bearer\s+)[^\s"\'<>]+', r'\1[redacted]', text)
    text = re.sub(r'(?i)((?:api[_-]?key|access_token|authorization)["\']?\s*[:=]\s*["\']?)[^\s"\'&,<>]+', r'\1[redacted]', text)
    return text[:16000]


def error_info(exc, *, provider='', model='', url='', secret='', tool='', upstream=None, request_id=None, stage=''):
    if isinstance(exc, ModelRequestError):
        return exc.diagnostic
    response = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
    status, code, param = None, None, None
    detail = str(exc) or type(exc).__name__
    if response is not None:
        status, url = response.status_code, str(response.request.url)
        request_id = response.headers.get('x-request-id') or response.headers.get('request-id') or response.headers.get('x-goog-request-id') or response.headers.get('x-ds-trace-id')
        try:
            body = response.json()
            error = body.get('error', body)
            if isinstance(error, dict):
                detail = error.get('message') or json.dumps(error, ensure_ascii=False)
                code, param = error.get('code') or error.get('type') or error.get('status'), error.get('param')
                request_id = request_id or body.get('request_id') or error.get('request_id')
            else:
                detail = str(error)
        except (ValueError, UnicodeError):
            detail = response.text or detail
    if upstream:
        code, param = upstream.get('code') or upstream.get('type') or upstream.get('status'), upstream.get('param')
        detail = upstream.get('message') or detail
        status = code if isinstance(code, int) else status
        request_id = request_id or upstream.get('request_id')
    local_only = response is None and not upstream
    if tool:
        kind, title, suggestion = 'TOOL_ERROR', '工具执行失败', '查看工具名称和实际异常，修正参数或执行环境。'
    elif isinstance(exc, ValidationError):
        kind, title, suggestion = 'TOOL_ERROR', 'Harness 数据校验失败', '检查知识、上下文或工具数据格式。'
    elif status in (401, 403) or code in {'authentication_error', 'permission_error', 'UNAUTHENTICATED', 'PERMISSION_DENIED'}:
        kind, title, suggestion = 'AUTH_ERROR', 'API 认证失败', '检查 API Key、账号权限及服务可用地区。'
    elif status == 429 or code in {'rate_limit_error', 'rate_limit_exceeded', 'RESOURCE_EXHAUSTED'}:
        kind, title, suggestion = 'RATE_LIMIT', '请求受到限制', '查看账号额度和频率限制，必要时稍后重试。'
    elif (status is not None and status >= 500) or code in {'server_error', 'api_error', 'overloaded_error', 'INTERNAL', 'UNAVAILABLE'}:
        kind, title, suggestion = 'SERVER_ERROR', '模型服务暂不可用', '稍后重试，或更换可用模型。'
    elif isinstance(
        exc,
        (
            httpx.TransportError,
            TimeoutError,
            ConnectionError,
            ssl.SSLError,
            socket.gaierror,
            socket.herror,
            URLError,
        ),
    ):
        kind, title, suggestion = 'NETWORK_ERROR', '连接失败或超时', '检查网络、代理及超时设置。'
    elif local_only and isinstance(exc, ImportError):
        kind, title = 'RUNTIME_ERROR', '运行环境缺少依赖'
        suggestion = ('在运行 Harness 的 Python 环境安装 httpx[socks]，然后重启服务。'
                      if 'socks' in detail.lower() else '请在当前运行环境检查并安装详情中列出的依赖。')
    elif local_only and isinstance(exc, UnicodeError):
        kind, title, suggestion = (
            'RUNTIME_ERROR',
            '本地文件编码读取失败',
            '请查看文件路径及编码，将对应文本保存为 UTF-8 后重试。',
        )
    elif local_only and isinstance(exc, (OSError, sqlite3.Error)):
        kind, title, suggestion = (
            'RUNTIME_ERROR',
            '本地工作区或运行环境异常',
            '请检查工作区权限、文件状态和可用磁盘空间后重试。',
        )
    elif local_only and isinstance(exc, RuntimeError) and (
        'Model API is disabled' in detail or 'no API request was made' in detail
    ):
        kind, title, suggestion = (
            'AUTH_ERROR',
            'API 未启用或缺少密钥',
            '请在「API 连接」中启用模型连接并填写有效的 API Key。',
        )
    elif local_only and isinstance(exc, json.JSONDecodeError) and stage in {'context', 'local'}:
        kind, title, suggestion = (
            'RUNTIME_ERROR',
            '本地状态数据解析失败',
            '请检查详情中对应的会话或任务状态文件。',
        )
    elif local_only and stage in {'context', 'local'} and not isinstance(exc, ValueError):
        kind, title, suggestion = (
            'RUNTIME_ERROR',
            'Harness 内部运行异常',
            '请查看运行详情，修正对应的工作区状态后重试。',
        )
    else:
        kind, title, suggestion = 'REQUEST_ERROR', '模型请求无效', '检查模型 ID、接口协议和请求参数。'
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    safe_url = urlunsplit((parsed.scheme, host + (f':{parsed.port}' if parsed.port else ''), parsed.path, '', '')) if url else ''
    result = dict(type=kind, message=title, detail=redact(detail, secret), suggestion=suggestion,
                  status=status, retryable=kind in {'RATE_LIMIT', 'SERVER_ERROR', 'NETWORK_ERROR'},
                  provider=provider, model=model, request_id=request_id, url=safe_url, code=code, param=param)
    if tool:
        result['tool'] = tool
    # Only diagnostic fields are returned; request headers and bodies stay private.
    return {key: redact(value, secret) if isinstance(value, str) else value for key, value in result.items()}
