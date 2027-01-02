#!/usr/bin/env python3
"""Idempotent multi-harness sync for dot-agents.

Wires Antigravity, Claude Code, Codex, Pi, and OpenCode to this git repo.
Backs up any replaced non-symlink files/dirs to ~/.dot-agents-backup/<timestamp>/.
"""

# Python 3.9 cannot evaluate "str | None" in a signature.
from __future__ import annotations

import argparse
import datetime
import errno
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

HOME = Path.home()
REPO = Path(__file__).resolve().parent.parent
ALL_HARNESSES = ["antigravity", "claude", "codex", "pi", "opencode"]
AGY_PLUGIN = {
    "name": "dot-agents",
    "displayName": "Dot Agents",
    "version": "1.0.0",
    "description": "Synced commands, subagents, instructions, and MCP servers from dot-agents.",
}
AGY_ALLOWED_MCP_KEYS = {
    "command", "args", "env", "cwd", "url", "headers", "disabled", "variables"
}
AGY_DEFAULT_TOOLS = [
    "read_file", "edit_file", "write_file", "run_command", "manage_task", "search_web"
]
CLAUDE_TOOL_MAP = {
    "Read": ["read_file"],
    "Glob": ["read_file"],
    "Grep": ["read_file"],
    "Edit": ["edit_file"],
    "MultiEdit": ["edit_file"],
    "Write": ["write_file"],
    "Bash": ["run_command", "manage_task"],
    "WebSearch": ["search_web"],
    "WebFetch": ["search_web"],
}

CLAUDE_HOOKS = (
    ("git_identity_hook.py", "SessionStart", None, "Git identity hook"),
    ("git_identity_hook.py", "PreToolUse", "Bash", "Git identity hook"),
    ("address_review_post_hook.py", "PreToolUse", "Bash", "Address-review submit hook"),
    ("ui_screenshot_hook.py", "PreToolUse", "Bash", "UI screenshot hook"),
    ("secret_mention_hook.py", "UserPromptSubmit", None, "Secret mention hook"),
)
SESSION_SOURCES = ("startup", "resume", "clear", "compact", "fork")
PRINTABLE_HOOK_EVENTS = {
    "ConfigChange", "CwdChanged", "Elicitation", "ElicitationResult", "FileChanged",
    "InstructionsLoaded", "Notification", "PermissionDenied", "PermissionRequest", "PostCompact",
    "PostToolUse", "PostToolUseFailure", "PreCompact", "PreToolUse", "SessionEnd", "SessionStart",
    "Setup", "Stop", "StopFailure", "SubagentStart", "SubagentStop", "TaskCompleted",
    "TaskCreated", "TeammateIdle", "UserPromptExpansion", "UserPromptSubmit", "WorktreeCreate",
    "WorktreeRemove",
}
SOURCE_DIRS = ("agents", "assets", "commands", "instructions", "plugins", "scripts", "skills", "workflows")
LINK_DIRS = {"claude": ("skills", "commands", "agents", "workflows"), "opencode": ("skills", "commands", "plugins")}
OVERRIDES = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "pi": "PI_CODING_AGENT_DIR"}
_GUARD = "ship-spec lint, address-review check/post, review-pr, triage-findings draft lint"
PRIVATE_FILES = (
    ("TASK-CONTEXT.md", "plan-task, orchestrate, full-review, ship-spec, handoff"),
    ("hooks/pr_post_guard.py", _GUARD),
    ("hooks/block-destructive-git.py", _GUARD),
    ("hooks/pr_code_container.py", "full-review, review-pr, blast-radius isolation guard"),
    ("evals/stage.sh", "learn-from-prs Tier 3 staging"),
    ("skills/claude-sync/SKILL.md", "learn-from-prs remote push"),
)
HOME_REF = re.compile(r"\$HOME(?![A-Za-z0-9_])|\$\{HOME\}")
SHELL_TOKEN = re.compile(
    r"(?P<space>[ \t]+)|(?P<or>\|\|)|'(?P<single>[^']*)'|\"(?P<double>[^\"\\`]*)\""
    rf"|(?P<home>{HOME_REF.pattern})"
    r"|(?P<plain>[^ \t\n'\"\\`$;&|<>()*?\[\]{}]+)"
)


def hook_commands(script: str) -> tuple[str, str]:
    path = shlex.quote(str(REPO / "scripts" / script))
    # A missing script must not exit 2: Claude Code reads that as "block every prompt".
    return f"test ! -f {path} || python3 {path}", f"python3 {path}"


def shell_words(command: str) -> list[str | None] | None:
    words: list[str | None] = []
    word = None
    command, pos = command.strip(), 0
    if "\0" in command:
        return None
    while True:
        m = SHELL_TOKEN.match(command, pos)
        if pos < len(command) and not m:
            return None
        kind = m.lastgroup if m else None
        if kind in (None, "space", "or"):
            if word is not None:
                if "\0" in word:
                    if not word.startswith("\0/") or word.count("\0") > 1:
                        return None
                    word = str(HOME) + word[1:]
                words.append(word)
                word = None
            if kind == "or":
                words.append(None)
            if not m:
                return words
        else:
            text = m[kind]
            if kind == "home":
                text = "\0"
            elif kind == "double":
                text = HOME_REF.sub("\0", text)
                if "$" in text:
                    return None
            elif kind == "plain" and word is None and text[0] in "~#":
                if not text.startswith("~/"):
                    return None
                text = "\0" + text[1:]
            word = (word or "") + text
        pos = m.end()


def matcher_matches(matcher: object, names: tuple[str, ...]) -> set[str] | None:
    """Which of names a hook matcher fires on; None when Python cannot tell.

    https://code.claude.com/docs/en/hooks: empty or "*" matches all, a plain matcher lists
    exact names, and anything else is an unanchored regular expression.
    """
    if matcher in (None, "", "*"):
        return set(names)
    if not isinstance(matcher, str):
        return set()
    if re.fullmatch(r"[\w\- ,|]+", matcher, re.ASCII):
        listed = {item.strip() for item in re.split(r"[|,]", matcher)}
        return listed & set(names)

    def give_up(*_):
        raise TimeoutError

    # Short names do not bound backtracking: "((((.*)*)*)*)*x" runs for minutes on "startup".
    previous = signal.signal(signal.SIGALRM, give_up)
    signal.setitimer(signal.ITIMER_REAL, 1)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # Python's re stands in for JavaScript's; the dialects differ at the edges.
            return {name for name in names if re.search(matcher, name)}
    except (re.error, OverflowError, RecursionError, TimeoutError):
        return None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def may_launch(path: str, args: list[str], access: int) -> bool:
    if not args:
        return False
    opaque = access == os.X_OK and not has_shebang(path)
    return opaque or any("/" in arg or not arg.startswith("-") for arg in args)


