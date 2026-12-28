#!/usr/bin/env python3
"""Drive ./sync.sh in a scratch copy of this repo and check what lands on disk.

Exit 0: every observation matched. 1: broken. 2: blocked, not tested.
"""

import hashlib
import json
import os
import pwd
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HELPER = Path(__file__).resolve()
SKILL = ".agents/skills/verify-dot-agents"
ALIAS = ".claude/skills/verify-dot-agents"
ROOT = HELPER.parents[min(3, len(HELPER.parents) - 1)]
DIRS = [".githooks", "agents", "commands", "instructions", "scripts", "skills", "workflows"]
INPUTS = ["sync.sh", *DIRS, SKILL, ALIAS]
SKIP = {".git", "__pycache__", ".env", ".env.local", "test_accounts.json", "release-test.config.json"}
TIMEOUT = 120
PROBE = {"command": "false", "args": ["local"]}
FIXTURE = "zz-verify-probe"
IDS = ["preview", "install", "repeat", "add", "prune", "preflight"]
SKILL_DIRS = ["home/.agents/skills", "claude/skills", "codex/skills", "pi/skills", "home/.config/opencode/skills"]
USER_JSON = ["claude/.claude.json", "claude/settings.json", "pi/mcp.json", "home/.config/opencode/opencode.json"]
LOGICAL = {
    "repo": "$REPO", "home": "$HOME", "claude": "$CLAUDE_CONFIG_DIR", "codex": "$CODEX_HOME",
    "pi": "$PI_CODING_AGENT_DIR", "blocklist": "$DOT_AGENTS_BLOCKLIST",
}
KINDS = [
    ("heading", r"\[(antigravity|claude|codex|pi|opencode)\]$"),
    ("done", r"Done\.$"),
    ("planned link", r"  \[dry-run\] link "),
    ("planned write", r"  \[dry-run\] write "),
    ("link", r"  link "),
    ("write", r"  write "),
    ("unlink stale", r"  unlink stale "),
    ("backed up", r"Backed up \d+ "),
    ("warning", r"\s*WARNING: "),
    ("invalid JSON", r"error: .*: invalid JSON: "),
]
LIMITATIONS = [
    "No harness client was run: a link or config file does not prove that a client loads it.",
    "No hook, MCP server, command or skill was executed.",
    "Snapshots show lasting changes, not a write that was undone between two of them.",
    "A temporary HOME is not a sandbox.",
]

STEPS = []
UNFINISHED = set()
SOURCE = {}


class Blocked(Exception):
    """Unsafe or unmet setup. The message goes to the evidence: no personal paths."""


class Broken(Exception):
    """A child timed out outside a scenario."""


class Stop(Exception):
    """An unexpected exit or timeout ends the scenario."""


def child_env(base):
    system = ["/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin"]
    return {
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), *system]),
        "HOME": str(base / "home"),
        "TMPDIR": str(base / "tmp"),
        "CLAUDE_CONFIG_DIR": str(base / "claude"),
        "CODEX_HOME": str(base / "codex"),
        "PI_CODING_AGENT_DIR": str(base / "pi"),
        "DOT_AGENTS_BLOCKLIST": str(base / "blocklist"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C",
    }


def run(argv, env, cwd):
    """Return (exit code, stdout, stderr); the exit code is None on timeout."""
    try:
        proc = subprocess.Popen(
            argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True,
        )
    except OSError as e:
        raise Blocked(f"cannot start {Path(argv[0]).name}: {type(e).__name__}") from None
    code, out, err = None, "", ""
    try:
        out, err = proc.communicate(timeout=TIMEOUT)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        pass
    finally:
        # Its own session: Ctrl-C and timeouts would leave grandchildren running.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
    return code, out, err


def git(env, repo, *args, ok=(0,)):
    code, out, _ = run(["git", "-c", "core.fsmonitor=false", *args], env, repo)
    if code is None:
        raise Broken(f"git {args[0]} timed out")
    if code not in ok:
        raise Blocked(f"git {args[0]} failed with exit {code}")
    return out


def walk(path):
    """The path and everything under it, parents first, never following links."""
    yield path
    if path.is_dir() and not path.is_symlink():
        for child in sorted(path.iterdir()):
            yield from walk(child)


