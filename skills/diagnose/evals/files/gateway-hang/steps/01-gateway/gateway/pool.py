import asyncio


class Pool:
    """At most `size` upstream connections at a time, reused when healthy."""

    def __init__(self, connect, size=5):
        self._connect = connect
        self._slots = asyncio.Semaphore(size)
        self._idle = []

    async def acquire(self):
        await self._slots.acquire()
        while self._idle:
            conn = self._idle.pop()
            if await conn.ping():
                return conn
            await conn.close()
        return await self._connect()

    async def release(self, conn):
        if conn.broken:
            await conn.close()
        else:
            await conn.reset()
            self._idle.append(conn)
        self._slots.release()
