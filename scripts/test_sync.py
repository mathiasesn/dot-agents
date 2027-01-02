"""Tests for sync.py and the git hooks. Run: python3 scripts/test_sync.py"""

import contextlib
import errno
import hashlib
import importlib.util
import itertools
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
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
SYNC = REPO / "scripts" / "sync.py"
ZERO = "0" * 40
ME, OTHER = "me@example.invalid", "other@example.invalid"
HOOK_WARNING = "WARNING: preserving existing Git hooks; dot-agents hooks not activated"
MISMATCH = "ERROR: pre-push: outgoing author differs from global user.email"
HOOK_FILES = (".githooks/pre-push", ".githooks/patterns.sh", "scripts/git_identity_hook.py")


def clean_env(**extra):
    drop = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR",
            "DOT_AGENTS_BLOCKLIST", "DOT_AGENTS_ALLOW_NO_BLOCKLIST")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in drop}
    return {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file", **extra}


def snapshot(root):
    out = {}
    for p in sorted(root.rglob("*")):
        mode = p.lstat().st_mode
        data = os.readlink(p) if stat.S_ISLNK(mode) else p.read_bytes() if stat.S_ISREG(mode) else None
        out[str(p.relative_to(root))] = (mode, data)
    return out


def git_state(base):
    return {k: v for k, v in snapshot(base).items()
            if not k.startswith("home") and not k.endswith("info/blocked-patterns")}


def write_hook(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 1\n")
    path.chmod(0o755)


def fake_git(directory, option, code):
    """A git that fails with code when it is given option."""
    directory.mkdir()
    git = directory / "git"
    git.write_text(f'#!/bin/sh\nfor a; do [ "$a" = {option} ] && exit {code}; done\n'
                   f'exec "{shutil.which("git")}" "$@"\n')
    git.chmod(0o755)


def python_3_9(test):
    python = shutil.which("python3.9")
    try:
        if python and subprocess.run([python, "-V"], capture_output=True, check=False).returncode:
            python = None  # A pyenv shim for a version that is not active.
    except OSError:
        python = None
    if not python and shutil.which("uv"):
        uv_env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "CONDA_PREFIX")}
        python = subprocess.run(["uv", "python", "find", "--system", "--no-project", "--no-config", "3.9"],
                                capture_output=True, text=True, check=False, env=uv_env).stdout.strip()
    if not python:
        test.skipTest("no Python 3.9")
    return python


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        for pattern in (
            "scripts/sync.py", "scripts/git_identity_hook.py", "scripts/address_review_post_hook.py", "scripts/ui_screenshot_hook.py", "scripts/secret_mention_hook.py", "mcp.json", "skills/*/SKILL.md", "instructions/*.md",
            "commands/*.md", "agents/*.md", "plugins/*.js", "workflows/*.js",
        ):
            for src in REPO.glob(pattern):
                dst = self.repo / src.relative_to(REPO)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    def sync(self, *args, env=None, ok=True, cwd=None, script=None, timeout=None, python=None):
        e = {k: v for k, v in os.environ.items()
             if not k.startswith("GIT_")
             and k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR")}
        e.update(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        e.update(env or {})
        r = subprocess.run(
            [python or sys.executable, str(script or self.repo / "scripts" / "sync.py"), *args],
            env=e, cwd=cwd, capture_output=True, text=True, check=False, timeout=timeout,
        )
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def git_env(self):
        """In a pre-commit hook in a linked worktree, GIT_DIR points git init at the real repo."""
        return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}

    def test_links_and_idempotent(self):
        self.sync()
        handoff = self.home / ".claude" / "skills" / "handoff"
        self.assertEqual(handoff.resolve(), self.repo / "skills" / "handoff")
        self.assertNotIn("link ", self.sync().stdout)

    def test_symlinked_parents_preserve_sources(self):
        claude = self.home / ".claude"
        claude.mkdir()
        sources = [self.repo / name for name in ("skills", "agents", "commands", "workflows")]
        for src in sources:
            (claude / src.name).symlink_to(src)
        (self.repo / "skills/handoff/SKILL.md").write_text("local edit")
        alias = self.repo / "skills/local-alias"
        alias.symlink_to("handoff")
        command = next((self.repo / "commands").glob("*.md"))
        second_name = self.repo / "other-command"
        os.link(command, second_name)

        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None
                    for src in sources for p in src.rglob("*") if not p.is_symlink()}

        before = snapshot()
        for args in (("--dry-run",), (), ()):
            result = self.sync("--only", "claude", *args)
            self.assertEqual(snapshot(), before)
            self.assertEqual(alias.readlink(), Path("handoff"))
            self.assertTrue(command.samefile(second_name))
            self.assertFalse((self.home / ".dot-agents-backup").exists())
            for src in sources:
                parent = claude / src.name
                self.assertEqual(parent.readlink(), src)
                self.assertNotIn(f"{parent}/", result.stdout)
        self.assertEqual((claude / "AGENTS.md").readlink(), self.repo / "instructions/AGENTS.md")

    def test_parent_alias_with_distinct_reported_identity(self):
        spec = importlib.util.spec_from_file_location("sync_under_test", SYNC)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.HOME = self.home
        source = self.repo / "alias-source"
        source.mkdir()
        (source / "file.md").write_text("local edit")
        (source / "link.md").symlink_to("file.md")
        (source / "directory").mkdir()
        (source / "directory" / "data").write_text("local edit")
        alias = self.home / "alias"
        alias.symlink_to(source, target_is_directory=True)
        resolve = Path.resolve
        samefile = Path.samefile

        def resolve_parent(path, *args, **kwargs):
            return path if path == alias else resolve(path, *args, **kwargs)

        def same_parent(path, other):
            return False if path == alias else samefile(path, other)

        syncer = module.Syncer()
        with (
            patch.object(Path, "resolve", resolve_parent),
            patch.object(Path, "samefile", same_parent),
        ):
            for name in ("file.md", "directory", "link.md"):
                syncer.ensure_symlink(alias / name, source / name)
        self.assertEqual(syncer.actions, [])
        self.assertEqual((source / "link.md").readlink(), Path("file.md"))
        self.assertFalse((source / "file.md").is_symlink())
        self.assertEqual((source / "file.md").read_text(), "local edit")
        self.assertFalse((source / "directory").is_symlink())
        self.assertEqual((source / "directory" / "data").read_text(), "local edit")
        self.assertFalse((self.home / ".dot-agents-backup").exists())

    def test_parent_identity_errors_propagate_after_correct_link_fast_path(self):
        spec = importlib.util.spec_from_file_location("sync_under_test", SYNC)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.HOME = self.home
        src = self.repo / "instructions" / "AGENTS.md"
        dst = self.home / "AGENTS.md"
        dst.symlink_to(src)
        syncer = module.Syncer()
        with patch.object(Path, "samefile", side_effect=PermissionError("denied")):
            syncer.ensure_symlink(dst, src)
            dst.unlink()
            dst.write_text("separate")
            with self.assertRaises(PermissionError):
                syncer.ensure_symlink(dst, src)
        self.assertEqual(dst.read_text(), "separate")
        self.assertEqual(syncer.actions, [])

    def test_unexpected_inspection_errors_propagate_in_preview(self):
        spec = importlib.util.spec_from_file_location("sync_under_test", SYNC)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        syncer = module.Syncer(dry_run=True)
        with patch.object(Path, "lstat", side_effect=OSError(errno.EIO, "io")):
            with self.assertRaises(OSError) as caught:
                syncer._can_inspect(self.home)
        self.assertEqual(caught.exception.errno, errno.EIO)

    def test_preview_continues_past_file_as_parent(self):
        codex = self.home / ".codex"
        codex.mkdir()
        skills = codex / "skills"
        skills.write_text("not a directory")
        result = self.sync("--dry-run", "--only", "codex")
        self.assertIn(f"cannot inspect {skills / 'handoff'}", result.stderr)
        self.assertNotIn(f"{skills}/", result.stdout)
        self.assertIn(str(codex / "AGENTS.md"), result.stdout)
        self.assertIn("Done.", result.stdout)
        result = self.sync("--only", "codex", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not a directory;", result.stderr)
        self.assertNotIn("Done.", result.stdout)
        self.assertEqual(skills.read_text(), "not a directory")

    def test_preview_continues_past_inaccessible_parent(self):
        locked = self.home / "locked"
        (locked / "skills").mkdir(parents=True)
        codex = self.home / ".codex"
        codex.mkdir()
        skills = codex / "skills"
        skills.symlink_to(locked / "skills")
        locked.chmod(0)
        try:
            try:
                skills.stat()
            except PermissionError:
                pass
            else:
                self.skipTest("chmod does not restrict this process")
            result = self.sync("--dry-run", "--only", "codex")
            self.assertIn(f"cannot inspect {skills / 'handoff'}", result.stderr)
            self.assertIn(f"cannot inspect {skills}:", result.stderr)
            self.assertNotIn(f"{skills}/", result.stdout)
            self.assertIn(str(codex / "AGENTS.md"), result.stdout)
            self.assertIn("Done.", result.stdout)
            result = self.sync("--only", "codex", ok=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PermissionError", result.stderr)
            self.assertNotIn("Done.", result.stdout)
            self.assertFalse((codex / "AGENTS.md").exists())
        finally:
            locked.chmod(0o700)

    def test_pruning_with_limited_directory_permissions(self):
        (self.repo / "skills").rename(self.repo / "unused-skills")
        codex = self.home / ".codex"
        skills = codex / "skills"
        skills.mkdir(parents=True)
        stale = skills / "stale"
        stale.symlink_to(self.repo / "skills/stale")
        for mode, blocked in ((0o100, skills), (0o400, stale)):
            with self.subTest(mode=oct(mode)):
                skills.chmod(mode)
                try:
                    if os.access(skills, os.R_OK | os.X_OK):
                        self.skipTest("chmod does not restrict this process")
                    preview = self.sync("--dry-run", "--only", "codex")
                    self.assertIn(f"cannot inspect {blocked}:", preview.stderr)
                    self.assertNotIn("unlink stale", preview.stdout)
                    self.assertIn(str(codex / "AGENTS.md"), preview.stdout)
                    result = self.sync("--only", "codex", ok=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("PermissionError", result.stderr)
                finally:
                    skills.chmod(0o700)
                self.assertTrue(stale.is_symlink())
                self.assertFalse((codex / "AGENTS.md").exists())

    def test_inaccessible_parent_is_not_source(self):
        repo = self.home / "minimal-repo"
        (repo / "scripts").mkdir(parents=True)
        (repo / "instructions").mkdir()
        shutil.copy2(SYNC, repo / "scripts" / "sync.py")
        (repo / "instructions" / "AGENTS.md").write_text("source")
        (repo / "instructions" / "REVIEW.md").write_text("not a directory")
        env = {"CODEX_HOME": str(repo / "instructions" / "REVIEW.md" / "..")}
        result = self.sync(
            "--only", "codex", script=repo / "scripts" / "sync.py", env=env, ok=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not a directory;", result.stderr)
        self.assertNotIn("Done.", result.stdout)
        self.assertEqual((repo / "instructions" / "AGENTS.md").read_text(), "source")

    def test_preview_continues_past_looped_parent(self):
        codex = self.home / ".codex"
        codex.mkdir()
        skills = codex / "skills"
        skills.symlink_to("skills")
        result = self.sync("--dry-run", "--only", "codex")
        self.assertIn(f"WARNING: {skills} is looping;", result.stderr)
        self.assertNotIn(f"{skills}/", result.stdout)
        self.assertIn(f"[dry-run] link {codex / 'AGENTS.md'} ->", result.stdout)
        self.assertIn("Done.", result.stdout)
        self.assertEqual(skills.readlink(), Path("skills"))

    def test_looping_links_do_not_stop_older_python(self):
        python = python_3_9(self)  # Path.resolve raises on a link loop before 3.13
        settings = self.home / ".claude" / "settings.json"
        skill = self.home / ".codex" / "skills" / "mine"
        plugins = self.home / ".gemini" / "config" / "skills.json"
        for p in (settings, skill, plugins):
            p.parent.mkdir(parents=True)
        settings.symlink_to(settings.name)
        skill.symlink_to(skill.name)
        entries = json.dumps({"entries": [{"path": str(skill)}, {"path": "~no-such-user/x"}]})
        plugins.write_text(entries)
        for harness, listed in (("claude", settings), ("codex", self.home / ".codex" / "AGENTS.md"),
                                ("antigravity", self.home / self.AGY / "plugin.json")):
            with self.subTest(harness):
                preview = self.sync("--dry-run", "--only", harness, python=python)
                self.assertIn(f"{listed}", preview.stdout)
                self.assertIn("Done.", preview.stdout)
                self.sync("--only", harness, python=python)
                self.assertTrue(listed.is_file())
        self.assertFalse(settings.is_symlink())
        self.assertEqual(skill.readlink(), Path(skill.name))
        self.assertEqual(plugins.read_text(), entries)

    def test_config_write_follows_link_but_not_into_a_loop(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir()
        dots = self.home / "dots"
        dots.mkdir()
        mine = dots / "settings.json"
        mine.write_text('{"mine": 1}')
        settings.symlink_to(mine)
        self.sync("--only", "claude")
        self.assertEqual(settings.readlink(), mine)
        self.assertEqual(json.loads(mine.read_text())["mine"], 1)
        self.assertIn("hooks", json.loads(mine.read_text()))

        settings.unlink()
        settings.symlink_to(dots / "new" / "settings.json")
        self.sync("--only", "claude")
        self.assertTrue(settings.is_symlink())
        self.assertIn("hooks", json.loads((dots / "new" / "settings.json").read_text()))

        settings.unlink()
        settings.symlink_to(dots / "a")
        (dots / "a").symlink_to("b")
        (dots / "b").symlink_to("a")
        for args, line in ((("--dry-run",), "[dry-run] write"), ((), "write")):
            self.assertIn(f"  {line} {settings} (was -> {dots / 'a'})\n",
                          self.sync(*args, "--only", "claude").stdout)
        self.assertEqual((dots / "a").readlink(), Path("b"))
        self.assertFalse(settings.is_symlink())
        self.assertIn("hooks", json.loads(settings.read_text()))

    def test_skills_json_entries_expand_home(self):
        config = self.home / ".gemini" / "config" / "skills.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"entries": [{"path": "~/mine"}, {"path": str(self.home / "mine")}]}))
        self.sync("--only", "antigravity")
        self.assertEqual(json.loads(config.read_text()), {"entries": [{"path": "~/mine"}]})

    def test_old_link_target_that_is_not_utf8(self):
        name = os.fsdecode(b"caf\xe9")
        settings = self.home / ".claude" / "settings.json"
        skill = self.home / ".claude" / "skills" / "handoff"
        skill.parent.mkdir(parents=True)
        try:
            (settings.parent / name).symlink_to(settings.name)
        except OSError:
            self.skipTest("this disk refuses names that are not UTF-8")
        settings.symlink_to(name)
        skill.symlink_to(name)
        env = {"PYTHONIOENCODING": "utf-8:strict"}
        for args in (("--dry-run",), ()):
            out = self.sync(*args, "--only", "claude", env=env).stdout
            self.assertIn(f"write {settings} (was -> caf?)", out)
            self.assertIn(f"{skill} (was -> caf?)", out)
            self.assertIn("Done.", out)

    def test_distinct_same_named_hard_links_are_replaced(self):
        codex = self.home / ".codex"
        codex.mkdir()
        src = self.repo / "instructions" / "AGENTS.md"
        dst = codex / "AGENTS.md"
        original = src.read_text()
        os.link(src, dst)
        self.sync("--only", "codex")
        self.assertEqual(dst.readlink(), src)
        self.assertEqual(src.read_text(), original)
        backups = list((self.home / ".dot-agents-backup").glob("*/.codex/AGENTS.md"))
        self.assertEqual([p.read_text() for p in backups], [original])
        self.assertTrue(backups[0].samefile(src))

    def test_distinct_leaf_symlink_to_source_is_relinked(self):
        codex = self.home / ".codex"
        codex.mkdir()
        src = self.repo / "instructions" / "AGENTS.md"
        dst = codex / "AGENTS.md"
        dst.symlink_to(os.path.relpath(src, codex))
        self.sync("--only", "codex")
        self.assertEqual(dst.readlink(), src)

    def test_dry_run_writes_nothing(self):
        self.sync("--dry-run")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_backups_outside_home_do_not_collide(self):
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        (out / "c").mkdir(), (out / "x").mkdir()
        (out / "c" / "AGENTS.md").write_text("mine-claude")
        (out / "x" / "AGENTS.md").write_text("mine-codex")
        self.sync("--only", "claude,codex",
                  env={"CLAUDE_CONFIG_DIR": str(out / "c"), "CODEX_HOME": str(out / "x")})
        texts = sorted(p.read_text() for p in (self.home / ".dot-agents-backup").rglob("AGENTS.md"))
        self.assertEqual(texts, ["mine-claude", "mine-codex"])

    def test_relative_config_backups_survive_multiple_runs(self):
        cwd = self.home / "work" / "nested"
        cwd.mkdir(parents=True)
        cfg = self.home / "cfg"
        cfg.mkdir()
        agents = cfg / "AGENTS.md"
        env = {"CODEX_HOME": "../../cfg"}
        agents.write_text("original")
        self.sync("--only", "codex", env=env, cwd=cwd)
        agents.unlink()
        agents.write_text("later")
        self.sync("--only", "codex", env=env, cwd=cwd)
        root = self.home / ".dot-agents-backup"
        backups = list(root.glob("*/cfg/AGENTS.md"))
        self.assertEqual(sorted(p.read_text() for p in backups), ["later", "original"])

    def test_backup_resolves_parent_without_following_leaf(self):
        real = self.home / "real"
        real.mkdir()
        alias = self.home / "alias"
        alias.symlink_to(real, target_is_directory=True)
        (real / "AGENTS.md").write_text("original")
        stale = self.home / ".gemini" / "config" / "plugins" / "dot-agents" / "agents" / "stale.md"
        stale.parent.mkdir(parents=True)
        stale.symlink_to(self.home / "missing")
        home_alias = self.home / "home-alias"
        home_alias.symlink_to(self.home, target_is_directory=True)
        self.sync("--only", "codex,antigravity",
                  env={"CODEX_HOME": str(alias), "HOME": str(home_alias)})
        root = self.home / ".dot-agents-backup"
        self.assertEqual([p.read_text() for p in root.glob("*/real/AGENTS.md")], ["original"])
        backup = next(root.iterdir()) / ".gemini/config/plugins/dot-agents/agents/stale.md"
        self.assertTrue(backup.is_symlink())
        self.assertEqual(backup.readlink(), self.home / "missing")

    def test_claude_json_follows_config_dir(self):
        cdir = self.home / "cc"
        self.sync("--only", "claude", env={"CLAUDE_CONFIG_DIR": str(cdir)})
        self.assertIn("mcpServers", json.loads((cdir / ".claude.json").read_text()))
        self.assertFalse((self.home / ".claude.json").exists())

    def test_git_config_failure_aborts_before_harness_writes(self):
        repo = self.home / "repo"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy2(SYNC, repo / "scripts" / "sync.py")
        shutil.copy2(REPO / "mcp.json", repo / "mcp.json")
        script = repo / "scripts" / "sync.py"
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"],
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", "-C", str(repo), "init", "-q"], env=env, check=True)
        (repo / ".git" / "config.lock").touch()
        result = self.sync("--only", "codex", script=script, ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not lock config file", result.stderr)
        self.assertIn("failed to configure Git hooks", result.stderr)
        self.assertNotIn("Done.", result.stdout)
        self.assertFalse((self.home / ".codex").exists())
        self.sync("--dry-run", "--only", "codex", script=script)
        self.assertFalse((self.home / ".codex").exists())

    def test_missing_git_and_archive_without_git(self):
        repo = self.home / "repo"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy2(SYNC, repo / "scripts" / "sync.py")
        shutil.copy2(REPO / "mcp.json", repo / "mcp.json")
        script = repo / "scripts" / "sync.py"
        env = {"PATH": str(self.home / "empty-path")}
        (repo / ".git").mkdir()
        result = self.sync("--only", "codex", script=script, env=env, ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed to configure Git hooks", result.stderr)
        self.assertFalse((self.home / ".codex").exists())
        self.sync("--dry-run", "--only", "codex", script=script, env=env)
        (repo / ".git").rename(repo / "not-git")
        self.sync("--only", "codex", script=script, env=env)
        self.assertTrue((self.home / ".codex" / "AGENTS.md").is_symlink())

    def test_bad_json_aborts_before_any_write(self):
        for bad in ("{bad", "[1,2]"):
            (self.home / ".claude.json").write_text(bad)
            r = self.sync("--only", "codex,claude", ok=False)
            self.assertEqual(r.returncode, 1)
            self.assertEqual((self.home / ".claude.json").read_text(), bad)
            self.assertFalse((self.home / ".codex").exists())

    def test_git_config_hooks_path_idempotent_and_mirrors_blocklist(self):
        repo = self.home / "repo"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy2(SYNC, repo / "scripts" / "sync.py")
        shutil.copy2(REPO / "mcp.json", repo / "mcp.json")
        script = repo / "scripts" / "sync.py"
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"],
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", "-C", str(repo), "init", "-q"], env=env, check=True)
        subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"], env=env, check=True)
        bl = self.home / ".config" / "dot-agents" / "blocked-patterns"
        bl.parent.mkdir(parents=True)
        bl.write_text("secret-host-[0-9]+\n")
        # Even with config.lock present, sync succeeds because hooksPath is already .githooks.
        (repo / ".git" / "config.lock").touch()
        fake_git(self.home / "old-git", "--path-format=absolute", 1)  # Git before 2.31
        old_git = {"PATH": f"{self.home / 'old-git'}{os.pathsep}{os.environ['PATH']}"}
        self.sync("--only", "codex", script=script, env=old_git)
        mirror = repo / ".git" / "info" / "blocked-patterns"
        self.assertEqual(mirror.read_text(), "secret-host-[0-9]+\n")
        self.assertEqual(mirror.stat().st_mode & 0o777, 0o600)
        bl.unlink()
        r = subprocess.run(["bash", "-c", '. "$1" && printf %s "$PATTERN"', "-", str(REPO / ".githooks" / "patterns.sh")],
                           cwd=repo, env={**env, **old_git}, capture_output=True, text=True, check=False)
        self.assertIn("secret-host-[0-9]+", r.stdout, r.stderr)

    def checkout(self, name, linked=False):
        base = self.home / name
        main, home = base / "repo", base / "home"
        blocklist = home / ".config" / "dot-agents" / "blocked-patterns"
        blocklist.parent.mkdir(parents=True)
        blocklist.write_text("secret-host-[0-9]+\n")
        (base / "gitconfig").touch()
        env = {"HOME": str(home), "GIT_CONFIG_GLOBAL": str(base / "gitconfig"),
               "DOT_AGENTS_BLOCKLIST": str(blocklist)}

        def git(*args, cwd=main):
            return subprocess.run(["git", *args], cwd=cwd, env=clean_env(**env), check=True,
                                  capture_output=True, text=True).stdout.strip()

        git("init", "-q", str(main), cwd=base)
        root = main
        if linked:
            root = base / "wt"
            git("-c", "user.name=t", "-c", f"user.email={ME}", "commit", "-q", "--allow-empty", "-m", "base")
            git("worktree", "add", "-q", str(root))
        c = SimpleNamespace(base=base, home=home, main=main, root=root, env=env, git=git)
        self.copy_sync(root)
        return c

    def copy_sync(self, root):
        (root / "scripts").mkdir(parents=True)
        shutil.copy2(SYNC, root / "scripts" / "sync.py")
        shutil.copy2(REPO / "mcp.json", root / "mcp.json")

    def sync_checkout(self, c, *args, ok=True, **env):
        return self.sync("--only", "codex", *args, script=c.root / "scripts" / "sync.py",
                         env={**c.env, **env}, cwd=c.base, ok=ok)

    def assert_preview_writes_nothing(self, c, **env):
        before = snapshot(c.base)
        self.sync_checkout(c, "--dry-run", **env)
        self.assertEqual(snapshot(c.base), before)

    def assert_synced(self, c, warned, **env):
        self.assert_preview_writes_nothing(c, **env)
        r = self.sync_checkout(c, **env)
        (self.assertIn if warned else self.assertNotIn)(HOOK_WARNING, r.stderr)
        self.assertIn("Done.", r.stdout)
        self.assertTrue((c.home / ".codex" / "AGENTS.md").is_symlink())
        mirror = c.main / c.git("rev-parse", "--git-common-dir") / "info" / "blocked-patterns"
        self.assertTrue(mirror.is_file(), "blocklist not mirrored into this checkout")
        self.assertEqual(mirror.read_text(), "secret-host-[0-9]+\n")

    def assert_hooks_error(self, c):
        self.assert_preview_writes_nothing(c)
        before = git_state(c.base)
        r = self.sync_checkout(c, ok=False)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("failed to configure Git hooks", r.stderr)
        self.assertNotIn("Done.", r.stdout)
        self.assertFalse((c.home / ".codex").exists())
        self.assertEqual(git_state(c.base), before)

    def test_preserve_git_hooks(self):
        for linked in (False, True):
            with self.subTest("unset activates", linked=linked):
                c = self.checkout(f"stock-{linked}", linked)
                self.assertTrue(list((c.main / ".git" / "hooks").glob("*.sample")))
                self.assert_synced(c, warned=False)
                self.assertEqual(c.git("config", "--local", "--get", "core.hooksPath"), ".githooks")
                before = (c.main / ".git" / "config").read_bytes()
                self.assert_synced(c, warned=False)
                self.assertEqual((c.main / ".git" / "config").read_bytes(), before)

        def move_hooks(c, target):
            hooks = c.main / ".git" / "hooks"
            hooks.rename(c.base / "stock-hooks")
            target.mkdir(exist_ok=True)
            hooks.symlink_to(target, target_is_directory=True)

        def custom(c):
            c.git("config", "core.hooksPath", ".custom")
            write_hook(c.root / ".custom" / "pre-push")

        def inherited(c):
            write_hook(c.base / "shared" / "pre-push")
            c.git("config", "--global", "core.hooksPath", str(c.base / "shared"))

        def worktree_scoped(c):
            c.git("config", "extensions.worktreeConfig", "true")
            c.git("config", "--worktree", "core.hooksPath", ".custom", cwd=c.root)
            write_hook(c.root / ".custom" / "pre-push")

        def symlinked_dir(c):
            write_hook(c.base / "dots" / "pre-push")
            move_hooks(c, c.base / "dots")

        def symlinked_hook(c):
            write_hook(c.base / "mine.sh")
            (c.main / ".git" / "hooks" / "pre-commit").symlink_to(c.base / "mine.sh")

        for name, linked, setup in (
            ("local", False, custom),
            ("inherited", False, inherited),
            ("worktree-scoped", True, worktree_scoped),
            ("dev-null", False, lambda c: c.git("config", "core.hooksPath", "/dev/null")),
            ("empty-value", False, lambda c: c.git("config", "core.hooksPath", "")),
            ("symlinked-dir", False, symlinked_dir),
            ("symlinked-empty-dir", False, lambda c: move_hooks(c, c.base / "empty")),
            ("pre-push", False, lambda c: write_hook(c.main / ".git" / "hooks" / "pre-push")),
            ("post-checkout", False, lambda c: write_hook(c.main / ".git" / "hooks" / "post-checkout")),
            ("symlinked-hook", False, symlinked_hook),
            ("common-hook-from-worktree", True, lambda c: write_hook(c.main / ".git" / "hooks" / "pre-push")),
        ):
            with self.subTest("preserved", case=name):
                c = self.checkout(name, linked)
                setup(c)
                before = git_state(c.base)
                self.assert_synced(c, warned=True)
                self.assertEqual(git_state(c.base), before)

        for name, scope, value in (("relative", "--local", ".githooks"), ("absolute", "--local", None),
                                   ("inherited-active", "--global", ".githooks")):
            with self.subTest("already active", case=name):
                c = self.checkout(name)
                write_hook(c.root / ".githooks" / "pre-commit")
                c.git("config", scope, "core.hooksPath", value or str(c.root / ".githooks"))
                before = git_state(c.base)
                self.assert_synced(c, warned=False)
                self.assertEqual(git_state(c.base), before)

        for name, redirect in (
            ("git-dir", lambda o: {"GIT_DIR": str(o / ".git"), "GIT_WORK_TREE": str(o)}),
            ("config-count", lambda o: {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath",
                                        "GIT_CONFIG_VALUE_0": str(o)}),
            ("config-file", lambda o: {"GIT_CONFIG": str(o / ".git" / "config")}),
            ("config-parameters", lambda o: {"GIT_CONFIG_PARAMETERS": f"'core.hooksPath'='{o}'"}),
        ):
            with self.subTest("redirected environment", case=name):
                c = self.checkout(f"redirect-{name}")
                other = c.base / "other"
                c.git("init", "-q", str(other))
                before = snapshot(other)
                self.assert_synced(c, warned=False, **redirect(other))
                self.assertEqual(snapshot(other), before)
                self.assertEqual(c.git("config", "--local", "--get", "core.hooksPath"), ".githooks")

        with self.subTest("empty .git nested in another repository"):
            c = self.checkout("nested")
            c.root = c.main / "sub"
            self.copy_sync(c.root)
            (c.root / ".git").mkdir()
            self.assert_hooks_error(c)

        for preset, linked in ((None, False), (".githooks", False), (None, True)):
            with self.subTest("core.bare checkout", preset=preset, linked=linked):
                c = self.checkout(f"bare-{preset}-{linked}", linked)
                if preset:
                    write_hook(c.root / preset / "pre-commit")
                    c.git("config", "core.hooksPath", preset)
                c.git("config", "core.bare", "true")
                self.assert_synced(c, warned=False)
                self.assertEqual(c.git("config", "--local", "--get", "core.hooksPath"), ".githooks")

        def git_file(c):
            c.git("init", "-q", "--separate-git-dir", str(c.base / "gitdir"))

        def git_symlink(c):
            (c.main / ".git").rename(c.base / "gitdir")
            (c.main / ".git").symlink_to(c.base / "gitdir", target_is_directory=True)

        for relocate in (git_file, git_symlink):
            for bare in ("false", "true"):
                with self.subTest("relocated git dir", layout=relocate.__name__, bare=bare):
                    c = self.checkout(f"{relocate.__name__}-{bare}")
                    relocate(c)
                    c.git("config", "core.bare", bare)
                    self.assert_synced(c, warned=False)
                    self.assertEqual(c.git("config", "--local", "--get", "core.hooksPath"), ".githooks")

        with self.subTest(".githooks beside the common git dir, not in this checkout"):
            c = self.checkout("main-hooks", linked=True)
            c.git("config", "core.hooksPath", str(c.main / ".githooks"))
            before = git_state(c.base)
            self.assert_synced(c, warned=True)
            self.assertEqual(git_state(c.base), before)

        with self.subTest("core.worktree elsewhere"):
            c = self.checkout("moved-worktree")
            (c.base / "other").mkdir()
            c.git("config", "core.worktree", str(c.base / "other"))
            self.assert_hooks_error(c)

        with self.subTest("failed config lookup"):
            c = self.checkout("bad-lookup")
            fake_git(c.base / "bin", "--get", 3)
            c.env["PATH"] = f"{c.base / 'bin'}{os.pathsep}{os.environ['PATH']}"
            self.assert_hooks_error(c)

        with self.subTest("empty .git nested in a core.bare repository"):
            c = self.checkout("nested-bare")
            c.git("config", "core.bare", "true")
            c.root = c.main / "sub"
            self.copy_sync(c.root)
            (c.root / ".git").mkdir()
            self.assert_hooks_error(c)

        with self.subTest("unreadable config"):
            c = self.checkout("bad-config")
            with (c.main / ".git" / "config").open("a") as f:
                f.write("[broken\n")
            self.assert_hooks_error(c)

        with self.subTest("unreadable hooks directory"):
            c = self.checkout("locked-hooks")
            hooks = c.main / ".git" / "hooks"
            hooks.chmod(0)
            try:
                if not os.access(hooks, os.R_OK):  # root can read it anyway
                    self.assert_hooks_error(c)
            finally:
                hooks.chmod(0o755)

    def test_antigravity_skills_and_review_pointer(self):
        cfg = self.home / ".gemini" / "config" / "skills.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"entries": [
            {"path": 5}, {"path": "/nonexistent/x"}, {"path": str(self.repo / "skills")}]}))
        stale = self.home / ".agents" / "skills" / "old-skill"
        stale.parent.mkdir(parents=True)
        stale.symlink_to(self.repo / "skills" / "old-skill")
        external = self.home / ".agents" / "skills" / "twg"
        external.symlink_to(self.home / "elsewhere" / "twg")
        self.sync("--only", "antigravity")
        self.sync("--only", "antigravity")
        # Legacy repo skills entry removed from skills.json; unrelated entry kept.
        paths = [e["path"] for e in json.loads(cfg.read_text())["entries"]]
        self.assertEqual(paths, ["/nonexistent/x"])
        # Skills are symlinked into ~/.agents/skills/; stale repo links pruned; external links kept.
        self.assertEqual((self.home / ".agents" / "skills" / "handoff").resolve(), self.repo / "skills" / "handoff")
        self.assertFalse(stale.exists() or stale.is_symlink())
        self.assertTrue(external.is_symlink())
        # REVIEW.md is referenced on-demand rather than inlined into always_on rules/AGENTS.md.
        plugin = self.home / ".gemini" / "config" / "plugins" / "dot-agents"
        rule = (plugin / "rules" / "AGENTS.md").read_text()
        self.assertIn("instructions/REVIEW.md", rule)
        self.assertNotIn("## Live test is mandatory", rule)

    def test_pi_links_distinct_names_in_same_parent(self):
        self.sync("--only", "pi", env={"PI_CODING_AGENT_DIR": str(self.repo)})
        self.assertEqual((self.repo / "prompts").readlink(), self.repo / "commands")

    def test_pi_repairs_links_after_repo_moves(self):
        old = self.home / "old"
        (old / "scripts").mkdir(parents=True)
        (old / "skills" / "handoff").mkdir(parents=True)
        (old / "instructions").mkdir()
        (old / "commands").mkdir()
        shutil.copy2(SYNC, old / "scripts" / "sync.py")
        shutil.copy2(REPO / "mcp.json", old / "mcp.json")
        (old / "skills" / "handoff" / "SKILL.md").write_text("skill")
        (old / "instructions" / "AGENTS.md").write_text("instructions")
        self.sync("--only", "pi", script=old / "scripts" / "sync.py")
        new = self.home / "new"
        old.rename(new)
        pi = self.home / ".pi" / "agent"
        self.sync("--dry-run", "--only", "pi", script=new / "scripts" / "sync.py")
        self.assertFalse((pi / "AGENTS.md").exists())
        self.sync("--only", "pi", script=new / "scripts" / "sync.py")
        self.assertEqual((pi / "AGENTS.md").resolve(), new / "instructions" / "AGENTS.md")
        self.assertEqual((pi / "prompts").resolve(), new / "commands")
        self.assertEqual((pi / "skills" / "handoff").resolve(), new / "skills" / "handoff")

    def test_pi_preserves_custom_paths(self):
        pi = self.home / ".pi" / "agent"
        (pi / "skills").mkdir(parents=True)
        (pi / "skills" / "handoff").symlink_to(self.home / "old" / "skills" / "handoff")
        agents = pi / "AGENTS.md"
        prompts = pi / "prompts"
        agents.symlink_to(self.home / "unrelated" / "instructions" / "AGENTS.md")
        prompts.symlink_to(self.home / "old" / "custom-commands")
        self.sync("--only", "pi")
        self.assertEqual(agents.readlink(), self.home / "unrelated" / "instructions" / "AGENTS.md")
        self.assertEqual(prompts.readlink(), self.home / "old" / "custom-commands")
        prompts.unlink()
        custom = self.home / "custom"
        custom.mkdir()
        prompts.symlink_to(custom)
        skill = pi / "skills" / "handoff"
        skill.unlink()
        skill.symlink_to(self.home / "old" / "skills" / "handoff")
        self.sync("--only", "pi")
        self.assertEqual(prompts.readlink(), custom)
        agents.unlink()
        prompts.unlink()
        agents.write_text("custom instructions")
        prompts.mkdir()
        self.sync("--only", "pi")
        self.assertEqual(agents.read_text(), "custom instructions")
        self.assertTrue(prompts.is_dir())
        self.assertFalse(prompts.is_symlink())

    def test_relink_logs_old_target(self):
        link = self.home / ".codex" / "skills" / "handoff"
        link.parent.mkdir(parents=True)
        link.symlink_to("/elsewhere")
        self.assertIn("was -> /elsewhere", self.sync("--only", "codex").stdout)

    def test_hooks_wired_once(self):
        shutil.copy2(REPO / "sync.sh", self.repo / "sync.sh")
        suite_stub = self.repo / "scripts" / "check.sh"

        def guarded(script):
            path = shlex.quote(str(self.repo.resolve() / "scripts" / script))
            return {"type": "command", "command": f"test ! -f {path} || python3 {path}"}

        managed = [
            ("SessionStart", None, guarded("git_identity_hook.py")),
            ("PreToolUse", "Bash", guarded("git_identity_hook.py")),
            ("PreToolUse", "Bash", guarded("address_review_post_hook.py")),
            ("PreToolUse", "Bash", guarded("ui_screenshot_hook.py")),
            ("UserPromptSubmit", None, guarded("secret_mention_hook.py")),
        ]
        for name in ("fresh", "seeded"):
            home = self.home / name
            ran = home / "ran"
            ran.mkdir(parents=True)

            def touch(marker, ran=ran):
                return f"touch {shlex.quote(str(ran / marker))}"

            suite_stub.write_text(f"#!/bin/sh\n{touch('suite')}\n")
            suite_stub.chmod(0o755)
            settings = home / ".claude" / "settings.json"
            unrelated, stop = {}, None
            if name == "seeded":
                unrelated = {"model": "x", "permissions": {"allow": ["Read(./docs/**)"]}}
                stop = [
                    {"hooks": [
                        {"type": "command", "command": touch("stop-z"), "timeout": 7, "if": "Bash(git *)"},
                        {"type": "command", "command": touch("stop-y")},
                    ]},
                    {"hooks": [{"type": "command", "command": touch("stop-a")}]},
                ]
                settings.parent.mkdir()
                settings.write_text(json.dumps({**unrelated, "hooks": {"Stop": stop}}))
            env = {"HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                   "PATH": os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin"))}
            for run in (1, 2):
                with self.subTest(home=name, sync=run):
                    r = subprocess.run(["./sync.sh", "--only", "claude"], cwd=self.repo, env=env,
                                       capture_output=True, text=True, check=False, timeout=60)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual([p.name for p in ran.iterdir()], [], "sync ran the suite or a user hook")
                    data = json.loads(settings.read_text())
                    hooks = data.pop("hooks")
                    self.assertEqual(data, unrelated)
                    if stop is None:
                        self.assertNotIn("Stop", hooks)
                    else:
                        self.assertEqual(hooks.pop("Stop"), stop)
                    self.assertEqual({event: len(groups) for event, groups in hooks.items()},
                                     {"SessionStart": 1, "PreToolUse": 3, "UserPromptSubmit": 1})
                    self.assertCountEqual(
                        [(event, group.get("matcher"), h)
                         for event, groups in hooks.items() for group in groups for h in group["hooks"]],
                        managed)

    def test_missing_hook_script_blocks_nothing(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        old = f"python3 {self.repo / 'scripts' / 'secret_mention_hook.py'}"  # pre-fix wiring
        settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": old}]}]}}))
        self.sync("--only", "claude")
        hooks = json.loads(settings.read_text())["hooks"]
        self.assertEqual(len(hooks["UserPromptSubmit"]), 1)
        for name in ("git_identity_hook.py", "address_review_post_hook.py", "ui_screenshot_hook.py", "secret_mention_hook.py"):
            (self.repo / "scripts" / name).unlink()
        for entries in hooks.values():
            for h in (h for e in entries for h in e["hooks"]):
                r = subprocess.run(h["command"], shell=True, input="{}", capture_output=True,
                                   text=True, check=False)
                self.assertEqual(r.returncode, 0, (h["command"], r.stderr))

    def test_secret_mention_hook(self):
        (self.home / ".env").write_text("K=v")
        (self.home / "innocent.txt").symlink_to(self.home / ".env")
        (self.home / "dotfiles").mkdir()
        (self.home / ".kube").symlink_to(self.home / "dotfiles")
        (self.home / "dotfiles" / "linked.yaml").symlink_to(self.home / "real.yaml")
        (self.home / "lib_rsa").mkdir()
        begin, putty = "-----" + "BEGIN", "PuTTY-User-Key-File-" + "3:"  # split, or the secret guard blocks this file
        body, end = "A" * 64 + "\n", "-----END PRIVATE KEY-----\n"
        pem, sample = f"{begin} PRIVATE KEY-----\n{body}{end}", f"{begin} PRIVATE KEY-----\n...\n{end}"
        legacy = f"{begin} RSA PRIVATE KEY-----\r\nProc-Type: 4,ENCRYPTED\r\nDEK-Info: x\r\n\r\n{body}"
        for name in ("work_ed25519", "bitbucket-rsa", "test_rsa", "plain"):
            (self.home / name).write_text(f"{begin} OPENSSH PRIVATE KEY-----\n{body}")
        for name, text in (("bag", f"Bag Attributes\n    x: 1\n{begin} PRIVATE KEY-----\n{body}"), ("putty", f"{putty} ecdsa-sha2-nistp256\nComment: x\n{body}"),
                           ("bundle", "certificate\n" * 1000 + f"{begin} PRIVATE KEY-----\n{body}"),
                           ("legacy", legacy), ("gcp.json", json.dumps({"private_key": pem})), ("legacy.json", json.dumps({"k": legacy})),
                           ("indented.yaml", "key: |\n  " + pem.replace("\n", "\n  ")), ("quoted", f'KEY="{pem}"'),
                           ("spaces", pem.replace("KEY-----\n", "KEY-----   \n", 1)),
                           ("pgp", f"{begin} PGP PRIVATE KEY BLOCK-----\n" + "Comment: x\n" * 9 + f"\n{body}"),
                           ("short.md", sample.replace("...", "yourkeyhere")), ("path.md", sample + "src/" * 20),
                           ("far.py", f'KEY = "{begin} PRIVATE KEY"\n' + "x = 1\n" * 500 + body),
                           ("far2.py", f"{begin} PRIVATE KEY-----\n" + "x = 1\n" * 500 + body),
                           ("bom", f"\N{ZERO WIDTH NO-BREAK SPACE}{begin} RSA PRIVATE KEY-----\n{body}"),
                           ("a#b", f"{begin} PRIVATE KEY-----\n{body}"),
                           ("doc.md", f"```\n{begin} PRIVATE KEY-----\n...\n```\n")):
            (self.home / name).write_text(text, encoding="utf-8")
        (self.home / "parser.py").write_text(f'KEY = "{begin} PRIVATE KEY-----"\n')
        blocked = ("sync @~/.bashrc now", "see @app/.env.local.", "@~/.ssh/id_ed25519",
                   '@"~/.env"', '@"/home/u/my dir/.env"', 'x "@.env"', "[@.env]",
                   "what is in @.env?", "@.env!", "see @.bashrc!", '@.env"', "@~/.bashrc>",
                   "@.env.production.local", "@.envrc", "@.npmrc", "@.pypirc", "@.zshenv",
                   "@.zprofile", "@.bash_aliases", "@~/.kube/config", "@.docker/config.json",
                   "@~/.aws/config", "@~/.aws/credentials", "@~/.netrc", "@.git-credentials",
                   "@id_rsa", "@~/.ssh/github_ed25519", "@key.pem", "@secrets.yaml",
                   "@service-account.json", "@.ENV", "@.Bashrc", "@~/.BASHRC", "@innocent.txt",
                   "@.env#L1-20", "@.env#5", "@innocent.txt#L1", "@~/.ssh/work#L1-2", "@.env-prod", "@.env_local",
                   "@.env.bak", "@.netrc~", "@id_rsa.old", "@id_rsa.1", "@id_rsa.bak2",
                   "@/etc/ssh/ssh_host_ed25519_key", "@.kube/prod.yaml",
                   "@app/.kube/config-prod", "@work_ed25519", "@bitbucket-rsa", "@~/test_rsa", "@plain#L1",
                   "@.kube/linked.yaml", "@bag", "@putty", "@bom", "@bundle", "@legacy",
                   "@gcp.json", "@legacy.json", "@indented.yaml", "@quoted", "@spaces", "@pgp", "@a#b#L1", "@c#proj/.env#L1-20", "@.env#a#b",
                   "@app/.kube/config2", "@app/.kube/config-mapbox", "@keys/deploy-key", "@~/.ssh/keys/work", "@keys/deploy_key",
                   "@keys/github_ed25519", "@~/.zlogin", "@~/.bash_login", "@~/.kube/prod.yaml",
                   "@~/.config/gcloud/application_default_credentials.json", "@~/.azure/msal_token_cache.json")
        allowed = ("@~/.ssh/id_ed25519.pub", "fix @src/env.py", "read ~/.bashrc", "@.env.example",
                   "@.env.sample", "@src/user_credentials", "mail me@corp.env", "@~/.ssh/known_hosts",
                   "@.env.example#L1-5", "@.env-example", "@~/.ssh/config", "@~/.ssh/config.d/work",
                   "@~/.ssh/known_hosts.old", "@~/.ssh/keys/work.pub", "@src/app.py#L1-20", "@~/.kube/cache/x",
                   "@README.md#environment", "@src/primary_key.py", "@.environment",
                   "@app/.kube/deployment.yaml", "@lib/verify_ed25519", "@python-ecdsa", "@docs/why-not-rsa",
                   "@app/.kube/configmap.yaml", "@app/.kube/config-map.yml", "@app/.kube/config_maps", "@app/.kube/config-map2.yaml",
                   "@app/.kube/configure.sh", "@app/.kube/configMapGenerator.yaml", "@doc.md", "@short.md", "@path.md", "@far.py", "@far2.py", "@lib_rsa", "@parser.py", "@src/generate_rsa")
        for prompt, rc in [(p, 2) for p in blocked] + [(p, 0) for p in allowed]:
            r = subprocess.run([sys.executable, str(REPO / "scripts" / "secret_mention_hook.py")],
                               input=json.dumps({"prompt": prompt, "cwd": str(self.home)}),
                               env={**os.environ, "HOME": str(self.home)},
                               capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, rc, prompt)
        for raw in ('{"prompt": null}', '{"prompt": 123}', ""):
            r = subprocess.run([sys.executable, str(REPO / "scripts" / "secret_mention_hook.py")],
                               input=raw, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, (raw, r.stderr))

    def doctor(self, *args, rc=0, **kwargs):
        r = self.sync("--doctor", *args, ok=False, timeout=30, **kwargs)
        self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
        self.assertEqual(r.stderr, "")
        lines = r.stdout.splitlines()
        for line in lines:
            self.assertRegex(line, r"^(PASS|WARN|ERROR) (antigravity|claude|codex|pi|opencode): \S")
        for path in (self.home, self.repo):
            self.assertNotIn(str(path), r.stdout)
        return lines

    @staticmethod
    def found(lines, level, harness, *parts):
        return [x for x in lines
                if x.startswith(f"{level} {harness}: ") and all(p in x for p in parts)]

    def assert_line(self, lines, level, harness, *parts):
        self.assertTrue(self.found(lines, level, harness, *parts),
                        f"no {level} {harness} line with {parts} in:\n" + "\n".join(lines))

    @staticmethod
    def errors(lines):
        return [x for x in lines if x.startswith("ERROR ")]

    def tempdir(self, prefix=None):
        path = Path(tempfile.mkdtemp(prefix=prefix))
        self.addCleanup(shutil.rmtree, path)
        return path

    def fresh_home(self):
        self.home = self.tempdir()

    @contextlib.contextmanager
    def damaged(self, path):
        aside = path.with_name(path.name + ".aside")
        path.rename(aside)
        try:
            yield aside
        finally:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
            aside.rename(path)

    @contextlib.contextmanager
    def unreadable(self, path):
        mode = path.stat().st_mode & 0o777
        path.chmod(0)
        try:
            if os.access(path, os.R_OK):
                self.skipTest("chmod does not restrict this process")
            yield
        finally:
            path.chmod(mode)

    def test_doctor_readiness(self):
        lines = self.doctor("--only", "claude", rc=1)
        self.assertEqual(len(self.errors(lines)), 1, lines)
        self.assert_line(lines, "ERROR", "claude", "not installed", "./sync.sh --only claude")
        self.assertEqual(list(self.home.iterdir()), [])

        self.sync("--only", "claude")
        self.sync("--only", "claude")
        claude = self.home / ".claude"
        lines = self.doctor("--only", "claude")
        for feature in ("managed links", "config", "Git identity hook",
                        "Address-review submit hook", "Secret mention hook"):
            self.assert_line(lines, "PASS", "claude", feature)
        self.assertEqual(self.errors(lines), [])
        self.assertEqual(self.found(lines, "PASS", "claude", "private prerequisites"), [])
        guard = ("ship-spec", "address-review", "review-pr", "triage")
        private = {
            "TASK-CONTEXT.md": ("plan-task", "orchestrate", "full-review", "ship-spec", "handoff"),
            "hooks/pr_post_guard.py": guard,
            "hooks/block-destructive-git.py": guard,
            "hooks/pr_code_container.py": ("full-review", "review-pr", "blast-radius"),
            "evals/stage.sh": ("learn-from-prs",),
            "skills/claude-sync/SKILL.md": ("learn-from-prs",),
        }
        for name, features in private.items():
            with self.subTest(private=name):
                self.assert_line(lines, "WARN", "claude", "unavailable", f"supply ~/.claude/{name}", *features)
        self.assert_line(lines, "WARN", "claude", "~/.claude/hooks/pr_code_container.py",
                         "do not run another author's PR code on the host")
        for name, unaffected in (("evals/stage.sh", "ship-spec"), ("TASK-CONTEXT.md", "learn-from-prs")):
            self.assertEqual(self.found(lines, "WARN", "claude", f"~/.claude/{name}", unaffected), [])

        settings = claude / "settings.json"
        original = settings.read_bytes()
        added = f"group {len(json.loads(original)['hooks']['PreToolUse']) + 1}"

        def with_hooks(change, rc):
            data = json.loads(original)
            change(data["hooks"])
            settings.write_text(json.dumps(data))
            try:
                return self.doctor("--only", "claude", rc=rc)
            finally:
                settings.write_bytes(original)

        def add(*hooks, event="PreToolUse"):
            return lambda h: h.setdefault(event, []).append(
                {"matcher": "Bash", "hooks": list(hooks)})

        def command(text):
            return {"type": "command", "command": text}

        with self.subTest("registered private target is missing"):
            lines = with_hooks(add(command("python3 ~/.claude/hooks/pr_post_guard.py")), rc=1)
            self.assert_line(lines, "ERROR", "claude", "user hook", "~/.claude/settings.json",
                             "PreToolUse", added, "hook 1", "missing or unreadable")

        for name in private:
            path = claude / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# harmless fixture\n")
        lines = self.doctor("--only", "claude")
        self.assert_line(lines, "PASS", "claude", "private prerequisites")
        self.assertEqual([x for x in lines if not x.startswith("PASS ")], [])

        for script, role, other in (
            ("git_identity_hook.py", "Git identity hook", "Secret mention hook"),
            ("secret_mention_hook.py", "Secret mention hook", "Git identity hook"),
            ("address_review_post_hook.py", "Address-review submit hook", "Git identity hook"),
            ("ui_screenshot_hook.py", "UI screenshot hook", "Git identity hook"),
        ):
            path = self.repo / "scripts" / script
            with self.subTest(moved=script), self.damaged(path):
                lines = self.doctor("--only", "claude", rc=1)
                self.assert_line(lines, "ERROR", "claude", role, f"restore scripts/{script}")
                self.assertEqual(self.found(lines, "PASS", "claude", role), [])
                self.assert_line(lines, "PASS", "claude", other)
            with self.subTest(unreadable=script), self.unreadable(path):
                self.assert_line(self.doctor("--only", "claude", rc=1), "ERROR", "claude", role)

        def rename_event(old, new):
            return lambda h: h.setdefault(new, []).extend(h.pop(old))

        identity, secret = "Git identity hook", "Secret mention hook"
        cases = {
            "no SessionStart": (lambda h: h.pop("SessionStart"),
                                identity, "not registered", "SessionStart"),
            "no PreToolUse": (lambda h: h.pop("PreToolUse"),
                              identity, "not registered", "PreToolUse"),
            "no UserPromptSubmit": (lambda h: h.pop("UserPromptSubmit"),
                                    secret, "not registered", "UserPromptSubmit"),
            "wrong event": (rename_event("UserPromptSubmit", "Stop"),
                            secret, "not registered", "UserPromptSubmit"),
            "wrong matcher": (lambda h: h["PreToolUse"][0].update(matcher="Write"),
                              identity, "wrong matcher", "PreToolUse", "settings.json"),
            "wrong type": (lambda h: h["UserPromptSubmit"][0]["hooks"][0].update(type="prompt"),
                           secret, "type", "settings.json"),
        }
        for label, (change, role, *parts) in cases.items():
            with self.subTest(label):
                self.assert_line(with_hooks(change, rc=1), "ERROR", "claude", role, *parts)

        gone = self.home / "zz-absent"
        spaced = self.home / "my hooks"
        spaced.mkdir()
        (spaced / "there.py").write_text("")
        (spaced / "python3").write_text("")
        for text in (
            f"'{spaced}/python3' '{spaced}/there.py'",
            "python3 ~/.claude/hooks/zz-absent.py",
            f"{gone}/hook.sh --flag",
            f"bash {gone}/hook.sh",
            f"sh '{gone}/hook.sh'",
            f'python3 "{spaced}/zz-absent.py"',
            f"/usr/bin/env python3 {gone}/a.py",
            f"{gone}/bin/python3 '{spaced}/there.py'",
            f"/usr/bin/env {gone}/bin/python3 '{spaced}/there.py'",
            f"{gone}/bin/python3 -m there",
            f'"{spaced}/there.py"',
            f'python3 "{spaced}"',
            f"python3 {gone}/{chr(0xd800)}.py",
        ):
            with self.subTest(missing=text):
                lines = with_hooks(add(command(text)), rc=1)
                self.assert_line(lines, "ERROR", "claude", "user hook", added, "hook 1",
                                 "missing or unreadable")
                self.assertNotIn("zz-absent", "".join(lines))

        with self.subTest("second hook of a group"):
            ok = command(f'python3 "{spaced}/there.py"')
            lines = with_hooks(add(ok, command(f"python3 {gone}/a.py")), rc=1)
            self.assert_line(lines, "ERROR", "claude", "user hook", added, "hook 2")
            self.assertEqual(self.found(lines, "ERROR", "claude", "hook 1"), [])

        with self.subTest("event outside the vendor list"):
            lines = with_hooks(add(command(f"python3 {gone}/a.py"), event="MadeUpEvent"), rc=1)
            self.assert_line(lines, "ERROR", "claude", "user hook", "event ", "group 1", "hook 1")
            self.assertNotIn("MadeUpEvent", "".join(lines))

        with self.subTest("old registration of another checkout"):
            path = f"{gone}/scripts/secret_mention_hook.py"
            lines = with_hooks(add(command(f"test ! -f {path} || python3 {path}"),
                                   event="UserPromptSubmit"), rc=1)
            self.assertTrue(self.errors(lines), lines)

        for label, hook in (
            ("quoted path with spaces", command(f'python3 "{spaced}/there.py"')),
            ("option of an interpreted script", command(f'python3 "{spaced}/there.py" --strict')),
            ("interpreter by its full path", command(f"'{sys.executable}' '{spaced}/there.py'")
             if re.fullmatch(r"python(3(\.\d+)?)?", Path(sys.executable).name)
             else command(f"/bin/sh '{spaced}/there.py'")),
            ("prompt hook", {"type": "prompt", "prompt": "check it"}),
            ("non-command type with a command", {"type": "http", "command": f"python3 {gone}/a.py"}),
        ):
            with self.subTest(label):
                lines = with_hooks(add(hook), rc=0)
                self.assertEqual([x for x in lines if not x.startswith("PASS ")], [])

        missing = command(f"python3 {gone}/a.py")
        for hook in (
            command('"$HOOK_RUNNER" --check'),
            command('eval "$(cat somewhere)"'),
            command("test ! -f || || python3 ||"),
            command(f"test ! -f {gone}/a || python3 {gone}/b"),
            command('python3 "/nonexistent/$OTHER/x.py"'),
            command("python3 #/nonexistent.py"),
            command("python3 \0/nonexistent.py"),
            {**missing, "args": []},
            {**missing, "shell": "bash"},
        ):
            with self.subTest(opaque=hook):
                lines = with_hooks(add(hook), rc=0)
                self.assert_line(lines, "WARN", "claude", "user hook", added, "hook 1",
                                 "not verified")
                self.assertEqual(self.errors(lines), [])
                self.assertNotIn(hook["command"], "".join(lines))

    def test_doctor_selection_and_drift(self):
        every = ["antigravity", "claude", "codex", "pi", "opencode"]

        def not_installed(args, harnesses):
            lines = self.doctor(*args, rc=1)
            errors = self.errors(lines)
            self.assertEqual([x.split(":")[0] for x in errors],
                             [f"ERROR {h}" for h in harnesses], lines)
            for h in harnesses:
                self.assert_line(errors, "ERROR", h, "not installed", f"./sync.sh --only {h}")
            self.assertEqual({x.split()[1] for x in lines}, {f"{h}:" for h in harnesses})

        not_installed((), every)
        for h in every:
            with self.subTest(only=h):
                not_installed(("--only", h), [h])
        not_installed(("--only", "pi, codex,pi"), ["pi", "codex"])
        for args in (("-n",), ("--dry-run",), ("--only", ""), ("--only", ","),
                     ("--only", "bogus"), ("--only", "codex,bogus")):
            with self.subTest(usage=args):
                r = self.sync("--doctor", *args, ok=False, timeout=30)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertNotIn("unrecognized arguments: --doctor", r.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text("{bad")
        lines = self.doctor("--only", "claude", rc=1)
        self.assert_line(lines, "ERROR", "claude", "not installed")
        self.assert_line(lines, "ERROR", "claude", "config", "~/.claude/settings.json", "invalid JSON")

        self.fresh_home()
        bad = "~nosuchuser_xyz/x"
        unrelated = {"CLAUDE_CONFIG_DIR": bad, "PI_CODING_AGENT_DIR": bad}
        self.sync("--only", "codex", env=unrelated)
        self.doctor("--only", "codex", env=unrelated)
        self.sync("--dry-run", "--only", "codex", env=unrelated)
        (self.home / ".claude.json").write_text("{bad")
        self.doctor("--only", "codex")

        self.fresh_home()
        self.sync()
        lines = self.doctor()
        self.assertEqual(self.errors(lines), [])
        for h in every:
            self.assert_line(lines, "PASS", h, "managed links")
        self.assert_line(lines, "PASS", "antigravity", "generated plugin")
        for h in ("claude", "pi", "opencode"):
            self.assert_line(lines, "PASS", h, "config")
        self.assertEqual([x for x in lines if "user-owned" in x], [])
        self.assertEqual({x.split()[1] for x in self.doctor("--only", "opencode,codex")},
                         {"opencode:", "codex:"})

        for h, var in (("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME"),
                       ("pi", "PI_CODING_AGENT_DIR")):
            with self.subTest(unresolvable=var):
                lines = self.doctor("--only", f"{h},opencode", env={var: bad}, rc=1)
                self.assertTrue(self.found(lines, "ERROR", h), lines)
                self.assert_line(lines, "PASS", "opencode", "managed links")
                self.assertNotIn("nosuchuser", "".join(lines))

        for h, link, item in (
            ("antigravity", ".agents/skills/handoff", "skills/handoff"),
            ("claude", ".claude/agents/implementer.md", "agents/implementer.md"),
            ("codex", ".codex/AGENTS.md", "AGENTS.md"),
            ("pi", ".pi/agent/skills/handoff", "skills/handoff"),
            ("opencode", ".config/opencode/commands/ship-spec.md", "commands/ship-spec.md"),
        ):
            with self.subTest(broken=h), self.damaged(self.home / link):
                lines = self.doctor(rc=1)
                self.assert_line(lines, "ERROR", h, "managed links", "missing", item,
                                 f"--dry-run --only {h}")
                self.assertEqual(self.errors(lines), self.found(lines, "ERROR", h))
                for other in every:
                    if other != h:
                        self.assert_line(lines, "PASS", other, "managed links")

        claude = self.home / ".claude"
        for link, reason, target in (
            ("skills/handoff", "dangling", self.home / "nowhere"),
            ("skills/handoff", "looping", claude / "skills" / "handoff"),
            ("skills/handoff", "wrong target", self.repo / "skills" / "how"),
            ("workflows/full-review-fanout.js", "wrong target", self.repo / "mcp.json"),
        ):
            with self.subTest(link=link, reason=reason), self.damaged(claude / link):
                (claude / link).symlink_to(target)
                lines = self.doctor("--only", "claude", rc=1)
                self.assert_line(lines, "ERROR", "claude", "managed links", reason, link)
        for name in ("CLAUDE.md", "AGENTS.md", "REVIEW.md", "RTK.md"):
            with self.subTest(replaced=name), self.damaged(claude / name):
                (claude / name).write_text("mine")
                lines = self.doctor("--only", "claude", rc=1)
                self.assert_line(lines, "ERROR", "claude", "managed links", name)
        with self.subTest("inaccessible"), self.unreadable(claude / "workflows"):
            lines = self.doctor("--only", "claude", rc=1)
            self.assert_line(lines, "ERROR", "claude", "managed links", "inaccessible",
                             "workflows/full-review-fanout.js")

        with self.subTest("second checkout"):
            other = self.tempdir()
            shutil.copytree(self.repo, other, dirs_exist_ok=True)
            lines = self.doctor(script=other / "scripts" / "sync.py", rc=1)
            for h in every:
                self.assert_line(lines, "ERROR", h, "managed links", "wrong target", "skills/handoff")
            self.assertNotIn(str(other), "".join(lines))

        for h, directory in (("claude", ".claude/skills"), ("codex", ".codex/skills"),
                             ("antigravity", ".agents/skills")):
            with self.subTest(stale=h):
                stale = self.home / directory / "old-skill"
                external = self.home / directory / "external-skill"
                stale.symlink_to(self.repo / "skills" / "old-skill")
                external.symlink_to(self.home / "elsewhere" / "external-skill")
                lines = self.doctor("--only", h, rc=1)
                self.assert_line(lines, "ERROR", h, "managed links", "stale", "skills/old-skill")
                self.assertNotIn("external-skill", "".join(lines))
                stale.unlink()
                self.assertNotIn("external-skill", "".join(self.doctor("--only", h)))
                external.unlink()

        plugin = self.home / ".gemini" / "config" / "plugins" / "dot-agents"
        for name, item in (
            ("rules/AGENTS.md", "AGENTS.md"),
            ("skills/ship-spec/SKILL.md", "ship-spec"),
            ("agents/implementer.md", "implementer"),
            ("plugin.json", "plugin.json"),
            ("mcp_config.json", "mcp_config.json"),
        ):
            with self.subTest(missing=name), self.damaged(plugin / name):
                lines = self.doctor("--only", "antigravity", rc=1)
                self.assert_line(lines, "ERROR", "antigravity", "missing", item)
            with self.subTest(unreadable=name), self.unreadable(plugin / name):
                lines = self.doctor("--only", "antigravity", rc=1)
                self.assert_line(lines, "ERROR", "antigravity", "unreadable", item)
        with self.subTest("stale bytes"):
            (plugin / "rules" / "AGENTS.md").write_text("older text")
            self.doctor("--only", "antigravity")

        deep = b"[" * 200_000 + b"]" * 200_000
        configs = (
            ("claude", self.home / ".claude" / "settings.json", "~/.claude/settings.json"),
            ("claude", self.home / ".claude.json", "~/.claude.json"),
            ("claude", self.repo / "mcp.json", "mcp.json"),
            ("pi", self.home / ".pi" / "agent" / "mcp.json", "~/.pi/agent/mcp.json"),
            ("opencode", self.home / ".config" / "opencode" / "opencode.json",
             "~/.config/opencode/opencode.json"),
            ("antigravity", plugin / "plugin.json", "plugin.json"),
            ("antigravity", plugin / "mcp_config.json", "mcp_config.json"),
        )
        for h, path, label in configs:
            for content, problem in (
                (b"{bad", "invalid JSON"), (b"\xff\xfe{}", "invalid JSON"),
                (b"[1, 2]", "wrong type"), (deep, ""),
            ):
                with self.subTest(config=label, content=content[:8]), self.damaged(path):
                    path.write_bytes(content)
                    lines = self.doctor("--only", f"{h},codex", rc=1)
                    self.assert_line(lines, "ERROR", h, label, problem)
                    self.assert_line(lines, "PASS", h, "managed links")
                    self.assert_line(lines, "PASS", "codex", "managed links")
            with self.subTest(config=label, content="directory"), self.damaged(path):
                path.mkdir()
                lines = self.doctor("--only", h, rc=1)
                self.assert_line(lines, "ERROR", h, label, "not a regular file")
            with self.subTest(config=label, content="fifo"), self.damaged(path):
                os.mkfifo(path)
                lines = self.doctor("--only", h, rc=1)
                self.assert_line(lines, "ERROR", h, label, "not a regular file")
        for h, path, label in configs[:5]:
            with self.subTest(missing=label), self.damaged(path):
                lines = self.doctor("--only", h, rc=1)
                self.assert_line(lines, "ERROR", h, "config", label, "missing")
        with self.subTest("bad repo mcp.json without consumers"), self.damaged(self.repo / "mcp.json"):
            (self.repo / "mcp.json").write_text("{bad")
            self.doctor("--only", "codex")
        with self.subTest("legacy skills.json"):
            legacy = self.home / ".gemini" / "config" / "skills.json"
            legacy.write_text("{bad")
            lines = self.doctor("--only", "antigravity", rc=1)
            self.assert_line(lines, "ERROR", "antigravity", "skills.json", "invalid JSON")
            legacy.unlink()

        claude_settings, claude_json = configs[0][1], configs[1][1]
        pi_json, opencode_json, agy_mcp = configs[3][1], configs[4][1], configs[6][1]
        for h, path, data in (
            ("claude", claude_settings, {"hooks": []}),
            ("claude", claude_settings, {"hooks": {"PreToolUse": {}}}),
            ("claude", claude_settings, {"hooks": {"PreToolUse": [1]}}),
            ("claude", claude_settings, {"hooks": {"PreToolUse": [{"hooks": 1}]}}),
            ("claude", claude_settings, {"hooks": {"PreToolUse": [{"hooks": [1]}]}}),
            ("claude", claude_json, {"mcpServers": []}),
            ("claude", self.repo / "mcp.json", {"mcpServers": []}),
            ("pi", pi_json, {"mcpServers": 1}),
            ("opencode", opencode_json, {"mcp": []}),
            ("opencode", opencode_json, {"mcp": {"servers": []}}),
            ("antigravity", agy_mcp, {"mcpServers": []}),
        ):
            with self.subTest(nested=data, harness=h), self.damaged(path):
                path.write_text(json.dumps(data))
                lines = self.doctor("--only", h, rc=1)
                self.assert_line(lines, "ERROR", h, "wrong type")

        warnings = len(self.found(self.doctor("--only", "claude"), "WARN", "claude"))
        for event_value in ([1], 5):
            with self.subTest("malformed group in an event sync does not write", value=event_value):
                original = claude_settings.read_bytes()
                data = json.loads(original)
                data["hooks"]["PostToolUse"] = event_value
                claude_settings.write_text(json.dumps(data))
                lines = self.doctor("--only", "claude")
                self.assertGreater(len(self.found(lines, "WARN", "claude")), warnings, lines)
                self.assertEqual(self.errors(lines), [])
                claude_settings.write_bytes(original)

        for broken in ({"PreToolUse": 5}, {"PreToolUse": 5, "SessionStart": [1]}):
            with self.subTest("malformed managed events are named", events=list(broken)):
                lines = self.doctor_with_settings(lambda d, bad=broken: d["hooks"].update(bad), rc=1)
                for event in broken:
                    self.assertEqual(len(self.found(lines, "ERROR", "claude", "wrong type",
                                                    f"({event})")), 1, lines)
                self.assertEqual(self.found(lines, "PASS", "claude", "Git identity hook"), [])

        for h, path, keys in (
            ("claude", claude_json, ("mcpServers",)),
            ("pi", pi_json, ("mcpServers",)),
            ("opencode", opencode_json, ("mcp", "servers")),
        ):
            original = path.read_bytes()
            for change, rc in (("extra", 0), ("changed", 1), ("removed", 1)):
                with self.subTest(mcp=h, change=change):
                    data = json.loads(original)
                    servers = data
                    for key in keys:
                        servers = servers[key]
                    if change == "extra":
                        servers["my-own"] = {"command": "x", "env": {"TOKEN": "s3cret"}}
                    elif change == "changed":
                        servers["playwright"]["extra"] = "s3cret"
                    else:
                        del servers["playwright"]
                    path.write_text(json.dumps(data))
                    lines = self.doctor("--only", h, rc=rc)
                    if rc:
                        self.assert_line(lines, "ERROR", h, "config",
                                         "managed MCP entries missing or out of date")
                    for leak in ("playwright", "huggingface", "my-own", "s3cret"):
                        self.assertNotIn(leak, "".join(lines))
                    path.write_bytes(original)
        with self.subTest("antigravity entries need not be fresh"), self.damaged(agy_mcp):
            agy_mcp.write_text(json.dumps({"mcpServers": {
                "huggingface": {"url": "https://old.invalid"}, "playwright": {"command": "old"}}}))
            self.doctor("--only", "antigravity")
        with self.subTest("antigravity entries must be present"), self.damaged(agy_mcp):
            agy_mcp.write_text(json.dumps({"mcpServers": {}}))
            self.assertTrue(self.found(self.doctor("--only", "antigravity", rc=1), "ERROR", "antigravity"))

        self.fresh_home()
        (self.repo / "agents" / "file-stem.md").write_text("---\nname: renamed\n---\nbody\n")
        (self.repo / "agents" / "skipped.md").write_text("---\nname: ../skipped\n---\nbody\n")
        self.sync("--only", "antigravity")
        self.doctor("--only", "antigravity")

        self.fresh_home()
        out = self.tempdir()
        (out / "work").mkdir()
        env = {"CLAUDE_CONFIG_DIR": "../cc", "CODEX_HOME": "../cx", "PI_CODING_AGENT_DIR": "../pi"}
        only = ("--only", "claude,codex,pi")
        self.sync(*only, env=env, cwd=out / "work")
        lines = self.doctor(*only, env=env, cwd=out / "work")
        self.assertEqual(self.errors(lines), [])
        self.assert_line(lines, "WARN", "claude", "ship-spec", "~/.claude/skills/full-review/SKILL.md")
        self.assert_line(lines, "WARN", "claude", "supply ~/.claude/TASK-CONTEXT.md")
        (out / "cc" / "TASK-CONTEXT.md").write_text("x")
        self.assert_line(self.doctor(*only, env=env, cwd=out / "work"),
                         "WARN", "claude", "supply ~/.claude/TASK-CONTEXT.md")
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        self.assertEqual(len(self.errors(self.doctor(*only, env=env, cwd=elsewhere, rc=1))), 3)
        for path, label in (
            (out / "cc" / "settings.json", "$CLAUDE_CONFIG_DIR/settings.json"),
            (out / "cc" / ".claude.json", "$CLAUDE_CONFIG_DIR/.claude.json"),
            (out / "pi" / "mcp.json", "$PI_CODING_AGENT_DIR/mcp.json"),
        ):
            with self.subTest(label=label), self.damaged(path):
                path.write_text("{bad")
                lines = self.doctor(*only, env=env, cwd=out / "work", rc=1)
                self.assertTrue([x for x in lines if label in x and "invalid JSON" in x], lines)
                self.assertNotIn(str(out), "".join(lines))
        self.sync("--only", "codex", env={"CODEX_HOME": "~/cx2"})
        self.doctor("--only", "codex", env={"CODEX_HOME": "~/cx2"})

        self.fresh_home()
        (self.home / ".claude").mkdir()
        for name in ("skills", "agents", "commands", "workflows"):
            (self.home / ".claude" / name).symlink_to(self.repo / name)
        self.sync("--only", "claude")
        self.assert_line(self.doctor("--only", "claude"), "PASS", "claude", "managed links")

        self.fresh_home()
        old = self.home / "old-checkout"
        shutil.copytree(self.repo, old)
        self.sync("--only", "pi", script=old / "scripts" / "sync.py")
        new = self.home / "new-checkout"
        old.rename(new)
        lines = self.doctor("--only", "pi", script=new / "scripts" / "sync.py", rc=1)
        for item in ("skills/handoff", "AGENTS.md", "prompts"):
            self.assert_line(lines, "ERROR", "pi", "managed links", item)
        self.assertEqual(self.found(lines, "WARN", "pi", "user-owned"), [])

        self.fresh_home()
        self.sync("--only", "pi")
        pi = self.home / ".pi" / "agent"
        for label, make in (
            ("files", lambda: ((pi / "AGENTS.md").write_text("mine"), (pi / "prompts").mkdir())),
            ("external links", lambda: (
                (pi / "AGENTS.md").symlink_to(self.home / "unrelated" / "AGENTS.md"),
                (pi / "prompts").symlink_to(self.home / "old" / "custom-commands"))),
        ):
            with self.subTest(custom=label), self.damaged(pi / "AGENTS.md"), self.damaged(pi / "prompts"):
                make()
                lines = self.doctor("--only", "pi")
                for name in ("AGENTS.md", "prompts"):
                    self.assert_line(lines, "WARN", "pi", name, "user-owned")

        for name in ("AGENTS.md", "prompts"):
            path = pi / name
            for reason, level, target in (
                ("dangling", "WARN", self.home / "gone"), ("looping", "WARN", path),
                ("dangling", "ERROR", self.repo / "instructions" / "GONE.md"),
                ("dangling", "WARN", self.home / ".pi" / "agent" / "mcp.json" / "sub"),
                ("dangling", "ERROR", self.repo / "mcp.json" / "sub"),
            ):
                with self.subTest(broken=name, reason=reason, level=level), self.damaged(path):
                    path.symlink_to(target)
                    lines = self.doctor("--only", "pi", rc=int(level == "ERROR"))
                    self.assert_line(lines, level, "pi", name, reason, "fix or remove that link first")
                    self.assertEqual(self.found(lines, "PASS", "pi", "managed links"), [])

            locked = self.tempdir()
            (locked / name).mkdir()
            with self.subTest(denied=name), self.damaged(path), self.unreadable(locked):
                path.symlink_to(locked / name)
                lines = self.doctor("--only", "pi")
                self.assert_line(lines, "WARN", "pi", name, "user-owned, but inaccessible",
                                 "fix the permissions on the way there first")
                self.assertEqual(self.found(lines, "PASS", "pi", "managed links"), [])

    def test_doctor_missing_directory(self):
        self.sync("--only", "codex")
        with self.damaged(self.home / ".codex" / "skills"):
            lines = self.doctor("--only", "codex", rc=1)
            self.assert_line(lines, "ERROR", "codex", "managed links — missing: skills/")

    def test_doctor_empty_mcp_config(self):
        for content in ('{"mcpServers": {}}', "{}"):
            with self.subTest(content):
                self.fresh_home()
                (self.repo / "mcp.json").write_text(content)
                self.sync("--only", "claude,pi,opencode")
                lines = self.doctor("--only", "claude,pi,opencode")
                self.assert_line(lines, "PASS", "claude", "config")

    def test_doctor_looping_config(self):
        self.sync("--only", "claude")
        settings = self.home / ".claude" / "settings.json"
        with self.damaged(settings):
            settings.symlink_to(settings.name)
            lines = self.doctor("--only", "claude", rc=1)
            self.assert_line(lines, "ERROR", "claude", "~/.claude/settings.json looping",
                             "fix or remove that link")

    def test_doctor_read_only(self):
        base, scratch = self.tempdir(), self.tempdir()
        out = self.tempdir("CANARY-override-")
        repo = base / "it's a repo"
        shutil.copytree(self.repo, repo)
        self.repo = repo
        cc = out / "cc"
        env = {
            "CLAUDE_CONFIG_DIR": str(cc), "CODEX_HOME": str(out / "cx"),
            "PI_CODING_AGENT_DIR": str(out / "pi"),
            "DOT_AGENTS_BLOCKLIST": str(out / "blocklist"),
            "AUDIT_MARKER": str(scratch / "trapped"), "PYTHONDONTWRITEBYTECODE": "",
        }
        (out / "blocklist").write_text("CANARY_blocklist\n")
        cc.mkdir()
        for name in ("skills", "agents", "commands", "workflows"):
            (cc / name).symlink_to(repo / name)
        self.sync(env=env)

        for args in (("init", "-q"), ("config", "core.hooksPath", "other-hooks")):
            subprocess.run(["git", "-C", str(repo), *args], env=self.git_env(), check=True)
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "blocked-patterns").write_text("stale mirror\n")

        ran = scratch / "hook-ran"
        inert = f"open({str(ran)!r}, 'w').close()\n"
        for path in (repo / "scripts" / "git_identity_hook.py",
                     repo / "scripts" / "address_review_post_hook.py",
                     repo / "scripts" / "ui_screenshot_hook.py",
                     repo / "scripts" / "secret_mention_hook.py", out / "user_hook.py"):
            path.write_text(inert)

        private = [self.home / ".claude" / name for name in (
            "TASK-CONTEXT.md", "hooks/pr_post_guard.py", "hooks/block-destructive-git.py",
            "hooks/pr_code_container.py", "evals/stage.sh", "skills/claude-sync/SKILL.md")]
        for path in private:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("CANARY_private\n" + inert)

        def change(path, update):
            data = json.loads(path.read_text())
            update(data)
            path.write_text(json.dumps(data))

        def hook(command, event="PreToolUse"):
            return lambda d: d["hooks"].setdefault(event, []).append(
                {"matcher": "Bash", "hooks": [{"type": "command", "command": command}]})

        server = {"command": "CANARY_command", "env": {"TOKEN": "CANARY_token"}}
        change(cc / ".claude.json", lambda d: d["mcpServers"].update(CANARY_server=server))
        change(out / "pi" / "mcp.json", lambda d: d["mcpServers"].update(CANARY_server=server))
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        change(opencode, lambda d: d["mcp"]["servers"].update(CANARY_server=server))
        (self.home / ".gemini" / "config" / "skills.json").write_text(
            json.dumps({"entries": [{"path": "/CANARY_entry"}]}))
        settings = cc / "settings.json"
        change(settings, lambda d: d.update(env={"TOKEN": "CANARY_setting"}))
        change(settings, hook(f"python3 {out / 'user_hook.py'} CANARY_argument"))
        change(settings, lambda d: d["hooks"].update(CANARY_event=[]))

        launcher = scratch / "launcher.py"
        launcher.write_text(
            "import os, runpy, sys\n"
            "MARKER = os.environ['AUDIT_MARKER']\n"
            "TRAPPED = ('subprocess.', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn',\n"
            "           'os.fork', 'socket.')\n"
            "def trap(event, args):\n"
            "    if event.startswith(TRAPPED):\n"
            "        fd = os.open(MARKER, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)\n"
            "        os.write(fd, event.encode())\n"
            "        os._exit(97)\n"
            "sys.addaudithook(trap)\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )

        def launch(*args):
            return self.sync(str(repo / "scripts" / "sync.py"), *args, env=env,
                             script=launcher, ok=False, timeout=60)

        trapped = scratch / "trapped"
        r = launch("--only", "codex")
        self.assertEqual(r.returncode, 97, r.stdout + r.stderr)
        self.assertIn("subprocess.Popen", trapped.read_text())
        trapped.unlink()

        def snapshot():
            seen = {}
            for root in (self.home, out, base):
                paths = [root]
                for top, dirs, files in os.walk(root):
                    paths += [Path(top) / name for name in dirs + files]
                for path in paths:
                    st = path.lstat()
                    content = None
                    if path.is_symlink():
                        content = os.readlink(path)
                    elif path.is_dir():
                        content = sorted(os.listdir(path))
                    elif path.is_file():
                        content = path.read_bytes()
                    seen[path] = (st.st_mode, st.st_ino, st.st_mtime_ns, content)
            return seen

        def diagnose(rc):
            before = snapshot()
            r = launch("--doctor")
            self.assertFalse(trapped.exists(), trapped.exists() and trapped.read_text())
            self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
            self.assertFalse(ran.exists(), "a hook was run or imported")
            self.assertEqual(snapshot(), before)
            self.assertEqual(r.stderr, "")
            for leak in ("CANARY", str(repo), str(self.home)):
                self.assertNotIn(leak, r.stdout + r.stderr)
            return r.stdout.splitlines()

        with self.subTest("passing"):
            lines = diagnose(0)
            self.assertEqual(self.errors(lines), [])
            self.assert_line(lines, "PASS", "claude", "managed links")

        for path in private:
            path.unlink()
        change(settings, hook('"$CANARY_RUNNER" CANARY_opaque'))
        change(settings, lambda d: d["hooks"].update(CANARY_event=[1]))
        with self.subTest("warning"):
            lines = diagnose(0)
            self.assertEqual(self.errors(lines), [])
            self.assert_line(lines, "WARN", "claude", "not verified")
            self.assert_line(lines, "WARN", "claude", "supply ~/.claude/TASK-CONTEXT.md")

        change(settings, hook("python3 /nonexistent/CANARY_missing.py"))
        change(settings, lambda d: d["hooks"].update(CANARY_event=[]))
        change(settings, hook("python3 /nonexistent/CANARY_missing.py", event="CANARY_event"))
        change(cc / ".claude.json",
               lambda d: d["mcpServers"].update(playwright={"command": "CANARY_changed"}))
        opencode.write_text("{CANARY_invalid")
        link = out / "cx" / "AGENTS.md"
        link.unlink()
        link.symlink_to("/nonexistent/CANARY_target")
        with self.subTest("failing"):
            lines = diagnose(1)
            self.assert_line(lines, "ERROR", "claude", "user hook")
            self.assert_line(lines, "ERROR", "claude", "managed MCP entries")
            self.assert_line(lines, "ERROR", "codex", "managed links", "AGENTS.md")
            self.assert_line(lines, "ERROR", "opencode", "invalid JSON")
            self.assert_line(lines, "PASS", "pi", "managed links")

    def doctor_with_settings(self, change, rc=0):
        settings = self.home / ".claude" / "settings.json"
        original = settings.read_bytes()
        data = json.loads(original)
        change(data)
        settings.write_text(json.dumps(data))
        try:
            return self.doctor("--only", "claude", rc=rc)
        finally:
            settings.write_bytes(original)

    def test_annotations_stay_unevaluated_for_python_3_9(self):
        spec = importlib.util.spec_from_file_location("sync_under_test", SYNC)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.shell_words.__annotations__["return"], "list[str | None] | None")

    def test_doctor_matchers(self):
        self.sync("--only", "claude")

        def lines_for(event, matcher, rc):
            return self.doctor_with_settings(
                lambda d: d["hooks"][event][0].update(matcher=matcher), rc=rc)

        sources = "startup|resume|clear|compact|fork"
        for event, matcher in (
            *(("PreToolUse", m) for m in (
                "", "*", "Bash", "Edit|Bash", "Edit,Bash", "Edit, Bash", "Edit | Bash",
                ".*", "Bash.*", "^Bash$", "B.sh", "as.", "^(Write|Bash)$")),
            *(("UserPromptSubmit", m) for m in ("Bash", ".*", "foo", "(", "^Write$")),
            *(("SessionStart", m) for m in ("", "*", ".*", sources, sources.replace("|", ", "))),
        ):
            with self.subTest(covering=matcher, event=event):
                lines = lines_for(event, matcher, 0)
                self.assertEqual([x for x in lines if " hook" in x and not x.startswith("PASS ")], [])
        for event, matcher in (
            *(("PreToolUse", m) for m in (
                "Write", "bash", "BashOutput", "Bas", "Edit|Write", "Bash-x", "^Write$", "^ash",
                5, ["Bash"])),
            *(("SessionStart", m) for m in ("startup", "startup|resume", "^(startup|resume)$")),
            ("UserPromptSubmit", 5),
        ):
            with self.subTest(not_covering=matcher, event=event):
                self.assert_line(lines_for(event, matcher, 1), "ERROR", "claude",
                                 "wrong matcher", event)
        for matcher in ("(", "[", "(?<a>Bash)", "a{99999999999}", "(|)" * 40 + "x"):
            for event in ("PreToolUse", "SessionStart"):
                with self.subTest(unverifiable=matcher[:16], event=event):
                    lines = lines_for(event, matcher, 0)
                    self.assert_line(lines, "WARN", "claude", "Git identity hook",
                                     "not verified", event)
                    self.assertEqual(self.found(lines, "PASS", "claude", "Git identity hook"), [])
        # Python warns about this one; the warning must not reach stderr.
        lines_for("PreToolUse", "[[a]|Bash", 0)

        first, rest, cond = ("startup|resume", {}), "clear|compact|fork", {"if": "Bash(foo *)"}
        for registrations, rc, verdict in (
            ((first, (rest, {})), 0, None),
            ((("^(startup|resume)$", {}), ("clear, compact,fork", {})), 0, None),
            ((("(", {}), ("*", {})), 0, None),
            ((first, ("clear|compact", {})), 1, "wrong matcher"),
            ((first, (rest, {"type": "prompt"})), 1, "wrong matcher"),
            ((first, ("clear", cond)), 1, "wrong matcher"),
            ((first, (rest, cond)), 0, "never runs"),
            ((("startup|resume", cond), (rest, cond)), 0, "never runs"),
            ((first, ("(", {})), 0, "check its matcher by hand"),
            ((first, ("(", cond)), 0, "check its matcher by hand"),
        ):
            def split(data, registrations=registrations):
                command = data["hooks"]["SessionStart"][0]["hooks"][0]["command"]
                data["hooks"]["SessionStart"] = [
                    {"matcher": matcher, "hooks": [{"type": "command", "command": command, **keys}]}
                    for matcher, keys in registrations]

            with self.subTest(split=registrations):
                lines = self.doctor_with_settings(split, rc=rc)
                passed = self.found(lines, "PASS", "claude", "Git identity hook")
                self.assertEqual(bool(passed), verdict is None, lines)
                if verdict:
                    self.assert_line(lines, "ERROR" if rc else "WARN", "claude",
                                     "Git identity hook", verdict, "SessionStart")

    def test_matcher_cancels_its_alarm(self):
        spec = importlib.util.spec_from_file_location("sync_under_test", SYNC)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.matcher_matches("^Bash$", ("Bash",))
        left = signal.getitimer(signal.ITIMER_REAL)[0]
        signal.setitimer(signal.ITIMER_REAL, 0)
        self.assertEqual(left, 0)

    def test_doctor_switched_off_hooks(self):
        self.sync("--only", "claude")
        roles = ("Git identity hook", "Secret mention hook")

        def disabled(value=True, also=lambda d: None):
            def change(data):
                data["disableAllHooks"] = value
                also(data)
            return change

        lines = self.doctor_with_settings(disabled())
        for role in roles:
            self.assertEqual(len(self.found(lines, "WARN", "claude", role, "disabled",
                                            "~/.claude/settings.json")), 1, lines)
            self.assertEqual(self.found(lines, "PASS", "claude", role), [])
        for value in (False, "true", 1, None):
            with self.subTest(disableAllHooks=value):
                lines = self.doctor_with_settings(disabled(value))
                for role in roles:
                    self.assert_line(lines, "PASS", "claude", role)

        lines = self.doctor_with_settings(
            disabled(also=lambda d: d["hooks"].pop("PreToolUse")), rc=1)
        self.assert_line(lines, "ERROR", "claude", "Git identity hook", "not registered")
        lines = self.doctor_with_settings(disabled(also=lambda d: d["hooks"]["PreToolUse"].append(
            {"hooks": [{"type": "command", "command": "python3 /nonexistent/x.py"}]})), rc=1)
        self.assert_line(lines, "ERROR", "claude", "user hook", "missing or unreadable")
        script = self.repo / "scripts" / "secret_mention_hook.py"
        with self.damaged(script):
            lines = self.doctor_with_settings(disabled(), rc=1)
            self.assert_line(lines, "ERROR", "claude", "Secret mention hook", "restore")

        for event, role, other in (
            ("PreToolUse", *roles), ("SessionStart", *roles), ("UserPromptSubmit", *roles[::-1]),
        ):
            def conditional(data, event=event):
                data["hooks"][event][0]["hooks"][0]["if"] = "Bash(foo *)"

            with self.subTest(conditional=event):
                lines = self.doctor_with_settings(conditional)
                self.assert_line(lines, "WARN", "claude", role, "not verified", event,
                                 "limits when it runs" if event == "PreToolUse" else "never runs")
                self.assertEqual(self.found(lines, "PASS", "claude", role), [])
                self.assert_line(lines, "PASS", "claude", other)
                self.assertNotIn("foo", "".join(lines))

            def covered(data, event=event, conditional=conditional):
                group = json.loads(json.dumps(data["hooks"][event][0]))
                conditional(data)
                data["hooks"][event].append(group)

            with self.subTest(covered=event):
                self.assert_line(self.doctor_with_settings(covered), "PASS", "claude", role)

        def conditional_wrong_matcher(data):
            data["hooks"]["PreToolUse"][0]["matcher"] = "Write"
            data["hooks"]["PreToolUse"][0]["hooks"][0]["if"] = "Bash(foo *)"

        lines = self.doctor_with_settings(conditional_wrong_matcher, rc=1)
        self.assert_line(lines, "ERROR", "claude", "Git identity hook", "wrong matcher")

    def test_doctor_launchers(self):
        self.sync("--only", "claude")
        tools = self.home / "tools"
        tools.mkdir()

        def program(name, content, mode=0o755):
            path = tools / name
            path.write_bytes(content)
            path.chmod(mode)
            return path

        binary = program("binary", b"\x7fELF\x02\x01\x01\x00")
        script = program("script", b"#!/bin/sh\n")
        empty = program("empty", b"")
        plain = program("plain", b"\x7fELF", 0o644)

        def verdict(command, rc=0):
            lines = self.doctor_with_settings(lambda d: d["hooks"].setdefault("Stop", []).append(
                {"hooks": [{"type": "command", "command": command}]}), rc=rc)
            return [x for x in lines if "user hook" in x]

        for command in (f"{binary} /nonexistent/hook.sh", f"{binary} 5", f"{empty} --flag",
                        f"{script} tsx /nonexistent/hook.sh",
                        f"{script} tsx missing.ts", f"{script} no-such-package",
                        f"{script} --file=/nonexistent/hook.sh",
                        f"bash {script} /nonexistent/hook.sh", f"python3 {plain} /nonexistent/hook.py"):
            with self.subTest(launcher=command):
                (line,) = verdict(command)
                self.assertRegex(line, "^WARN .*not verified")
        for command in (str(binary), f"{script} --flag", str(script)):
            with self.subTest(silent=command):
                self.assertEqual(verdict(command), [])
        for command in (f"{plain} x", f"{tools}/absent x", f"{tools} x"):
            with self.subTest(broken=command):
                (line,) = verdict(command, rc=1)
                self.assertRegex(line, "^ERROR .*missing or unreadable")
        script.chmod(0o111)
        with self.subTest("unreadable"):
            if os.access(script, os.R_OK):
                self.skipTest("chmod does not restrict this process")
            (line,) = verdict(f"{script} x")
            self.assertRegex(line, "^WARN .*not verified")

    AGY = ".gemini/config/plugins/dot-agents"
    BLOCKABLE = (
        ("claude", ".claude", "~/.claude"),
        *(("claude", f".claude/{d}", d) for d in ("skills", "commands", "agents", "workflows")),
        ("codex", ".codex", "~/.codex"),
        ("codex", ".codex/skills", "skills"),
        ("pi", ".pi", "~/.pi"),
        ("pi", ".pi/agent", "~/.pi/agent"),
        ("pi", ".pi/agent/skills", "skills"),
        ("opencode", ".config", "~/.config"),
        ("opencode", ".config/opencode", "~/.config/opencode"),
        *(("opencode", f".config/opencode/{d}", d) for d in ("skills", "commands", "plugins")),
        ("antigravity", ".agents", "~/.agents"),
        ("antigravity", ".agents/skills", "skills"),
        *(("antigravity", p, f"~/{p}") for p in (
            ".gemini", ".gemini/config", AGY, f"{AGY}/rules", f"{AGY}/skills",
            f"{AGY}/skills/ship-spec", f"{AGY}/agents")),
    )
    OTHER_SOURCE = {"skills": "skills", "commands": "commands", "agents": "agents",
                    "workflows": "workflows", "rules": "instructions", "ship-spec": "skills/handoff"}

    @staticmethod
    def tree(*roots):
        found = {}
        for root in roots:
            for base, dirs, files in os.walk(root):
                for name in dirs + files:
                    p = Path(base) / name
                    found[str(p)] = (os.readlink(p) if p.is_symlink()
                                     else p.read_bytes() if p.is_file() else None)
        return found

    def other_checkout(self):
        other = self.tempdir()
        shutil.copytree(self.repo, other, dirs_exist_ok=True)
        (other / "skills" / "handoff" / "SKILL.md").write_text("the other checkout's")
        return other

    def refused(self, *args, **kwargs):
        r = self.sync(*args, ok=False, **kwargs)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.stdout, "")
        return r.stderr.splitlines()

    def previewed(self, *args, **kwargs):
        r = self.sync("--dry-run", *args, **kwargs)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("Done.", r.stdout)
        return r

    def test_blocked_directories(self):
        self.sync()
        installed = self.home
        other = self.other_checkout()
        (other / "skills" / "gone").symlink_to(self.repo / "skills" / "gone")
        (other / "agents" / "theirs.txt").write_text("theirs")
        theirs = self.tree(other)
        for harness, path, label in self.BLOCKABLE:
            for kind, reason in (("dangling", "dangling"), ("looping", "looping"),
                                 ("other", "linked to another checkout")):
                with self.subTest(path=path, kind=kind):
                    self.fresh_home()
                    shutil.copytree(installed, self.home, symlinks=True, dirs_exist_ok=True)
                    link = self.home / path
                    link.rename(self.tempdir() / "aside")
                    source = self.OTHER_SOURCE.get(link.name, ".")
                    link.symlink_to({"dangling": self.home / "nowhere", "looping": link.name,
                                     "other": other / source}[kind])
                    only = ("--only", harness)
                    before = self.tree(self.home, self.repo)

                    preview = self.previewed(*only)
                    self.assertIn(f"WARNING: {link} is {reason}", preview.stderr)
                    self.assertNotIn(f"{link}/", preview.stdout)
                    errors = self.refused(*only)
                    self.assertEqual(len(errors), 1, errors)
                    self.assertIn(f"{link} is {reason}", errors[0])
                    lines = self.doctor(*only, rc=1)
                    self.assertEqual(len(self.errors(lines)), 1, lines)
                    self.assert_line(lines, "ERROR", harness, f"managed links — {reason}: {label};",
                                     "remove that link first", f"--dry-run --only {harness}")
                    for feature, gone in (
                        ("managed links", True),
                        ("generated plugin", path.startswith(".gemini")),
                        ("private prerequisites", path == ".claude"),
                        ("config", path in (".gemini", ".gemini/config", self.AGY)),
                    ):
                        if gone:
                            self.assertEqual(self.found(lines, "PASS", harness, feature), [])
                    if path == ".claude":
                        self.assertEqual(self.found(lines, "WARN", harness, "supply"), [])
                    self.assertEqual(self.tree(self.home, self.repo), before)
                    self.assertEqual(self.tree(other), theirs)

                    if kind == "dangling":
                        link.unlink()
                        self.sync(*only)
                        self.assertEqual(self.errors(self.doctor(*only)), [])

    def test_file_where_a_directory_belongs(self):
        blocker = self.tempdir() / "blocker"
        blocker.write_text("mine")
        for harness, path, label in self.BLOCKABLE:
            for reason, remedy, target in (
                ("not a directory", "move that file", None),
                ("not a directory", "fix or remove that link", blocker),
                ("dangling", "fix or remove that link", blocker / "sub"),
            ):
                with self.subTest(path=path, target=target):
                    self.fresh_home()
                    there = self.home / path
                    there.parent.mkdir(parents=True, exist_ok=True)
                    if target:
                        there.symlink_to(target)
                    else:
                        there.write_text("mine")
                    only = ("--only", harness)
                    before = self.tree(self.home, self.repo)
                    self.assertEqual(self.refused(*only), [
                        f"error: {there} is {reason}; {remedy}, then preview and sync"])
                    preview = self.previewed(*only)
                    self.assertIn(f"WARNING: {there} is {reason}; {remedy},", preview.stderr)
                    self.assertNotIn(f"{there}/", preview.stdout)
                    lines = self.found(self.doctor(*only, rc=1), "ERROR", harness, "managed links")
                    self.assertEqual(len([x for x in lines if f"— {reason}: " in x]), 1, lines)
                    self.assert_line(lines, "ERROR", harness,
                                     f"{reason}: {label}; {remedy} first")
                    self.assertEqual([x for x in lines if "inaccessible" in x], [])
                    self.assertEqual(self.tree(self.home, self.repo), before)
        with self.subTest("override"):
            env = {"CODEX_HOME": str(blocker)}
            (error,) = self.refused("--only", "codex", env=env)
            self.assertIn(f"{blocker} is not a directory; fix or remove that override", error)
            self.assert_line(self.doctor("--only", "codex", env=env, rc=1), "ERROR", "codex",
                             "not a directory: $CODEX_HOME; fix or remove that override first")

    def test_unwritable_config_targets(self):
        for harness, path, sibling in (
            ("claude", ".claude/settings.json", ".claude/AGENTS.md"),
            ("claude", ".claude.json", ".claude/AGENTS.md"),
            ("pi", ".pi/agent/mcp.json", ".pi/agent/AGENTS.md"),
            ("opencode", ".config/opencode/opencode.json", ".config/opencode/AGENTS.md"),
            *(("antigravity", f"{self.AGY}/{p}", ".agents/skills/handoff") for p in (
                "plugin.json", "mcp_config.json", "rules/AGENTS.md", "skills/ship-spec/SKILL.md",
                "agents/implementer.md")),
        ):
            for kind in ("under file", "looping folder", "linked directory", "directory", "device"):
                with self.subTest(path=path, kind=kind):
                    self.fresh_home()
                    config = self.home / path
                    config.parent.mkdir(parents=True, exist_ok=True)
                    other = self.home / "other"
                    reason, remedy = "a directory", "fix or remove that link"
                    if kind == "under file":
                        other.write_text("mine")
                        config.symlink_to(other / "x.json")
                        reason = f"linked under {other}, which is not a directory"
                    elif kind == "looping folder":
                        other.symlink_to("other")
                        config.symlink_to(other / "x.json")
                        reason = f"linked under {other}, which is looping"
                    elif kind == "device":
                        config.symlink_to(os.devnull)
                        reason = "not a regular file"
                    elif kind == "linked directory":
                        other.mkdir()
                        config.symlink_to(other)
                    else:
                        config.mkdir()
                        remedy = "move that directory"
                    line = f"{config} is {reason}; {remedy}, then preview and sync"
                    before = self.tree(self.home, self.repo)
                    preview = self.previewed("--only", harness)
                    self.assertEqual(preview.stderr.splitlines(), [f"  WARNING: {line}"])
                    self.assertNotIn(f"write {config}\n", preview.stdout)
                    self.assertIn(f"link {self.home / sibling} ->", preview.stdout)
                    self.assertEqual(self.refused("--only", harness), [f"error: {line}"])
                    self.assertEqual(self.tree(self.home, self.repo), before)

    def test_locked_and_read_only_folders(self):
        self.sync()
        installed = self.home
        plugin = f"{self.AGY}/skills"
        for harness, folder, gone, listed in (
            ("claude", ".claude", "AGENTS.md", None),
            ("claude", ".claude/skills", "handoff", ".claude/AGENTS.md"),
            ("codex", ".codex", "AGENTS.md", None),
            ("pi", ".pi/agent", "mcp.json", None),
            ("pi", ".pi/agent/skills", "handoff", ".pi/agent/AGENTS.md"),
            ("opencode", ".config/opencode", "opencode.json", None),
            ("antigravity", self.AGY, "plugin.json", ".agents/skills/handoff"),
            ("antigravity", plugin, None, ".agents/skills/handoff"),
            ("antigravity", f"{self.AGY}/agents", None, ".agents/skills/handoff"),
        ):
            for mode in (0, 0o400, 0o555):
                with self.subTest(folder=folder, mode=oct(mode)):
                    self.fresh_home()
                    shutil.copytree(installed, self.home, symlinks=True, dirs_exist_ok=True)
                    locked = self.home / folder
                    if gone:
                        (locked / gone).unlink()
                    else:
                        (locked / "old").mkdir()
                    if listed:
                        (self.home / listed).unlink()
                    with self.unreadable(locked):
                        locked.chmod(mode)
                        preview = self.previewed("--only", f"{harness},codex")
                        errors = self.refused("--only", f"{harness},codex")
                    message, remedy = f"cannot inspect {locked}", "fix the permissions"
                    if mode == 0o555:
                        message = f"cannot write in {locked}"
                    elif harness == "antigravity":
                        message, remedy = f"{locked} is inaccessible", "fix the permissions on the way there"
                    self.assertIn(f"WARNING: {message}", preview.stderr)
                    self.assertNotIn(f"{locked}/", preview.stdout)
                    if listed:
                        self.assertIn(f"link {self.home / listed} ->", preview.stdout)
                        self.assertFalse((self.home / listed).is_symlink())
                    self.assertIn(f"error: {message}", errors[0])
                    self.assertIn(f"; {remedy}, then preview and sync", errors[0])

    def test_read_only_folder_that_is_up_to_date(self):
        self.sync()
        folders = [self.home / p for p in (".claude", ".codex", ".pi/agent", self.AGY)]
        for folder in folders:
            folder.chmod(0o555)
        try:
            self.assertEqual(self.previewed().stderr, "")
            self.sync()
        finally:
            for folder in folders:
                folder.chmod(0o755)

    def test_pi_link_into_a_locked_folder(self):
        python = python_3_9(self)  # Path.exists raises on a locked folder before 3.14
        locked, pi = self.home / "locked", self.home / ".pi" / "agent"
        locked.mkdir()
        (pi / "skills").mkdir(parents=True)
        agents, skill = pi / "AGENTS.md", pi / "skills" / "handoff"
        agents.symlink_to(locked / "instructions" / "AGENTS.md")
        skill.symlink_to(locked / "skills" / "handoff")
        with self.unreadable(locked):
            preview = self.previewed("--only", "pi", python=python)
            self.assertEqual(preview.stderr, "")
            self.assertIn(f"relink {skill} (was ->", preview.stdout)
            self.assertIn(f"relink {agents} (was ->", preview.stdout)
            self.assert_line(self.doctor("--only", "pi", rc=1), "ERROR", "pi", "managed links", "AGENTS.md")
            self.sync("--only", "pi", python=python)
        self.assertEqual(agents.readlink(), self.repo / "instructions" / "AGENTS.md")
        self.assertEqual(skill.readlink(), self.repo / "skills" / "handoff")
        agents.unlink()
        agents.symlink_to(locked / "mine.md")
        with self.unreadable(locked):
            result = self.sync("--only", "pi", python=python)
        self.assertIn(f"skip {agents} (exists, not managed by dot-agents)", result.stdout)
        self.assertEqual(agents.readlink(), locked / "mine.md")

    def test_read_only_folder_with_one_change_left(self):
        self.sync()
        skills, backups = self.home / ".codex" / "skills", self.home / ".dot-agents-backup"
        stale, config = skills / "gone", self.home / ".claude.json"
        stale.symlink_to(self.repo / "skills" / "gone")
        config.write_text("{}")
        backups.mkdir(exist_ok=True)
        for harness, folder, path in (("codex", skills, stale), ("claude", backups, config)):
            with self.subTest(harness):
                folder.chmod(0o555)
                try:
                    if os.access(folder, os.W_OK):
                        self.skipTest("chmod does not restrict this process")
                    preview = self.previewed("--only", harness)
                    self.assertIn(f"WARNING: cannot write in {folder}, needed for", preview.stderr)
                    self.assertNotIn(f"{path}", preview.stdout)
                    (error,) = self.refused("--only", harness)
                    self.assertIn(f"cannot write in {folder}, needed for", error)
                finally:
                    folder.chmod(0o755)
                self.assertTrue(os.path.lexists(path))

    def test_unwritable_link_target_and_backups(self):
        claude = self.home / ".claude"
        dots, backups = self.home / "dots", self.home / ".dot-agents-backup"
        skill = claude / "skills" / "handoff"
        for folder in (claude, dots, backups, skill):
            folder.mkdir(parents=True)
        config = dots / "settings.json"
        config.write_text('{"mine": 1}')
        (claude / "settings.json").symlink_to(config)
        for path, mode, message in (
            (dots, 0, f"cannot inspect {claude / 'settings.json'}"),
            (dots, 0o555, f"cannot write in {dots}, needed for {config}"),
            (config, 0, f"cannot inspect {claude / 'settings.json'}"),
            (backups, 0, f"cannot write in {backups}, needed for"),
            (backups, 0o555, f"cannot write in {backups}, needed for"),
            (skill, 0o555, f"cannot write in {skill}, needed for {skill}"),
        ):
            with self.subTest(path=path, mode=oct(mode)):
                before = self.tree(self.home)
                with self.unreadable(path):
                    path.chmod(mode)
                    self.assertIn(f"WARNING: {message}", self.previewed("--only", "claude").stderr)
                    (error,) = self.refused("--only", "claude")
                self.assertIn(f"error: {message}", error)
                self.assertEqual(self.tree(self.home), before)

    def test_every_permission_problem_is_named(self):
        self.sync("--only", "claude")
        claude = self.home / ".claude"
        agents, settings = claude / "AGENTS.md", claude / "settings.json"
        skills, commands = claude / "skills", claude / "commands"
        with self.subTest("read-only folder with an unreadable file"):
            agents.unlink()
            with self.unreadable(settings), self.unreadable(claude):
                claude.chmod(0o555)
                preview = self.previewed("--only", "claude").stderr
                errors = "\n".join(self.refused("--only", "claude"))
            for text in (f"cannot inspect {settings}", f"cannot write in {claude}, needed for {agents}"):
                self.assertIn(f"WARNING: {text}", preview)
                self.assertIn(f"error: {text}", errors)
        with self.subTest("two folders that cannot be listed"):
            with self.unreadable(skills), self.unreadable(commands):
                skills.chmod(0o333)
                commands.chmod(0o333)
                errors = "\n".join(self.refused("--only", "claude"))
            for folder in (skills, commands):
                self.assertIn(f"error: cannot inspect {folder}:", errors)

    def test_unusable_backup_folder(self):
        agents, backups = self.home / ".codex" / "AGENTS.md", self.home / ".dot-agents-backup"
        agents.parent.mkdir()
        agents.write_text("mine")
        for kind, reason, remedy in (
            ("dangling", "dangling", "fix or remove that link"),
            ("looping", "looping", "fix or remove that link"),
            ("file", "not a directory", "move that file"),
            ("executable", "not a directory", "move that file"),
        ):
            with self.subTest(kind):
                backups.unlink(missing_ok=True)
                if kind in ("dangling", "looping"):
                    backups.symlink_to("missing" if kind == "dangling" else backups.name)
                else:
                    backups.write_text("mine")
                    backups.chmod(0o755 if kind == "executable" else 0o644)
                before = self.tree(self.home)
                preview = self.previewed("--only", "codex")
                self.assertIn(f"WARNING: {backups} is {reason}, needed for", preview.stderr)
                self.assertNotIn(f"{agents}", preview.stdout)
                (error,) = self.refused("--only", "codex")
                self.assertIn(f"error: {backups} is {reason}, needed for", error)
                self.assertIn(f"; {remedy}, then preview and sync", error)
                self.assertEqual(self.tree(self.home), before)

    def test_backup_to_another_disk(self):
        shm = Path("/dev/shm")
        if not os.access(shm, os.W_OK) or shm.stat().st_dev == self.home.stat().st_dev:
            self.skipTest("no second filesystem")
        other = tempfile.TemporaryDirectory(dir=shm)
        self.addCleanup(other.cleanup)
        env = {"CODEX_HOME": other.name}
        skill, agents = Path(other.name) / "skills" / "handoff", Path(other.name) / "AGENTS.md"
        inner = skill / "sub"
        inner.mkdir(parents=True)
        (inner / "file").write_text("mine")
        agents.write_text("mine")
        for path, mode in ((inner, 0), (inner, 0o555), (inner / "file", 0), (agents, 0)):
            with self.subTest(path=path.name, mode=oct(mode)):
                before = self.tree(Path(other.name), self.home)
                with self.unreadable(path):
                    path.chmod(mode)
                    preview = self.previewed("--only", "codex", env=env)
                    (error,) = self.refused("--only", "codex", env=env)
                self.assertIn(f"WARNING: cannot move {path} to the backup folder", preview.stderr)
                self.assertIn(f"error: cannot move {path} to the backup folder", error)
                self.assertEqual(self.tree(Path(other.name), self.home), before)
        self.sync("--only", "codex", env=env)
        self.assertTrue(skill.is_symlink())

    def test_stale_plugin_folder_with_read_only_backups(self):
        self.sync("--only", "antigravity")
        stale, backups = self.home / self.AGY / "skills" / "gone", self.home / ".dot-agents-backup"
        stale.mkdir()
        backups.mkdir(exist_ok=True)
        with self.unreadable(backups):
            backups.chmod(0o555)
            before = self.tree(self.home)
            self.assertIn(f"WARNING: cannot write in {backups}",
                          self.previewed("--only", "antigravity").stderr)
            self.refused("--only", "antigravity")
            self.assertEqual(self.tree(self.home), before)

    def test_refusal_for_a_read_only_folder_leaves_git_config(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], env=self.git_env(), check=True)
        codex, config = self.home / ".codex", self.repo / ".git" / "config"
        codex.mkdir()
        before = config.read_bytes()
        with self.unreadable(codex):
            codex.chmod(0o555)
            self.refused("--only", "codex")
        self.assertEqual(config.read_bytes(), before)

    def test_unreadable_repo_mcp_json_stops_preview(self):
        mcp = self.repo / "mcp.json"
        with self.unreadable(mcp):
            for args in (("--dry-run",), ()):
                (error,) = self.refused(*args)
                self.assertIn(f"error: {mcp}: cannot read: ", error)

    def test_config_link_that_only_realpath_can_follow(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir()
        other = self.home / "other.json"
        other.write_text('{"mine": 1}')
        (settings.parent / "loop").symlink_to("loop")
        for through in ("loop", "missing"):
            with self.subTest(through):
                settings.unlink(missing_ok=True)
                settings.symlink_to(f"{through}/../../other.json")
                result = self.sync("--only", "claude")
                self.assertIn(f"write {settings} (was -> {through}/../../other.json)", result.stdout)
                self.assertFalse(settings.is_symlink())
                self.assertIn("hooks", json.loads(settings.read_text()))
                self.assertEqual(other.read_text(), '{"mine": 1}')

    def test_blocked_directory_stops_every_harness(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], env=self.git_env(), check=True)
        blocklist = self.home / "blocklist"
        blocklist.write_text("synthetic\n")
        env = {"DOT_AGENTS_BLOCKLIST": str(blocklist)}
        codex = self.home / ".codex"
        codex.mkdir()
        claude = self.home / ".claude"
        claude.mkdir()
        (codex / "skills").symlink_to("../nowhere")
        (claude / "commands").symlink_to("commands")
        before = self.tree(self.home, self.repo)
        errors = self.refused(env=env)
        self.assertEqual(len(errors), 2, errors)
        self.assertEqual(self.tree(self.home, self.repo), before)
        self.sync("--only", "pi,opencode", env=env)

        lines = self.doctor("--only", "codex", rc=1)
        self.assert_line(lines, "ERROR", "codex", "managed links — dangling: skills;")
        self.assert_line(lines, "ERROR", "codex", "managed links — missing: AGENTS.md;")
        self.assertEqual([x for x in lines if "not installed" in x], [])

    def test_blocked_override_and_checkout_shapes(self):
        other = self.other_checkout()
        nested = self.repo / ".worktrees" / "feature"
        shutil.copytree(other, nested)
        real = self.tempdir()
        shutil.copytree(other, real / "other")
        (real / "codex").symlink_to(other)
        alias = self.tempdir() / "alias"
        alias.symlink_to(real)
        theirs = self.tree(other, nested, real / "other")
        inside = other / "instructions"
        dangling = self.home / "dangling"
        dangling.symlink_to("nowhere")
        parent = self.tempdir() / "parent"
        parent.symlink_to("nowhere")
        foreign = self.home / "foreign"
        foreign.symlink_to(os.path.relpath(other, self.home))
        for var, value, reason, noun, link in (
            ("CODEX_HOME", dangling, "dangling", "link", dangling),
            ("CODEX_HOME", parent / "codex", "dangling", "link", parent),
            ("CODEX_HOME", foreign, "linked to another checkout", "link", foreign),
            ("CODEX_HOME", inside, "part of another checkout", "override", inside),
            ("CODEX_HOME", nested, "part of another checkout", "override", nested),
            ("CODEX_HOME", alias / "other" / "instructions", "part of another checkout",
             "override", alias / "other" / "instructions"),
            ("CODEX_HOME", alias / "codex" / "instructions", "linked to another checkout",
             "link", alias / "codex"),
        ):
            with self.subTest(value=value):
                env = {var: str(value)}
                errors = self.refused("--only", "codex", env=env)
                self.assertIn(f"{link} is {reason}; fix or remove that {noun},", errors[0])
                lines = self.doctor("--only", "codex", env=env, rc=1)
                label = "$CODEX_HOME" if link == value else "a parent of $CODEX_HOME"
                self.assert_line(lines, "ERROR", "codex", f"managed links — {reason}: {label};",
                                 f"remove that {noun} first")
                self.assertNotIn(str(value), "".join(lines))
                if noun == "link":
                    link.unlink()
                else:
                    env = {}
                self.sync("--only", "codex", env=env)
                self.assertEqual(self.errors(self.doctor("--only", "codex", env=env)), [])

        self.assertEqual(self.tree(other, nested, real / "other"), theirs)

        for harness, path in (("antigravity", ".agents"), ("claude", ".claude"),
                              ("opencode", ".config/opencode")):
            with self.subTest("a checkout at a managed path", path=path):
                self.fresh_home()
                clone = self.home / path
                if harness == "opencode":
                    dots = self.tempdir()
                    (self.home / ".config").symlink_to(dots)
                clone.parent.mkdir(exist_ok=True)
                shutil.copytree(other, clone, symlinks=True)
                before = self.tree(clone)
                for home in (self.home, None):
                    if home is None:  # HOME in one checkout does not excuse another one
                        home = self.tempdir() / "home"
                        shutil.copytree(other, home, symlinks=True)
                        (home / path).parent.mkdir(exist_ok=True)
                        shutil.copytree(clone, home / path, symlinks=True)
                    env = {"HOME": str(home)}
                    message = f"{home / path} is part of another checkout; move that directory,"
                    self.assertIn(message, self.previewed("--only", harness, env=env).stderr)
                    self.assertIn(message, self.refused("--only", harness, env=env)[0])
                    self.assert_line(self.doctor("--only", harness, env=env, rc=1), "ERROR", harness,
                                     f"part of another checkout: ~/{path}; move that directory first")
                self.assertEqual(self.tree(clone), before)

        beside = self.tempdir() / "opencode"
        shutil.copytree(other, beside, symlinks=True)
        inner = beside / "home"
        (inner / ".codex").mkdir(parents=True)
        (inner / ".config").symlink_to(beside.parent)
        with self.subTest("a link to the folder that holds HOME's checkout"):
            env = {"HOME": str(inner)}
            errors = self.refused("--only", "opencode", env=env)
            self.assertIn(f"{inner / '.config'} is linked to another checkout; fix or remove that link",
                          errors[0])
            self.assert_line(self.doctor("--only", "opencode", env=env, rc=1), "ERROR", "opencode",
                             "linked to another checkout: ~/.config; fix or remove that link first")
        with self.subTest("an override that names the default place"):
            env = {"HOME": str(inner), "CODEX_HOME": str(inner / ".codex")}
            self.sync("--only", "codex", env=env)
            self.assertEqual(self.errors(self.doctor("--only", "codex", env=env)), [])
        for value in (other, other / "instructions"):
            with self.subTest("an override that names a checkout's own folder", value=value.name):
                env = {"HOME": str(other), "CODEX_HOME": str(value)}
                errors = self.refused("--only", "codex", env=env)
                self.assertIn(f"{value} is part of another checkout; fix or remove that override",
                              errors[0])
        for home in (inner, beside):
            work, dots = home / "codex-work", home / "dotfiles" / "codex"
            dots.mkdir(parents=True)
            if (home / ".codex").exists():
                (home / ".codex").rename(self.tempdir() / "aside")
            (home / ".codex").symlink_to(dots)
            for var in ({"CODEX_HOME": str(work)}, {}):
                with self.subTest("HOME's own folder without a dot", home=home.name, var=var):
                    env = {"HOME": str(home), **var}
                    self.sync("--only", "codex", env=env)
                    self.assertEqual(self.errors(self.doctor("--only", "codex", env=env)), [])
            with self.subTest("a harmless link above the one into the sources", home=home.name):
                (dots / "skills").rename(self.tempdir() / "aside")
                (dots / "skills").symlink_to(beside / "skills")
                env = {"HOME": str(home)}
                errors = self.refused("--only", "codex", env=env)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"{home / '.codex' / 'skills'} is linked to another checkout; "
                              "fix or remove that link", errors[0])
                self.assert_line(self.doctor("--only", "codex", env=env, rc=1), "ERROR", "codex",
                                 "linked to another checkout: skills; fix or remove that link first")
                (dots / "skills").unlink()
                self.sync("--only", "codex", env=env)
        with self.subTest("a checkout above a managed directory that does not exist yet"):
            home = self.tempdir()
            shutil.copytree(other, home / ".config", symlinks=True)
            errors = self.refused("--only", "opencode", env={"HOME": str(home)})
            self.assertIn(f"{home / '.config' / 'opencode'} is part of another checkout; "
                          "move that directory,", errors[0])
        with self.subTest("a checkout below a valid override"):
            custom = self.tempdir()
            shutil.copytree(other, custom / "skills", symlinks=True)
            env = {"CODEX_HOME": str(custom)}
            errors = self.refused("--only", "codex", env=env)
            self.assertIn(f"{custom / 'skills'} is part of another checkout; move that directory",
                          errors[0])
            self.assert_line(self.doctor("--only", "codex", env=env, rc=1), "ERROR", "codex",
                             "part of another checkout: skills; move that directory first")

        with self.subTest("a HOME that does not exist yet, beside a linked override"):
            alias_home = self.tempdir() / "alias"
            alias_home.symlink_to(beside)
            env = {"HOME": str(beside / "new"), "CODEX_HOME": str(alias_home / "skills" / "handoff")}
            errors = self.refused("--only", "codex", env=env)
            self.assertIn(f"{alias_home} is linked to another checkout; fix or remove that link",
                          errors[0])
        for inside, to in (("skills", "."), (".", "Skills"), (".", "assets")):
            with self.subTest("a link into the sources of the checkout HOME is in", to=to):
                checkout = self.tempdir() / "checkout"
                shutil.copytree(self.repo, checkout, symlinks=True)
                home = checkout / inside
                (home / ".codex").mkdir()
                (home / to).mkdir(exist_ok=True)
                env = {"HOME": str(home)}
                self.sync("--only", "codex", env=env)
                (home / ".codex" / "skills").rename(self.tempdir() / "aside")
                (home / ".codex" / "skills").symlink_to(home / to)
                if to == "Skills" and not os.path.samefile(home / to, home / "skills"):
                    self.sync("--only", "codex", env=env)
                    continue
                errors = self.refused("--only", "codex", env=env)
                self.assertIn(f"{home / '.codex' / 'skills'} is linked to another checkout; "
                              "fix or remove that link", errors[0])
        with self.subTest("a link to a folder above HOME, over links into the sources"):
            checkout = self.tempdir() / "checkout"
            shutil.copytree(self.repo, checkout, symlinks=True)
            (checkout / "home").mkdir()
            above = self.tempdir() / "above"
            above.symlink_to(checkout)
            work = above / "home" / "work"
            env = {"HOME": str(checkout / "home"), "CLAUDE_CONFIG_DIR": str(work)}
            self.sync("--only", "claude", env=env)
            for name in ("skills", "commands"):
                (work / name).rename(self.tempdir() / "aside")
                (work / name).symlink_to(checkout / name)
            errors = self.refused("--only", "claude", env=env)
            self.assertEqual([e.split(" is ")[0] for e in errors],
                             [f"error: {work / name}" for name in ("skills", "commands")])
            for name in ("skills", "commands"):
                (work / name).unlink()
            self.sync("--only", "claude", env=env)
        with self.subTest("a link into the checkout around the one HOME is in"):
            clone = self.tempdir() / "clone"
            shutil.copytree(self.repo, clone, symlinks=True)
            worktree = clone / ".worktrees" / "inner"
            shutil.copytree(self.repo, worktree, symlinks=True)
            (worktree / "home").mkdir()
            (worktree / "home" / ".config").symlink_to(clone)
            env = {"HOME": str(worktree / "home")}
            errors = self.refused("--only", "opencode", env=env)
            self.assertIn(f"{worktree / 'home' / '.config'} is linked to another checkout; "
                          "fix or remove that link", errors[0])
            (worktree / "home" / ".config").unlink()
            self.sync("--only", "opencode", env=env)
        with self.subTest("a clone below a harmless link to HOME"):
            checkout = self.tempdir() / "checkout"
            shutil.copytree(self.repo, checkout, symlinks=True)
            (checkout / ".config").symlink_to(checkout)
            shutil.copytree(self.repo, checkout / "opencode" / "skills", symlinks=True)
            env = {"HOME": str(checkout)}
            clone = checkout / ".config" / "opencode" / "skills"
            errors = self.refused("--only", "opencode", env=env)
            self.assertIn(f"{clone} is part of another checkout; move that directory", errors[0])
            clone.rename(self.tempdir() / "aside")
            self.sync("--only", "opencode", env=env)
        for inside, to, below in ((None, ".", "clone"), (None, ".", "link"), (".", "skills", "clone"),
                                  (".", "skills", "link"), ("home", ".", "clone")):
            with self.subTest("one fix is enough", inside=inside, to=to, below=below):
                checkout = self.tempdir() / "checkout"
                shutil.copytree(self.repo, checkout, symlinks=True)
                home = self.tempdir() if inside is None else checkout / inside
                home.mkdir(exist_ok=True)
                (home / ".config").symlink_to(checkout / to)
                second = checkout / to / "opencode"
                if below == "clone":
                    shutil.copytree(self.repo, second, symlinks=True)
                else:
                    second.symlink_to(other)
                env = {"HOME": str(home)}
                errors = self.refused("--only", "opencode", env=env)
                self.assertIn(f"{home / '.config'} is linked to another checkout; "
                              "fix or remove that link", errors[0])
                (home / ".config").unlink()
                self.sync("--only", "opencode", env=env)
        for in_worktree in (False, True):
            with self.subTest("a harmless link over one into the sources", in_worktree=in_worktree):
                clone = self.tempdir() / "clone"
                shutil.copytree(self.repo, clone, symlinks=True)
                home, above = clone, self.tempdir() / "above"
                above.symlink_to(clone)
                if in_worktree:
                    home = clone / ".worktrees" / "inner"
                    shutil.copytree(self.repo, home, symlinks=True)
                work = above / home.relative_to(clone) / "work"
                env = {"HOME": str(home), "CODEX_HOME": str(work)}
                self.sync("--only", "codex", env=env)
                work.rename(self.tempdir() / "aside")
                work.symlink_to(home / "skills")
                errors = self.refused("--only", "codex", env=env)
                self.assertIn(f"{work} is linked to another checkout; fix or remove that link", errors[0])
        for in_worktree in (False, True):
            with self.subTest("an override into the sources through a link to HOME", in_worktree=in_worktree):
                clone = self.tempdir() / "clone"
                shutil.copytree(self.repo, clone, symlinks=True)
                home, above = clone, self.tempdir() / "above"
                above.symlink_to(clone)
                if in_worktree:
                    home = clone / ".worktrees" / "inner"
                    shutil.copytree(self.repo, home, symlinks=True)
                value = above / home.relative_to(clone) / "skills" / "x"
                errors = self.refused("--only", "codex", env={"HOME": str(home), "CODEX_HOME": str(value)})
                self.assertIn(f"{value} is part of another checkout; fix or remove that override",
                              errors[0])
        for at_home in (False, True):
            with self.subTest("an override that names a checkout without instructions", at_home=at_home):
                partial = self.tempdir() / "partial"
                shutil.copytree(self.repo, partial, symlinks=True)
                (partial / "instructions").rename(self.tempdir() / "aside")
                up = self.tempdir() / "up"
                up.symlink_to(partial.parent)
                value = up / "partial" if at_home else partial
                env = {"CODEX_HOME": str(value)}
                if at_home:
                    env["HOME"] = str(partial)
                errors = self.refused("--only", "codex", env=env)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"{value} is part of another checkout; fix or remove that override",
                              errors[0])
                self.assertNotIn(f"{value}/", self.previewed("--only", "codex", env=env).stdout)
                self.assertEqual(len(self.errors(self.doctor("--only", "codex", env=env, rc=1))), 1)
        with self.subTest("a link to the folder that holds the checkout around HOME's"):
            outer = self.tempdir() / "opencode"
            shutil.copytree(self.repo, outer, symlinks=True)
            shutil.copytree(self.repo, outer / ".worktrees" / "inner", symlinks=True)
            home = outer / ".worktrees" / "inner" / "home"
            home.mkdir()
            (home / ".config").symlink_to(outer.parent)
            errors = self.refused("--only", "opencode", env={"HOME": str(home)})
            self.assertIn(f"{home / '.config'} is linked to another checkout; fix or remove that link",
                          errors[0])
        with self.subTest("a refused override does not hide another harness's preview"):
            checkout = self.tempdir() / "checkout"
            shutil.copytree(self.repo, checkout, symlinks=True)
            env = {"HOME": str(checkout), "CODEX_HOME": str(checkout)}
            preview = self.previewed("--only", "codex,claude", env=env).stdout
            self.assertIn(f"link {checkout / '.claude' / 'CLAUDE.md'}", preview)
            self.assertNotIn(f"link {checkout / 'AGENTS.md'}", preview)
        with self.subTest("a source folder the checkout lacks"):
            checkout = self.tempdir() / "checkout"
            shutil.copytree(self.repo, checkout, symlinks=True)
            env = {"HOME": str(checkout), "CODEX_HOME": str(checkout / "assets")}
            errors = self.refused("--only", "codex", env=env)
            self.assertIn("assets is part of another checkout; fix or remove that override", errors[0])
        for harness, link, d in (("opencode", ".config", "opencode"), ("codex", "alias", "work")):
            with self.subTest("a link to HOME above one into the sources", harness=harness):
                checkout = self.tempdir() / "checkout"
                shutil.copytree(self.repo, checkout, symlinks=True)
                (checkout / link).symlink_to(checkout)
                (checkout / d).mkdir()
                env = {"HOME": str(checkout)}
                if harness == "codex":
                    env["CODEX_HOME"] = str(checkout / link / d)
                self.sync("--only", harness, env=env)
                (checkout / d / "skills").rename(self.tempdir() / "aside")
                (checkout / d / "skills").symlink_to(checkout / "skills")
                errors = self.refused("--only", harness, env=env)
                self.assertIn(f"{checkout / link / d / 'skills'} is linked to another checkout; "
                              "fix or remove that link", errors[0])
                self.assert_line(self.doctor("--only", harness, env=env, rc=1), "ERROR", harness,
                                 "linked to another checkout: skills; fix or remove that link first")

        home_link = self.tempdir() / "home"
        home_link.symlink_to(other)
        for home in (alias / "other", home_link):
            with self.subTest("HOME inside another checkout", home=home.name):
                env = {"HOME": str(home)}
                self.previewed("--only", "codex", env=env)
                self.sync("--only", "codex", env=env)
                self.assertEqual(self.errors(self.doctor("--only", "codex", env=env)), [])
                (home / ".codex" / "skills").rename(self.tempdir() / "aside")
                (home / ".codex" / "skills").symlink_to("../skills")
                errors = self.refused("--only", "codex", env=env)
                self.assertIn(f"{home / '.codex' / 'skills'} is linked to another checkout", errors[0])
                now = self.tree(other, nested, real / "other")
                self.assertEqual({p: now.get(p) for p in theirs}, theirs)

        broken = self.tempdir() / "broken"
        broken.symlink_to("nowhere")
        for home in (broken, broken / "home"):
            with self.subTest(home=home.name):
                lines = self.doctor("--only", "codex", env={"HOME": str(home)}, rc=1)
                self.assert_line(lines, "ERROR", "codex", "managed links — dangling: ~;")

    def test_linked_directories_that_stay_valid(self):
        dotfiles = self.tempdir()
        for name in ("skills", "commands", "agents", "workflows", "instructions", "claude"):
            (dotfiles / name).mkdir()
        claude = self.home / ".claude"
        claude.symlink_to(os.path.relpath(dotfiles / "claude", self.home))
        (dotfiles / "claude" / "commands").symlink_to("../commands")
        codex = self.home / ".codex"
        codex.mkdir()
        (codex / "skills").symlink_to(self.repo / "skills")
        plain = self.tempdir()
        for name in ("skills", "scripts"):
            (plain / name).mkdir()
        (plain / "scripts" / "sync.py").write_text("# mine\n")
        (plain / "commands").mkdir()
        opencode = self.home / ".config" / "opencode"
        opencode.mkdir(parents=True)
        (opencode / "commands").symlink_to(plain / "commands")
        piped = self.tempdir()
        for name in ("skills", "scripts"):
            (piped / name).mkdir()
        os.mkfifo(piped / "scripts" / "sync.py")
        (opencode / "skills").symlink_to(piped / "skills")
        for args in (("--dry-run",), ()):
            self.assertNotIn(" is ", self.sync(*args, timeout=30).stderr)
        self.assertEqual(self.errors(self.doctor()), [])

    def changes(self, before):
        now = self.tree(self.home, self.repo)
        return sorted(p for p in before.keys() | now.keys() if before.get(p, 0) != now.get(p, 0))

    def assert_unchanged(self, before, step):
        changed = self.changes(before)
        self.assertEqual([p for p in changed if Path(p).is_relative_to(self.repo)], [],
                         f"{step} damaged the checkout")
        self.assertEqual(changed, [], f"{step} changed the home")

    def assert_overlap_refused(self, path, reason, remedy="fix or remove that link"):
        only = ("--only", "antigravity")
        before = self.tree(self.home, self.repo)
        # Every run comes before any message check, so that old code shows what it damages.
        preview = self.previewed(*only)
        self.assert_unchanged(before, "preview")
        self.sync("--doctor", *only, ok=False, timeout=30)
        self.assert_unchanged(before, "doctor")
        install = self.sync(*only, ok=False, timeout=30)
        self.assert_unchanged(before, "install")

        message = f"{path} is {reason}; {remedy}, then preview and sync"
        self.assertEqual(install.returncode, 1, install.stdout + install.stderr)
        self.assertEqual(install.stdout, "")
        self.assertEqual(install.stderr.splitlines(), [f"error: {message}"])
        self.assertEqual([x for x in preview.stderr.splitlines() if "checkout" in x],
                         [f"  WARNING: {message}"])
        # Destinations only: a link elsewhere may still point below the blocked path.
        self.assertNotRegex(preview.stdout, rf"\[dry-run\] [a-z ]+ {re.escape(str(path))}[/ \n]")
        lines = self.doctor(*only, rc=1)
        label = f"~/{path.relative_to(self.home).as_posix()}"
        self.assert_line(lines, "ERROR", "antigravity", f"managed links — {reason}: {label};",
                         f"{remedy} first")
        for feature in ("managed links", "generated plugin"):
            self.assertEqual(self.found(lines, "PASS", "antigravity", feature), [])
        return preview.stdout, lines

    def test_antigravity_plugin_preserves_checkout(self):
        pristine = self.repo
        for folder in ("skills", "agents"):
            for form in ("relative", "absolute"):
                for installed in (False, True):
                    with self.subTest(folder=folder, form=form, installed=installed):
                        self.repo = self.tempdir() / "repo"
                        shutil.copytree(pristine, self.repo)
                        (self.repo / "agents" / "sentinel.LICENSE").write_text("license")
                        (self.repo / "skills" / "handoff" / "SKILL.md").write_text("local edit")
                        (self.repo / folder / "local-alias").symlink_to(self.repo / folder / "gone")
                        self.fresh_home()
                        plugin = self.home / self.AGY
                        if installed:
                            self.sync("--only", "antigravity")
                            (plugin / folder).rename(self.tempdir() / "aside")
                            (plugin / "rules" / "AGENTS.md").write_text("outdated")
                        else:
                            plugin.mkdir(parents=True)
                        link, source = plugin / folder, self.repo / folder
                        link.symlink_to(os.path.relpath(source, plugin) if form == "relative" else source)

                        preview, lines = self.assert_overlap_refused(link, "linked to this checkout")
                        self.assertIn(f"[dry-run] write {plugin / 'rules' / 'AGENTS.md'}", preview)
                        if installed:
                            self.assertEqual(len(self.errors(lines)), 1, lines)

    def test_antigravity_plugin_overlap_paths(self):
        def link(path, target):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
            return path

        def plugin():
            return self.home / self.AGY

        def indirect():
            alias = self.tempdir() / "alias"
            alias.symlink_to(self.repo / "skills")
            return link(plugin() / "skills", alias)

        def linked_parent():
            (self.repo / "vendor" / "dot-agents").mkdir(parents=True)
            return link(self.home / ".gemini" / "config" / "plugins", self.repo / "vendor")

        def not_yet_created():
            (self.repo / "assets").mkdir()
            return link(self.home / ".gemini", self.repo / "assets")

        def ancestor(folder):
            # The sweep moves everything here, so the container holds the disposable repo only.
            self.assertEqual(os.listdir(self.repo.parent), ["repo"])
            return link(plugin() / folder, self.repo.parent)

        def moved_out():
            outside = self.tempdir() / "skills"
            (self.repo / "skills").rename(outside)
            (self.repo / "skills").symlink_to(outside)
            return outside

        def plugins_above_the_checkout():
            checkout = self.tempdir() / "dot-agents"
            self.repo.rename(checkout)
            self.repo = checkout
            return link(self.home / ".gemini" / "config" / "plugins", checkout.parent)

        def home_in_checkout():
            self.home = self.repo / "home"
            self.home.mkdir()
            return plugin()

        def checkout_below(folder):
            checkout = plugin() / folder / "checkout"
            shutil.copytree(self.repo, checkout)
            self.repo = checkout
            return plugin() / folder

        linked, containing = "linked to this checkout", "linked to a directory containing this checkout"
        separate = "separate the plugin directory from the checkout"
        cases = [
            ("root", linked, lambda: link(plugin(), self.repo)),
            ("rules", linked, lambda: link(plugin() / "rules", self.repo / "instructions")),
            ("agents to commands", linked, lambda: link(plugin() / "agents", self.repo / "commands")),
            ("one command", linked,
             lambda: link(plugin() / "skills" / "ship-spec", self.repo / "skills" / "handoff")),
            ("indirect", linked, indirect),
            ("linked parent", linked, linked_parent),
            ("not yet created", linked, not_yet_created),
            ("skills to ancestor", containing, lambda: ancestor("skills")),
            ("agents to ancestor", containing, lambda: ancestor("agents")),
            ("moved-out skills", linked, lambda: link(plugin() / "skills", moved_out())),
            ("agents to above moved-out skills", containing,
             lambda: link(plugin() / "agents", moved_out().parent)),
            ("plugins folder linked above the checkout", containing, plugins_above_the_checkout),
            ("home in checkout", "part of this checkout", home_in_checkout),
            ("checkout below skills", "a directory containing this checkout",
             lambda: checkout_below("skills")),
            ("checkout below agents", "a directory containing this checkout",
             lambda: checkout_below("agents")),
        ]
        pristine = self.repo
        for name, reason, arrange in cases:
            with self.subTest(name):
                self.repo = self.tempdir() / "repo"
                shutil.copytree(pristine, self.repo)
                self.fresh_home()
                path = arrange()
                remedy = "fix or remove that link" if path.is_symlink() else separate
                preview, _ = self.assert_overlap_refused(path, reason, remedy)
                self.assertIn(f"[dry-run] link {self.home / '.agents' / 'skills' / 'handoff'}", preview)

        with self.subTest("every harness"):
            self.repo = self.tempdir() / "repo"
            shutil.copytree(pristine, self.repo)
            self.fresh_home()
            subprocess.run(["git", "init", "-q", str(self.repo)], env=self.git_env(), check=True)
            blocklist = self.home / "blocklist"
            blocklist.write_text("synthetic\n")
            env = {"DOT_AGENTS_BLOCKLIST": str(blocklist)}
            (self.home / ".codex").mkdir()
            path = link(plugin() / "skills", self.repo / "skills")
            before = self.tree(self.home, self.repo)

            install = self.sync("--only", "codex,antigravity", env=env, ok=False)
            self.assert_unchanged(before, "install")
            self.assertEqual(install.returncode, 1, install.stdout + install.stderr)
            self.assertEqual(install.stdout, "")
            self.assertIn(f"{path} is {linked};", install.stderr)

            self.assertNotIn("checkout", self.sync("--dry-run", "--only", "codex", env=env).stderr)
            self.sync("--only", "codex", env=env)
            self.assertTrue((self.home / ".codex" / "skills" / "handoff").is_symlink())
            self.assertEqual(self.found(self.doctor("--only", "codex"), "ERROR", "codex"), [])

    def test_antigravity_plugin_blames_the_unsafe_link(self):
        def link(path, target):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
            return path

        def below_a_harmless_link():
            link(self.home / ".gemini", self.tempdir())
            return link(self.home / self.AGY / "skills", self.repo / "skills")

        def above_a_link_inside_the_checkout():
            (self.repo / "assets").mkdir()
            (self.repo / "vendor").mkdir()
            (self.repo / "assets" / "config").symlink_to(self.repo / "vendor")
            return link(self.home / ".gemini", self.repo / "assets")

        def back_into_the_checkout():
            outside = self.tempdir()
            (self.repo / "assets").mkdir()
            (self.repo / "vendor").mkdir()
            (self.repo / "assets" / "config").symlink_to(outside)
            link(self.home / ".gemini", self.repo / "assets")
            (outside / "plugins").symlink_to(self.repo / "vendor")
            return self.home / ".gemini" / "config" / "plugins"

        def checkout_below_a_harmless_link():
            link(self.home / ".gemini", self.tempdir())
            checkout = self.home / self.AGY
            shutil.copytree(self.repo, checkout)
            self.repo = checkout.resolve()
            return checkout

        def to_an_ancestor_after_leaving_the_checkout():
            # Swept folder: the container must hold only the disposable repo.
            self.assertEqual(os.listdir(self.repo.parent), ["repo"])
            outside = self.tempdir()
            (self.repo / "vendor").mkdir()
            (self.repo / "vendor" / "config").symlink_to(outside)
            link(self.home / ".gemini", self.repo / "vendor")
            return link(self.home / self.AGY / "skills", self.repo.parent)

        linked, remove = "linked to this checkout", "fix or remove that link"
        pristine = self.repo
        for arrange, reason, remedy in (
            (below_a_harmless_link, linked, remove),
            (above_a_link_inside_the_checkout, linked, remove),
            (back_into_the_checkout, linked, remove),
            (checkout_below_a_harmless_link, "part of this checkout",
             "separate the plugin directory from the checkout"),
            (to_an_ancestor_after_leaving_the_checkout,
             "linked to a directory containing this checkout", remove),
        ):
            with self.subTest(arrange.__name__):
                self.repo = self.tempdir() / "repo"
                shutil.copytree(pristine, self.repo)
                self.fresh_home()
                self.assert_overlap_refused(arrange(), reason, remedy)

        with self.subTest("plugin root above the checkout"):
            container = self.tempdir()
            self.repo = container / "skills" / "checkout"
            shutil.copytree(pristine, self.repo)
            self.fresh_home()
            path = link(self.home / self.AGY, container)
            self.assert_plugin_refused(
                path, f"linked to a directory containing this checkout; {remove}")

    def assert_plugin_refused(self, path, problem, *roots, lock=None, mode=0):
        only, roots = ("--only", "antigravity"), (self.home, self.repo, *roots)
        before = self.tree(*roots)
        with self.unreadable(lock) if lock else contextlib.nullcontext():
            if lock:
                lock.chmod(mode)
            preview = self.previewed(*only)
            errors = self.refused(*only)
            lines = self.doctor(*only, rc=1)
        self.assertEqual(self.tree(*roots), before)
        self.assertEqual(errors, [f"error: {path} is {problem}, then preview and sync"])
        self.assertEqual([x for x in preview.stderr.splitlines() if " is " in x],
                         [f"  WARNING: {path} is {problem}, then preview and sync"])
        reason, remedy = problem.split("; ")
        self.assert_line(lines, "ERROR", "antigravity",
                         f"managed links — {reason}: ~/{path.relative_to(self.home)}; {remedy} first")
        self.assertEqual(self.found(lines, "PASS", "antigravity", "generated plugin"), [])
        return preview.stdout

    def test_antigravity_plugin_file_links(self):
        rule = f"{self.AGY}/rules/AGENTS.md"
        source = self.repo / "instructions" / "AGENTS.md"
        for name, target in (("existing", source), ("not yet created", self.repo / "agents" / "new.md")):
            with self.subTest(name):
                self.fresh_home()
                path = self.home / rule
                path.parent.mkdir(parents=True)
                path.symlink_to(target)
                preview = self.assert_plugin_refused(
                    path, "linked to this checkout; fix or remove that link")
                self.assertNotIn(f"write {path}", preview)
                self.assertIn(f"write {self.home / self.AGY / 'plugin.json'}", preview)

        with self.subTest("folder of links that belong to Claude Code"):
            self.fresh_home()
            self.sync("--only", "claude")
            path = self.home / self.AGY / "agents"
            path.parent.mkdir(parents=True)
            path.symlink_to(self.home / ".claude" / "agents")
            preview = self.assert_plugin_refused(
                path, "linked to a folder of live links into this checkout; fix or remove that link")
            self.assertNotIn(f"{path}/", preview)

        for folder, item in ((self.AGY, "rules/AGENTS.md"), (f"{self.AGY}/agents", "reviewer.md")):
            with self.subTest("one bad link in a linked folder", folder=folder):
                self.fresh_home()
                path, outside = self.home / folder, self.tempdir()
                (outside / item).parent.mkdir(exist_ok=True)
                (outside / item).symlink_to(self.repo / "agents" / "reviewer.md")
                path.parent.mkdir(parents=True)
                path.symlink_to(outside)
                preview = self.assert_plugin_refused(
                    path, f"linked to a directory whose {item} leads into this checkout; "
                    "fix or remove that link", outside)
                self.assertNotIn(f"{(path / item).parent}/", preview)

        with self.subTest("linked to itself"):
            self.fresh_home()
            path = self.home / rule
            path.parent.mkdir(parents=True)
            path.symlink_to(path)
            lines = self.doctor("--only", "antigravity", rc=1)
            self.assert_line(lines, "ERROR", "antigravity", "generated plugin", "looping: rules/AGENTS.md")
            self.assertEqual(self.found(lines, "ERROR", "antigravity", "is linked"), [])

        with self.subTest("outside the checkout"):
            self.fresh_home()
            path, outside = self.home / rule, self.tempdir() / "rule.md"
            path.parent.mkdir(parents=True)
            path.symlink_to(outside)
            self.assertNotIn(" is ", self.sync("--only", "antigravity").stderr)
            self.assertIn("trigger: always_on", outside.read_text())
            self.assertTrue(path.is_symlink())

    def test_antigravity_plugin_moved_out_items(self):
        above = "linked to a directory containing this checkout"
        inside = "linked to this checkout"
        pristine = self.repo
        for item, name, to_parent, reason in (
            ("skills/handoff", "skills", True, above),
            ("agents/reviewer.md", "agents", True, above),
            ("skills/handoff", "skills/ship-spec", False, inside),
            ("instructions/AGENTS.md", "rules/AGENTS.md", False, inside),
            ("instructions/AGENTS.md", "rules", True,
             "linked to a directory whose AGENTS.md leads into this checkout"),
            ("commands/ship-spec.md", "skills/ship-spec/SKILL.md", False, inside),
            ("mcp.json", "mcp_config.json", False, inside),
        ):
            with self.subTest(item, linked=name):
                self.repo = self.tempdir() / "repo"
                shutil.copytree(pristine, self.repo)
                self.fresh_home()
                outside = self.tempdir()
                moved = outside / Path(item).name
                (self.repo / item).rename(moved)
                (self.repo / item).symlink_to(moved)
                path = self.home / self.AGY / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(outside if to_parent else moved)
                self.assert_plugin_refused(path, f"{reason}; fix or remove that link", outside)

        with self.subTest("the generated file is the source"):
            self.repo = self.tempdir() / "repo"
            shutil.copytree(pristine, self.repo)
            self.fresh_home()
            path, source = self.home / self.AGY / "rules" / "AGENTS.md", self.repo / "instructions" / "AGENTS.md"
            path.parent.mkdir(parents=True)
            source.rename(path)
            source.symlink_to(path)
            self.assert_plugin_refused(
                path, "part of this checkout; separate the plugin directory from the checkout")

        with self.subTest("a dangling link into the plugin protects nothing"):
            self.repo = self.tempdir() / "repo"
            shutil.copytree(pristine, self.repo)
            self.fresh_home()
            self.sync("--only", "antigravity")
            (self.repo / "skills" / "old").symlink_to(self.home / self.AGY / "skills" / "old")
            self.assertNotIn(" is ", self.sync("--only", "antigravity").stderr)

    def test_antigravity_plugin_keeps_live_links(self):
        live = "a folder of live links into this checkout"
        for name, target, reason in (
            ("skills", ".claude/skills", f"linked to {live}"),
            ("skills", ".agents/skills", f"linked to {live}"),
            ("skills/ship-spec", ".agents/skills/handoff", f"linked to {live}"),
            ("agents", ".", f"linked to a directory containing {live}"),
        ):
            with self.subTest(name, target=target):
                self.fresh_home()
                (self.home / ".agents" / "skills" / "handoff").mkdir(parents=True)
                (self.home / ".claude" / "skills" / "mine").mkdir(parents=True)
                path = self.home / self.AGY / name
                path.parent.mkdir(parents=True)
                path.symlink_to(self.home / target)
                self.assert_plugin_refused(path, f"{reason}; fix or remove that link")

        with self.subTest("links that another harness adds in the same run"):
            self.fresh_home()
            (self.home / ".pi" / "agent").mkdir(parents=True)
            path = self.home / self.AGY / "rules"
            path.parent.mkdir(parents=True)
            path.symlink_to(self.home / ".pi" / "agent")
            source = self.tree(self.repo)
            self.sync("--only", "pi,antigravity")
            self.assertEqual(self.tree(self.repo), source)

    def test_antigravity_plugin_ignores_an_unreadable_source(self):
        locked = self.tempdir()
        (self.repo / "workflows").rename(locked / "workflows")
        (self.repo / "workflows").symlink_to(locked / "workflows")
        with self.unreadable(locked):
            for args in (("--dry-run",), ()):
                self.assertNotIn(" is ", self.sync("--only", "antigravity", *args).stderr)

    def test_antigravity_plugin_keeps_another_checkout(self):
        clone = self.tempdir() / "clone"
        shutil.copytree(self.repo, clone)
        with self.subTest("a stale link to it is only unlinked"):
            path = self.home / self.AGY / "skills" / "clone"
            path.parent.mkdir(parents=True)
            path.symlink_to(clone)
            theirs = self.tree(clone)
            self.sync("--only", "antigravity")
            self.assertFalse(os.path.lexists(path))
            self.assertEqual(self.tree(clone), theirs)
        with self.subTest("below a harmless link"):
            self.fresh_home()
            (self.home / ".gemini").symlink_to(self.tempdir())
            path = self.home / self.AGY / "skills" / "clone"
            shutil.copytree(self.repo, path)
            self.assert_plugin_refused(path, "another checkout; move that directory")
        for folder, locked in itertools.product(("skills", "agents"), ("", "scripts", "scripts/sync.py")):
            with self.subTest("unreadable", folder=folder, locked=locked):
                self.fresh_home()
                path = self.home / self.AGY / folder / "clone"
                shutil.copytree(self.repo, path)
                self.assert_plugin_refused(
                    path, "inaccessible; fix the permissions on the way there", lock=path / locked)
        for folder in ("skills", "agents"):
            with self.subTest("linked", folder=folder):
                self.fresh_home()
                code = self.tempdir()
                shutil.copytree(self.repo, code / "clone")
                path = self.home / self.AGY / folder
                path.parent.mkdir(parents=True)
                path.symlink_to(code)
                self.assert_plugin_refused(
                    path, "linked to a directory containing another checkout; fix or remove that link", code)
            with self.subTest("inside", folder=folder):
                self.fresh_home()
                path = self.home / self.AGY / folder / "clone"
                shutil.copytree(self.repo, path)
                self.assert_plugin_refused(path, "another checkout; move that directory")

        with self.subTest("unreadable in a linked folder"):
            self.fresh_home()
            outside, plugin = self.tempdir(), self.home / self.AGY
            shutil.copytree(self.repo, outside / "clone")
            plugin.mkdir(parents=True)
            (plugin / "skills").symlink_to(outside)
            self.assert_plugin_refused(
                plugin / "skills" / "clone", "inaccessible; fix the permissions on the way there",
                outside, lock=outside / "clone")

    def test_antigravity_plugin_behind_an_unreadable_folder(self):
        locked = self.tempdir()
        (locked / "skills").mkdir()
        plugin = self.home / self.AGY
        plugin.mkdir(parents=True)
        (plugin / "skills").symlink_to(locked / "skills")
        before = self.tree(self.home, self.repo)
        with self.unreadable(locked):
            preview = self.sync("--dry-run", "--only", "antigravity", ok=False)
            self.assertIn("[antigravity]", preview.stdout)
            self.assert_unchanged(before, "preview")
            install = self.sync("--only", "antigravity", ok=False)
            self.assertNotEqual(install.returncode, 0, install.stdout)
            self.assert_unchanged(before, "install")

    def test_antigravity_plugin_names_the_unreadable_folder(self):
        denied = "inaccessible; fix the permissions on the way there"
        for name, mode in (("", 0), ("skills", 0), ("agents", 0o100), ("agents", 0o400), ("rules", 0)):
            with self.subTest(folder=name or "root", mode=oct(mode)):
                self.fresh_home()
                self.sync("--only", "antigravity")
                path = self.home / self.AGY / name
                self.assert_plugin_refused(path, denied, lock=path, mode=mode)

        for name in ("skills", "rules/AGENTS.md"):
            with self.subTest(linked=name):
                self.fresh_home()
                locked = self.tempdir()
                (locked / "skills").mkdir()
                (locked / "AGENTS.md").write_text("theirs")
                path = self.home / self.AGY / name
                path.parent.mkdir(parents=True)
                path.symlink_to(locked / path.name)
                self.assert_plugin_refused(path, denied, locked, lock=locked)

        for name in (".gemini", ".gemini/config"):
            with self.subTest(parent=name):
                self.fresh_home()
                self.sync("--only", "antigravity")
                self.assert_plugin_refused(self.home / name, denied, lock=self.home / name)

        unreadable = "unreadable; restore read access to it"
        for name, linked in itertools.product(
                ("plugin.json", "rules/AGENTS.md", "skills/ship-spec/SKILL.md"), (False, True)):
            with self.subTest(file=name, linked=linked):
                self.fresh_home()
                self.sync("--only", "antigravity")
                path = lock = self.home / self.AGY / name
                if linked:
                    lock = self.tempdir() / "theirs"
                    path.rename(lock)
                    path.symlink_to(lock)
                self.assert_plugin_refused(path, unreadable, lock=lock)

        with self.subTest("a parent that can only be passed through"):
            self.fresh_home()
            self.sync("--only", "antigravity")
            plugins = (self.home / self.AGY).parent
            with self.unreadable(plugins):
                plugins.chmod(0o100)
                self.assertNotIn(" is ", self.sync("--only", "antigravity").stderr)

    def test_antigravity_plugin_external_link_stays_valid(self):
        container = self.tempdir()
        shutil.copytree(self.repo, container / "repo")
        self.repo = container / "repo"
        plugin = self.home / self.AGY
        plugin.mkdir(parents=True)
        # A string-prefix comparison would mistake these for the checkout, one in each direction.
        skills, agents = container / "repo-plugin", container / "rep"
        (skills / "old-command").mkdir(parents=True)
        (skills / "old-command" / "SKILL.md").write_text("stale")
        agents.mkdir()
        (agents / "old-agent.md").write_text("stale")
        (plugin / "skills").symlink_to(skills)
        (plugin / "agents").symlink_to(agents)
        source = self.tree(self.repo)

        self.sync("--only", "antigravity")
        self.assertTrue((skills / "ship-spec" / "SKILL.md").is_file())
        self.assertTrue(list(agents.glob("*.md")))
        for gone, name in ((skills / "old-command", "old-command/SKILL.md"),
                           (agents / "old-agent.md", "old-agent.md")):
            self.assertFalse(gone.exists())
            (backup,) = self.home.glob(f".dot-agents-backup/*/_abs/**/{name}")
            self.assertEqual(backup.read_text(), "stale")
        self.assertEqual((plugin / "skills").readlink(), skills)
        self.assertEqual((plugin / "agents").readlink(), agents)

        installed = self.tree(self.home, container)
        for args in (("--dry-run",), ()):
            self.assertNotIn(" is ", self.sync("--only", "antigravity", *args).stderr)
        self.assertEqual(self.errors(self.doctor("--only", "antigravity")), [])
        self.assertEqual(self.tree(self.home, container), installed)
        self.assertEqual(self.tree(self.repo), source)

    def test_doctor_output_is_safe_to_print(self):
        self.sync("--only", "codex")
        (self.home / ".codex" / "skills" / "bad\nPASS codex: forged\x1b[2J").symlink_to(
            self.repo / "skills" / "gone")
        lines = self.doctor("--only", "codex", rc=1)
        self.assert_line(lines, "ERROR", "codex", "stale: skills/bad?PASS codex: forged?[2J;")
        self.assertEqual(self.found(lines, "PASS", "codex", "forged"), [])
        lines = self.doctor("--only", "codex", rc=1, env={"PYTHONIOENCODING": "ascii"})
        self.assert_line(lines, "ERROR", "codex", "managed links ? stale")

    def test_doctor_pi_unreadable_paths(self):
        self.sync("--only", "pi")
        pi = self.home / ".pi" / "agent"
        with self.unreadable(pi / "skills"):
            lines = self.doctor("--only", "pi", rc=1)
            self.assert_line(lines, "ERROR", "pi", "managed links", "inaccessible", "skills/handoff")
            self.assert_line(lines, "PASS", "pi", "config")
            preview = self.sync("--dry-run", "--only", "pi")
            self.assertIn("cannot inspect", preview.stderr)
            result = self.sync("--only", "pi", ok=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PermissionError", result.stderr)

        locked = self.home / "locked"
        locked.mkdir()
        for name in ("skills/handoff", "AGENTS.md"):
            (pi / name).unlink()
            (pi / name).symlink_to(locked / name)
        with self.unreadable(locked):
            lines = self.doctor("--only", "pi", rc=1)
            self.assert_line(lines, "ERROR", "pi", "managed links", "inaccessible", "skills/handoff")
            self.assert_line(lines, "PASS", "pi", "config")
            self.assert_line(lines, "WARN", "pi", "AGENTS.md", "user-owned")

    def test_doctor_unreadable_repo_inputs(self):
        self.sync("--only", "antigravity")
        agent = self.repo / "agents" / "broken.md"
        agent.write_bytes(bytes([255, 254]))

        def one_error(kind):
            with self.subTest(agent=kind):
                lines = self.doctor("--only", "antigravity", rc=1)
                self.assertEqual(len(self.errors(lines)), 1, lines)
                self.assert_line(lines, "ERROR", "antigravity", "generated plugin",
                                 "agents/broken.md", "in this checkout")
                self.assert_line(lines, "PASS", "antigravity", "managed links")
                self.assert_line(lines, "PASS", "antigravity", "config")
                self.assertEqual(self.found(lines, "PASS", "antigravity", "generated plugin"), [])

        one_error("not UTF-8")
        agent.write_text("body")
        with self.unreadable(agent):
            one_error("unreadable")

        with self.subTest("a failing claude check keeps the private one"), self.unreadable(
                self.repo / "agents"):
            lines = self.doctor("--only", "claude", rc=1)
            self.assert_line(lines, "ERROR", "claude", "could not inspect")
            self.assert_line(lines, "WARN", "claude", "supply ~/.claude/TASK-CONTEXT.md")

    def test_doctor_plugin_manifest_shape(self):
        self.sync("--only", "antigravity")
        manifest = self.home / ".gemini" / "config" / "plugins" / "dot-agents" / "plugin.json"
        good = json.loads(manifest.read_text())
        for label, data in (
            ("empty", {}),
            ("other name", {**good, "name": "other"}),
            ("name is not a string", {**good, "name": 1}),
            *((f"no {key}", {k: v for k, v in good.items() if k != key}) for key in good),
            *((f"{key} is a number", {**good, key: 1}) for key in good),
        ):
            with self.subTest(label):
                manifest.write_text(json.dumps(data))
                lines = self.doctor("--only", "antigravity", rc=1)
                self.assert_line(lines, "ERROR", "antigravity", "plugin.json", "wrong type",
                                 "move it aside, then ./sync.sh --only antigravity")
                self.assertEqual(self.found(lines, "PASS", "antigravity", "config"), [])
        manifest.write_text(json.dumps({**good, "version": "9", "description": "old", "extra": 1}))
        self.assert_line(self.doctor("--only", "antigravity"), "PASS", "antigravity", "config")


class GitIdentityHookTest(unittest.TestCase):
    def run_hook(self, event, command="", cwd=None, raw=None):
        payload = {"hook_event_name": event, "cwd": str(cwd or self.dir / "work"),
                   "tool_input": {"command": command}}
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "git_identity_hook.py")],
                           input=json.dumps(payload) if raw is None else raw, env=self.env,
                           capture_output=True, text=True, check=True)
        return r.stdout

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        gc = self.dir / "gitconfig"
        gc.write_text("[user]\n\tname = Me\n\temail = me@example.com\n")
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                    "GIT_CONFIG_GLOBAL": str(gc), "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.dir)}
        git = lambda *a, cwd=self.dir: subprocess.run(  # noqa: E731
            ["git", *a], cwd=cwd, env=self.env, check=True, capture_output=True)
        git("init", "-q", "--bare", "origin.git")
        git("clone", "-q", "origin.git", "work")
        self.git = lambda *a: git(*a, cwd=self.dir / "work")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        self.git("push", "-q", "origin", "HEAD")

    def test_session_start_drops_placeholder_identity(self):
        self.git("config", "user.email", "a@b")
        self.git("config", "user.name", "t")
        self.run_hook("SessionStart")
        r = subprocess.run(["git", "config", "--local", "user.email"], cwd=self.dir / "work",
                           env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.stdout, "")

    def test_push_blocked_for_other_author(self):
        self.assertEqual(self.run_hook("PreToolUse", "git push"), "")
        self.git("-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
        self.assertIn('"deny"', self.run_hook("PreToolUse", "git push"))
        self.assertEqual(self.run_hook("PreToolUse", "git status"), "")

    def test_push_blocked_from_another_dir(self):
        self.git("-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
        subprocess.run(["git", "clone", "-q", "origin.git", "my repo"], cwd=self.dir, env=self.env, check=True)
        subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty",
                        "-m", "x"], cwd=self.dir / "my repo", env=self.env, check=True)
        for cmd in ("cd work && git push", f"cd /tmp && cd {self.dir}/work && git push -q",
                    f"git -C {self.dir}/work push", "git -C 'work' push origin HEAD",
                    'cd "my repo" && git push', "cd 'my repo' && git push", r"cd my\ repo; git push",
                    f"cd '{self.dir}/my repo' && git push", 'git -C "my repo" push',
                    "cd work; git push", "cd work&&git push", "if true; then cd work; git push; fi",
                    "echo hi # note\ncd work && git push",
                    "git --git-dir=work/.git push", "git --git-dir work/.git push",
                    "GIT_DIR=work/.git git push", "env GIT_DIR=work/.git git push",
                    "pushd work && git push", "sh -c 'cd work && git push'",
                    "cd -P work && git push", "cd -- work && git push", "cd ~/work && git push",
                    "cd work && git -C . push", f"cd {self.dir} && git -C work push",
                    "git -C other -C ../work push", 'git commit -m "fix push" && git -C work push',
                    "git -C /tmp status; cd work && git push",
                    "git push --dry-run origin; cd work && git push"):
            self.assertIn('"deny"', self.run_hook("PreToolUse", cmd, cwd=self.dir), cmd)
        for cmd in ("(cd /tmp && ls) && git push", "cd nosuch; git push", "cd && git push",
                    'git commit -m "don\'t push'):
            self.assertIn('"deny"', self.run_hook("PreToolUse", cmd), cmd)

    def test_push_checks_pushed_refs(self):
        self.git("checkout", "-q", "-b", "bad")
        self.git("-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
        self.git("checkout", "-q", "-")
        self.assertEqual(self.run_hook("PreToolUse", "git push"), "")
        for cmd in ("git push origin bad", "git push origin bad:main", "git push --all origin",
                    "git push -u origin +bad"):
            self.assertIn('"deny"', self.run_hook("PreToolUse", cmd), cmd)

    def test_malformed_input(self):
        for raw in ("", '{"tool_input": null}', '{"tool_input": {"command": null}}'):
            self.assertEqual(self.run_hook("PreToolUse", raw=raw), "", raw)

    def test_repo_identity_config_denied(self):
        for cmd in ("git config user.email a@b", "cd x && git config --local user.name t",
                    'git -C repo config --worktree user.name "T T"', "git config USER.EMAIL a@b",
                    "git config user.Email t@b", 'git config --local "user.email" a@b',
                    "git config 'user.name' t", "git config user.name --local t",
                    "git config --local user.email x # --global", "git config user.name 'x --global'",
                    "git config --replace-all user.name -- t", "git config set user.email a@b"):
            self.assertIn('"deny"', self.run_hook("PreToolUse", cmd), cmd)
        for cmd in ("git config --global user.email me@example.com", "git config user.email",
                    "git -c user.email=a@b -c user.name=t commit -m x",
                    "git config --local --unset user.email", "git config get user.email",
                    "git config --get user.name", "git commit -m 'docs: git config user.name foo'",
                    "echo git config user.email a@b", "grep -rn 'git config user.name t' .",
                    "echo \"it's"):
            self.assertEqual(self.run_hook("PreToolUse", cmd), "", cmd)

    def g(self, *args, cwd=None, check=True, **env):
        return subprocess.run(["git", *args], cwd=cwd or self.work, env={**self.env, **env},
                              check=check, capture_output=True, text=True)

    def rev(self, name="HEAD", cwd=None):
        return self.g("rev-parse", name, cwd=cwd).stdout.strip()

    def commit(self, subject, email=ME, cwd=None, **env):
        self.g("-c", f"user.email={email}", "-c", "user.name=Secretname",
               "commit", "-q", "--allow-empty", "-m", subject, cwd=cwd, **env)
        return self.rev(cwd=cwd)

    def raw_commit(self, email, name=b"t", headers=b""):
        body = (b"tree %s\nparent %s\nauthor %s <%s> 1700000000 +0000\n"
                b"committer t <t@example.invalid> 1700000000 +0000\n%s\nraw\n") % (
            self.rev("HEAD^{tree}").encode(), self.base.encode(), name, os.fsencode(email), headers)
        r = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], input=body,
                           cwd=self.work, env=self.env, check=True, capture_output=True)
        return r.stdout.decode().strip()

    def set_global(self, email):
        line = "" if email is None else f"\temail = {email}\n"
        (self.dir / "pp-gitconfig").write_text("[user]\n\tname = Me\n" + line)

    def fixture(self, name="pp", files=HOOK_FILES, init=()):
        (self.dir / "pp-blocklist").write_text("internal-host-[0-9]+\n")
        self.env = clean_env(HOME=str(self.dir), GIT_CONFIG_GLOBAL=str(self.dir / "pp-gitconfig"),
                             DOT_AGENTS_BLOCKLIST=str(self.dir / "pp-blocklist"))
        self.set_global(ME)
        self.work = self.dir / name
        self.g("init", "-q", "-b", "main", *init, str(self.work), cwd=self.dir)
        for f in files:
            self.assertTrue((REPO / f).is_file(), f"feature missing: {f}")
            (self.work / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / f, self.work / f)
        self.base = self.commit("base")
        self.g("update-ref", "refs/remotes/origin/main", self.base)

    def line(self, local, remote=ZERO, local_ref="refs/heads/secretref-local"):
        return f"{local_ref} {local} refs/heads/secretref-remote {remote}\n"

    def pre_push(self, *lines, code=0, remote="secretremote", url="/secret/url"):
        r = subprocess.run([str(self.work / ".githooks" / "pre-push"), remote, url],
                           input="".join(lines), cwd=self.work, env=self.env, capture_output=True,
                           text=True, check=False)
        self.assertNotIn("Traceback", r.stderr)
        if code is None:
            self.assertNotEqual(r.returncode, 0, lines)
        else:
            self.assertEqual(r.returncode, code, (lines, r.stderr))
        if r.returncode:
            self.assertIn("ERROR", r.stderr)
        return r.stderr

    def assert_mismatch(self, oid, *lines):
        err = self.pre_push(*(lines or (self.line(oid),)), code=1)
        self.assertIn(MISMATCH, err)
        self.assertIn(oid[:7], err)
        for secret in (ME, OTHER, "Secretname", "secretsubject", "secretref", "secretremote", "/secret/url"):
            self.assertNotIn(secret, err)

    def test_pre_push_input(self):
        self.fixture()
        good = self.commit("good")
        bad = self.commit("secretsubject", OTHER)
        gone = "3" * 40
        self.assertEqual(self.pre_push(), "")
        with self.subTest("branch renamed on the remote"):
            self.pre_push(self.line(bad), self.line(ZERO, bad, "(delete)"))
        for email in (ME, None):
            self.set_global(email)
            self.pre_push(self.line(ZERO, self.base, "(delete)"))
            self.pre_push(self.line(ZERO, gone, "(delete)"))
        self.set_global(ME)
        for raw in ("secretraw\n", "secretraw b c\n", self.line("abc123"), self.line(good[:12]),
                    self.line("g" * 40), self.line("0" * 39), self.line(good, "0" * 39),
                    self.line(good + "0" * 24), self.line("0" * 64), self.line("--all"),
                    self.line("1" * 40)):
            with self.subTest(raw=raw):
                self.assertNotIn("secretraw", self.pre_push(raw, code=None))
        self.assertIn("fetch", self.pre_push(self.line(good, "2" * 40), code=None).lower())
        self.pre_push(self.line(ZERO, gone, "(delete)"), self.line(good, self.base))
        self.pre_push(self.line(good, local_ref="HEAD@{0 days ago}"))
        self.assert_mismatch(bad, self.line(bad, local_ref="HEAD@{0 days ago}"))
        parent = self.commit("parent")
        tip = self.commit("child")
        (self.work / ".git" / "objects" / parent[:2] / parent[2:]).unlink()
        self.pre_push(self.line(tip), code=None)

    def test_pre_push_input_identity(self):
        self.fixture()
        good = self.commit("good")
        for email in (None, ""):
            with self.subTest(global_email=email):
                self.set_global(email)
                self.g("config", "user.email", ME)
                err = self.pre_push(self.line(good), code=None)
                self.assertIn("ERROR: pre-push: set global user.email before pushing", err)
                self.pre_push(self.line(self.base))
        self.set_global(ME)
        self.pre_push(self.line(self.commit("other committer", GIT_COMMITTER_EMAIL=OTHER)))
        self.assert_mismatch(self.commit("other author", GIT_AUTHOR_EMAIL=OTHER))
        self.g("checkout", "-q", "-B", "case", self.base)
        self.assert_mismatch(self.commit("secretsubject", "Me@example.invalid"))
        self.g("checkout", "-q", "-B", "foreign", self.base)
        foreign = self.commit("secretsubject", OTHER)
        (self.work / ".mailmap").write_text(f"Me <{ME}> <{OTHER}>\n")
        self.g("config", "log.mailmap", "true")
        self.assertEqual(self.g("log", "-1", "--format=%aE", foreign).stdout.strip(), ME)
        self.assert_mismatch(foreign)
        self.assertIn('"deny"', self.run_hook("PreToolUse", "git push", cwd=self.work))
        self.g("config", "user.email", OTHER)
        self.assert_mismatch(foreign)

    def test_push_non_ascii_email_with_log_encoding(self):
        self.fixture()
        self.g("config", "i18n.logOutputEncoding", "ISO-8859-1")
        email = "mé@exämple.invalid"
        (self.dir / "pp-gitconfig").write_text(f"[user]\n\temail = {email}\n", encoding="utf-8")
        self.pre_push(self.line(self.commit("good", email)))
        self.assertEqual(self.run_hook("PreToolUse", "git push", cwd=self.work), "")
        legacy = "[i18n]\n\tcommitEncoding = ISO-8859-1\n"
        for encoding, i18n in (("utf-8", legacy), ("latin-1", legacy), ("latin-1", "")):
            with self.subTest(config=encoding, i18n=i18n):
                self.g("checkout", "-q", "--detach", self.base)
                (self.dir / "pp-gitconfig").write_text(
                    f"[user]\n\tname = Me\n\temail = {email}\n{i18n}", encoding=encoding)
                self.g("commit", "-q", "--allow-empty", "-m", "mine")
                self.pre_push(self.line(self.rev()))
                self.assertEqual(self.run_hook("PreToolUse", "git push", cwd=self.work), "")
                foreign = self.commit("secretsubject", OTHER)
                self.assert_mismatch(foreign)
                self.assertIn('"deny"', self.run_hook("PreToolUse", "git push", cwd=self.work))
        for config, author in ((b"m\xe9@x.invalid", b"m\xe9@x.invalid"), (b"\xc3\xa9m\xe9@x.invalid", None),
                               (b"me@x.invalid\xc2\xa0", None)):
            with self.subTest(config=config):
                self.g("checkout", "-q", "--detach", self.base)
                (self.dir / "pp-gitconfig").write_bytes(b"[user]\n\tname = Me\n\temail = " + config + b"\n")
                if author:
                    self.g("checkout", "-q", "--detach", self.raw_commit(os.fsdecode(author)))
                else:
                    self.g("commit", "-q", "--allow-empty", "-m", "mine")
                self.pre_push(self.line(self.rev()))
                self.assertEqual(self.run_hook("PreToolUse", "git push", cwd=self.work), "")

    def test_pre_push_ignores_python_path(self):
        self.fixture()
        (self.dir / "json.py").write_text("raise SystemExit(3)\n")
        self.env["PYTHONPATH"] = str(self.dir)
        self.pre_push(self.line(self.commit("good")))

    def test_pre_push_input_history(self):
        self.fixture()
        bad = self.commit("secretsubject", OTHER)
        for i in range(12):
            tip = self.commit(f"good {i}")
        self.assert_mismatch(bad, self.line(tip))

        self.g("checkout", "-q", "-B", "many", self.base)
        many = [self.commit(f"bad {i}", OTHER) for i in range(13)]
        err = self.pre_push(self.line(many[-1]), self.line(many[5]), code=1)
        self.assertEqual(sum(oid[:7] in err for oid in many), 10, err)

        (self.work / "blob").write_text("data")
        blob = self.g("hash-object", "-w", "blob").stdout.strip()
        tree = self.rev("HEAD^{tree}")
        self.g("tag", "-a", "-m", "t", "of-tree", tree)
        self.g("tag", "-a", "-m", "t", "of-bad", bad)
        for email in (ME, None):
            self.set_global(email)
            self.pre_push(self.line(blob), self.line(tree), self.line(self.rev("of-tree")))
        self.set_global(ME)
        self.assert_mismatch(bad, self.line(self.rev("of-bad")))

        mine = self.g("commit-tree", "-p", self.base, "-m", "mine", tree).stdout.strip()
        self.g("replace", bad, mine)
        self.assertEqual(self.g("log", "-1", "--format=%ae", bad).stdout.strip(), ME)
        self.assert_mismatch(bad)
        self.g("replace", "-d", bad)

        gpg, gpg_ran = self.dir / "gpg", self.dir / "gpg-ran"
        gpg.write_text(f"#!/bin/sh\n: > '{gpg_ran}'\necho 'gpg: noise <{OTHER}>' >&2\nexit 1\n")
        gpg.chmod(0o755)
        for key, value in (("log.showSignature", "true"), ("log.decorate", "full"), ("gpg.program", str(gpg))):
            self.g("config", key, value)
        sig = b"gpgsig -----BEGIN PGP SIGNATURE-----\n \n aaaa\n -----END PGP SIGNATURE-----\n"
        signed = self.raw_commit(ME, headers=sig)
        self.assertIn("gpg: noise", self.g("log", "-1", "--format=%ae", signed).stdout)
        gpg_ran.unlink()
        self.pre_push(self.line(signed))
        self.assertEqual(self.run_hook("PreToolUse", f"git push origin {signed}:refs/heads/t", cwd=self.work), "")
        self.assertFalse(gpg_ran.exists())
        self.assert_mismatch(self.raw_commit(OTHER, headers=sig))
        for name in (b"\xff|\x01 name", "a\N{LINE SEPARATOR}b".encode()):
            mine, foreign = self.raw_commit(ME, name=name), self.raw_commit(OTHER, name=name)
            self.pre_push(self.line(mine))
            self.assert_mismatch(foreign)
            self.assertEqual(self.run_hook("PreToolUse", f"git push origin {mine}:refs/heads/t", cwd=self.work), "")
            self.assertIn('"deny"', self.run_hook("PreToolUse", f"git push origin {foreign}:refs/heads/t", cwd=self.work))

    def test_pre_push_scans_outgoing_commits(self):
        self.fixture()
        self.g("remote", "add", "origin", "/secret/url")
        bad, name = "on internal-host-3\n", "internal-host-4.txt"

        def add(path, text, message="add", *args):
            (self.work / path).write_text(text)
            self.g("add", path)
            self.g("-c", f"user.email={ME}", "commit", "-q", "-m", message, *args)
            return self.rev()

        def blocked(oid, kind, commit=None):
            err = self.pre_push(self.line(oid), code=1, remote="origin")
            self.assertIn("ERROR: pre-push: outgoing commits match", err)
            self.assertIn(f"{(commit or oid)[:12]} {kind}", err)
            if commit not in (None, oid):
                self.assertNotIn(oid[:12], err)
            for secret in ("internal-host", "ghp_"):
                self.assertNotIn(secret, err)

        def passes(oid):
            self.pre_push(self.line(oid), remote="origin")

        passes(add("ok", "fine\n"))
        clean = self.rev()
        side = add("f", bad)
        patch = self.g("format-patch", "-1", "--stdout").stdout
        removed = add("f", "gone\n")
        with self.subTest("removed again, still in the history"):
            blocked(removed, "content", side)
        for command in (("cherry-pick", side), ("merge", "-q", "--no-ff", "-m", "merge", side)):
            with self.subTest(command[0]):
                self.g("checkout", "-q", "--detach", clean)
                add("other", "x\n")
                self.g(*command)
                blocked(self.rev(), "content", self.rev() if command[0] == "cherry-pick" else side)
        with self.subTest("am"):
            self.g("checkout", "-q", "--detach", clean)
            subprocess.run(["git", "am", "-q"], input=patch, text=True, cwd=self.work, env=self.env,
                           check=True, capture_output=True)
            blocked(self.rev(), "content")
        for case, content, path, kind in (("text", bad, "m", "content"), ("binary", "\0" + bad, "m", "content"),
                                          ("-diff attribute", bad, "m.lock", "content"),
                                          ("file name", "x\n", name, "file name")):
            with self.subTest("only in the merge commit", case=case):
                conflict = "m.lock" if path == "m.lock" else "m"
                self.g("checkout", "-q", "--detach", clean)
                start = add(".gitattributes", "*.lock -diff\n")
                left = add(conflict, "left\n")
                self.g("checkout", "-q", "--detach", start)
                add(conflict, "right\n")
                self.g("merge", "-q", left, check=False)
                (self.work / conflict).write_text("both\n")
                self.g("add", conflict)
                blocked(add(path, content, "merge"), kind)
        with self.subTest("published content merged in"):
            self.g("update-ref", "refs/remotes/origin/pub", side)
            self.g("checkout", "-q", "--detach", clean)
            add("other", "x\n")
            self.g("merge", "-q", "--no-ff", "-m", "merge", side)
            passes(self.rev())
            passes(add("f", "gone\n", "remove it"))
        with self.subTest("published where origin fetches from, pushed to its pushurl"):
            self.pre_push(self.line(self.rev()), code=1, remote="origin", url="/public/url")
        with self.subTest("published on another remote only"):
            self.pre_push(self.line(self.rev()), code=1, remote="other")
            self.g("update-ref", "refs/remotes/origin/pub", clean)
            self.g("update-ref", "refs/remotes/private/pub", side)
            blocked(side, "content")
            self.g("update-ref", "-d", "refs/remotes/private/pub")
            self.g("update-ref", "-d", "refs/remotes/origin/pub")
        with self.subTest("published line beside a conflict"):
            self.g("checkout", "-q", "--detach", clean)
            published = add("c", bad + "theirs\n")
            self.g("update-ref", "refs/remotes/origin/pub", published)
            self.g("checkout", "-q", "--detach", clean)
            add("c", "mine\n")
            self.g("merge", "-q", published, check=False)
            merged = add("c", bad + "both\n", "merge")
            self.assertIn("+ on internal-host-3", self.g("show", "--cc", merged).stdout)
            passes(merged)
            self.g("update-ref", "-d", "refs/remotes/origin/pub")
        with self.subTest("conflict settled with the published side"):
            self.g("checkout", "-q", "--detach", clean)
            published = add("b", "\0theirs internal-host-6\n")
            self.g("update-ref", "refs/remotes/origin/pub", published)
            self.g("checkout", "-q", "--detach", clean)
            add("b", "\0mine\n")
            self.g("merge", "-q", published, check=False)
            self.g("checkout", "--theirs", "b")
            passes(add("ok", "6\n", "merge", "-a"))
            self.g("update-ref", "-d", "refs/remotes/origin/pub")
        for kind, args in (("file name", (name, "x\n")), ("message", ("ok", "2\n", "see internal-host-5")),
                           ("message", ("ok", "3\n", "fix\n\n# internal-host-5")),
                           ("content", ("ok", "ghp_" + "a" * 30 + "\n")),
                           ("content", ("ok", "\0internal-host-5\n")),
                           ("content", ("ok", "++ internal-host-5\n"))):
            with self.subTest(kind, args=args):
                self.g("checkout", "-q", "--detach", clean)
                blocked(add(*args), kind)
        with self.subTest("non-ASCII"):
            (self.dir / "pp-blocklist").write_text("internal-host-[0-9]+\n^Ørsted\n", encoding="utf-8")
            self.g("config", "i18n.logOutputEncoding", "ISO-8859-1")
            for kind, args in (("message", ("ok", "5\n", "Ørsted")), ("file name", ("Ørsted.txt", "x\n"))):
                self.g("checkout", "-q", "--detach", clean)
                blocked(add(*args), kind)
            self.g("config", "--unset", "i18n.logOutputEncoding")
        with self.subTest("anchored pattern"):
            (self.dir / "pp-blocklist").write_text("internal-host-3$\n^internal-host-4\n")
            self.g("checkout", "-q", "--detach", clean)
            blocked(add('internal-host-4 "x".txt', "x\n"), "file name")
            self.g("checkout", "-q", "--detach", clean)
            blocked(add("ok", "7\n", "on internal-host-3\r\n", "--cleanup=verbatim"), "message")
            self.g("checkout", "-q", "--detach", clean)
            start = add(".gitattributes", "*.lock -diff\n")
            left = add("m.lock", "left\n")
            self.g("checkout", "-q", "--detach", start)
            add("m.lock", "right\n")
            self.g("merge", "-q", left, check=False)
            blocked(add("m.lock", "on internal-host-3\r\n", "merge"), "content")
            (self.dir / "pp-blocklist").write_text("internal-host-[0-9]+\n")
        with self.subTest("hidden by git replace"):
            self.g("checkout", "-q", "--detach", clean)
            self.g("replace", side, clean)
            blocked(side, "content")
            self.g("replace", "-d", side)
        with self.subTest("removing a published name"):
            self.g("checkout", "-q", "--detach", clean)
            published = add(name, "x\n")
            self.g("update-ref", "refs/remotes/origin/pub", published)
            passes(add(name, "edited\n"))
            self.g("rm", "-q", name)
            passes(add("ok", "4\n"))
            self.g("update-ref", "-d", "refs/remotes/origin/pub")
        with self.subTest("git config that changes the output"):
            for key, value in (("color.ui", "always"), ("diff.external", "true"), ("log.showRoot", "false"),
                               ("log.diffMerges", "off"), ("log.showSignature", "true")):
                self.g("config", key, value)
            blocked(side, "content")
            self.g("checkout", "-q", "--orphan", "root")
            blocked(add("f", bad), "content")
        with self.subTest("no blocklist"):
            self.g("checkout", "-q", "--detach", clean)
            self.env["DOT_AGENTS_BLOCKLIST"] = str(self.dir / "missing")
            self.assertIn("unreadable", self.pre_push(self.line(clean), code=1))
            passes(self.base)
            self.env["DOT_AGENTS_ALLOW_NO_BLOCKLIST"] = "1"
            passes(clean)

    def test_pre_push_input_sha256(self):
        self.fixture(init=("--object-format=sha256",))
        good = self.commit("good")
        self.pre_push(self.line(good, "0" * 64), self.line("0" * 64, self.base, "(delete)"))
        self.assert_mismatch(bad := self.commit("secretsubject", OTHER), self.line(bad, "0" * 64))
        self.pre_push(self.line(good), code=None)

    def bare_refs(self, bare):
        return dict(reversed(row.split(" ", 1)) for row in self.g(
            "for-each-ref", "--format=%(objectname) %(refname)", cwd=bare).stdout.splitlines())

    def assert_push_rejected(self, bare, oid, *refspecs, cwd=None):
        before = self.bare_refs(bare)
        r = self.g("push", "origin", *refspecs, cwd=cwd, check=False)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn(MISMATCH, r.stderr)
        self.assertIn(oid[:7], r.stderr)
        self.assertEqual(self.bare_refs(bare), before)

    def test_pre_push_refs(self):
        self.fixture()
        fork, upstream = self.dir / "fork.git", self.dir / "upstream.git"
        for name, bare in (("origin", fork), ("upstream", upstream)):
            self.g("init", "-q", "--bare", str(bare))
            self.g("remote", "add", name, str(bare))
        self.commit("shared foreign", OTHER)
        self.g("push", "-q", "origin", "main", "main:refs/heads/doomed")
        self.g("checkout", "-q", "-b", "up")
        self.commit("upstream foreign", OTHER)
        self.g("push", "-q", "upstream", "up:main")
        self.g("fetch", "-q", "upstream")
        self.g("checkout", "-q", "-b", "known", "main")
        old = self.commit("known foreign", OTHER)
        self.g("push", "-q", str(fork), "known")
        self.g("update-ref", "-d", "refs/remotes/origin/known")
        self.assertEqual(self.g("for-each-ref", "--contains", old, "refs/remotes").stdout, "")
        self.g("config", "core.hooksPath", ".githooks")

        for branch, start, ref in (("main", None, "main"), ("feature", "upstream/main", "feature"),
                                   ("known", None, "known")):
            with self.subTest("allowed", ref=ref):
                self.g("checkout", "-q", *(("-b", branch, start) if start else (branch,)))
                tip = self.commit(f"mine on {ref}")
                self.g("push", "-q", "origin", f"HEAD:refs/heads/{ref}")
                self.assertEqual(self.bare_refs(fork)[f"refs/heads/{ref}"], tip)

        self.g("checkout", "-q", "-b", "bad", "main")
        bad = self.commit("unpublished foreign", OTHER)
        self.commit("mine over foreign")
        with self.subTest("foreign ancestor under my tip"):
            self.assert_push_rejected(fork, bad, "HEAD:refs/heads/new")
        with self.subTest("foreign side parent"):
            self.g("checkout", "-q", "-b", "side", "main")
            side = self.commit("side foreign", OTHER)
            self.g("checkout", "-q", "-b", "merged", "main")
            self.commit("mine beside")
            self.g("merge", "-q", "--no-ff", "-m", "merge", "side")
            self.assert_push_rejected(fork, side, "HEAD:refs/heads/merged")
        self.g("checkout", "-q", "main")
        with self.subTest("annotated tag of bad history"):
            self.g("tag", "-a", "-m", "v1", "v1", bad)
            self.assert_push_rejected(fork, bad, "refs/tags/v1")
        with self.subTest("explicit bad sha with good HEAD"):
            self.assert_push_rejected(fork, bad, f"{bad}:refs/heads/sha")
        with self.subTest("deletion with bad HEAD"):
            self.g("checkout", "-q", "bad")
            self.g("push", "-q", "origin", ":refs/heads/feature")
            self.assertNotIn("refs/heads/feature", self.bare_refs(fork))
            self.g("checkout", "-q", "main")
        with self.subTest("one bad ref rejects the whole push"):
            good = self.commit("good update")
            self.assert_push_rejected(fork, bad, f"{good}:refs/heads/main", f"{bad}:refs/heads/newbad",
                                      ":refs/heads/doomed")
            self.g("push", "-q", "origin", f"{good}:refs/heads/main")
            self.g("push", "-q", "origin", ":refs/heads/doomed")
            refs = self.bare_refs(fork)
            self.assertEqual(refs["refs/heads/main"], good)
            self.assertNotIn("refs/heads/doomed", refs)
            self.assertNotIn("refs/heads/newbad", refs)

    def test_terminal_push_after_sync(self):
        blocklist = self.dir / ".config" / "dot-agents" / "blocked-patterns"
        blocklist.parent.mkdir(parents=True)
        blocklist.write_text("secret-host-[0-9]+\n")
        files = ("sync.sh", "scripts/sync.py", "scripts/git_identity_hook.py", "mcp.json",
                 "instructions/AGENTS.md", ".githooks/pre-commit", ".githooks/commit-msg",
                 ".githooks/patterns.sh")
        for adapter in (False, True):
            with self.subTest(adapter=adapter):
                self.fixture(f"terminal-{adapter}", files + ((".githooks/pre-push",) if adapter else ()))
                bare = self.dir / f"terminal-{adapter}.git"
                self.g("init", "-q", "--bare", str(bare))
                self.g("remote", "add", "origin", str(bare))
                self.g("push", "-q", "origin", "HEAD:refs/heads/main")
                r = subprocess.run(["./sync.sh", "--only", "codex"], cwd=self.work, env=self.env,
                                   capture_output=True, text=True, check=False)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.g("config", "--get", "core.hooksPath").stdout.strip(), ".githooks")
                good = self.commit("mine")
                self.g("push", "-q", "origin", "HEAD:refs/heads/task")
                self.assertEqual(self.bare_refs(bare)["refs/heads/task"], good)
                bad = self.commit("foreign", OTHER)
                if adapter:
                    self.assert_push_rejected(bare, bad, "HEAD:refs/heads/task")
                else:
                    self.g("push", "-q", "origin", "HEAD:refs/heads/task")
                    self.assertEqual(self.bare_refs(bare)["refs/heads/task"], bad)

    def add_origin(self):
        bare = self.dir / "bare origin.git"
        self.g("init", "-q", "--bare", "-b", "main", str(bare))
        self.g("remote", "add", "origin", str(bare))
        self.g("push", "-q", "origin", "main")
        return bare

    def test_pre_push_adapter_location(self):
        self.fixture("pp spaced repo")
        bare = self.add_origin()
        older, without = self.dir / "older wt", self.dir / "plain wt"
        for wt in (older, without):
            self.g("worktree", "add", "-q", "--detach", str(wt))
        (older / "scripts").mkdir()
        (older / "scripts" / "git_identity_hook.py").write_text("raise SystemExit('old script')\n")
        (self.work / ".git" / "hooks" / "pre-push").symlink_to(Path("..", "..", ".githooks", "pre-push"))
        absolute = str(self.work / ".githooks")
        for case, cwd, hooks_path in (("symlink", self.work, None), ("relative", self.work, ".githooks"),
                                      ("older", older, absolute), ("without", without, absolute)):
            with self.subTest(case):
                if hooks_path:
                    self.g("config", "core.hooksPath", hooks_path)
                self.g("checkout", "-q", "--detach", self.base, cwd=cwd)
                good = self.commit(case, cwd=cwd)
                r = self.g("push", "-q", "origin", f"HEAD:refs/heads/{case}", cwd=cwd, check=False)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.bare_refs(bare)[f"refs/heads/{case}"], good)
                bad = self.commit("secretsubject", OTHER, cwd=cwd)
                self.assert_push_rejected(bare, bad, f"HEAD:refs/heads/{case}", cwd=cwd)

    def test_pre_push_on_python_3_9(self):
        python = python_3_9(self)
        self.fixture()
        (self.dir / "bin").mkdir()
        (self.dir / "bin" / "python3").symlink_to(python)
        self.env["PATH"] = f"{self.dir / 'bin'}{os.pathsep}{self.env['PATH']}"
        self.pre_push(self.line(self.commit("good")))
        self.assert_mismatch(self.commit("secretsubject", OTHER))

    def home_config(self, files):
        home = Path(tempfile.mkdtemp(dir=self.dir))
        for name, text in files.items():
            (home / name).parent.mkdir(parents=True, exist_ok=True)
            (home / name).write_text(text)
        self.env = {k: v for k, v in self.env.items() if k not in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME")}
        self.env["HOME"] = str(home)

    def work_identity(self):
        return {".gitconfig": f'[user]\n\tname = Me\n\temail = {OTHER}\n'
                              f'[includeIf "gitdir:{self.work}/"]\n\tpath = work\n',
                "work": f"[user]\n\temail = {ME}\n"}

    def test_global_email_sources(self):
        self.fixture()
        user = f"[user]\n\tname = Me\n\temail = {ME}\n"
        for case, files in (
            ("include", {".gitconfig": "[include]\n\tpath = id\n", "id": user}),
            ("xdg beside gitconfig", {".gitconfig": "[init]\n\tdefaultBranch = main\n",
                                      ".config/git/config": user}),
            ("includeIf", self.work_identity()),
            ("brackets", {".gitconfig": f"[user]\n\temail = <{ME}>\n"}),
            ("single quotes", {".gitconfig": f"[user]\n\temail = '{ME}'\n"}),
            ("punctuation", {".gitconfig": f'[user]\n\temail = ":;{ME};:,"\n'}),
            ("inner brackets", {".gitconfig": "[user]\n\temail = " + ME.replace("@", "<@>") + "\n"}),
            ("control characters", {".gitconfig": f"[user]\n\temail = \x0b{ME}\x1f\n"}),
            ("inner newline", {".gitconfig": '[user]\n\temail = "' + ME.replace("@", "\\n@") + '"\n'}),
        ):
            with self.subTest(case):
                self.home_config(files)
                self.g("checkout", "-q", "--detach", self.base)
                self.pre_push(self.line(self.commit("good")))
                self.g("config", "user.email", OTHER)
                self.assert_mismatch(self.commit("secretsubject", OTHER))
                self.g("config", "--unset", "user.email")

    def test_global_email_before_git_2_26(self):
        self.fixture()
        good, foreign = self.commit("good"), self.commit("secretsubject", OTHER)
        fake_git(self.dir / "old-git", "--show-scope", 129)
        self.env["PATH"] = f"{self.dir / 'old-git'}{os.pathsep}{self.env['PATH']}"
        self.g("config", "user.email", OTHER)
        user = f"[user]\n\temail = {ME}\n"
        for case, files in (("include", {".gitconfig": "[include]\n\tpath = id\n", "id": user}),
                            ("xdg beside gitconfig", {".gitconfig": "[init]\n\tdefaultBranch = main\n",
                                                      ".config/git/config": user})):
            with self.subTest(case):
                self.home_config(files)
                self.pre_push(self.line(good))
                self.assert_mismatch(foreign)
                self.assertIn('"deny"', self.run_hook("PreToolUse", "git push", cwd=self.work))
                self.assertEqual(self.run_hook("SessionStart", cwd=self.work), "")
        self.home_config({})
        self.assertIn("set global user.email", self.pre_push(self.line(good), code=1))

    def test_claude_push_uses_email_of_pushed_repo(self):
        self.fixture()
        session = self.dir / "work"
        self.home_config(self.work_identity())
        self.commit("mine")
        cmd = f"cd '{self.work}' && git push"
        self.assertEqual(self.run_hook("PreToolUse", cmd, cwd=session), "")
        self.assertEqual(self.run_hook("PreToolUse", f"git --git-dir='{self.work}/.git' push", cwd=session), "")
        self.commit("foreign", OTHER)
        self.commit("foreign there", ME, cwd=session)
        out = self.run_hook("PreToolUse", f"git push; {cmd}", cwd=session)
        self.assertIn(f"not authored as {OTHER} or {ME}:\\n", out)
        out = self.run_hook("PreToolUse", cmd, cwd=session)
        self.assertIn(f"Unpushed commits are not authored as {ME}:\\n", out)
        self.assertEqual(self.run_hook("SessionStart", cwd=self.dir), "")
        self.home_config({})
        self.assertEqual(self.run_hook("PreToolUse", cmd, cwd=session), "")
        self.assertIn("No global git identity", self.run_hook("SessionStart", cwd=self.dir))
        self.home_config({**self.work_identity(), ".gitconfig": f'[includeIf "gitdir:{self.work}/"]\n\tpath = work\n'})
        self.assertEqual(self.run_hook("SessionStart", cwd=self.work), "")

    def test_pre_push_differing_remote_tag(self):
        self.fixture()
        bare = self.add_origin()
        other = self.dir / "other clone"
        self.g("clone", "-q", str(bare), str(other))
        self.commit("theirs", OTHER, cwd=other)
        self.g("tag", "-a", "-m", "theirs", "v1", cwd=other)
        self.g("push", "-q", "origin", "v1", cwd=other)
        theirs = self.bare_refs(bare)["refs/tags/v1"]
        for tag in ("v1", "v2"):
            self.commit(f"mine {tag}")
            self.g("tag", "-a", "-m", "mine", tag)
        self.g("config", "core.hooksPath", ".githooks")
        r = self.g("push", "origin", "--tags", check=False)
        self.assertNotIn("ERROR: pre-push", r.stderr)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        refs = self.bare_refs(bare)
        self.assertEqual(refs["refs/tags/v1"], theirs)
        self.assertEqual(refs["refs/tags/v2"], self.rev("refs/tags/v2"))
        bad = self.commit("secretsubject", OTHER)
        self.g("tag", "-f", "-a", "-m", "mine", "v1")
        self.assert_push_rejected(bare, bad, "--force", "refs/tags/v1")

    def test_pre_push_never_fetches(self):
        self.fixture()
        bare = self.add_origin()
        for key in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
            self.g("config", key, "true", cwd=bare)
        partial = self.dir / "partial clone"
        self.g("clone", "-q", "--filter=blob:none", f"file://{bare}", str(partial))
        self.g("checkout", "-q", "-b", "side")
        theirs = self.commit("theirs")
        self.g("push", "-q", "origin", "side")
        for f in HOOK_FILES:
            (partial / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / f, partial / f)
        self.work = partial
        self.assertIn("git fetch", self.pre_push(self.line(self.commit("mine"), theirs), code=1))

    def test_pre_push_without_git(self):
        self.fixture()
        line = self.line(self.commit("good"))
        tools = self.dir / "tools"
        tools.mkdir()
        for name in ("bash", "python3", "dirname", "readlink"):
            (tools / name).symlink_to(shutil.which(name))
        self.env["PATH"] = str(tools)
        self.assertIn("running git failed", self.pre_push(line, code=1))

    def test_pre_push_ref_outside_the_fetch_refspec(self):
        self.fixture()
        bare = self.add_origin()
        other = self.dir / "other clone"
        self.g("clone", "-q", str(bare), str(other))
        self.g("checkout", "-q", "-b", "side", cwd=other)
        self.commit("theirs", cwd=other)
        self.g("push", "-q", "origin", "side", "side:refs/notes/commits", cwd=other)
        self.g("config", "core.hooksPath", ".githooks")
        self.g("config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
        good = self.commit("mine")
        self.g("push", "-q", "--force", "origin", "HEAD:refs/notes/commits")
        self.assertEqual(self.bare_refs(bare)["refs/notes/commits"], good)
        r = self.g("push", "--force", "origin", "HEAD:side", check=False)
        self.assertIn("git fetch <remote> <branch>", r.stderr)
        self.g("fetch", "-q", "origin", "side")
        self.g("push", "-q", "--force", "origin", "HEAD:side")
        self.assertEqual(self.bare_refs(bare)["refs/heads/side"], good)


class AddressReviewPostHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "pr-59.json"
        self.state.write_text(json.dumps({"repo": "acme/shop", "n": 59, "me": "sam", "round_id": "r1"}))
        self.draft = self.dir / "draft.md"
        self.draft.write_text(
            "=== reply PRRT_1\nFixed line 1.\n"
            "=== summary\nFixed the race.\n```text\n=== description\nquoted\n```\n"
            "=== description\nUpdated PR description.\n"
            "=== log\n{\"title\": \"t1\"}\n"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def token(self, draft=None):
        """As round.approval_token makes it."""
        digest = hashlib.sha256((draft or self.draft).read_bytes()).hexdigest()
        return "c0ffee:" + hashlib.sha256(json.dumps(["acme/shop", 59, "sam", "r1", "c0ffee", digest]).encode()).hexdigest()

    def run_hook(self, command="", cwd=None, raw=None):
        command = command and re.sub(r"\btok\b", self.token(), command)
        payload = {"hook_event_name": "PreToolUse", "cwd": str(cwd or self.dir),
                   "tool_input": {"command": command}}
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "address_review_post_hook.py")],
                           input=json.dumps(payload) if raw is None else raw,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_asks_with_preview_on_submit_forms(self):
        for cmd in (
            f"python3 -I skills/address-review/scripts/round.py post --submit {self.state} {self.draft} tok",
            f"python3 -I round.py post {self.state} {self.draft} tok --submit",
            "python3 -I round.py post --submit -- pr-59.json draft.md tok",
            "uv run --no-project python round.py post --submit pr-59.json draft.md tok",
            "timeout 60 env FOO=1 python3.12 /path/to/round.py post --submit pr-59.json draft.md tok",
            f"cd {self.dir} && ./round.py post --submit pr-59.json draft.md tok",
            "bash -c 'python3 -I round.py post --submit pr-59.json draft.md tok'",
            "R=skills/address-review/scripts/round.py; D=draft.md; J=pr-59.json; F=--submit; python3 -I $R post $F $J $D tok",
            "export R=round.py; A='--submit pr-59.json draft.md tok'; python3 $R post $A",
            "echo a\n\npython3 -I round.py post --submit pr-59.json draft.md tok",
            "git push origin x &&\npython3 -I round.py post --submit pr-59.json draft.md tok",
            "python3 -I round.py post \\\n  --submit pr-59.json draft.md tok",
            "python3 -I round.py \\\n  post --submit \\\n  pr-59.json draft.md tok",
            "bash -lc 'python3 round.py post --submit pr-59.json draft.md tok'",
            "rtk proxy python3 round.py post --submit pr-59.json draft.md tok",
            "2>/dev/null nice -n 5 env -i python3 -X dev round.py post --submit pr-59.json draft.md tok",
            'out="$(python3 round.py post --submit pr-59.json draft.md tok)"',
            "python3 round.py post --sub\"mit\" pr-59.json draft.md tok",
        ):
            out = self.run_hook(cmd, cwd=self.dir if "cd " not in cmd else Path("/tmp"))
            self.assertTrue(out, cmd)
            decision = json.loads(out)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "ask", cmd)
            reason = decision["permissionDecisionReason"]
            self.assertIn("acme/shop#59", reason, cmd)
            self.assertIn("1 reply", reason, cmd)
            self.assertIn("Fixed the race.", reason, cmd)
            self.assertIn("Updated PR description.", reason, cmd)

    def test_asks_on_evasion_and_missing_draft(self):
        for cmd in (
            "python3 -I round.py post --submit missing.json missing.md tok",
            "python3 -I round.py post $(echo --submit) pr-59.json draft.md tok",
            "python3 -I round.py $(echo post --submit) pr-59.json draft.md tok",
            "python3 -c 'import round; round.post(\"a\", \"b\", \"c\", submit=True)'",
            "python3 -I round.py post --submit 'unterminated",
            "python3 -c'import round; round.post(1, 2, 3, submit=True)'",
            "python3 -c 'import round; round.submit_review(1, 2, 3)'",
            "python3 -c 'from round import post; post(1, 2, 3, submit=True)'",
            "python3 round.py post --sub\\mit pr-59.json draft.md tok",
            "# it's\npython3 round.py post --submit pr-59.json draft.md tok\n# don't",
            "echo `python3 round.py post --submit pr-59.json draft.md tok`",
            "echo round.py post --submit",
        ):
            out = self.run_hook(cmd)
            self.assertTrue(out, cmd)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask", cmd)

    def test_large_import_heavy_command_is_fast(self):
        start = time.monotonic()
        for lines in ("import os\n", "from a import b  # round (submit=1)\n"):
            self.assertEqual(self.run_hook("cat > x.py <<'E'\n" + lines * 10_000 + "E"), "")
        self.assertIn("could not be previewed", self.run_hook("gh pr comment 1 --body 'round --submit " + "a" * 1_000_000 + "'"))
        self.assertLess(time.monotonic() - start, 10)  # took far longer when every import rescanned the rest

    def test_doubled_variable_stays_small(self):
        spec = importlib.util.spec_from_file_location("post_hook", REPO / "scripts" / "address_review_post_hook.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        calls = hook.submit_calls("x=aaaa; " + "x=$x$x; " * 12 + "round.py post --submit $x b c", ".")
        self.assertLess(len(calls[0][0]), 5000)

    def test_preview_is_what_post_publishes(self):
        def reason(draft, cmd="python3 round.py post --submit pr-59.json draft.md tok"):
            self.draft.write_text(draft)
            return json.loads(self.run_hook(cmd))["hookSpecificOutput"]["permissionDecisionReason"]
        shown = reason("=== summary\nS\n    ```\n=== description\nintro\n=== Results ===\nnumbers\n")
        self.assertIn("updates PR description", shown)
        self.assertIn("numbers", shown)
        self.assertIn("updates PR description", reason("=== summary\r\nS\r\n=== description\r\nD\r\n"))
        self.assertNotIn("updates PR description", reason("=== summary\nS\n```\n=== description\n```\n"))
        self.assertIn("x" * 600 + "... [truncated]", reason("=== summary\n" + "x" * 601))
        self.assertIn("could not be previewed", reason("no markers"))
        spaced = self.dir / "with space.md"
        spaced.write_text("=== summary\nSpaced\n")
        self.assertIn("Spaced", reason("", f'D="{spaced}"; python3 round.py post --submit pr-59.json "$D" {self.token(spaced)}'))
        # A draft that is not the one the token was made for: read from another directory, or replaced by the command.
        self.draft.write_text("=== summary\nApproved\n")
        approved = self.token()
        other = self.dir / "other"
        other.mkdir()
        for name in ("pr-59.json", "draft.md"):
            shutil.copy(self.dir / name, other)
        (other / "draft.md").write_text("=== summary\nOther\n")
        for cmd in ("false && cd other; python3 round.py post --submit pr-59.json draft.md " + approved,
                    "cp draft.md other/draft.md && python3 round.py post --submit other/pr-59.json other/draft.md " + approved):
            shown = json.loads(self.run_hook(cmd))["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertNotIn("Other", shown, cmd)
            self.assertIn("could not be previewed", shown, cmd)
        both = "python3 round.py post --submit pr-59.json draft.md tok; python3 -c 'round --submit'"
        shown = reason("=== summary\nS\n", both)
        self.assertIn("acme/shop#59", shown)
        self.assertIn("could not be previewed", shown)

    def test_allows_readonly_stage_only_and_unrelated_commands(self):
        for cmd in (
            "python3 -I skills/address-review/scripts/round.py gather 59 out",
            "python3 -I skills/address-review/scripts/round.py check pr-59.json draft.md",
            "python3 -I skills/address-review/scripts/round.py post pr-59.json draft.md tok",
            "python3 -I skills/address-review/scripts/round.py post -- pr-59.json -draft.md tok",
            "python3 -I skills/address-review/scripts/round.py accept pr-59.json",
            "python3 -I skills/address-review/scripts/round.py discard pr-59.json",
            "git status",
            "python3 test_round.py --submit",
            "python3 -c 'import x; print(round(1.5)); form(submit=True)'",
        ):
            self.assertEqual(self.run_hook(cmd), "", cmd)
        for raw in ("", "{}", '{"tool_input": null}', '{"tool_input": {"command": null}}', "not json"):
            self.assertEqual(self.run_hook(raw=raw), "", raw)


class InstructionsTest(unittest.TestCase):
    def test_status_line_rule_is_the_same_in_both_files(self):
        # Claude Code skips the global AGENTS.md in a repo with its own CLAUDE.md, so the rule is in both.
        agents, claude = (
            [line for line in (REPO / "instructions" / name).read_text().splitlines() if "status line" in line]
            for name in ("AGENTS.md", "CLAUDE.md"))
        self.assertEqual(len(agents), 1, "instructions/AGENTS.md needs exactly one status-line rule")
        self.assertEqual(claude, agents, "change the status-line rule in both instruction files")


class UiScreenshotHookTest(unittest.TestCase):
    CREATE = "gh pr create --draft --title t --body "
    ASKS = CREATE + "'Adds a card.'"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.repo = self.dir / "shop"
        self.repo.mkdir()
        self.g("init", "-q", "-b", "main")
        self.g("remote", "add", "origin", "https://github.com/acme/shop.git")
        self.commit("README.md")
        self.g("update-ref", "refs/remotes/origin/main", "HEAD")
        self.g("switch", "-q", "-c", "feat/card")

    def g(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(self.repo), *args],
                       env=clean_env(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull), check=True, capture_output=True)

    def commit(self, name):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        self.g("add", "-A")
        self.g("commit", "-q", "-m", name)

    def run_hook(self, command, cwd=None, raw=None):
        payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd or self.repo), "tool_input": {"command": command}})
        return subprocess.run([sys.executable, str(REPO / "scripts" / "ui_screenshot_hook.py")],
                              input=payload if raw is None else raw, env=clean_env(),
                              capture_output=True, text=True, check=False)

    def assert_blocked(self, *commands, **kwargs):
        for cmd in commands:
            with self.subTest(blocked=cmd):
                r = self.run_hook(cmd, **kwargs)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("app/Card.vue", r.stderr)

    def assert_allowed(self, *commands, **kwargs):
        for cmd in commands:
            with self.subTest(allowed=cmd):
                r = self.run_hook(cmd, **kwargs)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_ui_change_needs_a_screenshot_or_a_reason(self):
        self.commit("app/Card.vue")
        body = self.dir / "body.md"
        body.write_text("Adds a card.\n")
        self.assert_blocked(
            self.ASKS,
            f"gh pr create --draft --title t --body-file {body}",
            f"cd {self.repo} && git push -u origin HEAD && rtk gh pr create -F {body}",
            f"GH_TOKEN=x gh pr create -F{body}",
            'url="$(gh pr create --fill)"',
            "git push\ngh pr new --fill",
            "gh pr create \\\n  --fill",
            self.CREATE + "'Screenshots: n/a'",
            self.CREATE + "'Screenshots: n/a, <reason>'",
            self.CREATE + "'<!-- Screenshots: n/a, no change -->'",
            self.CREATE + "'![card](./card.png)'",  # GitHub can't show a local file
            self.CREATE + "'x' && echo --attach",
            self.CREATE + "\"$(cat <<'EOF'\nIt's a \"card\". Uses --attach.\nEOF\n)\"",
        )
        self.assert_allowed(
            self.ASKS + " --attach './card.png#The new card'",
            self.ASKS + " --attach=./card.png",
            self.CREATE + "\"$(cat <<'EOF'\nIt's a \"card\".\nEOF\n)\" --attach card.png",
            self.CREATE + "'![card](https://github.com/user-attachments/assets/1)'",
            self.CREATE + "'<img width=\"3\" src=\"https://example.com/card.png\">'",
            self.CREATE + "'Screenshots: n/a, only types changed'",
            self.CREATE + "'**Screenshots:** NOT DONE (needs a paid API)'",
            self.CREATE + "'## Screenshots\n\nn/a: only types changed'",
            "gh pr create --help",
            "gh pr create --dry-run --fill",
            "gh pr view 3",
            "echo gh pr create",
            "git commit -F - <<'EOF'\ngh pr create is checked now\nEOF",
        )
        body.write_text("Screenshots: n/a, only types changed\n")
        self.assert_allowed(f"gh pr create --body-file {body}", f"B={self.dir}; gh pr create -F \"$B/body.md\"",
                            f"cd {self.dir} && cd shop && gh pr create -F ../body.md")
        r = self.run_hook("gh pr create -F missing.md")
        self.assertEqual(r.returncode, 2)
        self.assertIn("couldn't read the body file missing.md", r.stderr)

    def test_only_ui_files_count(self):
        for name in ("api/card.py", "app/Card.test.tsx", "tests/fixtures/page.html", "app/card.ts"):
            self.commit(name)
        self.assert_allowed(self.ASKS)
        self.commit("app/Card.vue")
        self.g("branch", "layer")
        self.g("update-ref", "refs/remotes/origin/feat/below", "HEAD")
        self.commit("api/more.py")
        self.assert_blocked(self.ASKS, self.ASKS + " --base main", self.ASKS + " --head layer", self.ASKS + " -H me:layer")
        self.assert_allowed(self.ASKS + " --base feat/below", self.ASKS + " -B feat/below")
        self.g("switch", "-q", "main")
        self.assert_allowed(self.ASKS)
        self.assert_blocked(self.ASKS + " --head=feat/card")

    def test_every_ui_file_type_counts(self):
        for ext in ("vue", "svelte", "astro", "tsx", "jsx", "css", "scss", "sass", "less", "styl", "html", "htm"):
            self.g("switch", "-q", "-C", "feat/card", "main")
            self.commit(f"app/page.{ext}")
            r = self.run_hook(self.ASKS)
            self.assertEqual(r.returncode, 2, ext)
            self.assertIn(f"app/page.{ext}", r.stderr)
        for ext in ("a", "b", "c"):
            self.commit(f"app/{ext}.css")
        self.assertIn("and 1 more", self.run_hook(self.ASKS).stderr)

    def test_finds_the_base_and_the_head(self):
        self.commit("app/Card.vue")
        self.g("update-ref", "refs/remotes/origin/pushed", "HEAD")
        for ref in ("master", "HEAD"):
            self.g("update-ref", "-d", "refs/remotes/origin/main" if ref == "master" else "refs/remotes/origin/master")
            self.g("update-ref", f"refs/remotes/origin/{ref}", "main")
            self.assert_blocked(self.ASKS)
        self.g("switch", "-q", "main")
        self.assert_blocked(self.ASKS + " --head pushed")
        self.g("switch", "-q", "-C", "main", "feat/card")
        self.g("update-ref", "refs/remotes/origin/HEAD", "HEAD")
        self.g("mv", "app/Card.vue", "app/card.txt")
        self.g("commit", "-q", "-m", "rename")
        self.assert_blocked(self.ASKS)

    def test_only_real_calls_count(self):
        self.commit("app/Card.vue")
        self.g("branch", "api-only", "main")
        fill = "gh pr create --fill"
        self.assert_blocked(
            f"timeout -k 5 60s {fill}", f"if {fill}; then echo ok; fi", f"{{ {fill}; }}", f"({fill})", f"env A=1 command {fill}",
            f"GH_TOKEN=$(gh auth token) {fill}", "gh -R acme/shop pr create --fill", "gh pr --repo=acme/shop create --fill",
            f"bash -lc '{fill}'", f"echo \"`{fill}`\"", f"echo $((1<<2))\n{fill}", f"{fill} -R acme/other; {fill}", f"# don't\n{fill}", f"echo $'it\\'s'; {fill}",
            f"gh pr create --dry-run --fill && {fill}", f"gh pr create --help; {fill}", f"gh pr create -H api-only -f; {fill}",
            f"cat > x <<'E'\nit's\nE\n{fill}", f"{fill} 2>&1 | tail -1", f"cat x &>/dev/null; {fill}",
        )
        self.assert_allowed(
            'grep -rnE "foo|gh pr create" .', 'git commit -m "docs: explain the hook (gh pr create)"',
            "git commit -m 'docs: explain the `gh pr create` hook'", "git commit -m 'docs\n\ngh pr create asks'", "echo gh pr create",
            "gh pr create-x", "gh pr list; echo create", f"# {fill}", f"cat > x <<'E'\n{fill}\nE", "gh pr create --web", "gh pr create -w",
            "echo " + '"$(' * 2000 + " gh pr create",
        )

    def test_only_the_description_counts(self):
        self.commit("app/Card.vue")
        body, reason = self.dir / "body.md", "Screenshots: n/a, only types"
        body.write_text(reason)
        self.assert_blocked(
            "gh pr create --title 'docs: screenshot n/a rule' --body x", f"git commit -m '{reason}' && {self.ASKS}",
            f"git commit -F - <<'E' && gh pr create -t t -F {self.dir}/none.md\n{reason}\nE",
            f"echo '![a](https://example.com/a.png)' && {self.ASKS}", self.CREATE + f"x --title --attach -m '{reason}'",
        )
        self.assert_allowed(
            f"gh pr create -dF {body}", f"gh pr create -t t -F - <<'E'\n{reason}\nE", f"echo '{reason}' | gh pr create -t t -F -",
            f"cat <<'E' | gh pr create -t t -F -\n{reason}\nE", f"gh pr create -t t -F - <<< '{reason}'",
            f"B=$(mktemp -d)/b.md; cat > \"$B\" <<'E'\n{reason}\nE\ngh pr create -t t -F \"$B\"",
            f"printf 'Adds a card.\\n{reason}\\n' > new.md && gh pr create -t t -F new.md",
            f"BODY=\"$(cat <<'E'\nIt's.\n{reason}\nE\n)\"; gh pr create -t t -b \"$BODY\"",
            f"export BODY='{reason}'; gh pr create -t t --body \"$BODY\"",
        )
        for cmd in (self.CREATE + f'"$(cat {body})"', f"B=$(cat {body}); " + self.CREATE + '"$B"', "gh pr create --fill",
                    f"cat {body} | gh pr create -t t -F -"):
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.assertEqual(r.returncode, 2)
                self.assertIn("The hook couldn't read", r.stderr)

    def test_the_reason_is_on_the_same_line(self):
        self.commit("app/Card.vue")
        self.assert_blocked(*(self.CREATE + shlex.quote(body) for body in (
            "Screenshots: n/a\n\nDeploy: none", "Screenshots: n/a\n\n**Merge danger:** two-way", "- Screenshots: NOT DONE\n- Tests: pass")))
        self.assert_allowed(*(self.CREATE + shlex.quote(body) for body in (
            "Screenshots: n/a — only types", "**Screenshots**: NOT DONE — needs a paid API", "Screenshots: `n/a`, `types.ts` only",
            "## Screenshots\n\n- n/a: only types", '<video src="https://example.com/a.mp4"></video>')))

    def test_a_subshell_keeps_its_directory(self):
        self.commit("app/Card.vue")
        (self.repo / "body.md").write_text("Screenshots: n/a, only types")
        self.assert_allowed("(cd app && ls) && gh pr create -t t -F body.md", "x=$(cd app && ls); gh pr create -t t -F body.md")
        self.assert_blocked(f"(cd {self.dir} && ls); {self.ASKS}", f"(cd app && {self.ASKS})")

    def test_slow_git_does_not_block(self):
        hook = "import subprocess as s, sys, ui_screenshot_hook as h\ndef slow(*a, **k): raise s.TimeoutExpired('git', 10)\ns.run = slow\nsys.exit(h.main())"
        r = subprocess.run([sys.executable, "-B", "-c", hook], cwd=REPO / "scripts", env=clean_env(), capture_output=True, text=True, check=False,
                           input=json.dumps({"cwd": str(self.repo), "tool_input": {"command": self.ASKS}}))
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_unknown_change_warns_and_bad_input_passes(self):
        self.commit("app/Card.vue")
        self.assert_blocked(self.ASKS + " -R acme/shop")
        for cmd, cwd in ((self.ASKS + " -R acme/other", None), (self.ASKS + " --base gone", None), (self.ASKS, self.dir)):
            with self.subTest(cmd=cmd, cwd=cwd):
                r = self.run_hook(cmd, cwd=cwd)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("were not checked", json.loads(r.stdout)["systemMessage"])
        for raw in ("", "{}", "[]", "nope", '{"tool_input": null}', '{"tool_input": {"command": 3}}'):
            self.assert_allowed("", raw=raw)

    def test_large_command_is_fast(self):
        start = time.monotonic()
        self.assert_allowed("cat > x <<'E'\n" + "a <<E gh pr\n" * 20_000 + "E", "echo " + "x" * 1_000_000, "<<A\n" * 5_000)
        self.assertLess(time.monotonic() - start, 10)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        blocklist = self.repo / ".blocklist"
        # In a pre-commit hook, git sets GIT_DIR and GIT_INDEX_FILE: with them, these tests change the real repo.
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                    "DOT_AGENTS_BLOCKLIST": str(blocklist)}
        self.git("init", "-q")
        blocklist.write_text("internal-host-[0-9]+\n")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], env=self.env, check=True, capture_output=True)

    def hook_result(self, name, *args, env=None):
        e = {**self.env, **(env or {})}
        return subprocess.run(["bash", str(REPO / ".githooks" / name), *args],
                              cwd=self.repo, env=e, capture_output=True, text=True, check=False)

    def hook(self, name, *args):
        return self.hook_result(name, *args).returncode

    def test_pre_commit(self):
        for text, rc in (("hello\n", 0), ("on internal-host-3\n", 1),
                         ("PuTTY-User-Key-File-" + "3: ssh-ed25519\n", 1),
                         ("PuTTY-User-Key-File-" + "3: ecdsa-sha2-nistp256\n", 1),
                         ("-----" + "BEGIN PGP PRIVATE KEY BLOCK-----\n", 1),
                         ("tok github_pat_" + "a" * 30 + "\n", 1)):
            (self.repo / "f.txt").write_text(text)
            self.git("add", "f.txt")
            self.assertEqual(self.hook("pre-commit"), rc, text)

    def test_pre_commit_fail_closed_and_git_info_mirror(self):
        (self.repo / "f.txt").write_text("hello\n")
        self.git("add", "f.txt")
        empty_home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty_home)
        base_env = {"HOME": str(empty_home), "DOT_AGENTS_BLOCKLIST": ""}

        # Missing blocklist fails closed by default.
        res = self.hook_result("pre-commit", env=base_env)
        self.assertEqual(res.returncode, 1)
        self.assertIn("DOT_AGENTS_ALLOW_NO_BLOCKLIST=1", res.stderr)

        # Explicit opt-out allows generic secret checks only.
        res = self.hook_result("pre-commit", env={**base_env, "DOT_AGENTS_ALLOW_NO_BLOCKLIST": "1"})
        self.assertEqual(res.returncode, 0, res.stderr)

        # .git/info/blocked-patterns mirror enforces internal names when $HOME file is hidden.
        mirror = self.repo / ".git" / "info" / "blocked-patterns"
        mirror.write_text("sandbox-secret-[0-9]+\n")
        (self.repo / "f.txt").write_text("on sandbox-secret-7\n")
        self.git("add", "f.txt")
        res = self.hook_result("pre-commit", env=base_env)
        self.assertEqual(res.returncode, 1)
        self.assertIn("sandbox-secret-7", res.stderr)

    def test_pre_commit_ignores_git_output_config(self):
        (self.repo / "f.dat").write_text("on internal-host-3\n")
        self.git("add", "f.dat")
        for key, value in (("color.diff", "always"), ("color.ui", "always"), ("diff.external", "true"),
                           ("diff.hide.textconv", "true"), ("diff.hide.command", "true")):
            with self.subTest(key):
                (self.repo / ".git" / "info" / "attributes").write_text("*.dat diff=hide\n")
                self.git("config", key, value)
                self.assertEqual(self.hook("pre-commit"), 1)
                self.git("config", "--unset", key)
        self.assertEqual(self.hook_result("pre-commit", env={"GIT_EXTERNAL_DIFF": "true"}).returncode, 1)

    def test_pre_commit_ignores_submodule_content(self):
        inner = self.repo / "inner"
        inner.mkdir()
        (inner / "f").write_text("on internal-host-3\n")
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        for args in (("init", "-q", "inner"), ("-C", "inner", "add", "f"),
                     ("-C", "inner", *identity, "commit", "-q", "-m", "x"), ("add", "inner"),
                     ("config", "diff.submodule", "diff")):
            self.git(*args)
        self.assertEqual(self.hook("pre-commit"), 0)

    def test_pre_commit_file_names(self):
        name = "internal-host-3 é.txt"
        (self.repo / name).write_text("ok\n")
        self.git("add", name)
        res = self.hook_result("pre-commit")
        self.assertEqual(res.returncode, 1)
        self.assertIn(name, res.stderr)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
        (self.repo / name).write_text("edited\n")
        self.git("add", name)
        self.assertEqual(self.hook("pre-commit"), 0)
        self.git("rm", "-qf", name)
        self.assertEqual(self.hook("pre-commit"), 0)

    def test_blocklist_file_format(self):
        blocklist = self.repo / ".blocklist"
        (self.repo / "f.txt").write_text("on zz-host here\n")
        self.git("add", "f.txt")
        for text in ("zz-host", "other\r\nzz-host\r\n", "\r\nzz-host\r\n", "^on zz-host here$\n",
                     "\N{ZERO WIDTH NO-BREAK SPACE}zz-host\n"):
            with self.subTest(text):
                blocklist.write_bytes(text.encode())
                self.assertEqual(self.hook("pre-commit"), 1)
        (self.repo / "f.txt").write_text("fine\n")
        self.git("add", "f.txt")
        blocklist.write_bytes(b"# note\r\n\r\nzz-host\r\n")
        self.assertEqual(self.hook("pre-commit"), 0)
        for text in ("", "# only a comment\n", "\r\n\r\n"):
            blocklist.write_text(text, newline="")
            res = self.hook_result("pre-commit")
            self.assertEqual(res.returncode, 1, text)
            self.assertIn("empty", res.stderr)
        fifo = self.repo / ".fifo"
        os.mkfifo(fifo)
        (self.repo / "f.txt").write_text("on zz-host\n")
        self.git("add", "f.txt")
        writer = subprocess.Popen(["sh", "-c", 'echo zz-host > "$1"', "-", str(fifo)])
        res = self.hook_result("pre-commit", env={"DOT_AGENTS_BLOCKLIST": str(fifo)})
        writer.wait(timeout=10)
        self.assertEqual(res.returncode, 1)
        self.assertIn("staged changes match", res.stderr)
        blocklist.write_text("^zz-host\n")
        (self.repo / "f.txt").write_text("fine\n")
        (self.repo / 'zz-host "x".txt').write_text("fine\n")
        self.git("add", "f.txt", 'zz-host "x".txt')
        self.assertEqual(self.hook("pre-commit"), 1)
        self.git("rm", "-qf", 'zz-host "x".txt')
        self.assertEqual(self.hook("pre-commit"), 0)
        blocklist.write_bytes("zz-host\n".encode("utf-16"))
        self.assertIn("UTF-16", self.hook_result("pre-commit").stderr)
        blocklist.write_text("zz-host$\n")
        (self.repo / "f.txt").write_bytes(b"on zz-host\r\n")
        self.git("add", "f.txt")
        self.assertEqual(self.hook("pre-commit"), 1)
        msg = self.repo / "MSG"
        msg.write_text("fine\n")
        for text in ("bad(\nzz-host\n", "a(\nb)\n", "(internal)-\\1-host\n"):
            blocklist.write_text(text)
            for hook, args in (("pre-commit", ()), ("commit-msg", (str(msg),))):
                with self.subTest(text, hook=hook):
                    res = self.hook_result(hook, *args)
                    self.assertEqual(res.returncode, 1)
                    self.assertIn("line 1", res.stderr)

    def test_mirror_follows_the_home_blocklist(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        source = home / ".config" / "dot-agents" / "blocked-patterns"
        source.parent.mkdir(parents=True)
        source.write_text("old-name\nnew-name\n")
        mirror = self.repo / ".git" / "info" / "blocked-patterns"
        (self.repo / "f.txt").write_text("hello\n")
        self.git("add", "f.txt")
        env = {"HOME": str(home), "DOT_AGENTS_BLOCKLIST": ""}
        self.assertEqual(self.hook_result("pre-commit", env=env).returncode, 0)
        self.assertFalse(mirror.exists())
        mirror.write_text("old-name\n")
        self.assertEqual(self.hook_result("pre-commit", env=env).returncode, 0)
        self.assertEqual(mirror.read_text(), source.read_text())
        self.assertEqual(stat.S_IMODE(mirror.stat().st_mode), 0o600)
        # An empty home file, as when a sandbox masks it with /dev/null, neither counts nor empties the mirror.
        (self.repo / "f.txt").write_text("on new-name\n")
        self.git("add", "f.txt")
        source.write_text("")
        self.assertEqual(self.hook_result("pre-commit", env=env).returncode, 1)
        self.assertEqual(mirror.read_text(), "old-name\nnew-name\n")

    def test_pre_commit_warns_without_node(self):
        script = self.repo / "workflows" / "full-review-fanout.js"
        script.parent.mkdir()
        script.write_text("x\n")
        self.git("add", "workflows")
        tools = self.repo / ".tools"
        tools.mkdir()
        for name in ("bash", "git", "grep", "awk", "tr", "mktemp", "rm", "dirname", "sort", "cat"):
            (tools / name).symlink_to(shutil.which(name))
        res = self.hook_result("pre-commit", env={"PATH": str(tools)})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("node not found on PATH", res.stderr)

    def test_pre_commit_ruff_and_shellcheck(self):
        if shutil.which("ruff"):
            (self.repo / "bad.py").write_text("import os\n")
            self.git("add", "bad.py")
            res = self.hook_result("pre-commit")
            self.assertEqual(res.returncode, 1)
            self.assertIn("F401", res.stdout + res.stderr)
            self.git("rm", "-f", "bad.py")
        if shutil.which("shellcheck"):
            (self.repo / "bad.sh").write_text("#!/usr/bin/env bash\necho $UNQUOTED\n")
            self.git("add", "bad.sh")
            res = self.hook_result("pre-commit")
            self.assertEqual(res.returncode, 1)
            self.assertIn("SC2086", res.stdout + res.stderr)
            self.git("rm", "-f", "bad.sh")

    def test_pre_commit_hides_git_variables_from_tests(self):
        seen = self.repo / ".seen"
        test = self.repo / "skills" / "prs" / "scripts" / "test_prs.py"
        test.parent.mkdir(parents=True)
        test.write_text("import os\nfrom pathlib import Path\n\n"
                        f"Path({str(seen)!r}).write_text(' '.join(k for k in os.environ if k.startswith('GIT_')))\n")
        self.git("add", "skills")
        git_dir = self.repo / ".git"
        res = self.hook_result("pre-commit", env={
            "GIT_DIR": str(git_dir), "GIT_INDEX_FILE": str(git_dir / "index"), "GIT_PREFIX": ""})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(seen.read_text(), "")

    def test_pre_commit_skillevaluator(self):
        demo = self.repo / "skills" / "demo"
        (demo / "references").mkdir(parents=True)
        (demo / "SKILL.md").write_text("---\nname: demo\ndescription: Demo.\n---\n# Demo\n")
        (demo / "references" / "extra.md").write_text("ref\n")
        self.git("add", "skills/demo")
        # A staged skill also runs this test of the correct skill.
        accepted = self.repo / "skills/correct/scripts/test_accepted.py"
        accepted.parent.mkdir(parents=True)
        accepted.touch()

        bin_dir = self.repo / ".fake-bin"
        bin_dir.mkdir()
        log = self.repo / ".fake-log"
        stub = bin_dir / "skillevaluator"
        stub.write_text(f"#!/usr/bin/env bash\necho \"$*\" >> {log}\nexit ${{FAKE_SE_RC:-0}}\n")
        stub.chmod(0o755)
        path_with_stub = f"{bin_dir}:{os.environ['PATH']}"

        # Passing run deduplicates multiple staged files in one skill dir and passes -o + --checks.
        res = self.hook_result("pre-commit", env={"PATH": path_with_stub, "FAKE_SE_RC": "0"})
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("tier1 skills/demo --no-llm -r cli -o ", lines[0])
        self.assertIn("--checks schema,version,pii,license,unicode,quality,lint,dependency", lines[0])

        # Failing run blocks commit and reports the skill.
        res = self.hook_result("pre-commit", env={"PATH": path_with_stub, "FAKE_SE_RC": "1"})
        self.assertEqual(res.returncode, 1)
        self.assertIn("skillevaluator tier1 failed for skills/demo", res.stderr)

        # Missing skillevaluator warns and allows commit (e.g. fresh remote host).
        no_se_path = ":".join(
            p for p in os.environ["PATH"].split(":") if not (Path(p) / "skillevaluator").exists()
        )
        res = self.hook_result("pre-commit", env={"PATH": no_se_path})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("skillevaluator not found on PATH", res.stderr)

        # Deleted skill directory is skipped without failing.
        shutil.rmtree(demo)
        log.unlink()
        res = self.hook_result("pre-commit", env={"PATH": path_with_stub, "FAKE_SE_RC": "1"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(log.exists())

    def test_check_compression_rules(self):
        for folder in ("scripts", "skills", "commands", "agents", "instructions", "workflows", ".fake-bin"):
            (self.repo / folder).mkdir(exist_ok=True)
        workflows = self.repo / ".github" / "workflows"
        workflows.mkdir(parents=True)
        shutil.copy2(REPO / ".github" / "workflows" / "check.yml", workflows)
        shutil.copy2(REPO / "scripts" / "check.sh", self.repo / "scripts" / "check.sh")
        (self.repo / "scripts/lint_repo.py").write_text("")  # a stub, like the linters below
        (self.repo / "README.md").write_text("See ~/.claude/skills/demo/SKILL.md\n")
        (self.repo / "skills/demo").mkdir()
        (self.repo / "skills/demo/SKILL.md").write_text("# Demo\n")
        for name in ("ruff", "shellcheck", "skillevaluator"):
            stub = self.repo / ".fake-bin" / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env = {**self.env, "PATH": f"{self.repo / '.fake-bin'}:{self.env['PATH']}"}

        def lint(folder, text, encoding="utf-8"):
            rule = self.repo / folder / "rule.md"
            rule.write_text(text + "\n", encoding=encoding)
            res = subprocess.run(["bash", str(self.repo / "scripts" / "check.sh"), "lint"],
                                 env=env, capture_output=True, text=True, errors="replace", check=False)
            rule.unlink()
            return res

        skill, policy = self.repo / "skills/demo/SKILL.md", self.repo / "skills/demo/agents/openai.yaml"
        policy.parent.mkdir()
        for indent in ("  ", "    "):
            with self.subTest("manual-only in Codex alone", indent=indent):
                policy.write_text(f"policy:\n{indent}allow_implicit_invocation: false\n")
                res = lint("instructions", "Fine.")
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertIn("but Codex can't", res.stderr)
        skill.write_text("---\ndisable-model-invocation: true\n---\n# Demo\n")
        with self.subTest("manual-only in both"):
            res = lint("instructions", "Fine.")
            self.assertEqual(res.returncode, 0, res.stderr)
        policy.unlink()
        with self.subTest("manual-only in Claude Code alone"):
            res = lint("instructions", "Fine.")
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("but Codex can still start it", res.stderr)
        skill.write_text("# Demo\n")

        banned = (
            "Sacrifice grammar for the sake of concision.", "Sacrificing grammar is fine.", "Drop articles.",
            "Drop the articles.", "Omit all articles and filler words.", "Drop: articles, filler.",
            "Write telegraphic fragments.", "Use a telegraphic style.", "Talk like a caveman.",
            "Use caveman mode.", "Use caveman-speak.", "Do not use filler; drop articles.",
            "Never drop articles. Sacrifice grammar instead.", "Drop all the articles.", "**Never pad.** Drop articles.",
            "Dropping articles is fine.", "Use caveman English.", "Omitting articles.", "Drops articles.",
            "A telegraphic fragment.", "Use caveman style.", "Now drop articles.", "Piano drop articles.",
            "Do not pad: drop articles.", "No filler! Drop articles.", "Why not? Drop articles.",
            "Never write i.e. or e.g. Drop articles.", "Never use symbols, etc. Drop articles.", "Never pad.Drop articles.",
            "**Drop** articles.", "**Drop:** articles, filler.", "**Drop**: articles, filler.", "Drop **all** articles.", "_Drop articles._",
            "__Sacrifice grammar__ for brevity.", "Use _caveman mode_.",
        )
        for text in banned:
            with self.subTest(banned=text):
                res = lint("instructions", text)
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertIn(f"instructions/rule.md:1:{text}", res.stderr)
                self.assertIn("cut filler instead", res.stderr)
        for folder in ("skills", "commands", "agents"):
            with self.subTest(folder=folder):
                self.assertEqual(lint(folder, "Drop articles.").returncode, 1)
        with self.subTest("invalid UTF-8"):
            res = lint("instructions", "Caf\xe9: drop articles.", "latin-1")
            self.assertEqual(res.returncode, 1, res.stderr)
        with self.subTest("evals are not scanned"):
            (self.repo / "skills/demo/evals").mkdir()
            res = lint("skills/demo/evals", "Drop articles.")
            self.assertEqual(res.returncode, 0, res.stderr)
        with self.subTest("grep failure"):
            real, stub = shutil.which("grep"), self.repo / ".fake-bin" / "grep"
            stub.write_text(f'#!/bin/sh\ncase "$1" in *P*) exit 2;; esac\nexec {real} "$@"\n')
            stub.chmod(0o755)
            self.assertNotEqual(lint("instructions", "Fine.").returncode, 0)
            stub.unlink()

        allowed = (
            "Never drop articles.", "Do not sacrifice grammar for brevity.", "Don't drop the articles.",
            "Don’t drop articles.", "**Never** drop articles.", "Never sacrifice grammar or drop articles.",
            "Be brief without sacrificing grammar.", "Never talk like a caveman.", "Avoid a telegraphic style.",
            "Skip grammar nits when reviewing.", "Ignore grammar errors in quoted text.",
            "Be terse: lead with the answer. Tight, not terse: cut filler.", "No caveman mode.",
            "Never write in a telegraphic style.", "_Never_ drop articles.", "Do not ever drop articles.",
            "You cannot drop articles.", "Never sacrifice grammar, drop articles, or use caveman mode.",
            "Cut filler instead of dropping articles.", "Keep articles rather than dropping the articles.",
            "Never edit AGENTS.md to drop articles.", "Never (even at v2.5) drop articles.",
            "Never use shorthand, e.g. drop articles.", "Do not compress prose (i.e. sacrifice grammar).",
            "Never **drop** articles.", "Snowdrop articles.", "Set drop_articles to false.",
            "Study caveman models.", "Never let a model, e.g. Claude, drop articles.",
            "Never edit System.Text to drop articles.", "Run DROP articles_table.", "foo_drop articles is a flag.",
            "Never use symbols, etc. or drop articles.",
        )
        for text in allowed:
            with self.subTest(allowed=text):
                res = lint("instructions", text)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_check_skillevaluator(self):
        for folder in ("scripts", "commands", "agents", "instructions", "workflows"):
            (self.repo / folder).mkdir()
        workflows = self.repo / ".github" / "workflows"
        workflows.mkdir(parents=True)
        shutil.copy2(REPO / ".github" / "workflows" / "check.yml", workflows)
        shutil.copy2(REPO / "scripts" / "check.sh", self.repo / "scripts" / "check.sh")
        orch = "skills/orchestrate/scripts/orch.sh"
        (self.repo / orch).parent.mkdir(parents=True)
        shutil.copy2(REPO / orch, self.repo / orch)
        (self.repo / "README.md").write_text("# Demo\n")
        (self.repo / "instructions/AGENTS.md").write_text("See ~/.claude/skills/visible/SKILL.md\n")
        for name in (".hidden", "visible", ".fixtures/nested"):
            skill = self.repo / "skills" / name
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("# Demo\n")

        bin_dir = self.repo / ".fake-bin"
        bin_dir.mkdir()
        for name in ("ruff", "shellcheck", "node"):
            stub = bin_dir / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        stub = bin_dir / "uv"
        stub.write_text('#!/bin/sh\nif [ "$1" = python ] && [ "$2" = find ]; then command -v true; fi\nexit 0\n')
        stub.chmod(0o755)
        stub = bin_dir / "skillevaluator"
        stub.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_SE_LOG"\n'
            'if [ "$2" = "$FAKE_SE_FAIL" ]; then echo "invalid frontmatter"; exit 1; fi\n'
        )
        stub.chmod(0o755)
        log = self.repo / ".fake-log"
        skills = {"skills/.hidden", "skills/visible"}
        for strict in (True, False):
            for failing in (False, True):
                with self.subTest(strict=strict, failing=failing):
                    log.write_text("")
                    env = {**self.env, "PATH": f"{bin_dir}:{self.env['PATH']}",
                           "FAKE_SE_LOG": str(log), "FAKE_SE_FAIL": "skills/.hidden" if failing else ""}
                    env.pop("REQUIRE_SKILLEVALUATOR", None)
                    if strict:
                        env["REQUIRE_SKILLEVALUATOR"] = "1"
                    res = subprocess.run(["bash", str(self.repo / "scripts" / "check.sh")],
                                         env=env, capture_output=True, text=True, check=False)
                    calls = log.read_text().splitlines()
                    self.assertCountEqual([line.split(" --", 1)[0] for line in calls],
                                          [f"tier1 {skill}" for skill in skills])
                    for line in calls:
                        self.assertIn(" --no-llm -r cli -o ", line)
                        self.assertTrue(line.endswith(
                            " --checks schema,version,pii,license,unicode,quality,lint,dependency"))
                    passes = [line for line in res.stdout.splitlines()
                              if line.startswith("PASS: skillevaluator tier1 ")]
                    expected = skills - ({"skills/.hidden"} if failing else set()) if strict else set()
                    self.assertCountEqual(passes, [f"PASS: skillevaluator tier1 {skill}" for skill in expected])
                    self.assertEqual(res.returncode, 1 if failing else 0, res.stderr)
                    if failing:
                        self.assertIn("invalid frontmatter", res.stderr)
                        self.assertIn("ERROR: skillevaluator tier1 failed for skills/.hidden", res.stderr)
                        self.assertNotIn("All checks passed.", res.stdout)
                    else:
                        self.assertIn("All checks passed.", res.stdout)

    def test_commit_msg(self):
        msg = self.repo / "MSG"
        msg.write_text("Synced from internal-host-3\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 1)
        msg.write_text("fix: a thing\n# internal-host-3 in a comment is ignored\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 0)
        # `git commit -v` shows the diff below this line, and Git drops it all.
        scissors = "# " + "-" * 24 + " >8 " + "-" * 24
        for first, rc in (("fix: a thing", 0), ("on internal-host-3", 1)):
            msg.write_text(f"{first}\n{scissors}\n-internal-host-3\n")
            self.assertEqual(self.hook("commit-msg", str(msg)), rc)



def load_tests(_loader, classes, _pattern):
    """SHARD=2/4 runs every fourth test, starting with the second. Default: all."""
    part, parts = map(int, os.environ.get("SHARD", "1/1").split("/"))
    return unittest.TestSuite([test for tests in classes for test in tests][part - 1::parts])


if __name__ == "__main__":
    unittest.main()
