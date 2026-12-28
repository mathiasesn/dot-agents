#!/usr/bin/env python3
"""Idempotent multi-harness sync for dot-agents.

Wires Antigravity, Claude Code, Codex, Pi, and OpenCode to this git repo.
Backs up any replaced non-symlink files/dirs to ~/.dot-agents-backup/<timestamp>/.
"""

import argparse
import datetime
import errno
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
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
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        self.backup_root = HOME / ".dot-agents-backup" / ts
        self.backed_up = 0
        self.actions: list[str] = []

    def log(self, msg: str):
        self.actions.append(msg)
        print(msg)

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
            if not self.dry_run:
                raise
            print(f"  WARNING: cannot inspect {path}: {e}", file=sys.stderr)
            return False
        except OSError as e:
            if e.errno not in (errno.ENOENT, errno.ELOOP):
                raise
        return True

    def _prune_links(self, d: Path):
        if not self._can_inspect(d, follow_symlinks=True) or not d.is_dir():
            return
        try:
            entries = list(d.iterdir())
        except PermissionError as e:
            if not self.dry_run:
                raise
            print(f"  WARNING: cannot inspect {d}: {e}", file=sys.stderr)
            return
        for p in entries:
            if not self._can_inspect(p) or not p.is_symlink():
                continue
            target = p.resolve()
            if target.is_relative_to(REPO) and not target.exists():
                if self.dry_run:
                    self.log(f"  [dry-run] unlink stale {p}")
                else:
                    p.unlink()
                    self.log(f"  unlink stale {p}")

    def ensure_symlink(self, dst: Path, src: Path):
        if not self._can_inspect(dst):
            return
        old = dst.readlink() if dst.is_symlink() else None
        if old == src:
            return
        if dst.name == src.name:
            try:
                if dst.parent.samefile(src.parent):
                    return
                src_stat, dst_stat = src.lstat(), dst.lstat()
                if os.path.samestat(src_stat, dst_stat) and (
                    stat.S_ISDIR(src_stat.st_mode) or src_stat.st_nlink == 1
                ):
                    return
            except FileNotFoundError:
                pass
            except OSError as e:
                if e.errno != errno.ELOOP:
                    raise
        if old is not None:
            if self.dry_run:
                self.log(f"  [dry-run] relink {dst} (was -> {old}) -> {src}")
                return
            dst.unlink()
            self.log(f"  unlink {dst} (was -> {old})")
        elif dst.exists():
            self._backup(dst)
        if self.dry_run:
            self.log(f"  [dry-run] link {dst} -> {src}")
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)
        self.log(f"  link {dst} -> {src}")

    def write_text(self, dst: Path, content: str):
        target = dst.resolve() if dst.is_symlink() else dst
        if target.exists() and target.is_file() and target.read_text() == content:
            return
        if self.dry_run:
            self.log(f"  [dry-run] write {dst}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.is_file():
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
        self.log(f"  write {dst}")

    def write_json(self, dst: Path, data: dict):
        self.write_text(dst, json.dumps(data, indent=2) + "\n")

    def load_json(self, path: Path) -> dict:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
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
            "antigravity": [HOME / ".gemini" / "config" / "skills.json"],
            "claude": [self.claude_json_path(), self.claude_dir() / "settings.json"],
            "codex": [],
            "pi": [self.pi_dir() / "mcp.json"],
            "opencode": [HOME / ".config" / "opencode" / "opencode.json"],
        }[harness]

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
        agents_skills_dir = HOME / ".agents" / "skills"
        for sk in self.list_skills():
            self.ensure_symlink(agents_skills_dir / sk.name, sk)
        self._prune_links(agents_skills_dir)

        skills_json_path = cfg_dir / "skills.json"
        if skills_json_path.is_file():
            skills_cfg = self.load_json(skills_json_path)
            entries = skills_cfg.get("entries")
            if isinstance(entries, list):
                repo_skills = str((REPO / "skills").resolve())
                cleaned = []
                seen = set()
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                        continue
                    key = str(Path(entry["path"]).expanduser().resolve())
                    if key == repo_skills or key in seen:
                        continue
                    seen.add(key)
                    cleaned.append(entry)
                if skills_cfg.get("entries") != cleaned:
                    skills_cfg["entries"] = cleaned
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

        # Clean up removed commands (or legacy symlinks) from plugin skills/
        if cmd_skills_dir.is_dir():
            for existing in cmd_skills_dir.iterdir():
                if existing.name not in expected_cmds:
                    if existing.is_symlink():
                        if self.dry_run:
                            self.log(f"  [dry-run] unlink stale {existing}")
                        else:
                            existing.unlink()
                            self.log(f"  unlink stale {existing}")
                    elif self.dry_run:
                        self.log(f"  [dry-run] remove stale {existing}")
                    else:
                        self._backup(existing)
                        self.log(f"  remove stale {existing}")

        # 1f. Subagents -> plugin agents/<name>.md
        agents_dir = plugin_dir / "agents"
        expected_agents = set()
        for ag_path in self.list_md("agents"):
            fm, body = self.split_frontmatter(ag_path.read_text())
            ag_name = fm.get("name") or ag_path.stem
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ag_name):
                print(
                    f"  WARNING: skipping agent {ag_path.name}: invalid name {ag_name!r}",
                    file=sys.stderr,
                )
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

        if agents_dir.is_dir():
            for existing in agents_dir.iterdir():
                if existing.name not in expected_agents:
                    if self.dry_run:
                        self.log(f"  [dry-run] remove stale {existing}")
                    else:
                        self._backup(existing)
                        self.log(f"  remove stale {existing}")

    # ------------------------------------------------------------------
    # 2. Claude Code
    # ------------------------------------------------------------------
    def sync_claude(self):
        self.log("[claude]")
        cdir = self.claude_dir()
        for sk in self.list_skills():
            self.ensure_symlink(cdir / "skills" / sk.name, sk)
        for cmd in self.list_md("commands"):
            self.ensure_symlink(cdir / "commands" / cmd.name, cmd)
        for ag in self.list_md("agents"):
            self.ensure_symlink(cdir / "agents" / ag.name, ag)
        for wf in sorted((REPO / "workflows").glob("*.js")):
            self.ensure_symlink(cdir / "workflows" / wf.name, wf)
        for d in (cdir / "skills", cdir / "commands", cdir / "agents", cdir / "workflows"):
            self._prune_links(d)
        for inst in ["CLAUDE.md", "AGENTS.md", "REVIEW.md", "RTK.md"]:
            src = REPO / "instructions" / inst
            if src.is_file():
                self.ensure_symlink(cdir / inst, src)

        # Merge MCP servers into .claude.json without touching other keys
        cjson_path = self.claude_json_path()
        cjson = self.load_json(cjson_path)
        servers = cjson.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
        changed = False
        for name, spec in self.load_canonical_mcp().items():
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
        for script, event, matcher in (
            ("git_identity_hook.py", "SessionStart", None),
            ("git_identity_hook.py", "PreToolUse", "Bash"),
            ("address_review_post_hook.py", "PreToolUse", "Bash"),
            ("secret_mention_hook.py", "UserPromptSubmit", None),
        ):
            path = shlex.quote(str(REPO / "scripts" / script))
            # A missing script must not exit 2: Claude Code reads that as "block every prompt".
            cmd = f"test ! -f {path} || python3 {path}"
            entries = hooks.setdefault(event, [])
            kept = [e for e in entries
                    if not any(h.get("command") == f"python3 {path}" for h in e.get("hooks", []))]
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
        xdir = self._config_dir("CODEX_HOME", HOME / ".codex")
        for sk in self.list_skills():
            self.ensure_symlink(xdir / "skills" / sk.name, sk)
        self._prune_links(xdir / "skills")
        self.ensure_symlink(xdir / "AGENTS.md", REPO / "instructions" / "AGENTS.md")

    # ------------------------------------------------------------------
    # 4. Pi
    # ------------------------------------------------------------------
    def sync_pi(self):
        self.log("[pi]")
        pdir = self.pi_dir()
        skills = self.list_skills()
        old_roots = set()
        for sk in skills:
            link = pdir / "skills" / sk.name
            if link.is_symlink() and not link.exists():
                target = Path(os.readlink(link))
                if (
                    target.is_absolute()
                    and target.name == sk.name
                    and target.parent.name == "skills"
                ):
                    old_roots.add(target.parent.parent)
        for sk in skills:
            self.ensure_symlink(pdir / "skills" / sk.name, sk)
        self._prune_links(pdir / "skills")
        # Keep AGENTS.md and prompts links for fresh machines too.
        for name, relative in (
            ("AGENTS.md", Path("instructions/AGENTS.md")),
            ("prompts", Path("commands")),
        ):
            dst = pdir / name
            src = REPO / relative
            if (
                dst.is_symlink()
                and not dst.exists()
                and any(Path(os.readlink(dst)) == root / relative for root in old_roots)
            ):
                self.ensure_symlink(dst, src)
            elif dst.exists() or dst.is_symlink():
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
        for name, spec in self.load_canonical_mcp().items():
            pi_spec = {k: v for k, v in spec.items() if k in ("command", "args", "env", "url", "headers")}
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
        odir = HOME / ".config" / "opencode"
        for sk in self.list_skills():
            self.ensure_symlink(odir / "skills" / sk.name, sk)
        for cmd in self.list_md("commands"):
            self.ensure_symlink(odir / "commands" / cmd.name, cmd)
        self.ensure_symlink(odir / "AGENTS.md", REPO / "instructions" / "AGENTS.md")
        for d in (odir / "skills", odir / "commands"):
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
        for name, spec in self.load_canonical_mcp().items():
            if "url" in spec:
                entry = {"type": "remote", "url": spec["url"]}
            else:
                cmd_list = [spec["command"]] + list(spec.get("args", []))
                entry = {"type": "local", "command": cmd_list}
                if "env" in spec:
                    entry["environment"] = spec["env"]
            if servers.get(name) != entry:
                servers[name] = entry
                changed = True
        if changed or not oc_path.exists():
            mcp["servers"] = servers
            oc["mcp"] = mcp
            self.write_json(oc_path, oc)


