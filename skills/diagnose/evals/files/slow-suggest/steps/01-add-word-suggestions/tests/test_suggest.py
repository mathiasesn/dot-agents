import unittest

from words.suggest import distance, suggest


class SuggestTest(unittest.TestCase):
    def test_distance(self):
        self.assertEqual(distance("kitten", "sitting"), 3)
        self.assertEqual(distance("", "abc"), 3)

    def test_order(self):
        self.assertEqual(suggest("cat", ["dog", "cart", "bat", "cat"], 3), ["cat", "bat", "cart"])
