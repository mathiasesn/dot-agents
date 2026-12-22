import sqlite3
import sys
from contextlib import closing

from orders.load import BadFile, load


def main(source, target):
    with open(source, encoding="utf-8", newline="") as handle, closing(sqlite3.connect(target)) as conn:
        try:
            print(f"stored {load(handle, conn)} orders")
        except (BadFile, UnicodeDecodeError) as error:
            sys.exit(f"nothing stored: {error}")


if __name__ == "__main__":
    main(*sys.argv[1:])