def git(env: dict[str, str], *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], env=env, stdout=subprocess.PIPE, text=True, check=check
    )


def git_path(env: dict[str, str], *args: str) -> Path:
    return REPO / git(env, "rev-parse", *args).stdout.removesuffix("\n")


def activate_git_hooks(env: dict[str, str]):
    """Point core.hooksPath at .githooks unless that would replace hooks the user already has."""
    # An invalid .git makes git fall through to an enclosing repository. A bare repo has no top level.
    if git(env, "rev-parse", "--is-bare-repository").stdout.strip() == "true":
        top = git_path(env, "--absolute-git-dir").parent
    else:
        top = git_path(env, "--show-toplevel")
    if top.resolve() != REPO:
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
        activate_git_hooks(env)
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
            common = git_path(env, "--path-format=absolute", "--git-common-dir")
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
    ap.add_argument("-n", "--dry-run", action="store_true", help="Show changes without writing")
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

    syncer = Syncer(dry_run=args.dry_run)
    # Validate every JSON config up front so a bad file aborts before any write.
    syncer.load_json(REPO / "mcp.json")
    for h in targets:
        for path in syncer.json_configs(h):
            syncer.load_json(path)

    if not args.dry_run and (REPO / ".git").exists():
        setup_git()

    try:
        for h in targets:
            getattr(syncer, f"sync_{h}")()
    finally:
        if syncer.backed_up:
            print(f"\nBacked up {syncer.backed_up} existing item(s) to {syncer.backup_root}")
    print("Done.")


if __name__ == "__main__":
    main()
