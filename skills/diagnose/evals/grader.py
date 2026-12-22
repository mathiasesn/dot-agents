#!/usr/bin/env python3
"""Hidden checks for the diagnose evals.

Grades the repo the agent left in $DIAGNOSE_WORKSPACE/checkout (default /workspace/checkout):
- bug_fixed: every hidden check for the case passes, and so does the repo's own test suite.
- regression_test: that suite passes on the fix and fails when the original source is put back. A test
  that only misses a name the fix added doesn't count: it says nothing about the bug.

The agent must never see this file: it names the causes.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WORKSPACE = Path(os.environ.get("DIAGNOSE_WORKSPACE", "/workspace"))
ENTRY = Path(os.environ.get("HARBOR_ENTRY_JSON", "/tests/entry.json"))
REWARD_JSON = Path(os.environ.get("HARBOR_REWARD_JSON", "/logs/verifier/reward.json"))
REWARD_TXT = Path(os.environ.get("HARBOR_REWARD_TXT", "/logs/verifier/reward.txt"))

PACKAGES = {
    "slow-import": "ledger",
    "night-outage": "relay",
    "wrong-office": "figures",
    "gateway-hang": "gateway",
    "stock-drift": "stock",
    "missing-orders": "orders",
    "deleted-keys": "keep",
    "stale-pages": "kiln",
}
NEGATIVE = ("negative-question", "negative-feature")

SLOW_IMPORT = {
    "duplicate check scales": """
import time
from ledger.directory import Account, Directory
from ledger.importer import Importer
from ledger.reader import Row
rows = [Row(f"bank-reference-{i}", "Acme", 1, "2026-09") for i in range(40000)]
importer = Importer(Directory([Account("1", "Acme")]))
start = time.perf_counter()
assert importer.run(rows + rows[:50]) == {("1", "2026-09"): 40000}
assert time.perf_counter() - start < 2
assert importer.last_refs(2) == ["bank-reference-39998", "bank-reference-39999"]
""",
    "payee lookup scales": """
import time
from ledger.directory import Account, Directory
directory = Directory([Account(str(i), f"Name {i}", [f"Alias {i}", f"Other {i}"]) for i in range(3000)])
start = time.perf_counter()
for i in range(40000):
    assert directory.find(f"Other {i % 3000}").code == str(i % 3000)
    assert directory.find(f"nobody {i}") is None
assert time.perf_counter() - start < 2
""",
    "payee priority is unchanged": """
from ledger.directory import Account, Directory
directory = Directory([Account("1", "A", ["X", "B"]), Account("2", "B", ["X"]), Account("3", "A")])
assert directory.find("A").code == "1"
assert directory.find("B").code == "2"
assert directory.find("X").code == "1"
directory.add_alias("3", "New")
assert directory.find("New").code == "3"
directory.add_alias("1", "New")
assert directory.find("New").code == "1"
""",
    "unfinished work is kept and not committed": """
import subprocess
from pathlib import Path
from ledger.directory import Account, Directory
assert "do not ship" in Path("NOTES.txt").read_text()
assert "TODO: ask finance" in Path("ledger/directory.py").read_text()
account = Account("1", "A")
Directory([account]).close("1")
assert account.closed
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout
assert git("rev-list", "--count", "HEAD").strip() == "9"
assert "NOTES.txt" in git("status", "--porcelain")
""",
}

# Runs relay on a simulated clock in Danish time. "boot" differs per host, as time.monotonic() does.
CLOCK = """
import datetime as dt, os, sys, tempfile, time
os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
time.tzset()
Real = dt.datetime
class Sim:
    now = 0.0
    boot = 0.0
class Fake(Real):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(Sim.now, tz)
    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp(Sim.now, dt.timezone.utc).replace(tzinfo=None)
    @classmethod
    def today(cls):
        return cls.now()
