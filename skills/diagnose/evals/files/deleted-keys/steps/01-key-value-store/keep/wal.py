import json
import zlib


class Wal:
    """Append-only log. Each line is a checksum and a JSON record."""

    def __init__(self, path):
        self.path = path
        self._file = open(path, "ab")

    def append(self, record):
        body = json.dumps(record).encode()
        self._file.write(b"%08x %s\n" % (zlib.crc32(body), body))
        self._file.flush()

    def replay(self):
        """Yield the records in order, up to the first one that is damaged."""
        with open(self.path, "rb") as handle:
            for line in handle:
                check, _, body = line.rstrip(b"\n").partition(b" ")
                if check != b"%08x" % zlib.crc32(body):
                    return
                yield json.loads(body)

    def reset(self):
        self._file.close()
        self._file = open(self.path, "wb")

    def close(self):
        self._file.close()
