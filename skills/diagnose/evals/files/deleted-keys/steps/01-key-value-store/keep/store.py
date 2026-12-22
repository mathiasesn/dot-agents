from pathlib import Path

from keep.manifest import Manifest
from keep.merge import live, newest, pick
from keep.table import read_table, write_table
from keep.wal import Wal


class Store:
    def __init__(self, root, flush_at=100, fan_in=3):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.flush_at = flush_at
        self.fan_in = fan_in
        self.manifest = Manifest(self.root)
        self.tables = {name: read_table(self.root / name) for name in self.manifest.tables}
        self.wal = Wal(self.root / "wal.log")
        self.recent = {}
        self.seq = 0
        for seq, key, value in self.wal.replay():
            self.recent[key] = [seq, value]
            self.seq = seq

    def put(self, key, value):
        self._write(key, value)

    def delete(self, key):
        self._write(key, None)

    def get(self, key, default=None):
        found = [source[key] for source in (*self.tables.values(), self.recent) if key in source]
        value = max(found)[1] if found else None
        return default if value is None else value

    def items(self):
        records = live(newest([*self.tables.values(), self.recent]))
        return {key: records[key][1] for key in sorted(records)}

    def close(self):
        self.wal.close()

    def _write(self, key, value):
        self.seq += 1
        self.wal.append([self.seq, key, value])
        self.recent[key] = [self.seq, value]
        if len(self.recent) >= self.flush_at:
            self._flush()

    def _flush(self):
        self._add_table(self.recent, len(self.manifest.tables))
        self.wal.reset()
        self.recent = {}
        self.manifest.save()
        self._compact()

    def _add_table(self, records, position):
        name = self.manifest.new_name()
        write_table(self.root / name, records)
        self.tables[name] = records
        self.manifest.tables.insert(position, name)

    def _compact(self):
        start = pick([len(self.tables[name]) for name in self.manifest.tables], self.fan_in)
        if start is None:
            return
        old = self.manifest.tables[start : start + self.fan_in]
        del self.manifest.tables[start : start + self.fan_in]
        self._add_table(live(newest(self.tables[name] for name in old)), start)
        self.manifest.save()
        for name in old:
            del self.tables[name]
            (self.root / name).unlink()
