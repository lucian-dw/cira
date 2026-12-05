"""A bounded stdio MCP adapter. A ToolSpec retains its discovered connection."""
import asyncio
from contextlib import AsyncExitStack
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from .registry import ToolSpec


class CancellableSession(ClientSession):
    async def send_request(self, *args, **kwargs):
        # mcp==1.30.0 allocates this ID synchronously before the first await.
        # Keep this single SDK-specific boundary here, not in the engine.
        request_id = self._request_id
        try:
            return await super().send_request(*args, **kwargs)
        except asyncio.CancelledError:
            notification = types.ClientNotification(types.CancelledNotification(params=types.CancelledNotificationParams(requestId=request_id, reason='Owned turn cancelled')))
            await asyncio.shield(self.send_notification(notification))
            raise


class MCPClient:
    def __init__(self, command, args=(), *, env=None, timeout=30):
        self.parameters = StdioServerParameters(command=command, args=list(args), env=env)
        self.timeout = timeout
        self.stack = None
        self.session = None
        self.valid = False
        self.catalog = {}

    async def __aenter__(self):
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        try:
            read, write = await self.stack.enter_async_context(stdio_client(self.parameters))
            self.session = await self.stack.enter_async_context(CancellableSession(read, write, read_timeout_seconds=timedelta(seconds=self.timeout)))
            await self.session.initialize()
            await self.discover()
            return self
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *args):
        await self.close()

    async def discover(self):
        try:
            response = await self.session.list_tools()
            bound = self.session
            catalog = {}
            for item in response.tools:
                name = item.name
                async def call(_name=name, **arguments):
                    if not self.valid or self.session is not bound:
                        raise RuntimeError('MCP tool connection is unavailable; no replacement dispatch')
                    response = await bound.call_tool(_name, arguments, read_timeout_seconds=timedelta(seconds=self.timeout))
                    value = response.model_dump(mode='json', exclude_none=True)
                    if response.isError:
                        raise RuntimeError(str(value))
                    return value
                # External annotations are hints, never grants to run concurrently.
                catalog[name] = ToolSpec(name, item.description or '', item.inputSchema, call, read_only=False,
                    action=lambda _: {'risk':'R2','network':['MCP server']})
            self.catalog, self.valid = catalog, True
            return dict(catalog)
        except Exception:
            self.valid = False
            raise

    async def call(self, name, arguments):
        spec = self.catalog[name]
        return await spec.execute(spec.prepare(arguments))

    async def close(self):
        self.valid = False
        if self.stack:
            stack, self.stack = self.stack, None
            await stack.aclose()
        self.session = None
