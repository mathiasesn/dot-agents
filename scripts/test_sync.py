"""Tests for sync.py and the git hooks. Run: python3 scripts/test_sync.py"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SYNC = REPO / "scripts" / "sync.py"


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        for pattern in (
            "scripts/sync.py", "mcp.json", "skills/*/SKILL.md", "instructions/*.md",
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

    def test_skills_json(self):
        cfg = self.home / ".gemini" / "config" / "skills.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"entries": [
            {"path": 5}, {"path": "/nonexistent/x"}, {"path": str(self.repo / "skills")}]}))
        self.sync("--only", "antigravity")
        self.sync("--only", "antigravity")
        paths = [e["path"] for e in json.loads(cfg.read_text())["entries"]]
        self.assertEqual(paths, ["/nonexistent/x", str(self.repo / "skills")])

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


class HookTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        self.git("init", "-q")
        blocklist = self.repo / ".blocklist"
        blocklist.write_text("internal-host-[0-9]+\n")
        self.env = {**os.environ, "DOT_AGENTS_BLOCKLIST": str(blocklist)}

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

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

        # Passing run deduplicates multiple staged files in one skill dir.
        res = self.hook_result("pre-commit", env={"PATH": path_with_stub, "FAKE_SE_RC": "0"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(log.read_text().splitlines(), ["tier1 skills/demo --no-llm -r cli"])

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
