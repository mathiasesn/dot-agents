def split_invoice(total_cents: int, parts: int) -> list[int]:
    """Split total_cents into `parts` amounts that differ by at most one cent and sum to total_cents."""
    if parts <= 0:
        raise ValueError("parts must be positive")
    base, extra = divmod(total_cents, parts)
    return [base + 1 if i < extra else base for i in range(parts)]
