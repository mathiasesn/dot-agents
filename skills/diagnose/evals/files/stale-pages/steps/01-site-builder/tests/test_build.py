import tempfile
import unittest
from pathlib import Path

from kiln.build import build


class BuildTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write("site.json", '{"name": "Kiln"}')
        self.write("parts/footer.html", "<footer>{{name}}</footer>")
        self.write("pages/index.html", "Home\n{{links blog}}\n{{include footer.html}}")
        self.write("pages/blog/one.html", "One\nFirst post")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def out(self, name):
        return (self.root / "out" / name).read_text()

    def test_renders_everything_once(self):
        self.assertEqual(build(self.root), ["blog/one.html", "index.html"])
        self.assertEqual(self.out("index.html"), 'Home\n<a href="/blog/one.html">One</a>\n<footer>Kiln</footer>')
        self.assertEqual(build(self.root), [])

    def test_changed_part_renders_the_pages_that_use_it(self):
        build(self.root)
        self.write("parts/footer.html", "<footer>new {{name}}</footer>")
        self.assertEqual(build(self.root), ["index.html"])
        self.assertIn("new Kiln", self.out("index.html"))


if __name__ == "__main__":
    unittest.main()
