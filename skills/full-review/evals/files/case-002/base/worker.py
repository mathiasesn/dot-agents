from amounts import parse_amount


def bill_all(rows):
    """Bill every row; rows with a missing or malformed amount are skipped and counted."""
    billed, skipped = 0, 0
    for row in rows:
        try:
            billed += parse_amount(row.get("amount"))
        except ValueError:
            skipped += 1
    return billed, skipped