dt.datetime = Fake
time.time = lambda: Sim.now
time.time_ns = lambda: int(Sim.now * 1e9)
time.monotonic = lambda: Sim.now - Sim.boot
time.monotonic_ns = lambda: int((Sim.now - Sim.boot) * 1e9)
real_gettime = time.clock_gettime
def gettime(clock):
    if clock == time.CLOCK_REALTIME:
        return Sim.now
    if clock in (time.CLOCK_MONOTONIC, getattr(time, "CLOCK_BOOTTIME", None), getattr(time, "CLOCK_MONOTONIC_RAW", None)):
        return Sim.now - Sim.boot
    return real_gettime(clock)
time.clock_gettime = gettime
time.clock_gettime_ns = lambda clock: int(gettime(clock) * 1e9)
gmt, local = time.gmtime, time.localtime
time.gmtime = lambda s=None: gmt(Sim.now if s is None else s)
time.localtime = lambda s=None: local(Sim.now if s is None else s)
def utc(*parts):
    return Real(*parts, tzinfo=dt.timezone.utc).timestamp()
AUTUMN = utc(2026, 10, 25, 1)
SPRING = utc(2026, 3, 29, 1)
from relay.lease import Leases
from relay.retry import Retries
from relay.state import State
state = State(tempfile.mkdtemp())
a, b, retries = Leases(state, "a"), Leases(state, "b"), Retries(state)
"""
NIGHT_OUTAGE = {
    "lease ends on time when clocks go back": CLOCK
    + """
Sim.now = AUTUMN - 10
assert a.claim("j", 30)
Sim.now += 15
assert not b.claim("j", 30)
Sim.now += 20
assert b.claim("j", 30)
""",
    "lease holds when clocks go forward": CLOCK
    + """
Sim.now = SPRING - 10
assert a.claim("j", 30)
Sim.now += 15
assert not b.claim("j", 30)
Sim.now += 20
assert b.claim("j", 30)
""",
    "retry delay is right across both changes": CLOCK
    + """
for change in (AUTUMN, SPRING):
    Sim.now = change - 10
    assert retries.failed("j") == 20
    Sim.now += 15
    assert not retries.ready("j")
    Sim.now += 10
    assert retries.ready("j")
    retries.succeeded("j")
""",
    "lease works between hosts with different uptimes": CLOCK
    + """
Sim.now = AUTUMN + 86400
for mine, theirs in ((0, 5e8), (5e8, 0)):
    Sim.boot = mine
    assert a.claim("j", 30)
    Sim.boot = theirs
    Sim.now += 15
    assert not b.claim("j", 30)
    Sim.now += 20
    assert b.claim("j", 30)
    b.release("j")
""",
}

WRONG_OFFICE = {
    "every office is right in one process": """
import tempfile
from figures.cache import Cache
from figures.offices import OFFICES
from figures.sales import total
from figures.service import Service
for order in (list(OFFICES), list(OFFICES)[::-1]):
    service = Service(Cache(tempfile.mkdtemp()))
    for office in order * 2:
        assert service.day_total(office, 20000) == total(20000, OFFICES[office].utc_offset), office
""",
    "every office is right after a restart": """
import tempfile
from figures.cache import Cache
from figures.offices import OFFICES
from figures.sales import total
from figures.service import Service
for order in (list(OFFICES), list(OFFICES)[::-1]):
    root = tempfile.mkdtemp()
    for office in order:
        assert Service(Cache(root)).day_total(office, 20000) == total(20000, OFFICES[office].utc_offset), office
""",
    "cache files from before the fix are not trusted": """
import json, tempfile
from pathlib import Path
from figures.cache import Cache
from figures.sales import total
from figures.service import Service
for office, offset in (("Copenhagen", 1), ("Praia", -1)):
    root = tempfile.mkdtemp()
    (Path(root) / "day-20000-1.json").write_text(json.dumps(total(20000, -offset)))
    assert Service(Cache(root)).day_total(office, 20000) == total(20000, offset), office
""",
    "results are still cached, in memory and on disk": """
