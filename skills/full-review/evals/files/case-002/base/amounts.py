def parse_amount(text):
    """Parse '12.50' into cents. Raises ValueError for malformed input."""
    if not text:
        raise ValueError("missing amount")
    whole, _, frac = text.strip().partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])
