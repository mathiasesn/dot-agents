import unittest

from labels.db import connect
from labels.queue import LEASE, Queue
from labels.worker import Worker


class Carrier:
    def __init__(self):
        self.booked = 0
        self.down = False

    def book(self, parcel):
        if self.down:
            raise ConnectionError("carrier")
        self.booked += 1
        return f"T{self.booked}"

    def label(self, tracking):
        return f"page for {tracking}"


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executemany("INSERT INTO jobs (parcel) VALUES (?)", [("p1",), ("p2",)])
        self.now = 1000.0
        self.carrier = Carrier()

    def queue(self, host):
        return Queue(self.conn, host, clock=lambda: self.now)

    def labels(self):
        return self.conn.execute("SELECT parcel, tracking FROM labels ORDER BY id").fetchall()

    def test_every_parcel_gets_a_label(self):
        worker = Worker(self.queue("north"), self.carrier)
        self.assertEqual([worker.step(), worker.step(), worker.step()], [True, True, False])
        self.assertEqual(self.labels(), [("p1", "T1"), ("p2", "T2")])

    def test_a_dead_workers_parcel_is_taken_over(self):
        self.assertEqual(self.queue("north").claim(), "p1")
        self.assertEqual(self.queue("south").claim(), "p2")
        self.assertIsNone(self.queue("south").claim())
        self.now += LEASE
        self.assertEqual(self.queue("south").claim(), "p1")

    def test_a_failed_booking_frees_the_parcel(self):
        self.carrier.down = True
        with self.assertRaises(ConnectionError):
            Worker(self.queue("north"), self.carrier).step()
        self.assertEqual(self.queue("south").claim(), "p1")


if __name__ == "__main__":
    unittest.main()
