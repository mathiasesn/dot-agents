import unittest

from badges.db import connect
from badges.desk import current, save
from badges.expire import expire

NOON = 1_790_000_000


class BadgesTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.addCleanup(self.conn.close)

    def test_a_new_badge_replaces_the_old_one(self):
        save(self.conn, "ida", "ida-1.jpg", now=lambda: NOON)
        save(self.conn, "bo", "bo-1.jpg", now=lambda: NOON)
        save(self.conn, "ida", "ida-2.jpg", now=lambda: NOON + 60)
        self.assertEqual(current(self.conn, "ida"), "ida-2.jpg")
        self.assertEqual(current(self.conn, "bo"), "bo-1.jpg")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM badges").fetchone()[0], 2)

    def test_nobody_has_a_badge_at_first(self):
        self.assertIsNone(current(self.conn, "ida"))

    def test_expires_after_a_year(self):
        save(self.conn, "ida", "ida-1.jpg", now=lambda: NOON)
        self.assertEqual(expire(self.conn, now=lambda: NOON + 364 * 86400), 0)
        self.assertEqual(expire(self.conn, now=lambda: NOON + 366 * 86400), 1)


if __name__ == "__main__":
    unittest.main()
