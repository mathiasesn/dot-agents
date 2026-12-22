from datetime import datetime, timedelta

FORMAT = "%Y-%m-%d %H:%M:%S.%f"


def stamp(offset=0):
    """The time `offset` seconds from now, as text for logs and state files."""
    return (datetime.now() + timedelta(seconds=offset)).strftime(FORMAT)


def passed(text):
    return datetime.now() >= datetime.strptime(text, FORMAT)
