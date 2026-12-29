"""Tests for sync.py and the git hooks. Run: python3 scripts/test_sync.py"""

import errno
import hashlib
import importlib.util
import json
import os
import re
import shutil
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
HOOK_FILES = (".githooks/pre-push", "scripts/git_identity_hook.py")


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


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        for pattern in (
            "scripts/sync.py", "scripts/git_identity_hook.py", "scripts/address_review_post_hook.py", "scripts/secret_mention_hook.py", "mcp.json", "skills/*/SKILL.md", "instructions/*.md",
            "commands/*.md", "agents/*.md", "workflows/*.js",
        ):
            for src in REPO.glob(pattern):
                dst = self.repo / src.relative_to(REPO)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    def sync(self, *args, env=None, ok=True, cwd=None, script=None):
        e = {k: v for k, v in os.environ.items()
             if not k.startswith("GIT_")
             and k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR")}
        e.update(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        e.update(env or {})
        r = subprocess.run(
            [sys.executable, str(script or self.repo / "scripts" / "sync.py"), *args],
            env=e, cwd=cwd, capture_output=True, text=True, check=False,
        )
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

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
        self.assertIn("NotADirectoryError", result.stderr)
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
        self.assertIn("NotADirectoryError", result.stderr)
        self.assertNotIn("Done.", result.stdout)
        self.assertEqual((repo / "instructions" / "AGENTS.md").read_text(), "source")

    def test_preview_continues_past_looped_parent(self):
        codex = self.home / ".codex"
        codex.mkdir()
        (codex / "skills").symlink_to("skills")
        result = self.sync("--dry-run", "--only", "codex")
        self.assertIn(str(codex / "AGENTS.md"), result.stdout)
        self.assertIn("Done.", result.stdout)
        self.assertEqual((codex / "skills").readlink(), Path("skills"))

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
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"model": "x"}')
        self.sync("--only", "claude")
        self.sync("--only", "claude")
        data = json.loads(settings.read_text())
        self.assertEqual(data["model"], "x")
        self.assertEqual(len(data["hooks"]["SessionStart"]), 1)
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 2)
        self.assertTrue(all(e["matcher"] == "Bash" for e in data["hooks"]["PreToolUse"]))
        self.assertEqual(len(data["hooks"]["UserPromptSubmit"]), 1)

    def test_missing_hook_script_blocks_nothing(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        old = f"python3 {self.repo / 'scripts' / 'secret_mention_hook.py'}"  # pre-fix wiring
        settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": old}]}]}}))
        self.sync("--only", "claude")
        hooks = json.loads(settings.read_text())["hooks"]
        self.assertEqual(len(hooks["UserPromptSubmit"]), 1)
        for name in ("git_identity_hook.py", "address_review_post_hook.py", "secret_mention_hook.py"):
            (self.repo / "scripts" / name).unlink()
        for entries in hooks.values():
            for h in (h for e in entries for h in e["hooks"]):
                r = subprocess.run(h["command"], shell=True, input="{}", capture_output=True,
                                   text=True, check=False)
                self.assertEqual(r.returncode, 0, (h["command"], r.stderr))

    def test_secret_mention_hook(self):
        (self.home / ".env").write_text("K=v")
        (self.home / "innocent.txt").symlink_to(self.home / ".env")
        blocked = ("sync @~/.bashrc now", "see @app/.env.local.", "@~/.ssh/id_ed25519",
                   '@"~/.env"', '@"/home/u/my dir/.env"', 'x "@.env"', "[@.env]",
                   "what is in @.env?", "@.env!", "see @.bashrc!", '@.env"', "@~/.bashrc>",
                   "@.env.production.local", "@.envrc", "@.npmrc", "@.pypirc", "@.zshenv",
                   "@.zprofile", "@.bash_aliases", "@~/.kube/config", "@.docker/config.json",
                   "@~/.aws/config", "@~/.aws/credentials", "@~/.netrc", "@.git-credentials",
                   "@id_rsa", "@~/.ssh/github_ed25519", "@key.pem", "@secrets.yaml",
                   "@service-account.json", "@.ENV", "@.Bashrc", "@~/.BASHRC", "@innocent.txt")
        allowed = ("@~/.ssh/id_ed25519.pub", "fix @src/env.py", "read ~/.bashrc", "@.env.example",
                   "@.env.sample", "@src/user_credentials", "mail me@corp.env", "@~/.ssh/known_hosts")
        for prompt, rc in [(p, 2) for p in blocked] + [(p, 0) for p in allowed]:
            r = subprocess.run([sys.executable, str(REPO / "scripts" / "secret_mention_hook.py")],
                               input=json.dumps({"prompt": prompt, "cwd": str(self.home)}),
                               capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, rc, prompt)
        for raw in ('{"prompt": null}', '{"prompt": 123}', ""):
            r = subprocess.run([sys.executable, str(REPO / "scripts" / "secret_mention_hook.py")],
                               input=raw, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, (raw, r.stderr))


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
        self.env = clean_env(HOME=str(self.dir), GIT_CONFIG_GLOBAL=str(self.dir / "pp-gitconfig"))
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

    def pre_push(self, *lines, code=0):
        r = subprocess.run([str(self.work / ".githooks" / "pre-push"), "secretremote", "/secret/url"],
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
        python = shutil.which("python3.9")
        if not python and shutil.which("uv"):
            python = subprocess.run(["uv", "python", "find", "--no-project", "--no-config", "3.9"],
                                    capture_output=True, text=True, check=False).stdout.strip()
        if not python:
            self.skipTest("no Python 3.9")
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

    def test_pre_commit_skillevaluator(self):
        demo = self.repo / "skills" / "demo"
        (demo / "references").mkdir(parents=True)
        (demo / "SKILL.md").write_text("---\nname: demo\ndescription: Demo.\n---\n# Demo\n")
        (demo / "references" / "extra.md").write_text("ref\n")
        self.git("add", "skills/demo")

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

    def test_commit_msg(self):
        msg = self.repo / "MSG"
        msg.write_text("Synced from internal-host-3\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 1)
        msg.write_text("fix: a thing\n# internal-host-3 in a comment is ignored\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 0)


if __name__ == "__main__":
    unittest.main()
