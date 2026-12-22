from figures.offices import OFFICES
from figures.sales import total


class Service:
    def __init__(self, cache):
        self.cache = cache

    def day_total(self, office, day):
        """Sales in cents for the office's local day. Offices in one time zone share a result."""
        offset = OFFICES[office].utc_offset
        return self.cache.get(("day", day, offset), lambda: total(day, offset))
