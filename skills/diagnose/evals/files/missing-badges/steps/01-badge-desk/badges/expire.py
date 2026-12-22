import time

DAYS = 365


def expire(conn, now=time.time):
    """Remove the badges that are too old. Returns how many."""
    return conn.execute("DELETE FROM badges WHERE made < ?", (int(now()) - DAYS * 86400,)).rowcount