def has_shebang(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def hook_target(command: str) -> tuple[str, int, list[str]] | None:
    words = shell_words(command)
    if not words:
        return None
    if None in words:
        if (
            len(words) == 7
            and words[:3] == ["test", "!", "-f"]
            and words[4:6] == [None, "python3"]
            and words[3] == words[6]
            and words[6]
            and words[6].startswith("/")
        ):
            return words[6], os.R_OK, []
        return None
    env = words[0] == "/usr/bin/env"
    if env:
        words = words[1:]
    if not words:
        return None
    program = words[0]
    if re.fullmatch(r"python(3(\.\d+)?)?|bash|sh|zsh", os.path.basename(program)) and (
        program.startswith("/") or "/" not in program
    ):
        if "/" in program and not (os.path.isfile(program) and os.access(program, os.X_OK)):
            return program, os.X_OK, []
        if len(words) > 1 and words[1].startswith("/"):
            return words[1], os.R_OK, words[2:]
        return None
    if not env and program.startswith("/"):
        return program, os.X_OK, words[1:]
    return None


def under(path: Path, dirs: list[Path]) -> bool:
    return any(path.is_relative_to(d) for d in dirs)


def broken_link(path: Path) -> str | None:
    if not os.path.islink(path):
        return None
    try:
        os.stat(path)
    except OSError as e:
        return {
            errno.ENOENT: "dangling", errno.ENOTDIR: "dangling", errno.ELOOP: "looping",
        }.get(e.errno)
    return None


def unmovable(path: Path) -> Path | None:
    """The first thing under path that a move to another disk, a copy and a delete, can't handle."""
    if path.is_symlink():
        return None
    if not path.is_dir():
        return None if os.access(path, os.R_OK) else path
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        return path
    return next((bad for p in path.iterdir() if (bad := unmovable(p))), None)


def dir_problem(path: Path) -> str | None:
    if os.path.exists(path) and not os.path.isdir(path):
        return "not a directory"
    return broken_link(path)


def other_checkout(path: Path, source: str) -> Path | None:
    real = Path(os.path.realpath(path))
    for root in (real, *real.parents):
        if os.path.isdir(root / source) and is_checkout(root):
            return None if os.path.samefile(root, REPO) else root
    return None


def leads_into_checkout(path: Path, source: str, below: Path = Path()) -> Path | None:
    """other_checkout, except for HOME's own folders when HOME itself lies in that checkout.

    below is the rest of a longer path, judged as if it held no links of its own.
    """
    checkout = other_checkout(path, source)
    home, base = Path(os.path.realpath(HOME)), Path(os.path.realpath(path))
    real = base / below
    if not checkout or not home.is_relative_to(checkout) or not real.is_relative_to(home):
        return checkout
    if below.parts and home.is_relative_to(base):
        return None  # path only leads to HOME; the rest of it leads into the sources
    in_home, in_checkout = real.relative_to(home).parts, real.relative_to(checkout).parts
    if in_home and in_home[0].startswith("."):
        return None
    if not in_checkout or in_checkout[0] in SOURCE_DIRS:
        return checkout
    # By identity: on a case-insensitive disk, Skills is skills.
    top = checkout / in_checkout[0]
    sources = (checkout / name for name in SOURCE_DIRS)
    same = (os.path.exists(p) and os.path.samefile(p, top) for p in sources)
    return checkout if os.path.exists(top) and any(same) else None


def is_checkout(root: Path) -> bool:
    script = root / "scripts" / "sync.py"
    try:
        if not stat.S_ISREG(os.stat(script).st_mode):
            return False
        with open(script, "rb") as f:
            return b"multi-harness sync for dot-agents" in f.read(500)
    except OSError:
        return False


class Syncer:
    def __init__(self, dry_run: bool = False, quiet: bool = False):
        self.dry_run = dry_run
        self.quiet = quiet
        self.warned: set[str] = set()
        self.problems: dict[tuple[str, Path], str] = {}
        self.skip_dirs: list[Path] = []
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        self.backup_root = HOME / ".dot-agents-backup" / ts
        self.backed_up = 0
        self.actions: list[str] = []

    def log(self, msg: str):
        self.actions.append(msg)
        if not self.quiet:
            print(printable(msg))

    def warn(self, msg: str):
        if not self.quiet and msg not in self.warned:
            print(f"  WARNING: {msg}", file=sys.stderr)
        self.warned.add(msg)

    def _cannot_inspect(self, path: Path, e: OSError):
        """In preview, warn and record what stops a real sync; a real sync stops here."""
        if not self.dry_run:
            raise e
        self.warn(f"cannot inspect {path}: {e}")
        # One error for a locked folder, not one for everything in it.
        where = path if os.access(path.parent, os.X_OK) else path.parent
        self.problems.setdefault(
            ("inspect", where), f"cannot inspect {path}: {type(e).__name__}: {e}; fix the permissions")

    def _can_write(self, dst: Path, backup: Path | None = None) -> bool:
        """Whether a real sync could create or replace dst, after a backup; preview warns when not."""
        needed = [(next(p for p in path.parents if os.path.lexists(p)), path)
                  for path in (dst, backup) if path]
        moved = needed[1][0] if backup else None
        if os.path.isdir(dst) and not os.path.islink(dst):
            needed.append((dst, dst))  # Moving a folder also writes in it.
        found = []
        for folder, path in needed:
            if reason := dir_problem(folder):
                fix = "fix or remove that link" if folder.is_symlink() else "move that file"
                found.append((folder, f"{folder} is {reason}, needed for {path}", fix))
            elif not os.access(folder, os.W_OK | os.X_OK):
                found.append((folder, f"cannot write in {folder}, needed for {path}", "fix the permissions"))
        if not found and moved and os.path.lexists(dst) and dst.lstat().st_dev != moved.stat().st_dev:
            if bad := unmovable(dst):
                found.append((bad, f"cannot move {bad} to the backup folder on another disk",
                              "fix the permissions"))
        for where, text, fix in found:
            if ("write", where) not in self.problems:
                self.warn(text)
                self.problems["write", where] = f"{text}; {fix}"
        return not found

    def _backup_path(self, dst: Path) -> Path:
        # Mirror the full path for destinations outside HOME so same-named files
        # (e.g. CLAUDE_CONFIG_DIR/AGENTS.md and CODEX_HOME/AGENTS.md) don't collide.
        dst = dst.parent.resolve() / dst.name
        home = HOME.resolve()
        if dst.is_relative_to(home):
            return self.backup_root / dst.relative_to(home)
        return self.backup_root / "_abs" / dst.relative_to(dst.anchor)

    def _backup(self, dst: Path):
        bpath = self._backup_path(dst)
        if self.dry_run:
            self.log(f"  [dry-run] backup {dst} -> {bpath}")
            return
        bpath.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(bpath))
        self.backed_up += 1

    def _backup_copy(self, dst: Path):
        bpath = self._backup_path(dst)
        bpath.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst, bpath)
        self.backed_up += 1

    def _can_inspect(self, path: Path, *, follow_symlinks: bool = False) -> bool:
        try:
            path.stat() if follow_symlinks else path.lstat()
        except (PermissionError, NotADirectoryError) as e:
            self._cannot_inspect(path, e)
            return False
        except OSError as e:
            if e.errno not in (errno.ENOENT, errno.ELOOP):
                raise
        return True

    @staticmethod
    def is_stale(link: Path) -> bool:
        target = Path(os.path.realpath(link))
        return target.is_relative_to(REPO) and not target.exists()

    def _entries(self, d: Path) -> list[Path]:
        if under(d, self.skip_dirs) or not self._can_inspect(d, follow_symlinks=True) or not d.is_dir():
            return []
        try:
            return [p for p in list(d.iterdir()) if self._can_inspect(p)]
        except PermissionError as e:
            self._cannot_inspect(d, e)
            return []

    def _unlink_stale(self, p: Path):
        if not self.dry_run:
            p.unlink()
            self.log(f"  unlink stale {p}")
        elif self._can_write(p):
            self.log(f"  [dry-run] unlink stale {p}")

    def _remove_stale(self, p: Path):
        if not self.dry_run:
            self._backup(p)
            self.log(f"  remove stale {p}")
        elif self._can_write(p, self._backup_path(p)):
            self.log(f"  [dry-run] remove stale {p}")

    def _prune_links(self, d: Path):
        for p in self._entries(d):
            if p.is_symlink() and self.is_stale(p):
                self._unlink_stale(p)

    @staticmethod
    def same_entry(dst: Path, src: Path) -> bool:
        if dst.name != src.name:
            return False
        try:
            if dst.parent.samefile(src.parent):
                return True
            src_stat, dst_stat = src.lstat(), dst.lstat()
            return os.path.samestat(src_stat, dst_stat) and (
                stat.S_ISDIR(src_stat.st_mode) or src_stat.st_nlink == 1
            )
        except FileNotFoundError:
            return False
        except OSError as e:
            if e.errno != errno.ELOOP:
                raise
            return False

    def ensure_symlink(self, dst: Path, src: Path):
        if under(dst, self.skip_dirs) or not self._can_inspect(dst):
            return
        old = dst.readlink() if dst.is_symlink() else None
        if old == src or self.same_entry(dst, src):
            return
        replaced = self._backup_path(dst) if old is None and dst.exists() else None
        if self.dry_run and not self._can_write(dst, replaced):
            return
        if old is not None:
            if self.dry_run:
                self.log(f"  [dry-run] relink {dst} (was -> {old}) -> {src}")
                return
            dst.unlink()
            self.log(f"  unlink {dst} (was -> {old})")
        elif replaced:
            self._backup(dst)
        if self.dry_run:
            self.log(f"  [dry-run] link {dst} -> {src}")
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)
        self.log(f"  link {dst} -> {src}")

    def write_text(self, dst: Path, content: str):
        if under(dst, self.skip_dirs) or not self._can_inspect(dst, follow_symlinks=True):
            return
        target = Path(os.path.realpath(dst)) if dst.is_symlink() else dst
        broken = broken_link(dst)
        if broken == "looping" or (broken and os.path.lexists(target)):
            target = dst  # realpath reads "loop/../file" as "file"; opening the link does not.
        exists = target.is_file()
        try:
            if exists and dst.read_text() == content:
                return
        except PermissionError as e:
            self._cannot_inspect(dst, e)
            return
        was = f" (was -> {dst.readlink()})" if target == dst and dst.is_symlink() else ""
        if self.dry_run:
            if not self._can_write(target, self._backup_path(target) if exists else None):
                return
            self.log(f"  [dry-run] write {dst}{was}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if exists:
            self._backup_copy(target)
        mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
        fd, tmp_name = tempfile.mkstemp(
            dir=target.parent, prefix=target.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp_name, mode)
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        self.log(f"  write {dst}{was}")

    def write_json(self, dst: Path, data: dict):
        self.write_text(dst, json.dumps(data, indent=2) + "\n")

    def load_json(self, path: Path) -> dict:
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                return {}
            data = json.loads(path.read_text())
        except PermissionError as e:
            if path == REPO / "mcp.json":
                print(f"error: {path}: cannot read: {e}", file=sys.stderr)
                raise SystemExit(1) from None
            self._cannot_inspect(path, e)
            return {}
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
            if getattr(e, "errno", None) in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                return {}
            print(f"error: {path}: invalid JSON: {e}", file=sys.stderr)
            raise SystemExit(1) from None
        if not isinstance(data, dict):
            print(
                f"error: {path}: expected a JSON object, got {type(data).__name__}",
                file=sys.stderr,
            )
            raise SystemExit(1)
        return data

    def json_configs(self, harness: str) -> list[Path]:
        """JSON files a harness reads; validated before any harness writes."""
        return {
            "antigravity": lambda: [HOME / ".gemini" / "config" / "skills.json"],
            "claude": lambda: [self.claude_json_path(), self.claude_dir() / "settings.json"],
            "codex": list,
            "pi": lambda: [self.pi_dir() / "mcp.json"],
            "opencode": lambda: [HOME / ".config" / "opencode" / "opencode.json"],
        }[harness]()

    def root(self, harness: str) -> Path:
        return {
            "antigravity": lambda: HOME / ".agents",
            "claude": self.claude_dir,
            "codex": lambda: self._config_dir("CODEX_HOME", HOME / ".codex"),
            "pi": self.pi_dir,
            "opencode": lambda: HOME / ".config" / "opencode",
        }[harness]()

    def dir_links(self, harness: str) -> dict[Path, list[tuple[Path, Path]]]:
        found = {}
        for d in self.link_dirs(harness):
            if d.name == "skills":
                sources = self.list_skills()
            elif d.name in ("workflows", "plugins"):
                sources = sorted((REPO / d.name).glob("*.js"))
            else:
                sources = self.list_md(d.name)
            found[d] = [(d / s.name, s) for s in sources]
        return found

    def link_dirs(self, harness: str) -> list[Path]:
        return [self.root(harness) / sub for sub in LINK_DIRS.get(harness, ("skills",))]

    def file_links(self, harness: str) -> list[tuple[Path, Path]]:
        if harness == "antigravity":
            return []
        root = self.root(harness)
        instructions = REPO / "instructions"
        if harness == "claude":
            names = ("CLAUDE.md", "AGENTS.md", "REVIEW.md", "RTK.md")
            return [(root / n, instructions / n) for n in names if (instructions / n).is_file()]
        links = [(root / "AGENTS.md", instructions / "AGENTS.md")]
        if harness == "pi":
            links.append((root / "prompts", REPO / "commands"))
        return links

    def remedy(self, harness: str, path: Path, reason: str) -> str:
        if reason == "inaccessible":
            return "fix the permissions on the way there"
        if reason == "unreadable":
            return "restore read access to it"
        if os.path.islink(path):
            return "fix or remove that link"
        if reason.endswith("this checkout"):
            return "separate the plugin directory from the checkout"
        var = OVERRIDES.get(harness)
        if var and os.environ.get(var) and path == self.root(harness):
            return "fix or remove that override"
        return "move that file" if dir_problem(path) else "move that directory"

    def blocked_dirs(self, harness: str) -> list[tuple[Path, Path, str]]:
        root = self.root(harness)
        plugin = self.agy_plugin_dir()
        var = OVERRIDES.get(harness)
        override = var and os.environ.get(var)
        dirs = [(root, "instructions", ""), *((d, d.name, "") for d in self.dir_links(harness))]
        if harness == "antigravity":
            skills = plugin / "skills"
            dirs += [
                (plugin, "instructions", "written"),
                (plugin / "rules", "instructions", "written"),
                (skills, "commands", "swept"),
                *((skills / cmd.stem, "commands", "written") for cmd in self.list_md("commands")),
                (plugin / "agents", "agents", "swept"),
            ]

        protected: list[tuple[str, set[Path]]] = []
        if harness == "antigravity":
            # A source folder, or one item in it, may be a link to a place outside the checkout.
            read = (REPO, *(REPO / n for n in ("agents", "commands", "instructions", "skills")))
            moved = (p for top in read for p in top.glob("*")
                     if os.path.islink(p) and broken_link(p) != "dangling")
            # Writing or cleaning up among the live links reaches the sources or removes the links.
            live = (d for h in ALL_HARNESSES for d in self.link_dirs(h))
            protected = [
                ("this checkout", {Path(os.path.realpath(p)) for p in (REPO, *moved)}),
                ("a folder of live links into this checkout", {Path(os.path.realpath(d)) for d in live}),
            ]

        def overlap(real: Path, swept: bool) -> str | None:
            def same(ours: Path, source: Path) -> bool:
                try:
                    there = os.stat(source)
                except OSError:
                    return False
                try:
                    return os.path.samestat(os.stat(ours), there)
                except (FileNotFoundError, NotADirectoryError):
                    return False

            for what, places in protected:
                if any(same(p, s) for p in (real, *real.parents) for s in places):
                    return f"part of {what}"
                if swept and any(same(real, p) for s in places for p in s.parents):
                    return f"a directory containing {what}"
            return None

        def denied(p: Path, listed: bool) -> bool:
            if os.path.isdir(p):
                return not os.access(p, os.X_OK | (os.R_OK if listed else 0))
            return os.path.islink(p) and not broken_link(p)

        def enters_overlap(link: Path) -> bool:
            if overlap(Path(os.path.realpath(link.parent)), False):
                return False
            # A link above the plugins folder, such as a ~/.gemini in dotfiles, is shared.
            return (link.is_relative_to(plugin.parent)
                    or overlap(Path(os.path.realpath(link)), False) is not None)

        def unsafe_to_sweep(d: Path) -> tuple[Path, str] | None:
            # Direct children only: a checkout deeper down would need a full scan.
            for p in sorted(d.iterdir()) if d.is_dir() else []:
                if p.is_symlink():
                    continue
                if is_checkout(p):
                    return p, "another checkout"
                script = p / "scripts" / "sync.py"
                try:
                    os.stat(script)
                except PermissionError:
                    return p, "inaccessible"
                except OSError:
                    continue
                if not os.access(script, os.R_OK):
                    return p, "inaccessible"
            return None

        blocked: list[tuple[Path, Path, str]] = []
        for d, source, generated in dirs:
            for p in (*reversed(d.parents), d):
                reason = dir_problem(p)
                if not reason and generated and denied(p, p == d and generated == "swept"):
                    reason = "inaccessible"
                if reason:
                    found = (p, p, reason)
                    break
            else:
                links = [p for p in (*reversed(d.parents), d)
                         if os.path.islink(p) and not HOME.is_relative_to(p)]
                if checkout := leads_into_checkout(d, source):
                    blame = next((p for p in links
                                  if leads_into_checkout(p, source, d.relative_to(p))), None)
                    if blame is None and override and any(
                            leads_into_checkout(root, s) for s in ("instructions", source)):
                        blame = root
                    elif blame is None:
                        around_home = Path(os.path.realpath(HOME)).is_relative_to(checkout)
                        blame = links[-1] if around_home and links else d
                    how = "linked to" if os.path.islink(blame) else "part of"
                    found = (root if blame == root else d, blame, f"{how} another checkout")
                elif generated:
                    swept = generated == "swept"
                    if what := overlap(Path(os.path.realpath(d)), swept):
                        blame = next((p for p in reversed(links) if enters_overlap(p)), d)
                    elif swept and (unsafe := unsafe_to_sweep(d)):
                        blame, what = unsafe
                        link = next((p for p in reversed(links) if p.is_relative_to(plugin)), None)
                        if link and what != "inaccessible":
                            blame, what = link, f"a directory containing {what}"
                    else:
                        continue
                    if os.path.islink(blame):
                        if not overlap(Path(os.path.realpath(blame)), False):
                            what = what.replace("part of", "a directory containing")
                        what = f"linked to {what.removeprefix('part of ')}"
                    found = (d, blame, what)
                else:
                    continue
            if not under(found[0], [b for b, _, _ in blocked]):
                blocked.append(found)

        for item in self.agy_files()[0] if harness == "antigravity" else ():
            f = plugin / item
            if broken_link(f) == "looping" or under(f, [b for b, _, _ in blocked]):
                continue
            try:
                what = overlap(Path(os.path.realpath(f)), False)
            except PermissionError:
                blocked.append((f, f, "inaccessible"))
                continue
            if not what:
                if os.path.isfile(f) and not os.access(f, os.R_OK):
                    blocked.append((f, f, "unreadable"))
                continue
            # Below a linked folder the file may be someone else's good link: blame the folder.
            if folder := next((p for p in f.parents if p.is_relative_to(plugin) and p.is_symlink()), None):
                inner = f.relative_to(folder)
                blocked.append((f.parent, folder, f"linked to a directory whose {inner} leads into this checkout"))
            elif os.path.islink(f):
                blocked.append((f, f, f"linked to {what.removeprefix('part of ')}"))
            else:
                blocked.append((f, f, what))
        return blocked

    def agy_files(self) -> tuple[list[str], list[str]]:
        """The files sync writes in the plugin, and the source agents it cannot read."""
        agents, unreadable = [], []
        for path in self.list_md("agents"):
            try:
                name, usable, *_ = self.agy_agent(path)
            except (OSError, ValueError):
                unreadable.append(path.name)
                continue
            if usable:
                agents.append(f"agents/{name}.md")
        commands = [f"skills/{cmd.stem}/SKILL.md" for cmd in self.list_md("commands")]
        return ["plugin.json", "mcp_config.json", "rules/AGENTS.md", *commands, *agents], unreadable

    def written_files(self, harness: str) -> list[Path]:
        if harness != "antigravity":
            return self.json_configs(harness)
        return [self.agy_plugin_dir() / item for item in self.agy_files()[0]]

    def blocked_files(self, harness: str, dirs: list[Path]) -> list[tuple[Path, Path, str]]:
        blocked = []
        for path in self.written_files(harness):
            if under(path, dirs):
                continue
            target = Path(os.path.realpath(path))
            bad = next((p for p in reversed(target.parents) if dir_problem(p)), None)
            if bad:
                blocked.append((path, path, f"linked under {bad}, which is {dir_problem(bad)}"))
            elif os.path.exists(target) and not os.path.isfile(target):
                what = "a directory" if os.path.isdir(target) else "not a regular file"
                blocked.append((path, path, what))
        return blocked

    def _link(self, links: list[tuple[Path, Path]]):
        for dst, src in links:
            self.ensure_symlink(dst, src)

    def _is_broken_link(self, link: Path) -> bool:
        # Counts a link into a locked folder too; Path.exists would raise on it before Python 3.14.
        return os.path.islink(link) and not os.path.exists(link)

    def pi_old_roots(self) -> set[Path]:
        roots = set()
        for sk in self.list_skills():
            link = self.pi_dir() / "skills" / sk.name
            if self._is_broken_link(link):
                target = Path(os.readlink(link))
                if (
                    target.is_absolute()
                    and target.name == sk.name
                    and target.parent.name == "skills"
                ):
                    roots.add(target.parent.parent)
        return roots

    def pi_relocated(self, dst: Path, src: Path, old_roots: set[Path]) -> bool:
        return (
            self._is_broken_link(dst)
            and any(Path(os.readlink(dst)) == root / src.relative_to(REPO) for root in old_roots)
        )

    @staticmethod
    def harness_mcp(harness: str, servers: dict) -> dict:
        if harness == "antigravity":
            clean = {
                name: {k: v for k, v in spec.items() if k in AGY_ALLOWED_MCP_KEYS}
                for name, spec in servers.items()
            }
            return {name: spec for name, spec in clean.items() if spec}
        if harness == "pi":
            keys = ("command", "args", "env", "url", "headers")
            return {
                name: {k: v for k, v in spec.items() if k in keys} for name, spec in servers.items()
            }
        if harness == "opencode":
            shaped = {}
            for name, spec in servers.items():
                if "url" in spec:
                    entry = {"type": "remote", "url": spec["url"]}
                else:
                    cmd_list = [spec["command"]] + list(spec.get("args", []))
                    entry = {"type": "local", "command": cmd_list}
                    if "env" in spec:
                        entry["environment"] = spec["env"]
                shaped[name] = entry
            return shaped
        return servers

    def agy_agent(self, path: Path) -> tuple[str, bool, dict[str, str], str]:
        fm, body = self.split_frontmatter(path.read_text())
        name = fm.get("name") or path.stem
        return name, bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)), fm, body

    def claude_dir(self) -> Path:
        return self._config_dir("CLAUDE_CONFIG_DIR", HOME / ".claude")

    def claude_json_path(self) -> Path:
        # Claude Code reads $CLAUDE_CONFIG_DIR/.claude.json when the variable is set.
        if os.environ.get("CLAUDE_CONFIG_DIR"):
            return self.claude_dir() / ".claude.json"
        return HOME / ".claude.json"

    def pi_dir(self) -> Path:
        return self._config_dir("PI_CODING_AGENT_DIR", HOME / ".pi" / "agent")

    @staticmethod
    def agy_plugin_dir() -> Path:
        return HOME / ".gemini" / "config" / "plugins" / "dot-agents"

    @staticmethod
    def _config_dir(env: str, default: Path) -> Path:
        value = os.environ.get(env)
        return Path(value).expanduser() if value else default

    def repo_tilde_path(self, sub: str) -> str:
        p = REPO / sub
        try:
            return "~/" + str(p.relative_to(HOME))
        except ValueError:
            return str(p)

    def list_skills(self) -> list[Path]:
        d = REPO / "skills"
        if not d.is_dir():
            return []
        return sorted(
            p for p in d.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
        )

    def list_md(self, sub: str) -> list[Path]:
        d = REPO / sub
        if not d.is_dir():
            return []
        return sorted(p for p in d.iterdir() if p.is_file() and p.suffix == ".md")

    def load_canonical_mcp(self) -> dict:
        return self.load_json(REPO / "mcp.json").get("mcpServers", {})

    @staticmethod
    def split_frontmatter(text: str) -> tuple[dict[str, str], str]:
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.DOTALL)
        if not m:
            return {}, text
        raw_fm, body = m.group(1), m.group(2)
        fm: dict[str, str] = {}
        for line in raw_fm.splitlines():
            if ":" in line and not line.startswith((" ", "\t", "-")):
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip().strip('"').strip("'")
        return fm, body

    @staticmethod
    def yaml_quote(val: str) -> str:
        return json.dumps(val)

    # ------------------------------------------------------------------
    # 1. Antigravity
    # ------------------------------------------------------------------
    def sync_antigravity(self):
        self.log("[antigravity]")
        cfg_dir = HOME / ".gemini" / "config"

        # 1a. Symlink skills into ~/.agents/skills/ (live via symlinks; Antigravity
        # discovers symlinks there, whereas plugin skills/ ignores symlinks and
        # ~/.gemini/config/skills.json entries are not loaded). Also clean up any
        # legacy skills.json entry pointing to this repo.
        for d, links in self.dir_links("antigravity").items():
            self._link(links)
            self._prune_links(d)

        skills_json_path = cfg_dir / "skills.json"
        skills_cfg = {} if under(skills_json_path, self.skip_dirs) else self.load_json(skills_json_path)
        entries = skills_cfg.get("entries")
        if isinstance(entries, list):
            repo_skills = str((REPO / "skills").resolve())
            cleaned = []
            seen = set()
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    continue
                key = os.path.realpath(os.path.expanduser(entry["path"]))
                if key == repo_skills or key in seen:
                    continue
                seen.add(key)
                cleaned.append(entry)
            if skills_cfg.get("entries") != cleaned:
                skills_cfg["entries"] = cleaned
                self.write_json(skills_json_path, skills_cfg)

        # 1b. Generated plugin ~/.gemini/config/plugins/dot-agents/
        plugin_dir = self.agy_plugin_dir()
        self.write_json(plugin_dir / "plugin.json", AGY_PLUGIN)

        # 1c. mcp_config.json
        agy_servers = self.harness_mcp("antigravity", self.load_canonical_mcp())
        self.write_json(plugin_dir / "mcp_config.json", {"mcpServers": agy_servers})

        # 1d. rules/AGENTS.md (always_on AGENTS.md + on-demand pointer to REVIEW.md)
        agents_text = (REPO / "instructions" / "AGENTS.md").read_text()
        agents_text = agents_text.replace(
            "use the Bash tool with `run_in_background: true`",
            "run it as a background task",
        )
        review_path = REPO / "instructions" / "REVIEW.md"
        review_pointer = (
            "Before you review code or launch review subagents "
            "(including /simplify, /code-review, /full-review, and the review step of /orchestrate), "
            f"read `{review_path}` and follow it."
        )
        combined_rule = (
            "---\n"
            "trigger: always_on\n"
            "---\n\n"
            + agents_text.strip()
            + "\n\n"
            + review_pointer
            + "\n"
        )
        if len(combined_rule.encode("utf-8")) > 24000:
            self.warn(f"rules/AGENTS.md is {len(combined_rule.encode('utf-8'))} bytes (> 24 KB cap)")
        self.write_text(plugin_dir / "rules" / "AGENTS.md", combined_rule)

        # 1e. Commands -> plugin skills/<cmd>/SKILL.md
        cmd_skills_dir = plugin_dir / "skills"
        expected_cmds = set()
        for cmd_path in self.list_md("commands"):
            cmd_name = cmd_path.stem
            expected_cmds.add(cmd_name)
            fm, body = self.split_frontmatter(cmd_path.read_text())
            desc = fm.get("description") or f"Run the {cmd_name} workflow."
            body_clean = body.replace("$ARGUMENTS", "what the user asked for")
            skill_md = (
                "---\n"
                f"name: {cmd_name}\n"
                f"description: {self.yaml_quote(desc)}\n"
                "---\n\n"
                + body_clean.lstrip()
            )
            self.write_text(cmd_skills_dir / cmd_name / "SKILL.md", skill_md)

        # Clean up removed commands (or legacy symlinks) from plugin skills/
        for existing in self._entries(cmd_skills_dir):
            if existing.name not in expected_cmds:
                if existing.is_symlink():
                    self._unlink_stale(existing)
                else:
                    self._remove_stale(existing)

        # 1f. Subagents -> plugin agents/<name>.md
        agents_dir = plugin_dir / "agents"
        expected_agents = set()
        for ag_path in self.list_md("agents"):
            ag_name, usable, fm, body = self.agy_agent(ag_path)
            if not usable:
                self.warn(f"skipping agent {ag_path.name}: invalid name {ag_name!r}")
                continue
            expected_agents.add(f"{ag_name}.md")
            desc = fm.get("description") or f"{ag_name} subagent."
            raw_tools = fm.get("tools", "")
            if raw_tools:
                mapped: list[str] = []
                for t in re.split(r"[\s,\[\]]+", raw_tools):
                    for nt in CLAUDE_TOOL_MAP.get(t.strip(), []):
                        if nt not in mapped:
                            mapped.append(nt)
                tools = mapped or AGY_DEFAULT_TOOLS
            else:
                tools = AGY_DEFAULT_TOOLS
            tools_yaml = "[" + ", ".join(tools) + "]"
            ag_md = (
                "---\n"
                f"name: {ag_name}\n"
                f"description: {self.yaml_quote(desc)}\n"
                "subagent: true\n"
                "mainAgent: false\n"
                f"tools: {tools_yaml}\n"
                "---\n\n"
                + body.lstrip()
            )
            self.write_text(agents_dir / f"{ag_name}.md", ag_md)

        for existing in self._entries(agents_dir):
            if existing.name not in expected_agents:
                self._remove_stale(existing)

    # ------------------------------------------------------------------
    # 2. Claude Code
    # ------------------------------------------------------------------
    def sync_claude(self):
        self.log("[claude]")
        cdir = self.claude_dir()
        dirs = self.dir_links("claude")
        for links in dirs.values():
            self._link(links)
        for d in dirs:
            self._prune_links(d)
        self._link(self.file_links("claude"))

        # Merge MCP servers into .claude.json without touching other keys
        cjson_path = self.claude_json_path()
        cjson = self.load_json(cjson_path)
        servers = cjson.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
        changed = False
        for name, spec in self.harness_mcp("claude", self.load_canonical_mcp()).items():
            if servers.get(name) != spec:
                servers[name] = spec
                changed = True
        if changed:
            cjson["mcpServers"] = servers
            self.write_json(cjson_path, cjson)

        # Hooks: keep commits under the global git identity; ask before round.py post --submit; block @-attaching secrets files.
        settings_path = cdir / "settings.json"
        settings = self.load_json(settings_path)
        hooks = settings.setdefault("hooks", {})
        added = False
        for script, event, matcher, _ in CLAUDE_HOOKS:
            cmd, legacy = hook_commands(script)
            entries = hooks.setdefault(event, [])
            kept = [e for e in entries
                    if not any(h.get("command") == legacy for h in e.get("hooks", []))]
            if len(kept) != len(entries):
                entries[:], added = kept, True
            if any(h.get("command") == cmd for e in entries for h in e.get("hooks", [])):
                continue
            entry = {"hooks": [{"type": "command", "command": cmd}]}
            if matcher:
                entry["matcher"] = matcher
            entries.append(entry)
            added = True
        if added:
            self.write_json(settings_path, settings)

    # ------------------------------------------------------------------
    # 3. Codex
    # ------------------------------------------------------------------
    def sync_codex(self):
        self.log("[codex]")
        for d, links in self.dir_links("codex").items():
            self._link(links)
            self._prune_links(d)
        self._link(self.file_links("codex"))

    # ------------------------------------------------------------------
    # 4. Pi
    # ------------------------------------------------------------------
    def sync_pi(self):
        self.log("[pi]")
        pdir = self.pi_dir()
        old_roots = self.pi_old_roots()
        for d, links in self.dir_links("pi").items():
            self._link(links)
            self._prune_links(d)
        # Keep AGENTS.md and prompts links for fresh machines too.
        for dst, src in self.file_links("pi"):
            if self.pi_relocated(dst, src, old_roots):
                self.ensure_symlink(dst, src)
            elif os.path.lexists(dst):
                if not (dst.is_symlink() and Path(os.readlink(dst)) == src):
                    self.log(f"  skip {dst} (exists, not managed by dot-agents)")
            else:
                self.ensure_symlink(dst, src)

        mcp_path = pdir / "mcp.json"
        pmcp = self.load_json(mcp_path)
        raw_servers = pmcp.get("mcpServers")
        servers = raw_servers if isinstance(raw_servers, dict) else {}
        changed = not isinstance(raw_servers, dict)
        if "mcpServers" not in pmcp:
            # Migrate the legacy bare-root shape: server entries are dicts with
            # a command or url; other top-level keys are preserved.
            for name in list(pmcp):
                spec = pmcp[name]
                if isinstance(spec, dict) and ("command" in spec or "url" in spec):
                    servers[name] = pmcp.pop(name)
                    changed = True
        for name, pi_spec in self.harness_mcp("pi", self.load_canonical_mcp()).items():
            if servers.get(name) != pi_spec:
                servers[name] = pi_spec
                changed = True
        if changed:
            pmcp["mcpServers"] = servers
            self.write_json(mcp_path, pmcp)

    # ------------------------------------------------------------------
    # 5. OpenCode
    # ------------------------------------------------------------------
    def sync_opencode(self):
        self.log("[opencode]")
        odir = self.root("opencode")
        dirs = self.dir_links("opencode")
        for links in dirs.values():
            self._link(links)
        self._link(self.file_links("opencode"))
        for d in dirs:
            self._prune_links(d)

        oc_path = odir / "opencode.json"
        oc = self.load_json(oc_path)
        oc.setdefault("$schema", "https://opencode.ai/config.json")
        mcp = oc.get("mcp")
        if not isinstance(mcp, dict):
            mcp = {}
        servers = mcp.get("servers")
        if not isinstance(servers, dict):
            servers = {}
        changed = not isinstance(oc.get("mcp"), dict) or not isinstance(
            mcp.get("servers"), dict
        )
        # Migrate the deprecated direct mcp.<name> shape into mcp.servers.
        for name in list(mcp):
            if name == "servers":
                continue
            entry = mcp[name]
            if isinstance(entry, dict) and (
                "command" in entry or "url" in entry or "type" in entry
            ):
                servers[name] = entry
                del mcp[name]
                changed = True
        for name, entry in self.harness_mcp("opencode", self.load_canonical_mcp()).items():
            if servers.get(name) != entry:
                servers[name] = entry
                changed = True
        if changed or not oc_path.exists():
            mcp["servers"] = servers
            oc["mcp"] = mcp
            self.write_json(oc_path, oc)


