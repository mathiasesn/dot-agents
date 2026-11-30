"""Tests for sync.py and the git hooks. Run: python3 scripts/test_sync.py"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SYNC = REPO / "scripts" / "sync.py"


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)

    def sync(self, *args, env=None, ok=True):
        e = {k: v for k, v in os.environ.items()
             if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR")}
        e.update(HOME=str(self.home), **(env or {}))
        r = subprocess.run(["python3", str(SYNC), *args], env=e, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_links_and_idempotent(self):
        self.sync()
        handoff = self.home / ".claude" / "skills" / "handoff"
        self.assertEqual(handoff.resolve(), REPO / "skills" / "handoff")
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

    def test_claude_json_follows_config_dir(self):
        cdir = self.home / "cc"
        self.sync("--only", "claude", env={"CLAUDE_CONFIG_DIR": str(cdir)})
        self.assertIn("mcpServers", json.loads((cdir / ".claude.json").read_text()))
        self.assertFalse((self.home / ".claude.json").exists())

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
            {"path": 5}, {"path": "/nonexistent/x"}, {"path": str(REPO / "skills")}]}))
        self.sync("--only", "antigravity")
        self.sync("--only", "antigravity")
        paths = [e["path"] for e in json.loads(cfg.read_text())["entries"]]
        self.assertEqual(paths, ["/nonexistent/x", str(REPO / "skills")])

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

    def hook(self, name, *args):
        return subprocess.run(["bash", str(REPO / ".githooks" / name), *args],
                              cwd=self.repo, env=self.env, capture_output=True).returncode

    def test_pre_commit(self):
        for text, rc in (("hello\n", 0), ("on internal-host-3\n", 1),
                         ("tok github_pat_" + "a" * 30 + "\n", 1)):
            (self.repo / "f.txt").write_text(text)
            self.git("add", "f.txt")
            self.assertEqual(self.hook("pre-commit"), rc, text)

    def test_commit_msg(self):
        msg = self.repo / "MSG"
        msg.write_text("Synced from internal-host-3\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 1)
        msg.write_text("fix: a thing\n# internal-host-3 in a comment is ignored\n")
        self.assertEqual(self.hook("commit-msg", str(msg)), 0)


if __name__ == "__main__":
    unittest.main()
