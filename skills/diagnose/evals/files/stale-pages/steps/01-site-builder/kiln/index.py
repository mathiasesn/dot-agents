import json


def stamp(path):
    """Changes when the file does. None if there is no such file."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return f"{info.st_size}-{int(info.st_mtime)}"


class Index:
    """Which files each page was made from, as they were at the time."""

    def __init__(self, root):
        self.root = root
        self.path = root / ".cache" / "index.json"
        self.pages = json.loads(self.path.read_text()) if self.path.exists() else {}

    def fresh(self, page):
        made_from = self.pages.get(page)
        return made_from is not None and all(stamp(self.root / name) == was for name, was in made_from.items())

    def record(self, page, used):
        self.pages[page] = {path.relative_to(self.root).as_posix(): stamp(path) for path in sorted(used)}

    def save(self):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.pages, indent=1))
