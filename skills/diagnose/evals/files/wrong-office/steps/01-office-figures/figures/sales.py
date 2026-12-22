"""Sales events as (unix time, cents). The real ones come from the warehouse."""

DAY = 86400


def events(day):
    return [(day * DAY + hour * 3600 + 60, 100 + hour) for hour in range(-14, 38)]


def total(day, utc_offset):
    start = day * DAY - utc_offset * 3600
    return sum(cents for at, cents in events(day) if start <= at < start + DAY)
