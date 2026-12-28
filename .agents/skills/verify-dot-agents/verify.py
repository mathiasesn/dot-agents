#!/usr/bin/env python3
"""Drive ./sync.sh in a scratch copy of this repo and check what lands on disk.

Exit 0: every observation matched. 1: broken. 2: blocked, not tested.
"""

import contextlib
import hashlib
import json
import os
import pwd
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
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
USER_SERVERS = {"user-server": {"command": "true"}}
USER_JSON = {  # your own entries, in the same sections sync.py merges into
    "claude/.claude.json": {"mcpServers": USER_SERVERS},
    "claude/settings.json": {
        "hooks": {event: [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]
                  for event in ("SessionStart", "PreToolUse", "UserPromptSubmit", "Stop")}},
    "pi/mcp.json": {"mcpServers": USER_SERVERS},
    "home/.config/opencode/opencode.json": {
        "mcp": {"servers": {"user-server": {"type": "local", "command": ["true"]}}}},
    "home/.gemini/config/skills.json": {"entries": [{"path": "/nonexistent/user-skills"}]},
}
CLAUDE_INSTRUCTIONS = ["AGENTS.md", "CLAUDE.md", "REVIEW.md", "RTK.md"]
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
DONE = set()  # feature IDs whose last check ran
SOURCE = {}
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
INTERRUPT = {"held": False, "seen": False}  # held: a child runs, so run() raises once it is gone


class Blocked(Exception):
    """Unsafe or unmet setup. The message goes to the evidence: no personal paths."""


class Broken(Exception):
    """Outside a scenario, the code under test failed or a child timed out."""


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
    code, out, err = None, "", ""
    INTERRUPT["held"] = True
    try:
        try:
            proc = subprocess.Popen(
                argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True,
            )
        except OSError as e:
            raise Blocked(f"cannot start {Path(argv[0]).name}: {type(e).__name__}") from None
        deadline = time.monotonic() + TIMEOUT
        while code is None and not INTERRUPT["seen"] and time.monotonic() < deadline:
            try:
                out, err = proc.communicate(timeout=0.2)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                pass
        # Its own session: Ctrl-C and timeouts would leave grandchildren running.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
    finally:
        INTERRUPT["held"] = False
        if INTERRUPT["seen"]:
            raise KeyboardInterrupt
    return code, out, err


def git(env, repo, *args, ok=(0,)):
    code, out, _ = run(["git", "-c", "core.fsmonitor=false", *args], env, repo)
    if code is None:
        raise Broken(f"git {args[0]} timed out")
    if code not in ok:
        raise Blocked(f"git {args[0]} failed with exit {code}")
    return out


def walk(path, strict=True):
    """The path and everything under it, parents first, never following links."""
    yield path
    try:
        children = sorted(path.iterdir()) if path.is_dir() and not path.is_symlink() else []
    except OSError:
        if strict:
            raise
        children = []
    for child in children:
        yield from walk(child, strict)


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
        elif stat.S_ISREG(st.st_mode):
            kind, data = "file", hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            kind, data = "other", None  # reading a FIFO would block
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
        return path.read_text() if path.is_file() else ""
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
    STEPS.append({"feature": feature, **fields, "observations": []})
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
    return "works" if ident in DONE else "not tested"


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
        shutil.copy(src, dst, follow_symlinks=False)
    (repo / "mcp.json").write_text(json.dumps({"mcpServers": {"probe": PROBE}}) + "\n")
    (base / "blocklist").write_text(canaries["blocklist"] + "\n")
    git(child_env(base), repo, "init", "-q", "--template=")


def seed(base, canaries):
    for d in SKILL_DIRS:
        (base / d).mkdir(parents=True)
        (base / d / "user-notes.txt").write_text(canaries["file"])
        (base / d / "user-dangling").symlink_to(base / "outside" / "missing")
    for rel, entries in USER_JSON.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text(json.dumps({"userKey": canaries["key"], **entries}))


