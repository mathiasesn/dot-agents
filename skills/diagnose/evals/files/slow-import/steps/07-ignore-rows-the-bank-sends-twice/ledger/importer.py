from collections import defaultdict


class Importer:
    def __init__(self, directory):
        self.directory = directory
        self.totals = defaultdict(int)
        self.unmatched = []
        self.refs = []

    def run(self, rows):
        for row in rows:
            if row.ref in self.refs:
                continue
            self.refs.append(row.ref)
            account = self.directory.find(row.payee)
            if account is None:
                self.unmatched.append(row.ref)
                continue
            self.totals[account.code, row.month] += row.cents
        return dict(self.totals)

    def last_refs(self, count=10):
        """The newest references, oldest first, for the import summary."""
        return self.refs[-count:]
