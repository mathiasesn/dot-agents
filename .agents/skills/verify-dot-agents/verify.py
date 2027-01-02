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
DIRS = [".githooks", "agents", "commands", "instructions", "plugins", "scripts", "skills", "workflows"]
INSTALLED = ["commands/*.md", "agents/*.md", "plugins/*.js", "workflows/*.js", "skills/*/SKILL.md"]
PRIVATE = {".env", ".env.local", "test_accounts.json", "release-test.config.json"}
TIMEOUT = 120
PROBE = {"command": "false", "args": ["local"]}
UPDATED_PROBE = {"command": "false", "args": ["updated"]}
FIXTURE = "zz-verify-probe"
IDS = ["preview", "install", "repeat", "update", "add", "prune", "preflight"]
SKILL_DIRS = ["home/.agents/skills", "claude/skills", "codex/skills", "pi/skills", "home/.config/opencode/skills"]
SEEDED_DIRS = [
    *SKILL_DIRS, "claude", "claude/commands", "claude/agents", "claude/workflows", "codex", "pi",
    "home/.config/opencode", "home/.config/opencode/commands", "home/.config/opencode/plugins",
    "home/.gemini/config", "home/.gemini/config/plugins",
]
STALE = [f"{d}/zz-stale" for d in (
    *SKILL_DIRS, "claude/commands", "claude/agents", "claude/workflows", "home/.config/opencode/commands",
    "home/.config/opencode/plugins")]
USER_FILES = ["zz-user-notes.txt", "zz-user-notes.md", "zz-user-notes.js", "zz-user-skill/SKILL.md"]
USER_SERVERS = {"user-server": {"command": "true"}}
USER_JSON = {
    "claude/.claude.json": {"mcpServers": USER_SERVERS},
    "claude/settings.json": {
        "hooks": {event: [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]},
                          {"hooks": [{"type": "command", "command": "true"}]}]
                  for event in ("SessionStart", "PreToolUse", "UserPromptSubmit", "Stop")}},
    "pi/mcp.json": {"mcpServers": USER_SERVERS},
    "home/.config/opencode/opencode.json": {
        "mcp": {"servers": {"user-server": {"type": "local", "command": ["true"]}}}},
    "home/.gemini/config/skills.json": {"entries": [{"path": "/nonexistent/user-skills"}]},
}
MERGED = list(USER_JSON)[:4]
LINKED = {"claude/settings.json": "outside/settings.json"}
MALFORMED = [("{", "invalid JSON: "), ("[]", "expected a JSON object")]
CLAUDE_INSTRUCTIONS = ["AGENTS.md", "CLAUDE.md", "REVIEW.md", "RTK.md"]
HOOKS = [
    ("git_identity_hook.py", "SessionStart", ""),
    ("git_identity_hook.py", "PreToolUse", "Bash"),
    ("address_review_post_hook.py", "PreToolUse", "Bash"),
    ("ui_screenshot_hook.py", "PreToolUse", "Bash"),
    ("secret_mention_hook.py", "UserPromptSubmit", ""),
]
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
    ("planned unlink", r"  \[dry-run\] unlink stale "),
    ("unlink stale", r"  unlink stale "),
    ("backed up", r"Backed up \d+ "),
    ("warning", r"\s*WARNING: "),
    ("invalid JSON", r"error: .*: (invalid JSON: |expected a JSON object)"),
]
LIMITATIONS = [
    "No harness client was run: a link or config file does not prove that a client loads it.",
    "No hook, MCP server, command or skill was executed.",
    "Snapshots show lasting changes, not a write that was undone between two of them.",
    "A temporary HOME is not a sandbox.",
]

STEPS = []
FULLY_CHECKED = set()
SOURCE = {}
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
INTERRUPT = {"held": False, "seen": False}


class Blocked(Exception):
    pass


class Broken(Exception):
    pass


class StopScenario(Exception):
    pass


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
        "GIT_CONFIG_GLOBAL": str(base / "home/.gitconfig"),  # missing, so a write to it shows as a new file
        "GIT_OPTIONAL_LOCKS": "0",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C",
    }


