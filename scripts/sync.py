#!/usr/bin/env python3
"""Idempotent multi-harness sync for dot-agents.

Wires Antigravity, Claude Code, Codex, Pi, and OpenCode to this git repo.
Backs up any replaced non-symlink files/dirs to ~/.dot-agents-backup/<timestamp>/.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

HOME = Path.home()
REPO = Path(__file__).resolve().parent.parent
ALL_HARNESSES = ["antigravity", "claude", "codex", "pi", "opencode"]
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


class Syncer:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.backup_root = HOME / ".dot-agents-backup" / ts
        self.backed_up = 0
        self.actions: list[str] = []

    def log(self, msg: str):
        self.actions.append(msg)
        print(msg)

    def _backup(self, dst: Path):
        rel = dst.relative_to(HOME) if dst.is_relative_to(HOME) else Path(dst.name)
        bpath = self.backup_root / rel
        if self.dry_run:
            self.log(f"  [dry-run] backup {dst} -> {bpath}")
            return
        bpath.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(bpath))
        self.backed_up += 1

    def ensure_symlink(self, dst: Path, src: Path):
        if dst.is_symlink():
            if Path(os.readlink(dst)) == src:
                return
            if self.dry_run:
                self.log(f"  [dry-run] relink {dst} -> {src}")
                return
            dst.unlink()
        elif dst.exists():
            self._backup(dst)
        if self.dry_run:
            self.log(f"  [dry-run] link {dst} -> {src}")
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)
        self.log(f"  link {dst} -> {src}")

    def write_text(self, dst: Path, content: str):
        if dst.exists() and not dst.is_symlink() and dst.read_text() == content:
            return
        if self.dry_run:
            self.log(f"  [dry-run] write {dst}")
            return
        if dst.is_symlink():
            dst.unlink()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content)
        self.log(f"  write {dst}")

    def write_json(self, dst: Path, data: dict):
        self.write_text(dst, json.dumps(data, indent=2) + "\n")

    def load_json(self, path: Path) -> dict:
        if path.is_file():
            with open(path) as f:
                return json.load(f)
        return {}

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
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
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

        # 1a. Live-register skills in ~/.gemini/config/skills.json
        skills_json_path = cfg_dir / "skills.json"
        skills_cfg = self.load_json(skills_json_path)
        entries = skills_cfg.get("entries", [])
        target_path = self.repo_tilde_path("skills")
        if not any(isinstance(e, dict) and e.get("path") == target_path for e in entries):
            entries.append({"path": target_path})
            skills_cfg["entries"] = entries
            self.write_json(skills_json_path, skills_cfg)

        # 1b. Generated plugin ~/.gemini/config/plugins/dot-agents/
        plugin_dir = cfg_dir / "plugins" / "dot-agents"
        self.write_json(
            plugin_dir / "plugin.json",
            {
                "name": "dot-agents",
                "displayName": "Dot Agents",
                "version": "1.0.0",
                "description": "Synced commands, subagents, instructions, and MCP servers from dot-agents.",
            },
        )

        # 1c. mcp_config.json
        agy_servers = {}
        for name, spec in self.load_canonical_mcp().items():
            clean = {k: v for k, v in spec.items() if k in AGY_ALLOWED_MCP_KEYS}
            if clean:
                agy_servers[name] = clean
        self.write_json(plugin_dir / "mcp_config.json", {"mcpServers": agy_servers})

        # 1d. rules/AGENTS.md (combine AGENTS.md + REVIEW.md, strip Claude-only wording)
        agents_text = (REPO / "instructions" / "AGENTS.md").read_text()
        review_text = (REPO / "instructions" / "REVIEW.md").read_text()
        agents_text = agents_text.replace(
            "use the Bash tool with `run_in_background: true`",
            "run it as a background task",
        )
        combined_rule = (
            "---\n"
            "trigger: always_on\n"
            "---\n\n"
            + agents_text.strip()
            + "\n\n---\n\n"
            + review_text.strip()
            + "\n"
        )
        if len(combined_rule.encode("utf-8")) > 24000:
            print(
                f"  WARNING: rules/AGENTS.md is {len(combined_rule.encode('utf-8'))} bytes (> 24 KB cap)",
                file=sys.stderr,
            )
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

        # Clean up removed commands from plugin skills/
        if cmd_skills_dir.is_dir():
            for existing in cmd_skills_dir.iterdir():
                if existing.is_dir() and existing.name not in expected_cmds:
                    if self.dry_run:
                        self.log(f"  [dry-run] remove stale {existing}")
                    else:
                        shutil.rmtree(existing)
                        self.log(f"  remove stale {existing}")

        # 1f. Subagents -> plugin agents/<name>.md
        agents_dir = plugin_dir / "agents"
        expected_agents = set()
        for ag_path in self.list_md("agents"):
            fm, body = self.split_frontmatter(ag_path.read_text())
            ag_name = fm.get("name") or ag_path.stem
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

        if agents_dir.is_dir():
            for existing in agents_dir.iterdir():
                if existing.is_file() and existing.name not in expected_agents:
                    if self.dry_run:
                        self.log(f"  [dry-run] remove stale {existing}")
                    else:
                        existing.unlink()
                        self.log(f"  remove stale {existing}")

    # ------------------------------------------------------------------
    # 2. Claude Code
    # ------------------------------------------------------------------
    def sync_claude(self):
        self.log("[claude]")
        cdir = HOME / ".claude"
        for sk in self.list_skills():
            self.ensure_symlink(cdir / "skills" / sk.name, sk)
        for cmd in self.list_md("commands"):
            self.ensure_symlink(cdir / "commands" / cmd.name, cmd)
        for ag in self.list_md("agents"):
            self.ensure_symlink(cdir / "agents" / ag.name, ag)
        for inst in ["CLAUDE.md", "REVIEW.md", "RTK.md"]:
            src = REPO / "instructions" / inst
            if src.is_file():
                self.ensure_symlink(cdir / inst, src)

        # Merge MCP servers into ~/.claude.json without touching other keys
        cjson_path = HOME / ".claude.json"
        cjson = self.load_json(cjson_path)
        servers = cjson.get("mcpServers", {})
        changed = False
        for name, spec in self.load_canonical_mcp().items():
            if servers.get(name) != spec:
                servers[name] = spec
                changed = True
        if changed:
            cjson["mcpServers"] = servers
            self.write_json(cjson_path, cjson)

    # ------------------------------------------------------------------
    # 3. Codex
    # ------------------------------------------------------------------
    def sync_codex(self):
        self.log("[codex]")
        xdir = HOME / ".codex"
        for sk in self.list_skills():
            self.ensure_symlink(xdir / "skills" / sk.name, sk)
        self.ensure_symlink(xdir / "AGENTS.md", REPO / "instructions" / "AGENTS.md")

    # ------------------------------------------------------------------
    # 4. Pi
    # ------------------------------------------------------------------
    def sync_pi(self):
        self.log("[pi]")
        pdir = HOME / ".pi" / "agent"
        # Pi already symlinks AGENTS.md -> ~/.claude/CLAUDE.md and prompts -> ~/.claude/commands
        # and reads ~/.claude/skills via settings.json. Ensure symlinks exist on fresh machines.
        if not (pdir / "AGENTS.md").exists():
            self.ensure_symlink(pdir / "AGENTS.md", REPO / "instructions" / "AGENTS.md")
        if not (pdir / "prompts").exists():
            self.ensure_symlink(pdir / "prompts", REPO / "commands")

        mcp_path = pdir / "mcp.json"
        pmcp = self.load_json(mcp_path)
        target_map = pmcp.get("mcpServers", pmcp)
        changed = False
        for name, spec in self.load_canonical_mcp().items():
            pi_spec = {k: v for k, v in spec.items() if k in ("command", "args", "env", "url", "headers")}
            if target_map.get(name) != pi_spec:
                target_map[name] = pi_spec
                changed = True
        if changed:
            if "mcpServers" in pmcp:
                pmcp["mcpServers"] = target_map
            else:
                pmcp = target_map
            self.write_json(mcp_path, pmcp)

    # ------------------------------------------------------------------
    # 5. OpenCode
    # ------------------------------------------------------------------
    def sync_opencode(self):
        self.log("[opencode]")
        odir = HOME / ".config" / "opencode"
        for sk in self.list_skills():
            self.ensure_symlink(odir / "skills" / sk.name, sk)
        for cmd in self.list_md("commands"):
            self.ensure_symlink(odir / "commands" / cmd.name, cmd)
        self.ensure_symlink(odir / "AGENTS.md", REPO / "instructions" / "AGENTS.md")

        oc_path = odir / "opencode.json"
        oc = self.load_json(oc_path)
        oc.setdefault("$schema", "https://opencode.ai/config.json")
        mcp = oc.get("mcp", {})
        changed = False
        for name, spec in self.load_canonical_mcp().items():
            if "url" in spec:
                entry = {"type": "remote", "url": spec["url"], "enabled": True}
            else:
                cmd_list = [spec["command"]] + list(spec.get("args", []))
                entry = {"type": "local", "command": cmd_list, "enabled": True}
                if "env" in spec:
                    entry["environment"] = spec["env"]
            if mcp.get(name) != entry:
                mcp[name] = entry
                changed = True
        if changed or not oc_path.exists():
            oc["mcp"] = mcp
            self.write_json(oc_path, oc)


def main():
    ap = argparse.ArgumentParser(description="Sync dot-agents to local harnesses.")
    ap.add_argument("-n", "--dry-run", action="store_true", help="Show changes without writing")
    ap.add_argument(
        "--only",
        help=f"Comma-separated subset of harnesses ({','.join(ALL_HARNESSES)})",
    )
    args = ap.parse_args()

    targets = (
        [h.strip() for h in args.only.split(",") if h.strip()]
        if args.only
        else ALL_HARNESSES
    )
    unknown = [h for h in targets if h not in ALL_HARNESSES]
    if unknown:
        ap.error(f"Unknown harness(es): {', '.join(unknown)}")

    syncer = Syncer(dry_run=args.dry_run)
    for h in targets:
        getattr(syncer, f"sync_{h}")()

    if syncer.backed_up:
        print(f"\nBacked up {syncer.backed_up} existing item(s) to {syncer.backup_root}")
    print("Done.")


if __name__ == "__main__":
    main()