def contains(have, want):
    """Whether everything in want is still in have, which may hold more."""
    if isinstance(want, dict):
        return isinstance(have, dict) and all(k in have and contains(have[k], v) for k, v in want.items())
    if isinstance(want, list):
        return isinstance(have, list) and all(any(contains(y, x) for y in have) for x in want)
    return have == want


def lost_seeds(base, canaries):
    lost = [f"{d}/user-notes.txt" for d in SKILL_DIRS if text(base / d / "user-notes.txt") != canaries["file"]]
    target = str(base / "outside" / "missing")
    lost += [f"{d}/user-dangling" for d in SKILL_DIRS if link(base / d / "user-dangling") != target]
    lost += [rel for rel, entries in USER_JSON.items()
             if not contains(load(base / rel), {"userKey": canaries["key"], **entries})]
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
    probe = base / "tmp" / "probe.sh"
    probe.write_text("#!/usr/bin/env bash\n")
    probe.chmod(0o700)
    check(rec, "a Bash script runs from the scratch directory", 0, run([str(probe)], env, repo)[0])
    if failed(rec):
        raise Blocked("doctor failed: " + "; ".join(failed(rec)))
    # The prerequisites hold, so from here a failure is the candidate's.
    before = inventory(base)
    try:
        rec["exit"], _, _ = run(["./sync.sh", "--help"], env, repo)
        changed = before != inventory(base)
    except (Blocked, OSError) as e:
        raise Broken(f"doctor failed: {e if isinstance(e, Blocked) else type(e).__name__}") from None
    check(rec, "./sync.sh --help exit code", 0, "timeout" if rec["exit"] is None else rec["exit"])
    check(rec, "entries changed by --help", False, changed)
    if failed(rec):
        raise Broken("doctor failed: " + "; ".join(failed(rec)))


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


def agent_name(path):
    """The frontmatter name, else the file stem."""
    front = re.match(r"---\s*\n(.*?)\n---", text(path), re.DOTALL)
    name = front and re.search(r"^name:(.*)$", front[1], re.MULTILINE)
    return (name and name[1].strip().strip("\"'")) or path.stem