def run(argv, env, cwd):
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
    code, out, _ = run(["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", *args], env, repo)
    if code is None:
        raise Broken(f"git {args[0]} timed out")
    if code not in ok:
        raise Blocked(f"git {args[0]} failed with exit {code}")
    return out


def walk(path, strict=True):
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
    seen = {}
    for path in walk(base):
        rel = path.relative_to(base)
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
    return re.sub(r"/_abs/.*", "/_abs/...", LOGICAL.get(head, head) + sep + tail)


def diff(before, after):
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
    rec["observations"].append({"check": what, "expected": expected, "actual": actual, "ok": expected == actual})


def detail(rec, what):
    values = [json.dumps(next(o[k] for o in rec["observations"] if o["check"] == what and not o["ok"]))
              for k in ("expected", "actual")]
    return " (expected {}, got {})".format(*(v if len(v) <= 500 else v[:500] + "... cut" for v in values))


def failed(rec):
    return [o["check"] for o in rec["observations"] if not o["ok"]]


def verdict(ident):
    records = [r for r in STEPS if r["feature"] == ident]
    if any(failed(r) for r in records):
        return "broken"
    states = {"bare", "negative"} if ident == "preflight" else {"fresh", "positive"}
    return "works" if {s for i, s in FULLY_CHECKED if i == ident} == states else "not tested"


def source_files(env):
    if (ROOT / ".git").exists():
        names = git(env, ROOT, "ls-files", "-z").split("\0")
    else:
        names = [p.relative_to(ROOT).as_posix() for p in walk(ROOT)
                 if (p.is_symlink() or not p.is_dir()) and not {".git", "__pycache__"} & set(p.relative_to(ROOT).parts)]
    return [n for n in names if n]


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
    if not (ROOT / ".git").exists():
        return None, None
    hooks = git(env, ROOT, "config", "--get-all", "core.hooksPath", ok=(0, 1))
    common = git(env, ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    mirror = Path(common) / "info" / "blocked-patterns"
    return hooks, hashlib.sha256(mirror.read_bytes()).hexdigest() if mirror.is_file() else None


def identify(env):
    commit = "unknown (export)"
    if (ROOT / ".git").exists():
        dirty = git(env, ROOT, "status", "--porcelain", "--untracked-files=all")
        if dirty:
            paths = ", ".join(line[3:] for line in dirty.splitlines()[:10])
            raise Blocked(f"uncommitted or untracked changes, commit or export them first: {paths}")
        commit = git(env, ROOT, "rev-parse", "HEAD").strip()
    files = source_files(env)
    if private := [rel for rel in files if PRIVATE & set(rel.split("/"))]:
        raise Blocked(f"private files are never copied, so the source would be incomplete: {', '.join(private[:10])}")
    for rel in files:
        path = ROOT / rel
        if path.is_symlink():
            target = os.readlink(path)
            inside = os.path.normpath(os.path.join(os.path.dirname(rel), target))
            if os.path.isabs(target) or inside.split(os.sep)[0] == ".." or not path.resolve().is_relative_to(ROOT):
                raise Blocked(f"link leaves the source: {rel}")
            if not path.exists():
                raise Blocked(f"link to something that is missing from the source: {rel}")
            if not rel.startswith(".claude/") and path.resolve().is_relative_to(ROOT / ".agents"):
                raise Blocked(f"link into .agents, which holds only this repo's own skills: {rel}")
        elif not path.is_file():
            raise Blocked(f"not a regular file: {rel}")
    SOURCE.update(commit=commit, content_sha256=content_hash(ROOT, files))
    return files


def prepare(base, files, canaries):
    for name in ("repo", "home", "tmp"):
        (base / name).mkdir(parents=True)
    repo = base / "repo"
    for rel in files:
        src, dst = ROOT / rel, repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst, follow_symlinks=False)
        if not dst.is_symlink():
            dst.chmod(dst.stat().st_mode | 0o200)  # the update step writes to copies of read-only files too
    # what sync.py finds by listing directories, also when git ignores it or the target of a tracked link
    found = [p.relative_to(ROOT) for pattern in INSTALLED for p in ROOT.glob(pattern) if p.is_file()]
    if hidden := [rel.as_posix() for rel in found if not (repo / rel).is_file()]:
        raise Blocked(f"./sync.sh installs files that git ignores, remove or commit them first: {', '.join(hidden[:10])}")
    if dangling := [rel for rel in files if not (repo / rel).exists()]:
        raise Blocked(f"links to files that git ignores: {', '.join(dangling[:10])}")
    (repo / "mcp.json").write_text(json.dumps({"mcpServers": {"probe": PROBE}}) + "\n")
    (base / "blocklist").write_text(canaries["blocklist"] + "\n")
    git(child_env(base), repo, "init", "-q", "--template=")


