import asyncio


class Conn:
    def __init__(self, delay=0):
        self.delay = delay
        self.broken = False
        self.closed = False

    async def ping(self):
        await asyncio.sleep(0)
        return not self.broken

    async def get(self, path):
        await asyncio.sleep(self.delay)
        return f"body of {path}"

    async def reset(self):
        await asyncio.sleep(0)

    async def close(self):
        await asyncio.sleep(0)
        self.closed = True
