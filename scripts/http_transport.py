"""Small HTTP transport adapter for controlled load-test comparisons."""
from contextlib import AsyncExitStack


class Transport:
    def __init__(self, base, budgets, engine):
        self.base = base.rstrip("/")
        self.budgets = budgets
        self.engine = engine
        self.clients = {}
        self.stack = AsyncExitStack()

    async def __aenter__(self):
        try:
            for group, limit in self.budgets.items():
                if self.engine == "aiohttp":
                    import aiohttp
                    client = aiohttp.ClientSession(
                        connector=aiohttp.TCPConnector(limit=limit,keepalive_timeout=4),
                        timeout=aiohttp.ClientTimeout(total=20),
                        trust_env=False)
                else:
                    import httpx
                    client = httpx.AsyncClient(timeout=20,trust_env=False,
                        limits=httpx.Limits(max_connections=limit,max_keepalive_connections=limit,
                                            keepalive_expiry=4))
                self.clients[group] = await self.stack.enter_async_context(client)
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self,*exc):
        return await self.stack.__aexit__(*exc)

    async def request(self, group, method, path, **kwargs):
        client = self.clients[group]
        url = self.base + path
        if self.engine == "aiohttp":
            if "content" in kwargs:
                kwargs["data"] = kwargs.pop("content")
            async with client.request(method,url,allow_redirects=False,**kwargs) as r:
                if r.status >= 400:
                    raise RuntimeError(f"{method} {path}: {r.status} {(await r.text())[:200]}")
                return await r.json(),r.headers.get("X-Process-Time-Ms")
        r = await client.request(method,url,**kwargs)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:200]}")
        return r.json(),r.headers.get("X-Process-Time-Ms")
