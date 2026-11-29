def parse_amount(text):
    """Parse '12.50' or 'DKK 12.50' into cents. Raises ValueError for malformed input."""
    text = text.split()[-1]
    whole, _, frac = text.partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])
