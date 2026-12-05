"""Reusable HTTP/2 transports, owned by the application event loop."""

import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from weakref import WeakKeyDictionary
import httpx


@dataclass(eq=False)
class Connection:
    client: httpx.AsyncClient
    users: int = 0
    retired: bool = False


class ClientPool:
    _loops = WeakKeyDictionary()

    def __init__(self):
        self.clients, self.profiles = {}, {}

    @classmethod
    def current(cls):
        loop = asyncio.get_running_loop()
        if loop not in cls._loops:
            cls._loops[loop] = cls()
        return cls._loops[loop]

    @asynccontextmanager
    async def connection(self, base_url, key, profile=None):
        proxies = tuple(os.environ.get(name) for name in ('HTTPS_PROXY','HTTP_PROXY','ALL_PROXY','NO_PROXY','https_proxy','http_proxy','all_proxy','no_proxy'))
        identity = (base_url, proxies, key)  # Credentials stay in process memory.
        previous = self.profiles.get(profile) if profile else None
        if previous and previous != identity:
            await self.retire(profile)
        if profile:
            self.profiles[profile] = identity
        if identity not in self.clients:
            self.clients[identity] = Connection(httpx.AsyncClient(
                http2=True, limits=httpx.Limits(max_connections=20,
                    max_keepalive_connections=10, keepalive_expiry=600),
            ))
        entry = self.clients[identity]
        entry.users += 1
        try:
            yield entry.client
        finally:
            entry.users -= 1
            if entry.retired and not entry.users:
                await entry.client.aclose()

    async def retire(self, profile):
        identity = self.profiles.pop(profile, None)
        if identity in self.profiles.values():
            return
        entry = self.clients.pop(identity, None)
        if entry:
            entry.retired = True
            if not entry.users:
                await entry.client.aclose()

    @classmethod
    def invalidate(cls, profile):
        for loop, pool in list(cls._loops.items()):
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(lambda p=pool: asyncio.create_task(p.retire(profile)))
                except RuntimeError:
                    pass

    @classmethod
    async def close(cls):
        pool = cls._loops.pop(asyncio.get_running_loop(), None)
        if pool:
            await asyncio.gather(*(c.client.aclose() for c in pool.clients.values()))
