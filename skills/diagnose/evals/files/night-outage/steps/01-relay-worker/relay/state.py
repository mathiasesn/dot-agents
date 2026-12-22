import json
import os
import tempfile
from pathlib import Path


class State:
    """One JSON file per record in a directory that every host mounts."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, kind, name):
        return self.root / f"{kind}-{name}.json"

    def get(self, kind, name):
        try:
            return json.loads(self._path(kind, name).read_text())
        except FileNotFoundError:
            return None

    def put(self, kind, name, record):
        fd, temp = tempfile.mkstemp(dir=self.root)
        with os.fdopen(fd, "w") as handle:
            json.dump(record, handle)
        os.replace(temp, self._path(kind, name))

    def drop(self, kind, name):
        self._path(kind, name).unlink(missing_ok=True)