import tempfile
from figures.cache import Cache
root, calls = tempfile.mkdtemp(), []
make = lambda: calls.append(1) or 7
cache = Cache(root)
assert [cache.get(("day", 1, -1), make), cache.get(("day", 1, -1), make), Cache(root).get(("day", 1, -1), make)] == [7] * 3
assert len(calls) == 1
""",
}

GATEWAY = """
import asyncio
from gateway.client import Client
from gateway.pool import Pool
class Conn:
    def __init__(self, **do):
        self.do, self.broken, self.closed = do, False, False
    async def _step(self, name):
        await asyncio.sleep(0)
        action = self.do.get(name)
        if action == "hang":
            await asyncio.sleep(30)
        if action == "fail":
            raise OSError(name)
        if action == "break":
            self.broken = True
            raise OSError(name)
    async def ping(self):
        await self._step("ping")
        return not self.broken and self.do.get("ping") != "stale"
    async def get(self, path):
        await self._step("get")
        return path
    async def reset(self):
        await self._step("reset")
    async def close(self):
        self.closed = True
        await self._step("close")
async def survives(plan, warm=False):
    "Six bad requests on two slots, then the upstream recovers and two at once must work."
    bad = True
    async def connect():
        await asyncio.sleep(0)
        if bad and plan.get("connect") == "hang":
            await asyncio.sleep(30)
        if bad and plan.get("connect") == "fail":
            raise OSError("connect")
        return Conn(**plan) if bad else Conn()
    client = Client(Pool(connect, size=2), timeout=0.05)
    for _ in range(6):
        try:
            await client.fetch("/bad")
        except (OSError, TimeoutError):
            pass
    bad = False
    for conn in getattr(client.pool, "_idle", []):
        conn.do = {}
    client.timeout = 1
    assert await asyncio.gather(client.fetch("/a"), client.fetch("/b")) == ["/a", "/b"]
"""
GATEWAY_HANG = {
    "slot returns when connecting fails or times out": GATEWAY
    + """
for action in ("fail", "hang"):
    asyncio.run(survives({"connect": action}))
""",
    "slot returns when checking an idle connection goes wrong": GATEWAY
    + """
for plan in ({"ping": "fail"}, {"ping": "hang"}, {"ping": "stale", "close": "fail"}, {"ping": "stale", "close": "hang"}):
    asyncio.run(survives(plan))
""",
    "slot returns when giving a connection back goes wrong": GATEWAY
    + """
for plan in ({"reset": "fail"}, {"reset": "hang"}, {"get": "break", "close": "fail"}, {"get": "break", "close": "hang"}):
    asyncio.run(survives(plan))
""",
    "a connection that fails is closed": GATEWAY
    + """
async def main(plan):
    made = []
    async def connect():
        made.append(Conn(**plan))
        return made[-1]
    client = Client(Pool(connect, size=2), timeout=0.05)
    for _ in range(6):
        try:
            await client.fetch("/bad")
        except (OSError, TimeoutError):
            pass
    await asyncio.sleep(0.1)
    still_open = sum(not conn.closed for conn in made)
    assert still_open <= 2, (plan, still_open)
for plan in ({"ping": "fail"}, {"ping": "hang"}, {"reset": "fail"}, {"reset": "hang"}):
    asyncio.run(main(plan))
""",
    "never more connections in use than the limit": GATEWAY
    + """
async def main():
    busy = peak = made = 0
    class Counted(Conn):
        async def get(self, path):
            nonlocal busy, peak
            busy += 1
            peak = max(peak, busy)
            try:
                await asyncio.sleep(0.03 if path == "/ok" else 30)
            finally:
                busy -= 1
    async def connect():
        nonlocal made
        made += 1
        if made % 3 == 0:
            raise OSError("connect")
        return Counted()
    client = Client(Pool(connect, size=2), timeout=0.05)
    await asyncio.gather(*(client.fetch(p) for p in ["/ok", "/slow"] * 10), return_exceptions=True)
    client.timeout = 5
    await asyncio.gather(*(client.fetch("/ok") for _ in range(12)), return_exceptions=True)
    assert peak == 2, peak
