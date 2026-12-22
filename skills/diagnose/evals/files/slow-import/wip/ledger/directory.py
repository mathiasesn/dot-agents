from dataclasses import dataclass, field


@dataclass
class Account:
    code: str
    name: str
    aliases: list = field(default_factory=list)
    closed: bool = False


class Directory:
    """Accounts in priority order: a name beats an alias, and an earlier account beats a later one."""

    def __init__(self, accounts):
        self.accounts = list(accounts)

    def add_alias(self, code, alias):
        for account in self.accounts:
            if account.code == code:
                account.aliases.append(alias)
                return
        raise KeyError(code)

    def close(self, code):
        # TODO: ask finance if closed accounts should still match refunds
        for account in self.accounts:
            if account.code == code:
                account.closed = True

    def find(self, payee):
        for account in self.accounts:
            if account.name == payee:
                return account
        for account in self.accounts:
            if payee in account.aliases:
                return account
        return None
