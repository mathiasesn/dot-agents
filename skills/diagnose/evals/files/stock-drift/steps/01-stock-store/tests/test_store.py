import tempfile
import unittest
from pathlib import Path

from stock.db import connect
from stock.store import OutOfStock, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        conn = connect(Path(temp.name) / "stock.db")
        self.addCleanup(conn.close)
        self.store = Store(conn)
        self.store.add_item("bolt", "cph", 10)
        self.store.add_item("bolt", "aar", 0)

    def test_move(self):
        self.assertEqual(self.store.move("bolt", "cph", -3, "sale"), 7)
        with self.assertRaises(OutOfStock):
            self.store.move("bolt", "cph", -8, "sale")
        self.assertEqual(self.store.quantity("bolt", "cph"), 7)

    def test_transfer(self):
        self.store.transfer("bolt", "cph", "aar", 4)
        self.assertEqual(self.store.quantity("bolt", "cph"), 6)
        self.assertEqual(self.store.quantity("bolt", "aar"), 4)


if __name__ == "__main__":
    unittest.main()
