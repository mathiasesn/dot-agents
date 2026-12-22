import tempfile
import unittest

from relay.lease import Leases
from relay.state import State
from relay.worker import Worker


class RelayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = State(temp.name)

    def test_lease_blocks_until_it_runs_out(self):
        self.assertTrue(Leases(self.state, "a").claim("mail"))
        self.assertFalse(Leases(self.state, "b").claim("mail"))
        self.assertTrue(Leases(self.state, "a").claim("mail", ttl=0))
        self.assertTrue(Leases(self.state, "b").claim("mail"))

    def test_failed_job_waits(self):
        def boom(job):
            raise RuntimeError("smtp")

        worker = Worker(self.state, "a", boom, log=lambda line: None)
        self.assertEqual(worker.step("mail"), "failed (smtp), retry in 20s")
        self.assertEqual(worker.step("mail"), "waiting for retry")


if __name__ == "__main__":
    unittest.main()
