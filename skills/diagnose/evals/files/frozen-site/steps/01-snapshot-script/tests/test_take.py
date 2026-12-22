import tempfile
import unittest
from pathlib import Path

from snap.site import Denied, Site
from snap.take import take


class TakeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "tables").mkdir()
        for name in ("orders", "customers", "stock"):
            (self.root / "tables" / f"{name}.csv").write_text(name)
        (self.root / "state.json").write_text('{"read_only": false}')
        (self.root / "login").write_text("valid")
        self.site = Site(self.root)

    def snapshots(self):
        return [path.name for path in (self.root / "snapshots").iterdir()]

    def test_copies_every_table(self):
        name = take(self.site)
        copied = self.root / "snapshots" / name
        self.assertEqual({p.stem: p.read_text() for p in copied.iterdir()}, {n: n for n in ("orders", "customers", "stock")})
        self.assertFalse(self.site.read_only())

    def test_a_failed_copy_leaves_nothing_behind(self):
        (self.root / "login").write_text("expired")
        with self.assertRaises(Denied):
            take(self.site)
        self.assertEqual(self.snapshots(), [])
        self.assertFalse(self.site.read_only())


if __name__ == "__main__":
    unittest.main()
