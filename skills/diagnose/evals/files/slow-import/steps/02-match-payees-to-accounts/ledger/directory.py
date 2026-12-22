from dataclasses import dataclass


@dataclass
class Account:
    code: str
    name: str


class Directory:
    def __init__(self, accounts):
        self.accounts = list(accounts)
        self._by_name = {a.name: a for a in reversed(self.accounts)}

    def find(self, payee):
        return self._by_name.get(payee)
