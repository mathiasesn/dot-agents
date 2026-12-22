from relay import clock

BASE = 20
LIMIT = 600


class Retries:
    def __init__(self, state):
        self.state = state

    def failed(self, job):
        record = self.state.get("retry", job) or {"count": 0}
        delay = min(BASE * 2 ** record["count"], LIMIT)
        self.state.put("retry", job, {"count": record["count"] + 1, "after": clock.stamp(delay)})
        return delay

    def ready(self, job):
        record = self.state.get("retry", job)
        return record is None or clock.passed(record["after"])

    def succeeded(self, job):
        self.state.drop("retry", job)
