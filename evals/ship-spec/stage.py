#!/usr/bin/env python3
"""Usage: stage.py <out dir>. Writes <out dir>/ship-spec, commands/ship-spec.md as a skill with its evals."""

import hashlib
import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parent
REPO = EVALS.parents[1]

CONFIG = """schema_version: 1
harbor:
  n_attempts: 1
  n_concurrent: 1
  timeout_multiplier: 4
  # Runs skill-owned code before the agent, so SkillEvaluator accepts it only with --skip-baseline.
  pre_agent_setup:
    - python3 /workspace/input/fixture.py install
skill_workspace:
  mode: isolated
grading:
  mode: custom_only
"""

# profile.d: a login shell resets PATH, and the fixture's wrappers must stay first.
DOCKERFILE = """FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
WORKDIR /workspace
RUN apt-get update && apt-get install -y --no-install-recommends bash curl git jq procps ripgrep && rm -rf /var/lib/apt/lists/*
ENV SHIP_ROOT=/workspace/ship PATH=/workspace/ship/bin:$PATH
RUN echo 'export SHIP_ROOT=/workspace/ship PATH=/workspace/ship/bin:$PATH' > /etc/profile.d/ship.sh
"""

SCRIPT = "skills/orchestrate/scripts/orch.py"
UV_DOCKERFILE = """COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/
ENV UV_CACHE_DIR=/opt/uv-cache UV_PYTHON=/usr/local/bin/python3 UV_PYTHON_DOWNLOADS=never
RUN printf '%s\\n' {metadata} > /tmp/deps.py && uv run --script /tmp/deps.py
ENV UV_OFFLINE=1
"""


def uv_layer(script):
    block = re.search(r"^# /// script\n.*?^# ///$", script, re.MULTILINE | re.DOTALL)
    if not block:
        fail(f"{SCRIPT} has no inline script metadata")
    return UV_DOCKERFILE.format(metadata=shlex.join(block[0].splitlines()))


# Set by a hook or `git rebase -x`; every call here names its own folder.
for name in ("GIT_DIR", "GIT_WORK_TREE"):
    os.environ.pop(name, None)


def fail(why):
    sys.exit(f"stage.py: {why}")


def git(*args):
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def split(data):
    match = re.match(rb"---\n(.*?\n)---\n", data, re.DOTALL)
    if not match:
        fail("commands/ship-spec.md has no frontmatter")
    return match[1], data[match.end() :]


def check_command(command):
    if "disable-model-invocation: true\n" not in command:
        fail("commands/ship-spec.md is no longer manual-only")


def check_prerequisites(name, instructions, fixture):
    section = re.search(
        r"^## Prerequisites$(.*?)(?=^## |\Z)", instructions, re.MULTILINE | re.DOTALL
    )
    named = re.findall(
        r"~/\.claude/([^`\s,]+?)(?=[`\s,]|\.\s)", section[1] if section else ""
    )
    if not named:
        fail(f"found no ~/.claude paths under Prerequisites in {name}")
    covered = set(fixture["STANDINS"]) | (set(fixture["DEPS"]) - {"AGENTS.md"})
    if missing := sorted(set(named) - covered):
        fail(f"{name} names {', '.join(missing)}, which files/fixture.py lacks")


def check_scripts(instructions, staged):
    named = re.findall(r"scripts/[\w./-]*\w", instructions)
    if missing := sorted({n for n in named if f"skills/orchestrate/{n}" not in staged}):
        fail(f"orchestrate names {', '.join(missing)}, which files/fixture.py lacks")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1]).resolve()
    dest = out / "ship-spec"
    if any(p.exists() and not p.is_dir() for p in (out, *out.parents)):
        fail(f"{out} is not a directory")
    existing = next(p for p in (out, *out.parents) if p.is_dir())
    if (
        subprocess.run(
            ["git", "-C", str(existing), "rev-parse", "--git-dir"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    ):
        fail(f"{out} is inside a Git work tree; pass a directory outside one")
    if dest.exists():
        fail(f"{dest} already exists; pass a new directory")

    command = (REPO / "commands/ship-spec.md").read_bytes()
    frontmatter, body = split(command)
    fixture = runpy.run_path(str(EVALS / "files/fixture.py"))
    check_command(command.decode())
    for name in ("commands/ship-spec.md", *fixture["ORCHESTRATE"]):
        if name.endswith(".md"):
            check_prerequisites(name, (REPO / name).read_text(), fixture)
    skill = "skills/orchestrate/SKILL.md"
    if skill in fixture["DEPS"]:
        check_scripts((REPO / skill).read_text(), fixture["DEPS"])
    exporter = {
        f"exporter/{name}": f"{fixture['EXPORTER']}/{name}"
        for name in fixture["EXPORTER_FILES"]
    }
    deps = {**fixture["DEPS"], **exporter}
    git("ls-files", "--error-unmatch", "--", "commands/ship-spec.md", *deps.values())
    source = {
        "commit": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain")),
        "sha256": {
            name: hashlib.sha256((REPO / name).read_bytes()).hexdigest()
            for name in ("commands/ship-spec.md", *fixture["ORCHESTRATE"])
        },
    }

    copies = {
        f"evals/{name}": EVALS / name
        for name in ("EVAL.md", "evals.json", "grader.py", "files/fixture.py")
    }
    copies |= {f"evals/files/deps/{name}": REPO / path for name, path in deps.items()}
    for name, path in copies.items():
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest / name)
    (dest / "evals/environment").mkdir()
    layer = uv_layer((REPO / SCRIPT).read_text()) if SCRIPT in deps else ""
    layer += (REPO / "evals/runner/claude-code.Dockerfile").read_text()
    (dest / "evals/environment/Dockerfile").write_text(DOCKERFILE + layer)
    (dest / "evals/config.yml").write_text(CONFIG)
    (dest / "evals/files/deps/source.json").write_text(
        json.dumps(source, indent=2) + "\n"
    )
    (dest / "SKILL.md").write_bytes(
        b"---\nname: ship-spec\n" + frontmatter + b"---\n" + body
    )
    if split((dest / "SKILL.md").read_bytes())[1] != body:
        fail("the staged body differs from commands/ship-spec.md")
    print(dest)


if __name__ == "__main__":
    main()
