import time


def print_card(photo):
    """Send the card to the printer and wait for it. Takes up to a minute."""


def save(conn, person, photo, print_card=print_card, now=time.time):
    """Make a badge and print its card. The badge counts at once, also while the card is printing."""
    made = int(now())
    badge = conn.execute("INSERT INTO badges (person, photo, made) VALUES (?, ?, ?)", (person, photo, made)).lastrowid
    print_card(photo)
    conn.execute("DELETE FROM badges WHERE person = ? AND id != ? AND made <= ?", (person, badge, made))
    return badge


def current(conn, person):
    """The photo on the person's badge, or None without a badge."""
    row = conn.execute("SELECT photo FROM badges WHERE person = ? ORDER BY made DESC LIMIT 1", (person,)).fetchone()
    return row and row[0]
