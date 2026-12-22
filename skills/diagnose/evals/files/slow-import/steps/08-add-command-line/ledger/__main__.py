import json
import sys

from ledger.directory import Account, Directory
from ledger.importer import Importer
from ledger.reader import read
from ledger.table import table


def main(accounts_path, bank_path):
    with open(accounts_path, encoding="utf-8") as handle:
        directory = Directory(Account(**a) for a in json.load(handle))
    importer = Importer(directory)
    with open(bank_path, encoding="utf-8", newline="") as handle:
        print(table(importer.run(read(handle))))
    print("last imported:", ", ".join(importer.last_refs()))


if __name__ == "__main__":
    main(*sys.argv[1:])
