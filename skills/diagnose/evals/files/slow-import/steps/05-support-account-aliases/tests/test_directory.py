import unittest

from ledger.directory import Account, Directory


class DirectoryTest(unittest.TestCase):
    def test_alias(self):
        directory = Directory([Account("100", "Acme", ["ACME A/S"]), Account("200", "Bolt")])
        self.assertEqual(directory.find("ACME A/S").code, "100")
        self.assertIsNone(directory.find("acme"))


if __name__ == "__main__":
    unittest.main()
