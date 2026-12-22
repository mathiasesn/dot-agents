import io
import sqlite3
import unittest

from orders.load import BadFile, load

HEAD = "order,customer,cents\n"


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)

    def stored(self):
        return [n for (n,) in self.conn.execute("SELECT number FROM orders ORDER BY number")]

    def test_stores_every_row_and_ignores_empty_lines(self):
        self.assertEqual(load(io.StringIO(HEAD + 'a,"Hansen, Bo",100\n\nb,Li,250\n'), self.conn), 2)
        self.assertEqual(self.stored(), ["a", "b"])

    def test_repeated_order_stops_the_whole_file(self):
        with self.assertRaises(BadFile):
            load(io.StringIO(HEAD + "a,Li,1\nb,Li,1\na,Li,1\n"), self.conn)
        self.assertEqual(self.stored(), [])

    def test_stray_quotes_cannot_swallow_rows(self):
        for text in ('a,"Li,1\nb,Li,2\nc,Bo",3\n', '"a,Li,1\nb",Li,2\n', 'a,"Li,1\rb,Bo",3\n'):
            with self.subTest(text), self.assertRaises(BadFile):
                load(io.StringIO(HEAD + text, newline=""), self.conn)

    def test_bad_row_stops_the_whole_file(self):
        with self.assertRaises(BadFile):
            load(io.StringIO(HEAD + "a,Li,1\nb,Li\n"), self.conn)


if __name__ == "__main__":
    unittest.main()
