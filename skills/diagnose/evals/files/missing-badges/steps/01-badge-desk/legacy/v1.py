"""Version 1, as it runs in the warehouse. For reference only: a change here changes nothing there."""

import time


def save(conn, person, photo, now=time.time):
    conn.execute("DELETE FROM badges WHERE person = ?", (person,))
    conn.execute("INSERT INTO badges (person, photo, made) VALUES (?, ?, ?)", (person, photo, int(now() * 1000)))