def printable(name: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in name)


def os_reason(e: OSError) -> str:
    if e.errno == errno.ELOOP:
        return "looping"
    if isinstance(e, (PermissionError, NotADirectoryError)):
        return "inaccessible"
    raise e


def file_problem(path: Path, *, directory: bool = False) -> str | None:
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return "missing"
    except OSError as e:
        return os_reason(e)
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(mode):
        return "not a regular file"
    return None if os.access(path, os.R_OK) else "unreadable"


def link_problem(dst: Path, src: Path) -> str | None:
    try:
        mode = dst.lstat().st_mode
    except FileNotFoundError:
        return "missing"
    except OSError as e:
        return os_reason(e)
    try:
        dst.stat()
    except (FileNotFoundError, NotADirectoryError):
        return "dangling"
    except OSError as e:
        return os_reason(e)
    if not (Syncer.same_entry(dst, src) or (stat.S_ISLNK(mode) and dst.resolve() == src.resolve())):
        return "wrong target"
    leaf = dst / "SKILL.md" if src.parent == REPO / "skills" else dst
    problem = file_problem(leaf, directory=leaf == dst and src.is_dir())
    return {"unreadable": "inaccessible", "not a regular file": "wrong target"}.get(problem, problem)


def read_json_object(path: Path) -> tuple[dict | None, str | None]:
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return None, "not a regular file"
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "missing"
    except OSError as e:
        return None, "looping" if e.errno == errno.ELOOP else "unreadable"
    except (ValueError, RecursionError):
        return None, "invalid JSON"
    return (data, None) if isinstance(data, dict) else (None, "wrong type")


