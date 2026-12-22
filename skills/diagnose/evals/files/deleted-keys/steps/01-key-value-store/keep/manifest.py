import json
import os


class Manifest:
    def __init__(self, root):
        self.path = root / "MANIFEST"
        self.tables = []
        self.next_id = 1
        if self.path.exists():
            saved = json.loads(self.path.read_text())
            self.tables, self.next_id = saved["tables"], saved["next_id"]

    def new_name(self):
        name = f"{self.next_id:06d}.table"
        self.next_id += 1
        return name

    def save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"tables": self.tables, "next_id": self.next_id}))
        os.replace(temp, self.path)