def inventory(base):
    """Type, mode, inode, mtime and content of each entry, without TMPDIR."""
    seen = {}
    for path in walk(base):
        rel = path.relative_to(base)
        if rel.parts[:1] == ("tmp",):
            continue
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            kind, data = "link", os.readlink(path)
        elif stat.S_ISDIR(st.st_mode):
            kind, data = "dir", None
        else:
            kind, data = "file", hashlib.sha256(path.read_bytes()).hexdigest()
        seen[rel.as_posix()] = (kind, st.st_mode, st.st_ino, st.st_mtime_ns, data)
    return seen


def logical(rel):
    head, sep, tail = str(rel).partition("/")
    # A backup of a path outside HOME mirrors it in full below _abs: keep that out of the evidence.
    return re.sub(r"/_abs/.*", "/_abs/...", LOGICAL.get(head, head) + sep + tail)


def diff(before, after):
    """(added, removed, changed); a parent's new mtime from an add or removal is no change."""
    added, removed = after.keys() - before.keys(), before.keys() - after.keys()
    parents = {os.path.dirname(k) for k in added | removed}
    changed = [
        k for k in before.keys() & after.keys()
        if before[k] != after[k]
        and not (k in parents and before[k][:3] + before[k][4:] == after[k][:3] + after[k][4:])
    ]
    return tuple(sorted(map(logical, keys)) for keys in (added, removed, changed))


def link(path):
    return os.readlink(path) if os.path.islink(path) else None


def text(path):
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def load(path, *keys):
    try:
        value = json.loads(text(path))
    except ValueError:
        return None
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def record(feature, **fields):
    STEPS.append({"feature": feature, "source": SOURCE, **fields, "observations": []})
    return STEPS[-1]


def check(rec, what, expected, actual):
    """Values go to the evidence: pass only booleans, counts and logical paths."""
    rec["observations"].append({"check": what, "expected": expected, "actual": actual, "ok": expected == actual})


def failed(rec):
    return [o["check"] for o in rec["observations"] if not o["ok"]]


def verdict(ident):
    records = [r for r in STEPS if r["feature"] == ident]
    if any(failed(r) for r in records):
        return "broken"
    return "works" if records and ident not in UNFINISHED else "not tested"


# Source


def source_files(env):
    if (ROOT / ".git").exists():
        names = git(env, ROOT, "ls-files", "-z", "--", *INPUTS).split("\0")
    else:
        names = [p.relative_to(ROOT).as_posix() for d in INPUTS for p in walk(ROOT / d)
                 if p.is_symlink() or not p.is_dir()]
    return [n for n in names if n and not SKIP & set(n.split("/"))]


def content_hash(root, files):
    digest = hashlib.sha256()
    for rel in sorted(files):
        path = root / rel
        if path.is_symlink():
            item = [rel, "link", os.readlink(path)]
        elif path.is_file():
            item = [rel, bool(path.stat().st_mode & 0o100), hashlib.sha256(path.read_bytes()).hexdigest()]
        else:
            item = [rel, "not a file"]
        digest.update(json.dumps(item).encode() + b"\n")
    return digest.hexdigest()