class Doctor:
    def __init__(self):
        self.syncer = Syncer(dry_run=True)
        self.findings: list[str] = []
        self.blocked: list[Path] = []

    def add(self, level: str, harness: str, text: str):
        self.findings.append(f"{level} {harness}: {text}")

    def run(self, targets: list[str]) -> int:
        for h in targets:
            try:
                self.check(h)
            except (OSError, ValueError, RuntimeError):
                var = OVERRIDES.get(h)
                hint = f"; check that {var} is a usable path" if var and os.environ.get(var) else ""
                self.add("ERROR", h, f"check — could not inspect this harness{hint}")
        sys.stdout.reconfigure(errors="replace")
        for line in self.findings:
            print(line)
        return int(any(line.startswith("ERROR ") for line in self.findings))

    def check(self, h: str):
        self.blocked = []
        try:
            installed = self.check_install(h)
            if h == "claude":
                self.check_claude(installed)
            elif h != "codex":
                self.check_configs(h, installed)
        finally:
            if h == "claude":
                self.check_private()

    @staticmethod
    def preview(h: str) -> str:
        return f"preview ./sync.sh --dry-run --only {h}, then ./sync.sh --only {h}"

    def check_install(self, h: str) -> bool:
        s = self.syncer
        root = s.root(h)
        blocked = s.blocked_dirs(h)
        self.blocked = [d for d, _, _ in blocked]
        for path, reason in dict.fromkeys((path, reason) for _, path, reason in blocked):
            self.add(
                "ERROR", h,
                f"managed links — {reason}: {self.dir_label(h, path)}; "
                f"{s.remedy(h, path, reason)} first, then {self.preview(h)}",
            )
        dirs = {d: pairs for d, pairs in s.dir_links(h).items() if not self.hidden(d)}
        files = [(dst, src) for dst, src in s.file_links(h) if not self.hidden(dst)]
        unusable = False
        if h == "pi":
            old_roots = s.pi_old_roots()
            managed = []
            for dst, src in files:
                if (
                    os.path.lexists(dst)
                    and os.path.realpath(dst) != os.path.realpath(src)
                    and not s.pi_relocated(dst, src, old_roots)
                    and not s.same_entry(dst, src)
                ):
                    reason = broken_link(dst)
                    fix = "fix or remove that link"
                    if not reason and not os.access(dst, os.R_OK):
                        reason, fix = "inaccessible", "fix the permissions on the way there"
                    unusable = unusable or bool(reason)
                    step = f"{fix} first, then {self.preview(h)}"
                    if reason == "dangling" and s.is_stale(dst):
                        self.add("ERROR", h, f"managed links — {reason}: {dst.name}; {step}")
                    elif reason:
                        self.add("WARN", h, f"{dst.name} — user-owned, but {reason}; {step}")
                    else:
                        self.add("WARN", h, f"{dst.name} — user-owned, not checked")
                else:
                    managed.append((dst, src))
            files = managed
        links = [*(pair for pairs in dirs.values() for pair in pairs), *files]
        problems: dict[str, list[str]] = {}
        for dst, src in links:
            if reason := link_problem(dst, src):
                problems.setdefault(reason, []).append(dst.relative_to(root).as_posix())

        generated, broken, unchecked = [], {}, False
        if h == "antigravity":
            plugin = s.agy_plugin_dir()
            generated, unreadable = s.agy_files()
            for name in unreadable:
                unchecked = True
                self.add(
                    "ERROR", h,
                    "generated plugin — unreadable in this checkout: "
                    f"agents/{printable(name)}; fix that file",
                )
            total = len(generated)
            generated = [item for item in generated if not self.hidden(plugin / item)]
            unchecked = unchecked or len(generated) < total
            for item in generated:
                if reason := file_problem(plugin / item):
                    reason = "unreadable" if reason == "inaccessible" else reason
                    broken.setdefault(reason, []).append(item)

        missing = len(problems.get("missing", [])) + len(broken.get("missing", []))
        installed = missing < len(links) + len(generated)
        if not installed and not blocked:
            self.add("ERROR", h, f"not installed — run ./sync.sh --only {h}")
            return False

        for d, pairs in dirs.items():
            expected = {dst.name for dst, _ in pairs}
            try:
                entries = sorted(d.iterdir())
            except PermissionError:
                problems.setdefault("inaccessible", []).append(d.name)
                continue
            except FileNotFoundError:
                continue
            for entry in entries:
                if entry.name in expected:
                    continue
                try:
                    if entry.is_symlink() and s.is_stale(entry):
                        problems.setdefault("stale", []).append(f"{d.name}/{printable(entry.name)}")
                except PermissionError:
                    problems.setdefault("inaccessible", []).append(f"{d.name}/{printable(entry.name)}")
                except (OSError, RuntimeError):
                    continue

        for reason, items in problems.items():
            step = self.preview(h)
            if reason in ("inaccessible", "looping"):
                step = f"fix the permissions or links on the way there, then {step}"
            self.add("ERROR", h, f"managed links — {reason}: {', '.join(items)}; {step}")
        if not problems and not blocked and not unusable:
            self.add("PASS", h, "managed links")
        for reason, items in broken.items():
            step = self.preview(h)
            if reason != "missing":
                step = f"fix access or move these aside, then {step}"
            self.add("ERROR", h, f"generated plugin — {reason}: {', '.join(items)}; {step}")
        if h == "antigravity" and not broken and not unchecked:
            self.add("PASS", h, "generated plugin")
        return installed

    def hidden(self, path: Path) -> bool:
        return under(path, self.blocked)

    def dir_label(self, h: str, d: Path) -> str:
        root = self.syncer.root(h)
        if d != root and d.is_relative_to(root):
            return d.relative_to(root).as_posix()
        var = OVERRIDES.get(h)
        if var and os.environ.get(var) and root.is_relative_to(d):
            return f"${var}" if d == root else f"a parent of ${var}"
        return "~" if HOME.is_relative_to(d) else f"~/{d.relative_to(HOME).as_posix()}"

    def config_error(self, h: str, label: str, problem: str, step: str | None = None):
        if step is None:
            resync = f"./sync.sh --only {h}"
            if problem == "missing":
                step = self.preview(h)
            elif problem == "not a regular file":
                step = f"move it aside, then {resync}"
            elif problem == "unreadable":
                step = f"restore read access to {label}, then {resync}"
            elif problem == "looping":
                step = f"fix or remove that link, then {resync}"
            else:
                step = f"fix {label} first, then {resync}"
        self.add("ERROR", h, f"config — {label} {problem}; {step}")

    @staticmethod
    def config_label(h: str, path: Path) -> str:
        var = OVERRIDES.get(h)
        if var and os.environ.get(var):
            return f"${var}/{path.name}"
        return f"~/{path.relative_to(HOME).as_posix()}"

    def read_config(self, h: str, path: Path, label: str, *, required: bool) -> dict | None:
        if self.hidden(path):
            return None
        data, problem = read_json_object(path)
        if problem and (required or problem != "missing"):
            self.config_error(h, label, problem)
        return data

    def canonical_mcp(self, h: str) -> dict | None:
        data, problem = read_json_object(REPO / "mcp.json")
        if data is not None:
            servers = data.get("mcpServers", {})
            if isinstance(servers, dict) and all(
                isinstance(spec, dict)
                and isinstance(spec.get("url" if "url" in spec else "command"), str)
                and isinstance(spec.get("args", []), list)
                and isinstance(spec.get("env", {}), dict)
                for spec in servers.values()
            ):
                return self.syncer.harness_mcp(h, servers)
            problem = "wrong type"
        step = "restore" if problem == "missing" else "fix"
        self.config_error(h, "mcp.json", problem, f"{step} mcp.json in this checkout")
        return None

    def check_mcp(self, h: str, data: dict, label: str, expected: dict | None, step: str | None = None):
        for key in ("mcp", "servers") if h == "opencode" else ("mcpServers",):
            data = data.get(key, {})
            if not isinstance(data, dict):
                self.config_error(h, label, "wrong type", step)
                return
        if expected is None:
            return
        if h == "antigravity":
            stale = any(not isinstance(data.get(name), dict) for name in expected)
        else:
            stale = any(data.get(name) != spec for name, spec in expected.items())
        if stale:
            self.config_error(h, label, "managed MCP entries missing or out of date", self.preview(h))

    def config_passed(self, h: str, before: int, installed: bool, *paths: Path):
        if installed and len(self.findings) == before and not any(map(self.hidden, paths)):
            self.add("PASS", h, "config")

    def check_configs(self, h: str, installed: bool):
        before = len(self.findings)
        expected = self.canonical_mcp(h)
        (path,) = self.syncer.json_configs(h)
        label = self.config_label(h, path)
        if h == "antigravity":
            self.read_config(h, path, label, required=False)
            plugin = self.syncer.agy_plugin_dir()
            for name in ("plugin.json", "mcp_config.json"):
                if self.hidden(plugin / name) or file_problem(plugin / name):
                    continue
                label = self.config_label(h, plugin / name)
                step = f"move it aside, then ./sync.sh --only {h}"
                data, problem = read_json_object(plugin / name)
                if data is None:
                    self.config_error(h, label, problem, step)
                elif name == "mcp_config.json":
                    self.check_mcp(h, data, label, expected, step)
                elif data.get("name") != AGY_PLUGIN["name"] or not all(
                    isinstance(data.get(key), str) for key in AGY_PLUGIN
                ):
                    self.config_error(h, label, "wrong type", step)
            paths = [path, plugin / "plugin.json", plugin / "mcp_config.json"]
        else:
            data = self.read_config(h, path, label, required=installed)
            if data is not None:
                self.check_mcp(h, data, label, expected if installed else None)
            paths = [path]
        self.config_passed(h, before, installed, *paths)

    def check_claude(self, installed: bool):
        before = len(self.findings)
        json_path, settings_path = self.syncer.json_configs("claude")
        json_label = self.config_label("claude", json_path)
        label = self.config_label("claude", settings_path)
        expected = self.canonical_mcp("claude")
        data = self.read_config("claude", json_path, json_label, required=installed and bool(expected))
        if data is not None:
            self.check_mcp("claude", data, json_label, expected if installed else None)

        settings = self.read_config("claude", settings_path, label, required=installed)
        hooks = {} if settings is None else settings.get("hooks", {})
        managed_events = {event for _, event, _, _ in CLAUDE_HOOKS}
        shaped: dict[str, list] = {}
        bad_events = set() if settings is not None else set(managed_events)
        if not isinstance(hooks, dict):
            self.config_error("claude", label, "wrong type")
            hooks, bad_events = {}, managed_events
        for n, (event, groups) in enumerate(hooks.items(), 1):
            name = event if event in PRINTABLE_HOOK_EVENTS else f"event {n}"
            if isinstance(groups, list) and all(
                isinstance(group, dict)
                and isinstance(group.get("hooks", []), list)
                and all(isinstance(hook, dict) for hook in group.get("hooks", []))
                for group in groups
            ):
                shaped[name] = groups
            elif event in managed_events:
                bad_events.add(event)
                self.config_error("claude", label, f"wrong type ({event})")
            else:
                self.add("WARN", "claude", f"config — {label} {name} hooks have the wrong type, not checked")
        self.config_passed("claude", before, installed, json_path, settings_path)

        disabled = settings is not None and settings.get("disableAllHooks") is True
        self.check_managed_hooks(installed, shaped, bad_events, label, disabled)
        self.check_user_hooks(shaped, label)

    def check_managed_hooks(
        self, installed: bool, shaped: dict, bad_events: set, label: str, disabled: bool
    ):
        roles: dict[str, list[tuple[str, str, str | None]]] = {}
        for script, event, matcher, role in CLAUDE_HOOKS:
            roles.setdefault(role, []).append((script, event, matcher))
        for role, registrations in roles.items():
            errors, unverified, unchecked, registered = [], [], False, False
            for script, event, matcher in registrations:
                if event in bad_events:
                    unchecked = True
                    continue
                command = hook_commands(script)[0]
                found = [
                    (group.get("matcher"), hook.get("type"), "if" in hook)
                    for group in shaped.get(event, [])
                    for hook in group.get("hooks", [])
                    if hook.get("command") == command
                ]
                registered = registered or bool(found)
                if not installed:
                    continue
                edit = f"remove that hook from {label}, then ./sync.sh --only claude"
                names = (matcher,) if matcher else SESSION_SOURCES if event == "SessionStart" else ("",)
                no_matcher = event == "UserPromptSubmit"  # it ignores any string
                usable = [
                    (matcher_matches("" if no_matcher and isinstance(m, str) else m, names), conditional)
                    for m, kind, conditional in found
                    if kind == "command"
                ]
                always = set().union(*(hit for hit, conditional in usable if hit and not conditional))
                ever = set().union(*(hit for hit, _ in usable if hit))
                if not found:
                    errors.append(f"not registered ({event}); {self.preview('claude')}")
                elif not usable:
                    errors.append(f"wrong hook type ({event}); {edit}")
                elif always >= set(names):
                    continue
                elif ever >= set(names):
                    # Claude Code evaluates "if" on tool events only and skips the hook elsewhere.
                    effect = (
                        "an if condition limits when it runs; check it by hand" if matcher
                        else f"it never runs with an if condition here; remove the if in {label}"
                    )
                    unverified.append(f"not verified ({event}): {effect}")
                elif any(hit is None for hit, _ in usable):
                    unverified.append(f"not verified ({event}): check its matcher by hand")
                else:
                    errors.append(f"wrong matcher ({event}); {edit}")
            script = registrations[0][0]
            if (installed or registered) and file_problem(REPO / "scripts" / script):
                errors.append(f"restore scripts/{script} (a readable file)")
            if disabled and (installed or registered):
                unverified.append(f"hooks are disabled in {label}; remove disableAllHooks")
            for error in errors:
                self.add("ERROR", "claude", f"{role} — {error}")
            for warning in unverified:
                self.add("WARN", "claude", f"{role} — {warning}")
            if installed and not errors and not unverified and not unchecked:
                self.add("PASS", "claude", role)

    def check_user_hooks(self, shaped: dict, label: str):
        ours = {hook_commands(script)[0] for script, *_ in CLAUDE_HOOKS}
        for name, groups in shaped.items():
            for g, group in enumerate(groups, 1):
                for n, hook in enumerate(group.get("hooks", []), 1):
                    command = hook.get("command")
                    if hook.get("type") != "command" or (isinstance(command, str) and command in ours):
                        continue
                    where = f"user hook ({label}, {name}, group {g}, hook {n})"
                    target = None
                    if isinstance(command, str) and not {"args", "shell"} & hook.keys():
                        target = hook_target(command)
                    if target is None:
                        self.add("WARN", "claude", f"{where} — not verified; check it by hand")
                        continue
                    path, access, args = target
                    try:
                        ok = stat.S_ISREG(os.stat(path).st_mode) and os.access(path, access)
                    except (OSError, ValueError):
                        ok = False
                    if not ok:
                        need = " (executable)" if access == os.X_OK else ""
                        self.add(
                            "ERROR", "claude",
                            f"{where} — target missing or unreadable; restore it{need} or edit that entry",
                        )
                    elif may_launch(path, args, access):
                        self.add("WARN", "claude", f"{where} — not verified; check what it launches by hand")

    def check_private(self):
        base = HOME / ".claude"
        complete = True
        for name, features in PRIVATE_FILES:
            if self.hidden(base / name):
                complete = False
            elif file_problem(base / name):
                complete = False
                note = ""
                if name == "hooks/pr_code_container.py":
                    note = "; do not run another author's PR code on the host instead"
                self.add("WARN", "claude", f"{features} unavailable — supply ~/.claude/{name}{note}")
        ship = REPO / "commands" / "ship-spec.md"
        if (
            os.environ.get("CLAUDE_CONFIG_DIR")
            and os.path.realpath(self.syncer.claude_dir()) != os.path.realpath(base)
            and ship.is_file()
        ):
            refs = re.findall(r"~/\.claude/((?:commands|skills)/[\w/-]+\.md)", ship.read_text())
            missing = [f"~/.claude/{ref}" for ref in dict.fromkeys(refs) if file_problem(base / ref)]
            if missing:
                complete = False
                self.add(
                    "WARN", "claude",
                    f"ship-spec unavailable — supply {', '.join(missing)} "
                    "(it reads these literal paths, not $CLAUDE_CONFIG_DIR)",
                )
        if complete:
            self.add("PASS", "claude", "private prerequisites")


