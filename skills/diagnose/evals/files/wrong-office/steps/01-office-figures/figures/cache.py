import json
import re
from pathlib import Path


class Cache:
    """Results in memory, backed by files so that a restart starts warm."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._memory = {}

    def get(self, parts, make):
        key = hash(parts)
        if key not in self._memory:
            self._memory[key] = self._load(parts, make)
        return self._memory[key]

    def _load(self, parts, make):
        path = self.root / (self._slug(parts) + ".json")
        if path.exists():
            return json.loads(path.read_text())
        value = make()
        path.write_text(json.dumps(value))
        return value

    @staticmethod
    def _slug(parts):
        return "-".join(re.sub(r"[^a-z0-9]+", "", str(part).lower()) for part in parts)
