import asyncio
import unittest

from gateway.client import Client
from gateway.pool import Pool
from tests.fakes import Conn


class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_reuses_connections(self):
        made = []

        async def connect():
            made.append(Conn())
            return made[-1]

        client = Client(Pool(connect, size=2))
        for _ in range(10):
            self.assertEqual(await client.fetch("/a"), "body of /a")
        self.assertEqual(len(made), 1)

    async def test_timeout_gives_the_slot_back(self):
        async def connect():
            return Conn(delay=1)

        client = Client(Pool(connect, size=1), timeout=0.01)
        for _ in range(3):
            with self.assertRaises(asyncio.TimeoutError):
                await client.fetch("/slow")


if __name__ == "__main__":
    unittest.main()