def git(env: dict[str, str], *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], env=env, stdout=subprocess.PIPE, text=True, check=check
    )


def git_path(env: dict[str, str], *args: str) -> Path:
    return REPO / git(env, "rev-parse", *args).stdout.removesuffix("\n")


def activate_hooks_unless_customized(env: dict[str, str]):
    # Fails on an invalid .git, where git would fall through to an enclosing repository.
    git(env, "rev-parse", "--resolve-git-dir", ".git")
    if git(env, "rev-parse", "--is-bare-repository").stdout.strip() != "true":
        top = git_path(env, "--show-toplevel")
        if not top.samefile(REPO):
            raise OSError(f"{REPO} is not the top of a Git checkout, git uses {top}")
    # No --path-format=absolute: it resolves symlinks and would hide a symlinked hooks dir.
    hooks = git_path(env, "--git-path", "hooks")
    if hooks.resolve() == (REPO / ".githooks").resolve():
        return
    configured = git(env, "config", "--get", "core.hooksPath", check=False)
    if configured.returncode not in (0, 1):
        configured.check_returncode()
    if configured.returncode == 0 or hooks.is_symlink() or (
        hooks.exists() and any(not p.name.endswith(".sample") for p in hooks.iterdir())
    ):
        print(
            "WARNING: preserving existing Git hooks; dot-agents hooks not activated",
            file=sys.stderr,
        )
    else:
        git(env, "config", "--local", "core.hooksPath", ".githooks")