def seed(base, canaries):
    (base / "outside/kept").mkdir(parents=True)
    for d in SEEDED_DIRS:
        (base / d / "zz-user-skill").mkdir(parents=True)
        for name in USER_FILES:
            (base / d / name).write_text(canaries["file"])
        (base / d / "zz-user-link").symlink_to(base / "outside/kept")
        (base / d / "zz-user-dangling").symlink_to(base / "outside/missing")
        (base / d / "zz-user-sibling").symlink_to(base / "repo-old/missing")
    for rel in STALE:
        (base / rel).symlink_to(base / "repo" / Path(rel).parent.name / "zz-stale")
    for rel, target in LINKED.items():
        (base / rel).symlink_to(base / target)
    for rel, entries in USER_JSON.items():
        (base / rel).write_text(json.dumps({"userKey": canaries["key"], **entries}))
        (base / rel).chmod(0o644 if rel == MERGED[2] else 0o600)


def doctor(base, files):
    env, repo = child_env(base), base / "repo"
    rec = record("doctor", command="./sync.sh --help", state=base.name)
    paths = [repo] + [Path(env[k]) for k in ("HOME", "TMPDIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME",
                                             "PI_CODING_AGENT_DIR", "DOT_AGENTS_BLOCKLIST")]
    check(rec, "isolated paths are real paths under this run", True,
          all(os.path.realpath(p) == str(p) and p.is_relative_to(base) for p in paths))
    common = git(env, repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    check(rec, "git common dir is the scratch repo's own", True, common == str(repo / ".git"))
    code, _, _ = run(["python3", "-c", "import sys; sys.exit(sys.version_info < (3, 11))"], env, repo)
    check(rec, "child python3 is 3.11 or newer", 0, code)
    copied = [f for f in files if f != "mcp.json"]
    check(rec, "copy matches the source hash", True, content_hash(repo, copied) == content_hash(ROOT, copied))
    probe = base / "tmp" / "probe.sh"
    probe.write_text("#!/usr/bin/env bash\n")
    probe.chmod(0o700)
    check(rec, "a Bash script runs from the scratch directory", 0, run([str(probe)], env, repo)[0])
    if failed(rec):
        raise Blocked("doctor failed: " + "; ".join(failed(rec)))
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


def step(base, ident, args, want=0, **fields):
    # both ways to start it: from the repo, and by its path from elsewhere
    repo = base / "repo"
    script, cwd = ("./sync.sh", repo) if "--dry-run" in args else (str(repo / "sync.sh"), base / "home")
    code, out, err = run([script, *args], child_env(base), cwd)
    lines = dict.fromkeys([k for k, _ in KINDS] + ["unrecognised"], 0)
    for line in (out + err).splitlines():
        if line.strip():
            lines[next((k for k, pattern in KINDS if re.match(pattern, line)), "unrecognised")] += 1
    rec = record(ident, command=" ".join([logical(script.removeprefix(f"{base}/")), *args]), state=base.name, **fields, exit=code,
                 lines={k: n for k, n in lines.items() if n or k == "unrecognised"})
    check(rec, "exit code", want, "timeout" if code is None else code)
    if code != want:
        raise StopScenario
    return rec, out, err


def previewed_step(base, ident):
    start = snapshot(base)
    preview, planned, _ = step(base, "preview", ["--dry-run"], before=f"before {ident}")
    check(preview, "entries changed", ([], [], []), diff(start[0], inventory(base)))
    rec, done, _ = step(base, ident, [])
    # every announced change counts, also of a kind that this install never makes
    planned = sorted(line.removeprefix("  [dry-run] ") for line in planned.splitlines() if line.startswith("  [dry-run] "))
    done = sorted(line.removeprefix("  ") for line in done.splitlines() if line.startswith(("  link ", "  write ", "  unlink stale ")))
    check(preview, "planned lines equal the done lines", True, planned == done)
    return rec, start, planned


def front_and_body(path):
    parts = re.match(r"---\s*\n(.*?)\n---\s*\n?(.*)", text(path), re.DOTALL)
    return parts.groups() if parts else ("", text(path))


def agent_name(path):
    names = [line.partition(":")[2] for line in front_and_body(path)[0].splitlines()
             if re.match(r"name\s*:", line)]
    return (names and names[-1].strip().strip('"').strip("'")) or path.stem


def generated_body(source):
    body = front_and_body(source)[1].lstrip()
    return body.replace("$ARGUMENTS", "what the user asked for") if source.parent.name == "commands" else body


def generated_right(path, name, source):
    body = generated_body(source)
    front = re.fullmatch(r"---\n((?:(?!---\n).*\n)+)---\n+", text(path).removesuffix(body))
    want = {f"name: {name}"} | ({"subagent: true", "mainAgent: false"} if source.parent.name == "agents" else set())
    return bool(front) and text(path).endswith(body) and want <= set(front[1].splitlines())


def snapshot(base):
    return inventory(base), git(child_env(base), base / "repo", "config", "--local", "--list").splitlines()


def wired(settings):
    return sorted(
        (event, "" if group.get("matcher") in (None, "", "*") else group["matcher"], json.dumps(hook, sort_keys=True),
         json.dumps({k: x for k, x in group.items() if k not in ("matcher", "hooks")}, sort_keys=True))
        for event, groups in settings.get("hooks", {}).items() for group in groups for hook in group["hooks"]
    )


def check_install(base, rec, start, seeded, updated=False):
    repo, probe = base / "repo", UPDATED_PROBE if updated else PROBE
    (before, config), (after, new_config) = start, snapshot(base)
    src = {d: sorted(p.name for p in (repo / d).glob(pattern)) for d, pattern in (
        ("commands", "*.md"), ("agents", "*.md"), ("plugins", "*.js"), ("workflows", "*.js"))}
    src["skills"] = sorted(p.parent.name for p in (repo / "skills").glob("*/SKILL.md"))
    check(rec, "harness headings and Done. lines", [5, 1], [rec["lines"].get(k, 0) for k in ("heading", "done")])
    check(rec, "copied source directories with nothing to install", [], [d for d, names in src.items() if not names])
    links = {
        **{f"{d}/{n}": f"skills/{n}" for d in SKILL_DIRS for n in src["skills"]},
        **{f"claude/{d}/{n}": f"{d}/{n}" for d in ("commands", "agents", "workflows") for n in src[d]},
        **{f"claude/{n}": f"instructions/{n}" for n in CLAUDE_INSTRUCTIONS},
        **{f"home/.config/opencode/{d}/{n}": f"{d}/{n}" for d in ("commands", "plugins") for n in src[d]},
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
    generated = {f"{plugin_rel}/skills/{Path(n).stem}/SKILL.md": (Path(n).stem, repo / "commands" / n)
                 for n in src["commands"]}
    generated |= {f"{plugin_rel}/agents/{agent_name(p)}.md": (agent_name(p), p)
                  for p in (repo / "agents" / n for n in src["agents"])}
    check(rec, "generated Antigravity files missing, or with the wrong frontmatter or source text", [],
          [logical(f) for f, (name, source) in generated.items() if not generated_right(base / f, name, source)])
    rule = text(plugin / "rules/AGENTS.md")
    body = text(repo / "instructions/AGENTS.md").strip().replace(
        "use the Bash tool with `run_in_background: true`", "run it as a background task")
    for what, ok in {
        "Antigravity plugin name is dot-agents": load(plugin / "plugin.json", "name") == "dot-agents",
        "Antigravity always-on rule has the text of AGENTS.md": rule.startswith(
            f"---\ntrigger: always_on\n---\n\n{body}\n"),
        "Antigravity always-on rule points to the copied REVIEW.md": str(repo / "instructions/REVIEW.md") in rule,
        "Codex full-review policy readable through the installed skill":
            "allow_implicit_invocation: false" in text(base / "codex/skills/full-review/agents/openai.yaml"),
    }.items():
        check(rec, what, True, ok)

    claude, settings, pi, opencode = [seeded.get(rel, {}) for rel in MERGED]
    want = {
        MERGED[0]: {**claude, "mcpServers": {**claude.get("mcpServers", {}), "probe": probe}},
        MERGED[2]: {**pi, "mcpServers": {**pi.get("mcpServers", {}), "probe": probe}},
        MERGED[3]: {**opencode, "$schema": "https://opencode.ai/config.json", "mcp": {"servers": {
            **opencode.get("mcp", {}).get("servers", {}), "probe": {"type": "local", "command": [probe["command"], *probe["args"]]}}}},
        f"{plugin_rel}/mcp_config.json": {"mcpServers": {"probe": probe}},
    }
    check(rec, "MCP configs that are not the user's entries plus the probe", [],
          [logical(rel) for rel, data in want.items() if load(base / rel) != data])
    managed = []
    for script, event, matcher in HOOKS:
        path = shlex.quote(str(repo / "scripts" / script))
        # a missing script must not block the client
        hook = {"type": "command", "command": f"test ! -f {path} || python3 {path}"}
        managed.append({"hooks": {event: [{"matcher": matcher, "hooks": [hook]}]}})
    installed = load(base / MERGED[1]) or {}
    check(rec, "Claude settings run exactly the user's hooks and each managed hook once", True,
          wired(installed) == sorted(wired(settings) + [w for m in managed for w in wired(m)]))
    check(rec, "other Claude settings unchanged", True,
          {**installed, "hooks": None} == {**settings, "hooks": None})
    check(rec, "managed hook scripts missing", [],
          sorted({s for s, _, _ in HOOKS if not (repo / "scripts" / s).is_file()}))

    rule_rel = f"{plugin_rel}/rules/AGENTS.md"
    rewrites = {*generated, *want, rule_rel} if updated else {LINKED.get(r, r) for r in MERGED if r in before}
    mirror = "repo/.git/info/blocked-patterns"
    expected = {*links, *generated, *want, MERGED[1], mirror,
                f"{plugin_rel}/plugin.json", rule_rel}
    parents = {str(p) for rel in expected for p in Path(rel).parents}
    new = after.keys() - before.keys()
    backups = {p for p in new if (p + "/").startswith("home/.dot-agents-backup/")}
    check(rec, "new entries that nothing accounts for", [], sorted(map(logical, new - backups - expected - parents)))
    check(rec, "new entries of the wrong type", [],
          sorted(logical(p) for p in new - backups
                 if after[p][0] != ("link" if p in links else "file" if p in expected else "dir")))
    check(rec, "new files or directories writable by group or others", [],
          sorted(logical(p) for p in new if after[p][0] != "link" and after[p][1] & 0o022))
    check(rec, "stale links into the repo left", [], sorted(logical(p) for p in STALE if p in after))
    originals = {r.removeprefix("home/") if r.startswith("home/") else f"_abs{base / r}": r for r in rewrites}
    stored = {"/".join(p.split("/")[3:]): after[p][1::3] for p in backups if after[p][0] != "dir"}
    check(rec, "backups missing, extra or not equal to the original, mode included", [],
          sorted(logical(originals.get(k, f"home/.dot-agents-backup/{k}")) for k in originals.keys() | stored.keys()
                 if k not in originals or stored.get(k) != before.get(originals[k], ())[1::3]))
    kept = [p for p in backups if after[p][0] != "dir"]
    needed = {str(p) for path in kept for p in Path(path).parents}
    check(rec, "backup directories without a backup", [], sorted(logical(p) for p in backups - needed - {*kept}))
    check(rec, "more than one timestamped backup directory", False, len({p.split("/")[2] for p in kept}) > 1)
    rewritten = {*rewrites, "repo/.git/config", *([mirror] if updated else [])}
    check(rec, "existing files, links or modes lost or changed", [],
          sorted(logical(p) for p, old in before.items() if p not in STALE
                 and (after.get(p, ())[:2] != old[:2] if old[0] == "dir" or p in rewritten else after.get(p) != old)))
    check(rec, "destination entries named verify-dot-agents", [],
          [logical(p.relative_to(base).as_posix())
           for d in ("home", "claude", "codex", "pi") for p in walk(base / d)
           if p.name in ("verify-dot-agents", "verify-dot-agents.md")])
    check(rec, "scratch Git config gained only core.hooksPath=.githooks", True,
          sorted(new_config) == sorted({*config, "core.hookspath=.githooks"}))
    check(rec, "Git hooks missing or not executable", [],
          [n for n in ("commit-msg", "pre-commit") if not os.access(repo / ".githooks" / n, os.X_OK)])
    check(rec, "blocklist mirrored with mode 0600", True,
          text(base / mirror) == text(base / "blocklist") and stat.S_IMODE((base / mirror).stat().st_mode) == 0o600)


def lifecycle(base, seeded):
    repo = base / "repo"
    rec, start, planned = previewed_step(base, "install")
    check(rec, "planned lines", True, bool(planned))
    check_install(base, rec, start, seeded)
    FULLY_CHECKED.add(("install", base.name))

    rec, start, _ = previewed_step(base, "repeat")
    check(rec, "entries changed", ([], [], []), diff(start[0], inventory(base)))
    check(rec, "output lines other than headings, warnings and Done.", 0,
          sum(n for kind, n in rec["lines"].items() if kind not in ("heading", "done", "warning")))
    FULLY_CHECKED.add(("repeat", base.name))

    for source in [*(repo / "commands").glob("*.md"), *(repo / "agents").glob("*.md"), repo / "instructions/AGENTS.md"]:
        with source.open("a") as f:
            f.write(f"\n{FIXTURE}\n")
    (repo / "mcp.json").write_text(json.dumps({"mcpServers": {"probe": UPDATED_PROBE}}) + "\n")
    with (base / "blocklist").open("a") as f:
        f.write(f"{FIXTURE}\n")
    rec, start, _ = previewed_step(base, "update")
    check_install(base, rec, start, seeded, updated=True)
    FULLY_CHECKED.add(("update", base.name))

    fixture = repo / "skills" / FIXTURE
    links = [f"{d}/{FIXTURE}" for d in SKILL_DIRS]
    names = sorted(map(logical, links))
    fixture.mkdir()
    (fixture / "SKILL.md").write_text(f"---\nname: {FIXTURE}\ndescription: probe\n---\n")
    absent = sum(not os.path.lexists(base / x) for x in links)
    rec, start, _ = previewed_step(base, "add")
    check(rec, "links absent before the sync", 5, absent)
    check(rec, "entries added, removed, changed", (names, [], []), diff(start[0], inventory(base)))
    check(rec, "links with the exact target and a readable SKILL.md", 5,
          sum(link(base / x) == str(fixture) and FIXTURE in text(base / x / "SKILL.md") for x in links))
    FULLY_CHECKED.add(("add", base.name))

    (base / "aside").mkdir()
    fixture.rename(base / "aside" / FIXTURE)
    dangling = sum(os.path.islink(base / x) and not os.path.exists(base / x) for x in links)
    rec, start, _ = previewed_step(base, "prune")
    check(rec, "broken links present before the sync", 5, dangling)
    check(rec, "links left, by lstat", [], [logical(x) for x in links if os.path.lexists(base / x)])
    check(rec, "entries added, removed, changed", ([], names, []), diff(start[0], inventory(base)))
    check(rec, "unlink stale lines", 5, rec["lines"].get("unlink stale", 0))
    FULLY_CHECKED.update({("prune", base.name), ("preview", base.name)})


def negative(base):
    for rel, bad, error in [(rel, *case) for rel in [*USER_JSON, "repo/mcp.json"] for case in MALFORMED]:
        config = base / rel
        good = config.read_text() if config.exists() else None
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(bad)
        before = inventory(base)
        for args in ["--dry-run"], []:
            malformed = ", ".join([f"{logical(rel)} holds {bad}", *args])
            rec, _, err = step(base, "preflight", args, want=1, malformed=malformed)
            check(rec, "stderr names the file and what is wrong", True,
                  any(x.startswith(f"error: {config}: {error}") for x in err.splitlines()))
            check(rec, "harness headings on stdout", 0, rec["lines"].get("heading", 0))
            check(rec, "entries changed", ([], [], []), diff(before, inventory(base)))
            if failed(rec):
                return
        if good is None:
            config.unlink()
            os.removedirs(config.parent)
            (base / "home").mkdir(exist_ok=True)
        else:
            config.write_text(good)
    FULLY_CHECKED.add(("preflight", base.name))


def scenario(drive, idents, base, *args):
    try:
        drive(base, *args)
    except StopScenario:
        pass
    except Exception as e:
        done = [r["feature"] for r in STEPS if r["feature"] in idents and r.get("state") == base.name]
        ident = done[-1] if done else idents[0]
        if (ident, base.name) in FULLY_CHECKED:  # that step passed: it is the setup of the next one that failed
            ident = idents[idents.index(ident) + 1]
        check(record(ident, state=base.name), "helper could not read the result", "no error", type(e).__name__)


def valid_server(server):
    if not isinstance(server, dict) or not server.keys() & {"command", "url"}:
        return False
    types = {**dict.fromkeys(("command", "url", "cwd", "type"), str), "args": list, "disabled": bool,
             **dict.fromkeys(("env", "headers", "variables"), dict)}
    return (all(isinstance(value, types.get(key, object)) for key, value in server.items())
            and all(isinstance(x, str) for x in server.get("args", []))
            and all(isinstance(x, str) for key in ("env", "headers", "variables") for x in server.get(key, {}).values()))


def verify(state, canaries):
    env = child_env(state / "source")
    (state / "source" / "home").mkdir(parents=True)
    files = identify(env)
    source = load(ROOT / "mcp.json")
    servers = source.get("mcpServers", {}) if isinstance(source, dict) else None
    if not isinstance(servers, dict) or source.keys() - {"mcpServers"} or not all(map(valid_server, servers.values())):
        raise Broken("mcp.json is not valid JSON, has a key other than mcpServers, or a server has a wrong shape")
    wiring = git_wiring(env)
    bases = [state / "positive", state / "negative", state / "fresh", state / "bare"]
    for base in bases:
        prepare(base, files, canaries)
    seed(bases[0], canaries)
    seed(bases[1], canaries)
    for base in bases:
        doctor(base, files)
    scenario(lifecycle, IDS[:-1], bases[2], {})
    scenario(lifecycle, IDS[:-1], bases[0],
             {rel: {"userKey": canaries["key"], **e} for rel, e in USER_JSON.items()})
    scenario(negative, IDS[-1:], bases[3])
    scenario(negative, IDS[-1:], bases[1])
    rec = record("source")
    check(rec, "source inputs unchanged", True, content_hash(ROOT, source_files(env)) == SOURCE["content_sha256"])
    after = git_wiring(env)
    check(rec, "checkout core.hooksPath unchanged", True, after[0] == wiring[0])
    check(rec, "checkout blocklist mirror unchanged", True, after[1] == wiring[1])


def identity(st):
    return st.st_dev, st.st_ino


def remove(path):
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
    try:
        st = state.lstat()
        if identity(st) != made or not stat.S_ISDIR(st.st_mode):
            return [state]
        return remove(state)
    except OSError:
        return [state]


def write_report(evidence, made, data):
    try:
        fd = os.open(evidence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if identity(os.fstat(fd)) != made:
                return False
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
    paths = {"run directory": str(run_dir), "source root": str(ROOT), "HOME": os.environ.get("HOME", "")}
    try:
        paths["account home"] = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        pass
    # a short path such as the container's /tmp or /w is also the tail of a logical one: $HOME/tmp
    return [f"canary ({k})" for k, v in canaries.items() if v in data] + [
        k for k, v in paths.items() if len(v) > 1
        and re.search((r"(?<![\w.-])" if v.count("/") == 1 else "") + re.escape(v) + r"(?![\w-])", data)
    ]


def missing_source():
    files = [f for f in ("sync.sh", "mcp.json") if (ROOT / f).is_symlink() or not (ROOT / f).is_file()]
    dirs = [d for d in DIRS if (ROOT / d).is_symlink() or not (ROOT / d).is_dir()]
    alias = (ROOT / ALIAS).is_symlink() and (ROOT / ALIAS).resolve() == ROOT / SKILL == HELPER.parent
    return files + dirs + ([] if alias else [ALIAS])


def ignore_signals():
    for name in SIGNALS:
        signal.signal(name, signal.SIG_IGN)


def label_of(rec):
    where = ", ".join(rec[k] for k in ("state", "before", "malformed") if k in rec)
    return f"{rec['feature']}{where and f' ({where})'}"


def interrupt(*_):
    ignore_signals()  # a second signal, such as the one uv forwards, must not cut cleanup short
    INTERRUPT["seen"] = True
    if not INTERRUPT["held"]:
        raise KeyboardInterrupt


def main():
    os.umask(0o022)
    sys.stdout.reconfigure(errors="backslashreplace")  # a leftover's name can be undecodable
    for name in SIGNALS:
        if signal.getsignal(name) != signal.SIG_IGN:  # nohup ignores SIGHUP
            signal.signal(name, interrupt)
    canaries = {k: f"canary-{secrets.token_hex(16)}" for k in ("file", "key", "blocklist")}
    run_dir, made, sealed, blocked, broken = None, None, None, None, False
    try:
        if missing := missing_source():
            raise Blocked(f"not a complete dot-agents source, missing or not the real thing: {', '.join(missing)}")
        if Path(tempfile.gettempdir()).resolve().is_relative_to(ROOT):
            raise Blocked("TMPDIR is inside the source")
        run_dir = Path(tempfile.mkdtemp(prefix="verify-dot-agents-")).resolve()
        (run_dir / "evidence").mkdir()
        state = run_dir / "scratch state"  # the space catches a path that is used without quotes
        sealed = identity((run_dir / "evidence").lstat())
        print(f"evidence: {run_dir / 'evidence'}", flush=True)
        state.mkdir()
        made = identity(state.lstat())
        verify(state, canaries)
    except Blocked as e:
        blocked = str(e)
    except Broken as e:
        blocked, broken = str(e), True
    except KeyboardInterrupt:
        blocked = "interrupted"
    except Exception as e:
        blocked = f"helper error: {type(e).__name__}"
    finally:
        ignore_signals()
        left = cleanup(state, made) if made else []

    broken = broken or any(failed(r) for r in STEPS if r["feature"] != "doctor") or bool(left and not blocked)
    label = "BROKEN" if broken else "BLOCKED"
    verdicts = {i: verdict(i) for i in IDS}
    code = 1 if broken else 2 if blocked or set(verdicts.values()) != {"works"} else 0
    overall = ["works", "broken", "blocked, not tested"][code]
    leaks = []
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
            print(f"FAIL {label_of(rec)}: {what}{'' if leaks else detail(rec, what)}")
    warned = dict.fromkeys(label_of(r) for r in STEPS if r.get("lines", {}).get("warning"))
    if warned:
        print(f"WARNING ./sync.sh printed warnings, see Evidence in SKILL.md: {', '.join(warned)}")
    for path in left:
        print(f"LEFTOVER {path}")
    print(f"verdict: {overall}")
    return code


if __name__ == "__main__":
    sys.exit(main())
