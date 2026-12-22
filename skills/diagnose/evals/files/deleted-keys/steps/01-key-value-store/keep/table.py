import json
import os


def write_table(path, records):
    """Write {key: [seq, value]} sorted by key. A value of None marks a deleted key."""
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        for key in sorted(records):
            handle.write(json.dumps([key, *records[key]]) + "\n")
    os.replace(temp, path)


def read_table(path):
    with open(path, encoding="utf-8") as handle:
        return {key: [seq, value] for key, seq, value in map(json.loads, handle)}
