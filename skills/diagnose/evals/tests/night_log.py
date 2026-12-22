#!/usr/bin/env python3
"""Write night-outage's log by running the case's own relay code on a simulated clock.

relay-c dies with two jobs in flight just before the clocks go back, and stays down until 03:10.
"""

import os
import random
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

RELAY = (
    Path(__file__).resolve().parent.parent / "files/night-outage/steps/01-relay-worker"
)
LOG = RELAY / "logs/2026-10-25.log"
JOBS = ("exports", "thumbs", "webhooks", "invoices", "mail", "search-index")


def utc(hour, minute, second=0):
    return datetime(2026, 10, 25, hour, minute, second, tzinfo=timezone.utc).timestamp()


STEP = 9
CRASH = utc(0, 59, 36)
START, RESTART, END = CRASH - 664 * STEP, CRASH + 470 * STEP, utc(2, 40)


def night_log():
    os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
    time.tzset()
    sys.path.insert(0, str(RELAY))
    from relay import clock
    from relay.state import State
    from relay.worker import Worker

    class Fake(datetime):
        at = START

        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(cls.at, tz)

    clock.datetime = Fake
    rng, lines = random.Random(25), []
    upstream_down = False

    def job(name):
        if name == "webhooks" and (upstream_down or rng.random() < 0.12):
            raise OSError("502 from upstream")

    def say(text):
        lines.append(f"{clock.stamp()[:-7]} {text}")

    with tempfile.TemporaryDirectory() as root:
        state = State(root)
        workers = {
            n: Worker(state, n, job, lines.append)
            for n in ("relay-a", "relay-b", "relay-c")
        }
        relay_c = workers["relay-c"]
        while Fake.at < END:
            if Fake.at == CRASH:
                relay_c.leases.claim("exports")
                relay_c.leases.claim("thumbs")
                del workers["relay-c"]
                say("relay-c: out of memory, killed by kernel")
            elif Fake.at == CRASH + STEP:
                upstream_down = True
                workers["relay-b"].step("webhooks")
                upstream_down = False
            elif Fake.at == RESTART:
                workers["relay-c"] = relay_c
                say("relay-c: started")
            else:
                workers[rng.choice(sorted(workers))].step(rng.choice(JOBS))
                if rng.random() < 0.06:
                    say(
                        f"db: slow query ({rng.uniform(1.2, 3.9):.1f}s) SELECT * FROM deliveries WHERE state = 'queued'"
                    )
            Fake.at += STEP
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    LOG.write_text(night_log(), encoding="utf-8")
