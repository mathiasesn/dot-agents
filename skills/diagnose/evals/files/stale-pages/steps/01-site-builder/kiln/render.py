import re

TAG = re.compile(r"\{\{\s*(.+?)\s*\}\}")


class Renderer:
    def __init__(self, root, config):
        self.root = root
        self.config = config
        self._parts = {}

    def page(self, path):
        """Returns the page's text and the set of files it was made from."""
        used = {path}
        return self._expand(path.read_text(encoding="utf-8"), used), used

    def _expand(self, text, used):
        return TAG.sub(lambda match: self._tag(match[1].split(), used), text)

    def _tag(self, words, used):
        if words[0] == "include":
            return self._part(self.root / "parts" / words[1], used)
        if words[0] == "include?":
            path = self.root / "parts" / words[1]
            return self._part(path, used) if path.exists() else ""
        if words[0] == "links":
            return self._links(words[1], used)
        return str(self.config[words[0]])

    def _part(self, path, used):
        used.add(path)
        if path not in self._parts:
            self._parts[path] = self._expand(path.read_text(encoding="utf-8"), used)
        return self._parts[path]

    def _links(self, folder, used):
        lines = []
        for path in sorted((self.root / "pages" / folder).glob("*.html")):
            used.add(path)
            title = path.read_text(encoding="utf-8").partition("\n")[0]
            lines.append(f'<a href="/{folder}/{path.name}">{title}</a>')
        return "\n".join(lines)
