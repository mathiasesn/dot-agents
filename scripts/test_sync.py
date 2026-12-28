"""Tests for sync.py and the git hooks. Run: python3 scripts/test_sync.py"""

import errno
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
SYNC = REPO / "scripts" / "sync.py"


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
        self.sync("--only", "codex", script=script)
        mirror = repo / ".git" / "info" / "blocked-patterns"
        self.assertEqual(mirror.read_text(), "secret-host-[0-9]+\n")
        self.assertEqual(mirror.stat().st_mode & 0o777, 0o600)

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
