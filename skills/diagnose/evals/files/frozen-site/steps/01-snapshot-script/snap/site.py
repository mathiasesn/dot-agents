import json
import shutil
import time
from pathlib import Path


class Denied(Exception):
    pass


class Site:
    """The shop's directory. The shop refuses orders while state.json says that it is read-only."""

    def __init__(self, root):
        self.root = Path(root)

    def tables(self):
        return sorted(path.name for path in (self.root / "tables").iterdir())

    def read_only(self):
        return json.loads((self.root / "state.json").read_text())["read_only"]

    def freeze(self):
        """Make the shop read-only and open a new snapshot. Returns its name."""
        name = f"{time.time_ns()}"
        self._part(name).mkdir(parents=True)
        self._set_read_only(True)
        return name

    def copy(self, name, table):
        if (self.root / "login").read_text().strip() == "expired":
            raise Denied(table)
        shutil.copyfile(self.root / "tables" / table, self._part(name) / table)

    def finish(self, name):
        """Close a complete snapshot and make the shop writable."""
        self._part(name).rename(self.root / "snapshots" / name)
        self._set_read_only(False)

    def abort(self, name):
        """Remove an incomplete snapshot and make the shop writable."""
        shutil.rmtree(self._part(name))
        self._set_read_only(False)

    def _part(self, name):
        return self.root / "snapshots" / f"{name}.part"

    def _set_read_only(self, value):
        (self.root / "state.json").write_text(json.dumps({"read_only": value}))
