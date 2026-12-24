import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS badges (
    id INTEGER PRIMARY KEY AUTOINCREMENT, person TEXT NOT NULL, photo TEXT NOT NULL, made INTEGER NOT NULL
)
"""


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute(SCHEMA)
    return conn
