import csv
import sqlite3

FIELDS = ["order", "customer", "cents"]


class BadFile(Exception):
    pass


def parse(handle):
    reader = csv.reader(handle, strict=True)
    if next(reader, None) != FIELDS:
        raise BadFile("wrong header")
    for row in reader:
        if not row:
            continue
        broken = any("\n" in cell or "\r" in cell for cell in row)
        if broken or len(row) != len(FIELDS) or not row[0] or not row[2].isdecimal():
            raise BadFile(f"line {reader.line_num}: {row}")
        yield row[0], row[1], int(row[2])


def load(handle, conn):
    """Store every order in the file, or none of them. Returns how many were stored."""
    rows = list(parse(handle))
    conn.execute("CREATE TABLE IF NOT EXISTS orders (number TEXT PRIMARY KEY, customer TEXT, cents INTEGER)")
    try:
        with conn:
            conn.executemany("INSERT INTO orders VALUES (?, ?, ?)", rows)
    except sqlite3.IntegrityError as error:
        raise BadFile(f"order already stored: {error}") from error
    return len(rows)