def git_wiring(env):
    """core.hooksPath and the blocklist mirror of the checkout under test, which must not move."""
    if not (ROOT / ".git").exists():
        return None, None
    hooks = git(env, ROOT, "config", "--get-all", "core.hooksPath", ok=(0, 1))
    common = git(env, ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    mirror = Path(common) / "info" / "blocked-patterns"
    return hooks, hashlib.sha256(mirror.read_bytes()).hexdigest() if mirror.is_file() else None


def identify(env):
    commit = "unknown (export)"
    if (ROOT / ".git").exists():
        dirty = git(env, ROOT, "status", "--porcelain", "--untracked-files=all", "--", *INPUTS)
        if dirty:
            paths = ", ".join(line[3:] for line in dirty.splitlines()[:10])
            raise Blocked(f"uncommitted or untracked changes, commit or export them first: {paths}")
        commit = git(env, ROOT, "rev-parse", "HEAD").strip()
    files = source_files(env)
    for rel in files:
        path = ROOT / rel
        if path.is_symlink():
            target = os.readlink(path)
            inside = os.path.normpath(os.path.join(os.path.dirname(rel), target))
            if os.path.isabs(target) or inside.split(os.sep)[0] == ".." or not path.resolve().is_relative_to(ROOT):
                raise Blocked(f"link leaves the source: {rel}")
        elif not path.is_file():
            raise Blocked(f"not a regular file: {rel}")
    SOURCE.update(commit=commit, content_sha256=content_hash(ROOT, files))
    return files


# Scratch state


def prepare(base, files, canaries):
    for name in ("repo", "home", "tmp"):
        (base / name).mkdir(parents=True)
    repo = base / "repo"
    for rel in files:
        src, dst = ROOT / rel, repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_symlink():
            dst.symlink_to(os.readlink(src))
        else:
            dst.write_bytes(src.read_bytes())
            dst.chmod(0o755 if src.stat().st_mode & 0o100 else 0o644)
    (repo / "mcp.json").write_text(json.dumps({"mcpServers": {"probe": PROBE}}) + "\n")
    (base / "blocklist").write_text(canaries["blocklist"] + "\n")
    git(child_env(base), repo, "init", "-q", "--template=")


def seed(base, canaries):
    for d in SKILL_DIRS:
        (base / d).mkdir(parents=True)
        (base / d / "user-notes.txt").write_text(canaries["file"])
        (base / d / "user-dangling").symlink_to(base / "outside" / "missing")
    for rel in USER_JSON:
        (base / rel).write_text(json.dumps({"userKey": canaries["key"]}))


def lost_seeds(base, canaries):
    lost = [f"{d}/user-notes.txt" for d in SKILL_DIRS if text(base / d / "user-notes.txt") != canaries["file"]]
    target = str(base / "outside" / "missing")
    lost += [f"{d}/user-dangling" for d in SKILL_DIRS if link(base / d / "user-dangling") != target]
    lost += [f"{rel} userKey" for rel in USER_JSON if load(base / rel, "userKey") != canaries["key"]]
    return [logical(x) for x in lost]


def doctor(base, files):
    env, repo = child_env(base), base / "repo"
    rec = record("doctor", command="./sync.sh --help")
    paths = [repo] + [Path(env[k]) for k in ("HOME", "TMPDIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME",
                                             "PI_CODING_AGENT_DIR", "DOT_AGENTS_BLOCKLIST")]
    check(rec, "isolated paths are real paths under this run", True,
          all(os.path.realpath(p) == str(p) and p.is_relative_to(base) for p in paths))
    common = git(env, repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    check(rec, "git common dir is the scratch repo's own", True, common == str(repo / ".git"))
    code, _, _ = run(["python3", "-c", "import sys; sys.exit(sys.version_info < (3, 11))"], env, repo)
    check(rec, "child python3 is 3.11 or newer", 0, code)
    check(rec, "copy matches the source hash", True, content_hash(repo, files) == SOURCE["content_sha256"])
    before = inventory(base)
    rec["exit"], _, _ = run(["./sync.sh", "--help"], env, repo)
    check(rec, "./sync.sh --help exit code", 0, rec["exit"])
    check(rec, "entries changed by --help", False, before != inventory(base))
    if code is None or rec["exit"] is None:
        raise Broken("doctor timed out")
    if failed(rec):
        raise Blocked("doctor failed: " + "; ".join(failed(rec)))


# Driving


def step(base, ident, args, want=0):
    code, out, err = run(["./sync.sh", *args], child_env(base), base / "repo")
    lines = dict.fromkeys([k for k, _ in KINDS] + ["unrecognised"], 0)
    for line in (out + err).splitlines():
        if line.strip():
            lines[next((k for k, pattern in KINDS if re.match(pattern, line)), "unrecognised")] += 1
    rec = record(ident, command=" ".join(["./sync.sh", *args]), exit=code,
                 lines={k: n for k, n in lines.items() if n or k == "unrecognised"})
    check(rec, "exit code", want, "timeout" if code is None else code)
    if code != want:
        raise Stop
    return rec, out, err


def planned_or_done(out, prefix):
    return {line.removeprefix(prefix) for line in out.splitlines()
            if line.startswith((prefix + "link ", prefix + "write "))}


def check_install(base, rec):
    repo, env = base / "repo", child_env(base)
    skills = [p.name for p in sorted((repo / "skills").iterdir()) if (p / "SKILL.md").is_file()]
    check(rec, "copied source has skills", True, bool(skills))
    check(rec, "skill links with a missing or wrong target", [],
          [logical(f"{d}/{n}") for d in SKILL_DIRS for n in skills
           if link(base / d / n) != str(repo / "skills" / n)])
    manifest = text(repo / "skills/full-review/SKILL.md")
    check(rec, "full-review manifest readable through all five links", 5,
          sum(bool(manifest) and text(base / d / "full-review/SKILL.md") == manifest for d in SKILL_DIRS))
    for dst, src in {
        "claude/commands/ship-spec.md": "commands/ship-spec.md",
        "claude/agents/implementer.md": "agents/implementer.md",
        "claude/workflows/full-review-fanout.js": "workflows/full-review-fanout.js",
        "claude/REVIEW.md": "instructions/REVIEW.md",
        "codex/AGENTS.md": "instructions/AGENTS.md",
        "pi/AGENTS.md": "instructions/AGENTS.md",
        "pi/prompts": "commands",
        "home/.config/opencode/AGENTS.md": "instructions/AGENTS.md",
        "home/.config/opencode/commands/ship-spec.md": "commands/ship-spec.md",
    }.items():
        check(rec, f"{logical(dst)} links to $REPO/{src}", True,
              link(base / dst) == str(repo / src) and (base / dst).exists())

    plugin = base / "home/.gemini/config/plugins/dot-agents"
    rule = text(plugin / "rules/AGENTS.md")
    bash_hooks = [h for e in load(base / "claude/settings.json", "hooks", "PreToolUse") or []
                  if e.get("matcher") == "Bash" for h in e.get("hooks", [])]
    for what, ok in {
        "Antigravity plugin name is dot-agents": load(plugin / "plugin.json", "name") == "dot-agents",
        "Antigravity MCP config has the probe": load(plugin / "mcp_config.json", "mcpServers") == {"probe": PROBE},
        "Antigravity always-on rule points to the copied REVIEW.md":
            "trigger: always_on" in rule and str(repo / "instructions/REVIEW.md") in rule,
        "Antigravity generated ship-spec skill has its name":
            "\nname: ship-spec\n" in text(plugin / "skills/ship-spec/SKILL.md"),
        "Claude .claude.json has the probe": load(base / "claude/.claude.json", "mcpServers", "probe") == PROBE,
        "Claude settings run the identity hook on Bash":
            any("git_identity_hook.py" in h.get("command", "") for h in bash_hooks),
        "Codex full-review policy readable through the installed skill":
            "allow_implicit_invocation: false" in text(base / "codex/skills/full-review/agents/openai.yaml"),
        "Pi mcp.json has the probe": load(base / "pi/mcp.json", "mcpServers", "probe") == PROBE,
        "OpenCode opencode.json has the probe as a local command array":
            load(base / "home/.config/opencode/opencode.json", "mcp", "servers", "probe")
            == {"type": "local", "command": ["false", "local"]},
    }.items():
        check(rec, what, True, ok)

    check(rec, "default paths used despite the overrides", [],
          [logical(p) for p in ("home/.claude", "home/.claude.json", "home/.codex", "home/.pi")
           if os.path.lexists(base / p)])
    check(rec, "destination entries named verify-dot-agents", [],
          [logical(p.relative_to(base).as_posix())
           for d in ("home", "claude", "codex", "pi") for p in walk(base / d)
           if p.name in ("verify-dot-agents", "verify-dot-agents.md")])
    hooks = git(env, repo, "config", "--local", "--get", "core.hooksPath", ok=(0, 1)).strip()
    check(rec, "scratch core.hooksPath is .githooks", True, hooks == ".githooks")
    mirror = repo / ".git/info/blocked-patterns"
    check(rec, "blocklist mirrored with mode 0600", True,
          text(mirror) == text(base / "blocklist") and stat.S_IMODE(mirror.stat().st_mode) == 0o600)


def positive(base, canaries):
    repo = base / "repo"

    def kept(rec):
        check(rec, "seeded user files, links and keys lost", [], lost_seeds(base, canaries))

    before = inventory(base)
    preview, out, _ = step(base, "preview", ["--dry-run"])
    UNFINISHED.add("preview")
    check(preview, "entries changed", ([], [], []), diff(before, inventory(base)))
    planned = planned_or_done(out, "  [dry-run] ")
    check(preview, "planned link and write lines", True, bool(planned))
    kept(preview)

    rec, out, _ = step(base, "install", [])
    check(preview, "lines planned or installed but not both", 0, len(planned ^ planned_or_done(out, "  ")))
    UNFINISHED.discard("preview")
    check_install(base, rec)
    kept(rec)

    before = inventory(base)
    rec, out, _ = step(base, "repeat", [])
    check(rec, "entries changed", ([], [], []), diff(before, inventory(base)))
    check(rec, "output lines other than headings and Done.", 0,
          sum(not re.match(KINDS[0][1] + "|" + KINDS[1][1], x) for x in out.splitlines() if x.strip()))
    kept(rec)

    fixture = repo / "skills" / FIXTURE
    links = [f"{d}/{FIXTURE}" for d in SKILL_DIRS]
    names = sorted(map(logical, links))
    fixture.mkdir()
    (fixture / "SKILL.md").write_text(f"---\nname: {FIXTURE}\ndescription: probe\n---\n")
    absent = sum(not os.path.lexists(base / x) for x in links)
    before = inventory(base)
    rec, _, _ = step(base, "add", [])
    check(rec, "links absent before the sync", 5, absent)
    check(rec, "entries added, removed, changed", (names, [], []), diff(before, inventory(base)))
    check(rec, "links with the exact target and a readable SKILL.md", 5,
          sum(link(base / x) == str(fixture) and FIXTURE in text(base / x / "SKILL.md") for x in links))
    kept(rec)

    (base / "aside").mkdir()
    fixture.rename(base / "aside" / FIXTURE)
    dangling = sum(os.path.islink(base / x) and not os.path.exists(base / x) for x in links)
    before = inventory(base)
    rec, _, _ = step(base, "prune", [])
    check(rec, "broken links present before the sync", 5, dangling)
    check(rec, "links left, by lstat", [], [logical(x) for x in links if os.path.lexists(base / x)])
    check(rec, "entries added, removed, changed", ([], names, []), diff(before, inventory(base)))
    check(rec, "unlink stale lines", 5, rec["lines"].get("unlink stale", 0))
    kept(rec)


def negative(base, _canaries):
    config = base / "home/.config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text("{")
    before = inventory(base)
    rec, out, err = step(base, "preflight", [], want=1)
    check(rec, "stderr names opencode.json as invalid JSON", True,
          any(x.startswith(f"error: {config}: invalid JSON: ") for x in err.splitlines()))
    check(rec, "harness headings on stdout", 0, rec["lines"].get("heading", 0))
    check(rec, "entries changed", ([], [], []), diff(before, inventory(base)))


def scenario(drive, idents, base, canaries):
    try:
        drive(base, canaries)
    except Stop:
        pass
    except Exception as e:  # the candidate can leave anything behind; report the type only
        done = [r["feature"] for r in STEPS if r["feature"] in idents]
        check(record(done[-1] if done else idents[0]), "helper could not read the result", "no error", type(e).__name__)


def verify(state, canaries):
    env = child_env(state / "source")
    (state / "source" / "home").mkdir(parents=True)
    files = identify(env)
    wiring = git_wiring(env)
    bases = [state / "positive", state / "negative"]
    for base in bases:
        prepare(base, files, canaries)
    seed(bases[0], canaries)
    for base in bases:
        doctor(base, files)
    scenario(positive, IDS[:-1], bases[0], canaries)
    scenario(negative, IDS[-1:], bases[1], canaries)
    rec = record("source")
    check(rec, "source inputs unchanged", True, content_hash(ROOT, source_files(env)) == SOURCE["content_sha256"])
    after = git_wiring(env)
    check(rec, "checkout core.hooksPath unchanged", True, after[0] == wiring[0])
    check(rec, "checkout blocklist mirror unchanged", True, after[1] == wiring[1])


def cleanup(state, made):
    """Remove this run's state entry by entry; return what is left."""
    left = []
    try:
        st = state.lstat()
        if (st.st_dev, st.st_ino) != made or not stat.S_ISDIR(st.st_mode):
            return [state]
        for path in reversed(list(walk(state))):
            try:
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
                else:
                    path.unlink()
            except OSError:
                left.append(path)
    except OSError:
        left.append(state)
    return left


def leaked(data, run_dir, canaries):
    """Which secrets and personal paths appear in the evidence."""
    paths = {"run directory": str(run_dir), "source root": str(ROOT), "HOME": os.environ.get("HOME", "")}
    try:
        paths["account home"] = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        pass
    # A whole path component: in the runner the source is /w, which is also the start of /workflows.
    return [f"canary ({k})" for k, v in canaries.items() if v in data] + [
        k for k, v in paths.items() if len(v) > 1 and re.search(re.escape(v) + r"(?![\w-])", data)
    ]


def complete_source():
    return (
        HELPER == ROOT / SKILL / "verify.py"
        and (ROOT / "sync.sh").is_file() and not (ROOT / "sync.sh").is_symlink()
        and all((ROOT / d).is_dir() and not (ROOT / d).is_symlink() for d in DIRS)
        and (ROOT / ALIAS).is_symlink() and (ROOT / ALIAS).resolve() == ROOT / SKILL
    )


def main():
    for name in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, signal.default_int_handler)  # raise KeyboardInterrupt, so cleanup runs
    canaries = {k: f"canary-{secrets.token_hex(16)}" for k in ("file", "key", "blocklist")}
    run_dir, made, blocked, broken = None, None, None, False
    try:
        if not complete_source():
            raise Blocked(f"run {SKILL}/verify.py from a complete dot-agents source with its .claude alias")
        if Path(tempfile.gettempdir()).resolve().is_relative_to(ROOT):
            raise Blocked("TMPDIR is inside the source")
        run_dir = Path(tempfile.mkdtemp(prefix="verify-dot-agents-")).resolve()
        (run_dir / "evidence").mkdir()
        print(f"evidence: {run_dir / 'evidence'}", flush=True)
        (run_dir / "state").mkdir()
        st = (run_dir / "state").lstat()
        made = (st.st_dev, st.st_ino)
        verify(run_dir / "state", canaries)
    except Blocked as e:
        blocked = str(e)
    except Broken as e:
        blocked, broken = str(e), True
    except KeyboardInterrupt:
        blocked = "interrupted"
    except Exception as e:  # exception text can hold paths
        blocked = f"helper error: {type(e).__name__}"
    finally:
        for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(name, signal.SIG_IGN)
        left = cleanup(run_dir / "state", made) if made else []

    broken = broken or any(failed(r) for r in STEPS if r["feature"] != "doctor")
    verdicts = {i: verdict(i) for i in IDS}
    code = 1 if broken else 2 if blocked or set(verdicts.values()) != {"works"} else 0
    overall = ["works", "broken", "blocked, not tested"][code]
    if run_dir:
        report = {
            "verdict": overall, "exit": code, "blocked": blocked, "source": SOURCE, "features": verdicts,
            "steps": STEPS, "leftovers": [p.relative_to(run_dir).as_posix() for p in left],
            "limitations": LIMITATIONS,
        }
        data = json.dumps(report, indent=2, ensure_ascii=False)
        leaks = leaked(data, run_dir, canaries)
        if leaks:
            code, overall = 1, "broken"
            data = json.dumps({"verdict": overall, "exit": code, "withheld, evidence held": leaks}, indent=2)
            print(f"FAIL evidence held: {', '.join(leaks)}")
        (run_dir / "evidence" / "report.json").write_text(data + "\n")

    if blocked:
        print(f"BLOCKED: {blocked}")
    for ident, result in verdicts.items():
        print(f"{ident:10} {result}")
    for rec in STEPS:
        for what in failed(rec):
            print(f"FAIL {rec['feature']}: {what}")
    for path in left:
        print(f"LEFTOVER {path}")
    print(f"verdict: {overall}")
    return code


if __name__ == "__main__":
    sys.exit(main())