def check_install(base, rec):
    repo, env = base / "repo", child_env(base)
    src = {d: sorted(p.name for p in (repo / d).glob(pattern)) for d, pattern in (
        ("commands", "*.md"), ("agents", "*.md"), ("workflows", "*.js"))}
    src["skills"] = sorted(p.parent.name for p in (repo / "skills").glob("*/SKILL.md"))
    check(rec, "copied source directories with nothing to install", [], [d for d, names in src.items() if not names])
    links = {
        **{f"{d}/{n}": f"skills/{n}" for d in SKILL_DIRS for n in src["skills"]},
        **{f"claude/{d}/{n}": f"{d}/{n}" for d in ("commands", "agents", "workflows") for n in src[d]},
        **{f"claude/{n}": f"instructions/{n}" for n in CLAUDE_INSTRUCTIONS},
        **{f"home/.config/opencode/commands/{n}": f"commands/{n}" for n in src["commands"]},
        "codex/AGENTS.md": "instructions/AGENTS.md",
        "pi/AGENTS.md": "instructions/AGENTS.md",
        "pi/prompts": "commands",
        "home/.config/opencode/AGENTS.md": "instructions/AGENTS.md",
    }
    check(rec, "links with a missing or wrong target", [],
          [logical(dst) for dst, to in links.items()
           if link(base / dst) != str(repo / to) or not (base / dst).exists()])
    manifest = text(repo / "skills/full-review/SKILL.md")
    check(rec, "full-review manifest readable through all five links", 5,
          sum(bool(manifest) and text(base / d / "full-review/SKILL.md") == manifest for d in SKILL_DIRS))

    plugin_rel = "home/.gemini/config/plugins/dot-agents"
    plugin = base / plugin_rel
    generated = {f"skills/{Path(n).stem}/SKILL.md": Path(n).stem for n in src["commands"]}
    generated |= {f"agents/{name}.md": name for name in (agent_name(repo / "agents" / n) for n in src["agents"])}
    check(rec, "generated Antigravity files missing or without their name", [],
          [logical(f"{plugin_rel}/{f}") for f, name in generated.items()
           if f"\nname: {name}\n" not in text(plugin / f)])
    hooks = load(base / "claude/settings.json", "hooks") or {}
    for script, event, matcher in (
        ("git_identity_hook.py", "SessionStart", None),
        ("git_identity_hook.py", "PreToolUse", "Bash"),
        ("secret_mention_hook.py", "UserPromptSubmit", None),
    ):
        path = shlex.quote(str(repo / "scripts" / script))
        command = f"test ! -f {path} || python3 {path}"  # a missing script must not block the client
        check(rec, f"Claude settings run {script} on {event}" + (f" for {matcher}" if matcher else ""), True,
              (repo / "scripts" / script).is_file()
              and any(h.get("command") == command
                      for e in hooks.get(event, []) if not matcher or e.get("matcher") == matcher
                      for h in e.get("hooks", [])))
    named = {path for entries in hooks.values() for e in entries for h in e.get("hooks", [])
             for path in re.findall(re.escape(f"{repo}/scripts/") + r"[\w./-]+", h.get("command", ""))}
    check(rec, "scripts named by a hook command but missing", [],
          sorted(logical(Path(p).relative_to(base)) for p in named if not Path(p).is_file()))

    rule = text(plugin / "rules/AGENTS.md")
    for what, ok in {
        "Antigravity plugin name is dot-agents": load(plugin / "plugin.json", "name") == "dot-agents",
        "Antigravity MCP config has the probe": load(plugin / "mcp_config.json", "mcpServers") == {"probe": PROBE},
        "Antigravity always-on rule points to the copied REVIEW.md":
            "trigger: always_on" in rule and str(repo / "instructions/REVIEW.md") in rule,
        "Claude .claude.json has the probe": load(base / "claude/.claude.json", "mcpServers", "probe") == PROBE,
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
    check(rec, "Git hooks missing or not executable", [],
          [n for n in ("commit-msg", "pre-commit") if not os.access(repo / ".githooks" / n, os.X_OK)])
    mirror = repo / ".git/info/blocked-patterns"
    check(rec, "blocklist mirrored with mode 0600", True,
          text(mirror) == text(base / "blocklist") and stat.S_IMODE(mirror.stat().st_mode) == 0o600)


def fresh(base, _canaries):
    rec, _, _ = step(base, "install", [])
    rec["state"] = "no config files before the sync"
    check_install(base, rec)


def positive(base, canaries):
    repo = base / "repo"

    def kept(rec):
        check(rec, "seeded user files, links and keys lost", [], lost_seeds(base, canaries))

    before = inventory(base)
    preview, out, _ = step(base, "preview", ["--dry-run"])
    check(preview, "entries changed", ([], [], []), diff(before, inventory(base)))
    planned = planned_or_done(out, "  [dry-run] ")
    check(preview, "planned link and write lines", True, bool(planned))
    kept(preview)

    rec, out, _ = step(base, "install", [])
    check(preview, "lines planned or installed but not both", 0, len(planned ^ planned_or_done(out, "  ")))
    DONE.add("preview")
    check_install(base, rec)
    kept(rec)
    DONE.add("install")

    before = inventory(base)
    rec, _, _ = step(base, "repeat", [])
    check(rec, "entries changed", ([], [], []), diff(before, inventory(base)))
    check(rec, "output lines other than headings, warnings and Done.", 0,
          sum(n for kind, n in rec["lines"].items() if kind not in ("heading", "done", "warning")))
    kept(rec)
    DONE.add("repeat")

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
    DONE.add("add")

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
    DONE.add("prune")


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
    DONE.add("preflight")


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
    bases = [state / "positive", state / "negative", state / "fresh"]
    for base in bases:
        prepare(base, files, canaries)
    seed(bases[0], canaries)
    for base in bases:
        doctor(base, files)
    scenario(fresh, ["install"], bases[2], canaries)
    scenario(positive, IDS[:-1], bases[0], canaries)
    scenario(negative, IDS[-1:], bases[1], canaries)
    rec = record("source")
    check(rec, "source inputs unchanged", True, content_hash(ROOT, source_files(env)) == SOURCE["content_sha256"])
    after = git_wiring(env)
    check(rec, "checkout core.hooksPath unchanged", True, after[0] == wiring[0])
    check(rec, "checkout blocklist mirror unchanged", True, after[1] == wiring[1])


def identity(st):
    return st.st_dev, st.st_ino


def remove(path):
    """Delete the path entry by entry, never following links; return what is left."""
    left = []
    for entry in reversed(list(walk(path, strict=False))):
        try:
            if entry.is_dir() and not entry.is_symlink():
                entry.rmdir()
            else:
                entry.unlink(missing_ok=True)
        except OSError:
            left.append(entry)
    return left


def cleanup(state, made):
    """Remove this run's state entry by entry; return what is left."""
    try:
        st = state.lstat()
        if identity(st) != made or not stat.S_ISDIR(st.st_mode):
            return [state]
        return remove(state)
    except OSError:
        return [state]


def write_report(evidence, made, data):
    """Write report.json into the directory this run made, never through or over a planted link."""
    try:
        fd = os.open(evidence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if identity(os.fstat(fd)) != made:
                return False
            # dir_fd and "x": whatever is swapped in after the check is not followed.
            with contextlib.suppress(FileNotFoundError):
                os.unlink("report.json", dir_fd=fd)
            with open("report.json", "x", encoding="utf-8", errors="backslashreplace",
                      opener=lambda name, flags: os.open(name, flags, 0o644, dir_fd=fd)) as f:
                f.write(data + "\n")
        finally:
            os.close(fd)
    except OSError:
        return False
    return True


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


def ignore_signals():
    for name in SIGNALS:
        signal.signal(name, signal.SIG_IGN)


def interrupt(*_):
    ignore_signals()  # a second signal, such as the one uv forwards, must not cut cleanup short
    INTERRUPT["seen"] = True
    if not INTERRUPT["held"]:
        raise KeyboardInterrupt


def main():
    sys.stdout.reconfigure(errors="backslashreplace")  # a leftover's name can be undecodable
    for name in SIGNALS:
        signal.signal(name, interrupt)
    canaries = {k: f"canary-{secrets.token_hex(16)}" for k in ("file", "key", "blocklist")}
    run_dir, made, sealed, blocked, broken = None, None, None, None, False
    try:
        if not complete_source():
            raise Blocked(f"run {SKILL}/verify.py from a complete dot-agents source with its .claude alias")
        if Path(tempfile.gettempdir()).resolve().is_relative_to(ROOT):
            raise Blocked("TMPDIR is inside the source")
        run_dir = Path(tempfile.mkdtemp(prefix="verify-dot-agents-")).resolve()
        (run_dir / "evidence").mkdir()
        sealed = identity((run_dir / "evidence").lstat())
        print(f"evidence: {run_dir / 'evidence'}", flush=True)
        (run_dir / "state").mkdir()
        made = identity((run_dir / "state").lstat())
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
        ignore_signals()
        left = cleanup(run_dir / "state", made) if made else []

    label = "BROKEN" if broken else "BLOCKED"
    broken = broken or any(failed(r) for r in STEPS if r["feature"] != "doctor") or bool(left and not blocked)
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
        if not write_report(run_dir / "evidence", sealed, data):
            code, overall = 1, "broken"
            print("FAIL report.json not written: evidence/ or its entry was changed during the run")

    if blocked:
        print(f"{label}: {blocked}")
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
