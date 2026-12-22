import time

LEASE = 60


class Queue:
    def __init__(self, conn, host, clock=time.time):
        self.conn = conn
        self.host = host
        self.clock = clock

    def claim(self):
        """Take a parcel that nobody holds. Returns None when there is none."""
        now = self.clock()
        rows = self.conn.execute(
            """UPDATE jobs SET host = ?, until = ? WHERE parcel = (
                SELECT parcel FROM jobs WHERE NOT done AND (until IS NULL OR until <= ?) ORDER BY parcel LIMIT 1
            ) RETURNING parcel""",
            (self.host, now + LEASE, now),
        ).fetchall()
        return rows[0][0] if rows else None

    def renew(self, parcel):
        """Keep the claim for longer."""
        self.conn.execute(
            "UPDATE jobs SET until = ? WHERE parcel = ? AND host = ?", (self.clock() + LEASE, parcel, self.host)
        )

    def release(self, parcel):
        self.conn.execute("UPDATE jobs SET host = NULL, until = NULL WHERE parcel = ?", (parcel,))

    def finish(self, parcel, tracking, page):
        self.conn.execute("INSERT INTO labels (parcel, tracking, page) VALUES (?, ?, ?)", (parcel, tracking, page))
        self.conn.execute("UPDATE jobs SET done = 1 WHERE parcel = ?", (parcel,))
