from stock.db import retry_when_busy


class OutOfStock(Exception):
    pass


class Store:
    def __init__(self, conn):
        self.conn = conn

    def quantity(self, sku, site):
        row = self.conn.execute("SELECT qty FROM stock WHERE sku = ? AND site = ?", (sku, site)).fetchone()
        if row is None:
            raise KeyError((sku, site))
        return row[0]

    @retry_when_busy
    def add_item(self, sku, site, qty):
        self.conn.execute("INSERT INTO stock VALUES (?, ?, ?)", (sku, site, qty))

    @retry_when_busy
    def move(self, sku, site, delta, reason):
        """Change the stock and write the movement that explains it."""
        qty = self.quantity(sku, site) + delta
        if qty < 0:
            raise OutOfStock(sku)
        self.conn.execute(
            "INSERT INTO movements (sku, site, delta, reason) VALUES (?, ?, ?, ?)", (sku, site, delta, reason)
        )
        self.conn.execute("UPDATE stock SET qty = ? WHERE sku = ? AND site = ?", (qty, sku, site))
        return qty

    def transfer(self, sku, source, target, count):
        self.move(sku, source, -count, f"to {target}")
        self.move(sku, target, count, f"from {source}")
