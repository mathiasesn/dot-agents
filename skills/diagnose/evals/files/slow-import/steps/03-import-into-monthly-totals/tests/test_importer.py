import io
import unittest

from ledger.directory import Account, Directory
from ledger.importer import Importer
from ledger.reader import read

CSV = """ref,payee,amount,date
r1,Acme,10.00,2026-09-01
r2,Bolt,2.50,2026-09-02
r3,Acme,1.25,2026-10-01
r4,Nobody,9.00,2026-10-01
"""


class ImporterTest(unittest.TestCase):
    def test_totals(self):
        importer = Importer(Directory([Account("100", "Acme"), Account("200", "Bolt")]))
        totals = importer.run(read(io.StringIO(CSV)))
        self.assertEqual(totals, {("100", "2026-09"): 1000, ("200", "2026-09"): 250, ("100", "2026-10"): 125})
        self.assertEqual(importer.unmatched, ["r4"])


if __name__ == "__main__":
    unittest.main()
