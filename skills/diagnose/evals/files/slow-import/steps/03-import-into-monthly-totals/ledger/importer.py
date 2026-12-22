from collections import defaultdict


class Importer:
    def __init__(self, directory):
        self.directory = directory
        self.totals = defaultdict(int)
        self.unmatched = []

    def run(self, rows):
        for row in rows:
            account = self.directory.find(row.payee)
            if account is None:
                self.unmatched.append(row.ref)
                continue
            self.totals[account.code, row.month] += row.cents
        return dict(self.totals)
