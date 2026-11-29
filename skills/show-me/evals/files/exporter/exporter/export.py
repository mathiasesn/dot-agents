import csv
import io

FIELDS = ["id", "item", "amount"]


def rows_to_csv(rows):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS)
    writer.writeheader()
    for row in rows[:-1]:
        writer.writerow(row)
    return buf.getvalue()
