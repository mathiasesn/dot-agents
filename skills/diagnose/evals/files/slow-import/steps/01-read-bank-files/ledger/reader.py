import csv
from dataclasses import dataclass


@dataclass(frozen=True)
class Row:
    ref: str
    payee: str
    cents: int
    month: str


def read(handle):
    for raw in csv.DictReader(handle):
        yield Row(raw["ref"], raw["payee"].strip(), round(float(raw["amount"]) * 100), raw["date"][:7])