def setup_git():
    try:
        # Inherited GIT_DIR, GIT_CONFIG_* and the like would redirect git to another repo or config.
        local_vars = subprocess.run(
            ["git", "rev-parse", "--local-env-vars"], stdout=subprocess.PIPE, text=True, check=True
        ).stdout.split()
        env = {k: v for k, v in os.environ.items() if k not in local_vars}
        activate_hooks_unless_customized(env)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"error: failed to configure Git hooks: {e}", file=sys.stderr)
        raise SystemExit(1) from None

    # Mirror ~/.config/dot-agents/blocked-patterns into .git/info/blocked-patterns
    # so sandboxed commits inside the repo still enforce internal-name checks.
    blocklist_src = Path(
        os.environ.get(
            "DOT_AGENTS_BLOCKLIST",
            str(HOME / ".config" / "dot-agents" / "blocked-patterns"),
        )
    ).expanduser()
    if blocklist_src.is_file():
        try:
            common = git_path(env, "--git-common-dir")
            mirror = common / "info" / "blocked-patterns"
            content = blocklist_src.read_text()
            if not mirror.is_file() or mirror.read_text() != content:
                mirror.parent.mkdir(parents=True, exist_ok=True)
                mirror.write_text(content)
                os.chmod(mirror, 0o600)
        except (subprocess.CalledProcessError, OSError) as e:
            print(
                f"  WARNING: could not mirror blocked-patterns into .git/info: {e}",
                file=sys.stderr,
            )


