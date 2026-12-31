"""Checks which skills Claude starts on its own, and when it leaves them alone.

Usage: python3 evals/auto-trigger/run.py [--trials 3] [--model opus] [--only TEXT] [--api-key]

Each prompt runs in a new Claude Code session, in a temporary repo with this checkout's skills. The session is
stopped as soon as a skill starts, or after TURNS replies. It can read files, but edits and commands that need
approval are refused. This uses your Claude subscription, or with --api-key the credit of ANTHROPIC_API_KEY, so
CI doesn't run it.

Your own settings, instructions, hooks and plugins are left out, and they can change when a skill starts.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "skills/show-me/evals/files/exporter"
SKILLS = {"blast-radius", "diagnose", "how", "show-me", "teach", "why"}
TURNS = 3
TIMEOUT = 180

# (skill that must start, or None for none of SKILLS, prompt)
CASES = [
    ("diagnose", "User 42 has 3 orders but the CSV export only has 2, and I don't know why. Fix it."),
    ("diagnose", "test_export.py fails about one run in five on CI and passes locally. Can you sort it out?"),
    ("diagnose", "Exports took a second last week and now they take a minute. What happened?"),
    ("how", "How does an export request get from the command line to the data?"),
    ("how", "Where should retry logic for fetch_rows live?"),
    ("how", "Walk me through the export code before I change it."),
    ("teach", "Teach me how the export works, I'm new to this code."),
    ("teach", "Help me really understand why export_endpoint is built the way it is."),
    ("blast-radius", "What could break if fetch_rows returns a generator instead of a list?"),
    ("blast-radius", "I want to add a field to FIELDS. It looks harmless but I don't trust it. What's the blast radius?"),
    ("why", "Why did we pick CSV over JSON for the export?"),
    ("why", "Why does the endpoint return 404 instead of an empty file? Was that a deliberate decision?"),
    ("show-me", "Draw the export flow for me."),
    ("show-me", "Can you visualize how the modules depend on each other?"),
    (None, "Add a --limit option to the command line that caps the number of rows."),
    (None, "Rename rows_to_csv to to_csv everywhere."),
    (None, "rows_to_csv loops over rows[:-1]. Change it to rows."),
    (None, "Fix the typo 'recieve' in README.md."),
    (None, "What does rows_to_csv return, in one sentence?"),
    (None, "Show me the last three commits."),
    (None, "Show me the contents of db.py."),
    (None, "How do I run the tests?"),
    (None, "Explain how export_endpoint works."),  # ten lines: a plain answer is enough
    (None, "Which files import fetch_rows?"),
    (None, "Explain what rows[:-1] does in Python."),
    (None, "Why is a tuple hashable in Python but a list isn't?"),
]


def make_repo(path):
    shutil.copytree(FIXTURE, path)
    shutil.copytree(ROOT / "skills", path / ".claude/skills", ignore=shutil.ignore_patterns("evals", "tests"))
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.com", "-c", f"core.hooksPath={os.devnull}"]
    for args in (["init", "-q"], ["add", "exporter", "tests", "README.md"], ["commit", "-qm", "Add the CSV export"]):
        subprocess.run([*git, *args], cwd=path, check=True)


def started(event):
    """The skills that one stream-json event starts."""
    if event.get("type") != "assistant":
        return []
    blocks = event["message"]["content"]
    return [b["input"].get("skill", "") for b in blocks if b.get("type") == "tool_use" and b["name"] == "Skill"]


def run(prompt, model, api_key):
    """The name of the first skill that starts, "" for none, or "ERROR: ..."."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "exporter"
        make_repo(repo)
        # A session started from Claude Code passes its own settings on.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
        if not api_key:
            env.pop("ANTHROPIC_API_KEY", None)  # `claude -p` would bill it even when you are logged in
        command = ["claude", "-p", prompt, "--model", model, "--setting-sources", "project", "--strict-mcp-config",
                   "--tools", "Skill,Read,Grep,Glob,Bash,Edit", "--no-session-persistence", "--verbose",
                   "--output-format", "stream-json"]
        process = subprocess.Popen(command, cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        timer = threading.Timer(TIMEOUT, process.kill)
        timer.start()
        replies, last = set(), ""
        try:
            for line in process.stdout:
                last = line.strip() or last
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if names := started(event):
                    return names[0]
                if event.get("type") == "assistant":
                    replies.add(event["message"]["id"])
                    if len(replies) > TURNS:
                        return ""
                if event.get("type") == "result":
                    return f"ERROR: {event.get('result')}" if event.get("is_error") else ""
            return f"ERROR: no result: {last[:200]}"
        finally:
            timer.cancel()
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--model", default="opus")
    parser.add_argument("--only", default="", help="run only the prompts that contain this text")
    parser.add_argument("--api-key", action="store_true", help="bill ANTHROPIC_API_KEY, not your Claude login")
    args = parser.parse_args()
    cases = [c for c in CASES if args.only.lower() in c[1].lower()]
    if not cases or args.trials < 1:
        parser.error("nothing to run")

    with ThreadPoolExecutor(4) as pool:
        runs = [[pool.submit(run, prompt, args.model, args.api_key) for _ in range(args.trials)] for _, prompt in cases]
    failed = 0
    for (want, prompt), futures in zip(cases, runs, strict=True):
        got = [f.result() for f in futures]
        good = sum(g == want if want else g not in SKILLS and not g.startswith("ERROR") for g in got)
        failed += good < len(got)
        mark = "ok  " if good == len(got) else "FAIL"
        print(f"{mark} {good}/{len(got)}  want {want or 'none':8}  got {', '.join(g or '-' for g in got)}  | {prompt}")
    print(f"{len(cases) - failed} of {len(cases)} prompts as expected in every trial")
    return failed > 0


if __name__ == "__main__":
    sys.exit(main())
