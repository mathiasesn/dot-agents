import functools
import random
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS stock (sku TEXT, site TEXT, qty INTEGER NOT NULL, PRIMARY KEY (sku, site));
CREATE TABLE IF NOT EXISTS movements (id INTEGER PRIMARY KEY, sku TEXT, site TEXT, delta INTEGER, reason TEXT);
"""


def connect(path):
    conn = sqlite3.connect(path, timeout=0.02, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def retry_when_busy(func):
    """SQLite allows one writer at a time, so try again when another process is writing."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        for _ in range(200):
            try:
                return func(*args, **kwargs)
            except sqlite3.OperationalError as error:
                if "locked" not in str(error):
                    raise
                time.sleep(random.uniform(0.001, 0.01))
        raise TimeoutError("database stayed busy")

    return wrapper
