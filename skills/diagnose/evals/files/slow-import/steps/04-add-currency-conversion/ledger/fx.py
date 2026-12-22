RATES = {"DKK": 1.0, "EUR": 7.46, "USD": 6.90}


def to_dkk(cents, currency):
    return round(cents * RATES[currency])
