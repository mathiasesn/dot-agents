import asyncio


class Client:
    def __init__(self, pool, timeout=2.0):
        self.pool = pool
        self.timeout = timeout

    async def fetch(self, path):
        async with asyncio.timeout(self.timeout):
            conn = await self.pool.acquire()
            try:
                return await conn.get(path)
            finally:
                await self.pool.release(conn)
