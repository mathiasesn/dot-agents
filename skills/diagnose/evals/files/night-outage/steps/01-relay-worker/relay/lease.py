from relay import clock

TTL = 30


class Leases:
    def __init__(self, state, worker):
        self.state = state
        self.worker = worker

    def claim(self, job, ttl=TTL):
        """Take or renew the lease on `job`. Returns False while another worker holds it."""
        held = self.state.get("lease", job)
        if held and held["worker"] != self.worker and not clock.passed(held["until"]):
            return False
        self.state.put("lease", job, {"worker": self.worker, "until": clock.stamp(ttl)})
        return True

    def release(self, job):
        self.state.drop("lease", job)