def main():
    ap = argparse.ArgumentParser(description="Sync dot-agents to local harnesses.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("-n", "--dry-run", action="store_true", help="Show changes without writing")
    mode.add_argument(
        "--doctor", action="store_true",
        help="Report installation health and missing private files; changes nothing",
    )
    ap.add_argument(
        "--only",
        help=f"Comma-separated subset of harnesses ({','.join(ALL_HARNESSES)})",
    )
    args = ap.parse_args()

    if args.only is not None:
        targets = [h.strip() for h in args.only.split(",") if h.strip()]
        if not targets:
            ap.error("--only needs at least one harness")
    else:
        targets = ALL_HARNESSES
    unknown = [h for h in targets if h not in ALL_HARNESSES]
    if unknown:
        ap.error(f"Unknown harness(es): {', '.join(unknown)}")

    if args.doctor:
        sys.exit(Doctor().run(list(dict.fromkeys(targets))))

    syncer = Syncer(dry_run=True, quiet=not args.dry_run)
    # In the fixed order Antigravity writes before the others add links it could write through.
    targets = [h for h in ALL_HARNESSES if h in targets]
    blocked = []
    for h in targets:
        dirs = syncer.blocked_dirs(h)
        files = syncer.blocked_files(h, [d for d, _, _ in dirs])
        blocked += [(h, *found) for found in dirs + files]
    locked = [d for _, d, _, reason in blocked if reason == "inaccessible"]
    # Validate every JSON config up front so a bad file aborts before any write.
    syncer.load_json(REPO / "mcp.json")
    for h in targets:
        for path in syncer.json_configs(h):
            if not under(path, locked):
                syncer.load_json(path)
    level = "  WARNING" if args.dry_run else "error"
    for line in dict.fromkeys(
        f"{level}: {path} is {reason}; {syncer.remedy(h, path, reason)}, then preview and sync"
        for h, _, path, reason in blocked
    ):
        print(line, file=sys.stderr)
    if blocked and not args.dry_run:
        raise SystemExit(1)

    # A silent preview finds what would stop a real sync before anything is written.
    for h in targets:
        syncer.skip_dirs = [d for owner, d, _, reason in blocked
                            if owner == h and reason != "not a directory"]
        getattr(syncer, f"sync_{h}")()
    if args.dry_run:
        print("Done.")
        return
    for problem in dict.fromkeys(syncer.problems.values()):
        print(f"error: {problem}, then preview and sync", file=sys.stderr)
    if syncer.problems:
        raise SystemExit(1)

    if (REPO / ".git").exists():
        setup_git()

    syncer = Syncer()
    try:
        for h in targets:
            getattr(syncer, f"sync_{h}")()
    finally:
        if syncer.backed_up:
            print(f"\nBacked up {syncer.backed_up} existing item(s) to {syncer.backup_root}")
    print("Done.")


if __name__ == "__main__":
    main()
