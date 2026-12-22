import tempfile
import unittest

from keep.store import Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name

    def open(self, **options):
        store = Store(self.root, **options)
        self.addCleanup(store.close)
        return store

    def test_put_get_delete(self):
        store = self.open()
        store.put("a", 1)
        store.put("b", 2)
        store.delete("a")
        self.assertIsNone(store.get("a"))
        self.assertEqual(store.items(), {"b": 2})

    def test_survives_a_restart(self):
        store = self.open()
        store.put("a", 1)
        store.delete("a")
        store.put("b", 2)
        self.assertEqual(self.open().items(), {"b": 2})

    def test_many_writes_are_merged_into_few_tables(self):
        store = self.open(flush_at=10)
        for i in range(500):
            store.put(f"key {i}", i)
        self.assertEqual(len(store.items()), 500)
        self.assertLessEqual(len(store.tables), 3)


if __name__ == "__main__":
    unittest.main()