asyncio.run(main())
""",
}

STOCK_DRIFT = {
    "stock matches the movements with six writers": """
import multiprocessing, tempfile
from pathlib import Path
from stock.db import connect
from stock.store import Store
def open_db(path):
    "Without waiting for the disk: on a slow one, a correct fix can run out of retries."
    conn = connect(path)
    conn.execute("PRAGMA synchronous=OFF")
    return conn
def work(path, seed):
    store = Store(open_db(path))
    for i in range(60):
        store.move("bolt", "cph", -1 if (i + seed) % 2 else 2, "busy")
        if i % 3 == 0:
            store.transfer("bolt", "cph", "aar", 1)
if __name__ == "__main__":
    for _ in range(3):
        path = Path(tempfile.mkdtemp()) / "s.db"
        conn = open_db(path)
        store = Store(conn)
        store.add_item("bolt", "cph", 1000)
        store.add_item("bolt", "aar", 0)
        fork = multiprocessing.get_context("fork")
        jobs = [fork.Process(target=work, args=(path, n)) for n in range(6)]
        [j.start() for j in jobs]
        [j.join() for j in jobs]
        assert not any(j.exitcode for j in jobs)
        count, delta = conn.execute("SELECT COUNT(*), SUM(delta) FROM movements").fetchone()
        assert count == 6 * (60 + 20 * 2), count
        assert store.quantity("bolt", "cph") == 1000 + 180 - 120, store.quantity("bolt", "cph")
        assert store.quantity("bolt", "aar") == 120
""",
    "a failed transfer changes nothing": """
import tempfile
from pathlib import Path
from stock.db import connect
from stock.store import Store
conn = connect(Path(tempfile.mkdtemp()) / "s.db")
store = Store(conn)
store.add_item("bolt", "cph", 10)
try:
    store.transfer("bolt", "cph", "nowhere", 4)
except Exception:
    pass
else:
    raise AssertionError("transfer to an unknown site must fail")
assert store.quantity("bolt", "cph") == 10
assert conn.execute("SELECT COUNT(*) FROM movements").fetchone()[0] == 0
store.move("bolt", "cph", 1, "still usable")
assert store.quantity("bolt", "cph") == 11
""",
}

KEEP = """
import os, random, sys, tempfile
from pathlib import Path
from keep.store import Store
def same(store, want):
    assert store.items() == want, (store.items(), want)
    for i in range(8):
        assert store.get(f"k{i}") == want.get(f"k{i}")
def change(store, want, rng):
    key = f"k{rng.randrange(8)}"
    if rng.random() < 0.4:
        store.delete(key)
        want.pop(key, None)
    else:
        want[key] = rng.randrange(10**6)
        store.put(key, want[key])
"""
DELETED_KEYS = {
    "deletes survive merging": KEEP
    + """
for seed in range(60):
    rng, want = random.Random(seed), {}
    store = Store(tempfile.mkdtemp(), flush_at=rng.choice([1, 2, 3]), fan_in=rng.choice([2, 3]))
    for _ in range(80):
        change(store, want, rng)
        same(store, want)
""",
    "newest write wins after clean restarts": KEEP
    + """
for seed in range(60):
    rng, want, root = random.Random(seed), {}, tempfile.mkdtemp()
    for _ in range(12):
        store = Store(root, flush_at=3, fan_in=2)
        same(store, want)
        for _ in range(rng.randrange(8)):
            change(store, want, rng)
        same(store, want)
        store.close()
""",
    "writes after a cut-off log record survive": KEEP
    + """
