import tempfile
import unittest

from figures.cache import Cache
from figures.sales import total
from figures.service import Service


class ServiceTest(unittest.TestCase):
    def test_each_office_gets_its_own_day(self):
        with tempfile.TemporaryDirectory() as root:
            service = Service(Cache(root))
            for office, offset in [("Copenhagen", 1), ("Athens", 2), ("London", 0)]:
                self.assertEqual(service.day_total(office, 20000), total(20000, offset))


if __name__ == "__main__":
    unittest.main()
