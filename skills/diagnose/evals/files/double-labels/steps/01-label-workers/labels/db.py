import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (parcel TEXT PRIMARY KEY, host TEXT, until REAL, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS labels (id INTEGER PRIMARY KEY, parcel TEXT NOT NULL, tracking TEXT NOT NULL, page TEXT);
"""


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.executescript(SCHEMA)
    return conn