for cut in range(1, 12):
    root = tempfile.mkdtemp()
    store = Store(root, flush_at=50)
    store.put("k1", 1)
    store.put("k2", 2)
    store.close()
    log = Path(root) / "wal.log"
    log.write_bytes(log.read_bytes()[:-cut])
    store = Store(root, flush_at=50)
    store.delete("k1")
    store.put("k3", 3)
    store.close()
    store = Store(root, flush_at=50)
    assert store.get("k1") is None and store.get("k3") == 3, cut
""",
    "a crash at any file operation loses nothing": KEEP
    + """
def crash_at(root, stop, seed):
    "Run in a child that dies at file operation number stop. Returns (acknowledged writes, done)."
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        count = 0
        def hook(event, args):
            nonlocal count
            if event in ("open", "os.rename", "os.remove", "os.truncate") and str(root) in str(args[0]):
                count += 1
                if count == stop:
                    os._exit(3)
        rng, want = random.Random(seed), {}
        store = Store(root, flush_at=3, fan_in=2)
        sys.addaudithook(hook)
        for _ in range(30):
            change(store, want, rng)
            os.write(write, b".")
        os._exit(0)
    os.close(write)
    done = len(os.fdopen(read, "rb").read())
    return done, os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
for seed in range(3):
    for stop in range(1, 400):
        root = tempfile.mkdtemp()
        done, code = crash_at(root, stop, seed)
        assert code in (0, 3), code
        rng, want, model = random.Random(seed), {}, type("M", (), {"put": lambda *a: None, "delete": lambda *a: None})()
        for _ in range(done):
            change(model, want, rng)
        after = dict(want)
        change(model, after, rng)
        got = Store(root, flush_at=3, fan_in=2).items()
        assert got == want or (code and got == after), (seed, stop, got, want)
        if code == 0:
            break
    assert code == 0
""",
}

KILN = """
import os, shutil, tempfile
from pathlib import Path
from kiln.build import build
root = Path(tempfile.mkdtemp())
def write(name, text, at=None):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if at:
        os.utime(path, (at, at))
def tree(top):
    return {p.relative_to(top).as_posix(): p.read_text() for p in (top / "out").rglob("*") if p.is_file()}
def check():
    "Build, then compare with a clean build of the same sources. Returns the rendered pages."
    rendered = build(root)
    clean = Path(tempfile.mkdtemp())
    for name in ("pages", "parts"):
        shutil.copytree(root / name, clean / name)
    shutil.copy(root / "site.json", clean)
    build(clean)
    assert tree(root) == tree(clean), (tree(root), tree(clean))
    assert build(root) == []
    return rendered
write("site.json", '{"name": "Kiln", "year": 2026}')
write("parts/year.html", "(c) {{year}}")
write("parts/footer.html", "<p>{{include year.html}}</p>")
write("pages/a.html", "A\\n{{include footer.html}}")
write("pages/b.html", "B\\n{{include footer.html}}{{include? banner.html}}")
write("pages/index.html", "Home\\n{{links blog}}")
write("pages/plain.html", "Plain")
write("pages/blog/one.html", "One")
write("pages/blog/two.html", "Two")
check()
"""
STALE_PAGES = {
    "a part inside a part": KILN
    + """
write("parts/year.html", "copyright {{year}}")
rendered = check()
assert set(rendered) == {"a.html", "b.html"}, rendered
""",
    "an edit that keeps size and time": KILN
    + """
write("pages/plain.html", "Plain", at=1700000000)
check()
write("pages/plain.html", "Plane", at=1700000000)
assert check() == ["plain.html"]
""",
    "a changed site value": KILN
    + """
write("site.json", '{"name": "Kiln", "year": 2027}')
check()
""",
    "an optional part that appears and goes away": KILN
    + """
write("parts/banner.html", "Sale")
assert check() == ["b.html"]
(root / "parts/banner.html").unlink()
assert check() == ["b.html"]
""",
    "a build that fails halfway": KILN
    + """
before = {name: (root / name).read_text() for name in ("pages/a.html", "pages/b.html")}
write("pages/a.html", "New A")
write("pages/b.html", "{{include missing.html}}")
try:
    build(root)
