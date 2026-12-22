from relay import clock
from relay.lease import Leases
from relay.retry import Retries


class Worker:
    def __init__(self, state, name, run, log=print):
        self.leases = Leases(state, name)
        self.retries = Retries(state)
        self.name = name
        self.run = run
        self.log = log

    def step(self, job):
        """Try to run `job` once. Returns what happened, for the log."""
        if not self.retries.ready(job):
            return self._say(job, "waiting for retry")
        if not self.leases.claim(job):
            return self._say(job, "held by another worker")
        try:
            self.run(job)
        except Exception as error:
            delay = self.retries.failed(job)
            self.leases.release(job)
            return self._say(job, f"failed ({error}), retry in {delay}s")
        self.retries.succeeded(job)
        self.leases.release(job)
        return self._say(job, "done")

    def _say(self, job, what):
        self.log(f"{clock.stamp()[:-7]} {self.name} {job}: {what}")
        return what