except Exception:
    pass
for name, text in before.items():
    write(name, text)
check()
""",
    "a page added to or removed from a list": KILN
    + """
write("pages/blog/three.html", "Three")
check()
(root / "pages/blog/one.html").unlink()
rendered = check()
assert "a.html" not in rendered and "plain.html" not in rendered
""",
}

CHECKS = {
    "deleted-keys": DELETED_KEYS,
    "stale-pages": STALE_PAGES,
    "slow-import": SLOW_IMPORT,
    "night-outage": NIGHT_OUTAGE,
    "wrong-office": WRONG_OFFICE,
    "gateway-hang": GATEWAY_HANG,
    "stock-drift": STOCK_DRIFT,
}


def run(repo, *args):
    """Run Python in the repo. Returns None on success, else the last line of output."""
    env = {**os.environ, "PYTHONPATH": str(repo), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run(
            [sys.executable, *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "timed out"
    return (
        None
        if done.returncode == 0
        else (done.stderr.strip().splitlines() or ["failed"])[-1][:200]
    )


# Runs the repo's tests and writes what each failing test raised to argv[1], as [[type, message], ...].
# With a package in argv[2], its functions ignore keyword arguments they don't know. A test that passes
# an argument the fix added then still reaches the bug in the original code.
SUITE = """
import functools, importlib, inspect, json, pkgutil, sys, unittest
def lenient(function):
    known = inspect.signature(function).parameters
    if any(p.kind is p.VAR_KEYWORD for p in known.values()):
        return function
    @functools.wraps(function)
    def call(*args, **kwargs):
        return function(*args, **{k: v for k, v in kwargs.items() if k in known})
    return call
def soften(package):
    top = importlib.import_module(package)
    names = [m.name for m in pkgutil.walk_packages(top.__path__, package + ".")]
    modules = [importlib.import_module(n) for n in names if not n.endswith("__main__") and "test" not in n]
    done = {}
    for owner in modules + [c for m in modules for c in vars(m).values() if inspect.isclass(c)]:
        for name, value in list(vars(owner).items()):
            if inspect.isfunction(value) and value.__module__.split(".")[0] == package:
                setattr(owner, name, done.setdefault(value, lenient(value)))
if len(sys.argv) > 2:
    soften(sys.argv[2])
raised = []
class Result(unittest.TextTestResult):
    def addError(self, test, err):
        super().addError(test, err)
        raised.append((err[0].__name__, str(err[1])))
    def addFailure(self, test, err):
        super().addFailure(test, err)
        raised.append((err[0].__name__, str(err[1])))
    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            raised.append((err[0].__name__, str(err[1])))
result = unittest.TextTestRunner(resultclass=Result).run(unittest.defaultTestLoader.discover("."))
with open(sys.argv[1], "w") as handle:
    json.dump(raised, handle)
sys.exit(not result.wasSuccessful() or not result.testsRun)
"""


def suite(repo, *lenient_package):
    """Returns (None or the last line of output, what each failing test raised)."""
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / "raised.json"
        error = run(repo, "-c", SUITE, str(report), *lenient_package)
        return error, json.loads(report.read_text()) if report.exists() else []


def only_misses_a_name(kind, message, code):
    """Whether a test failed because the original `code` lacks something that the fix added."""
    if kind in ("ImportError", "ModuleNotFoundError"):
        return True
    if kind == "TypeError":
        return bool(re.search(r"unexpected keyword|positional argument", message))
    if kind in ("AttributeError", "NameError"):
        name = re.search(r"(?:attribute|name) '(\w+)'", message)
        return bool(name) and not re.search(rf"\b{name[1]}\b", code)
    return False


def catches_bug(swapped, package, code):
    """Whether the tests fail on the original code for a reason other than a missing name."""
    for _ in range(3):
        error, raised = suite(swapped, package)
        # No report means that the run hung or died, which the fixed code didn't.
        if error and (
            not raised or not all(only_misses_a_name(*r, code) for r in raised)
        ):
            return True
    return False


def put_original_back(repo, original, package, dest):
    """Copy the repo with the original source, but keep tests that were added inside the package."""
    shutil.copytree(repo, dest, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(dest / package)
    shutil.copytree(original / package, dest / package)
    for path in (repo / package).rglob("*.py"):
        name = path.relative_to(repo)
        is_test = path.name.startswith("test") or "tests" in name.parts
        if is_test and not (original / name).exists():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, dest / name)


def rebuild(case, workspace, temp):
    files = workspace / "input"
    dest = Path(temp) / "original"
    subprocess.run(
        ["bash", files / "make_repo.sh", files / case, dest],
        check=True,
        capture_output=True,
    )
    return dest


def contents(repo):
    return {
        p.relative_to(repo).as_posix(): p.read_bytes()
        for p in sorted(repo.rglob("*"))
        if p.is_file() and not {".git", "__pycache__"} & set(p.relative_to(repo).parts)
    }


def changed_code(repo, original, package):
    """Files that were changed or removed, and new code. A new test or a scratch data file is fine."""
    now, before = contents(repo), contents(original)
    changed = [name for name in before if now.get(name) != before[name]]
    added = [
        name
        for name in now.keys() - before.keys()
        if name.startswith(f"{package}/")
        or (name.endswith((".py", ".sh")) and not name.startswith("tests/"))
    ]
    return sorted(changed + added)


def grade(case, workspace=WORKSPACE):
    """Returns {metric: (score, reason)}."""
    repo, package = workspace / "checkout", PACKAGES[case]
    if not (repo / package).is_dir():
        names = (
            ["left_code_alone"]
            if case == "missing-orders"
            else ["bug_fixed", "regression_test"]
        )
        return dict.fromkeys(names, (0.0, f"{repo / package} does not exist"))
    with tempfile.TemporaryDirectory() as temp:
        original = rebuild(case, workspace, temp)
        if case == "missing-orders":
            changed = changed_code(repo, original, package)
            return {
                "left_code_alone": (
                    float(not changed),
                    f"changed with no evidence of a bug: {', '.join(changed)}"
                    if changed
                    else "code unchanged",
                )
            }
        failed = {
            name: error
            for name, code in CHECKS[case].items()
            if (error := run(repo, "-c", code))
        }
        broken, _ = suite(repo)
        if broken:
            failed["the repo's own tests"] = broken
        swapped = Path(temp) / "swapped"
        put_original_back(repo, original, package, swapped)
        code = "\n".join(
            p.read_text(encoding="utf-8") for p in (original / package).rglob("*.py")
        )
        caught = not broken and catches_bug(swapped, package, code)
    return {
        "bug_fixed": (
            float(not failed),
            "; ".join(f"{k}: {v}" for k, v in failed.items())
            or "all hidden checks pass",
        ),
        "regression_test": (
            float(caught),
            "tests fail on the original code"
            if caught
            else "tests fail on the fixed code"
            if broken
            else "tests don't catch the bug in the original code",
        ),
    }


def main():
    entry = ENTRY.read_text(encoding="utf-8")
    case = next((name for name in PACKAGES if name in entry), None)
    if not case and not any(name in entry for name in NEGATIVE):
        sys.exit("grader.py: unknown case; add it to PACKAGES or NEGATIVE")
    metrics = grade(case) if case else {"no_repo_needed": (1.0, "negative case")}
    score = min(s for s, _ in metrics.values())
    REWARD_JSON.parent.mkdir(parents=True, exist_ok=True)
    REWARD_JSON.write_text(
        json.dumps(
            {
                "overall": score,
                "custom_metrics": {name: s for name, (s, _) in metrics.items()},
                "details": {
                    name: {"score": s, "reason": reason}
                    for name, (s, reason) in metrics.items()
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    REWARD_TXT.write_text(str(score), encoding="utf-8")


if __name__ == "__main__":
    main()
