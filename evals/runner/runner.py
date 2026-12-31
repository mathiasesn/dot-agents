#!/usr/bin/env python3
"""Start, use and stop the isolated eval runner. See README.md."""

import argparse
import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROXY = HERE / "proxy.py"
IMAGE = "python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
UPSTREAM = "https://api.anthropic.com"
PORT = 8080
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
VERSIONS = "skillevaluator 1.4.0, harbor 0.27.0"
VERSION = "import importlib.metadata as m; print(', '.join(f'{n} {m.version(n)}' for n in ('skillevaluator', 'harbor')))"
PURELIB = "import sysconfig; print(sysconfig.get_path('purelib'))"


def sh(*cmd, check=True):
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {done.stderr.strip()[-500:]}")
    return done


def json_lines(path):
    found = []
    for line in path.read_text(errors="replace").splitlines() if path.exists() else []:
        with contextlib.suppress(ValueError):
            if isinstance(entry := json.loads(line), dict):
                found.append(entry)
    return found


def make_venv(venv, tool):
    python = venv / "bin" / "python"
    sh("uv", "venv", "-q", "--offline", "--no-python-downloads", "--python", str(tool / "python"), str(venv))
    tool_site = sh(str(tool / "python"), "-I", "-B", "-c", PURELIB).stdout.strip()
    own_site = sh(str(python), "-I", "-c", PURELIB).stdout.strip()
    # The first line keeps Python from writing bytecode into the installed tool.
    Path(own_site, "tool.pth").write_text(f"import sys; sys.dont_write_bytecode = True\n{tool_site}\n")
    sh("uv", "pip", "install", "-q", "--offline", "--no-cache", "--no-deps", "--python", str(python), str(HERE))
    for name in ("skillevaluator", "harbor"):
        script = venv / "bin" / name
        script.write_text(f"#!{python}\n" + (tool / name).read_text().split("\n", 1)[1])
        script.chmod(0o700)


def require_default_socket():
    if os.environ.get("DOCKER_HOST"):
        raise RuntimeError("DOCKER_HOST is set, but the runner only uses the default local Docker socket: unset it")
    context = sh("docker", "context", "show").stdout.strip()
    if context != "default":
        raise RuntimeError(f"the Docker context is {context!r}, but the runner only uses the default one")


def remove(names):
    errors = []
    attached = ("ps", "-a", "--filter", f"network={names['isolated_network']}", "--format", "{{.Names}}")
    containers = {names["proxy"], *sh("docker", *attached, check=False).stdout.split()}
    for args in (
        ("rm", "-f", "-v", *sorted(containers)),
        ("network", "rm", "-f", names["isolated_network"]),
        ("network", "rm", "-f", names["network"]),
    ):
        done = sh("docker", *args, check=False)
        if done.returncode:
            errors.append(done.stderr.strip())
    return errors


def wait_listening(proxy, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        logs = sh("docker", "logs", proxy)
        try:
            if "listening" in json.loads(logs.stdout.split("\n", 1)[0]):
                return
        except ValueError:
            pass
        running = sh("docker", "inspect", "--format", "{{.State.Running}}", proxy).stdout.strip()
        if running != "true" or time.monotonic() > deadline:
            raise RuntimeError(f"the proxy did not start listening: {logs.stderr.strip()[-2000:]}")
        time.sleep(0.2)


def start(run_dir, key_file, agent_model, judge_model, max_requests, max_tokens, upstream=UPSTREAM):
    run_dir, key_file = Path(run_dir).resolve(), Path(key_file).resolve()
    info = key_file.stat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise RuntimeError("the key file must be a regular file with mode 0600")
    if any((p / ".git").is_file() or (p / ".git" / "HEAD").exists() for p in run_dir.parents):
        raise RuntimeError("the run dir must not be inside a Git work tree")
    if any(c.isspace() or c in ":," for c in str(run_dir)):
        raise RuntimeError("the run dir path must not contain spaces, ':' or ','")
    if min(max_requests, max_tokens) < 1:
        raise RuntimeError("the limits must be positive")
    if not (agent_model.strip() and judge_model.strip()):
        raise RuntimeError("the model IDs must not be empty")
    docker = shutil.which("docker")
    if not (docker and shutil.which("uv") and shutil.which("skillevaluator")):
        raise RuntimeError("docker, uv and skillevaluator must be on PATH")
    require_default_socket()
    # Older versions can ignore the isolated gateway option without an error.
    version = sh("docker", "version", "--format", "{{.Server.Version}}").stdout.strip()
    major = re.match(r"(\d+)\.\d", version)
    if not major or int(major[1]) < 28:
        raise RuntimeError(f"the Docker server version is {version!r}, but the isolated network needs 28 or newer")
    # A phase has its own HOME, so trials don't see plugins in ~/.docker/cli-plugins.
    clean = ("env", "-i", f"PATH={os.environ['PATH']}", "HOME=/nonexistent")
    if sh(*clean, "docker", "compose", "version", check=False).returncode:
        raise RuntimeError("Docker Compose must be installed system-wide, not in ~/.docker/cli-plugins")
    tool = Path(shutil.which("skillevaluator")).resolve().parent
    found = sh(str(tool / "python"), "-I", "-B", "-c", VERSION).stdout.strip()
    if found != VERSIONS:
        raise RuntimeError(f"found {found}, but the runner is only checked with {VERSIONS}")

    os.umask(0o077)
    run_dir.mkdir(mode=0o700)
    for name in ("home", "tmp", "state"):
        (run_dir / name).mkdir()
    try:
        make_venv(run_dir / "venv", tool)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"{error}\n{run_dir} is incomplete: delete it or use a new run dir") from error

    tag = secrets.token_hex(4)
    names = {
        "proxy": f"eval-runner-{tag}-proxy",
        "isolated_network": f"eval-runner-{tag}-isolated",
        "network": f"eval-runner-{tag}-upstream",
    }
    (run_dir / "runner.json").write_text(json.dumps(names) + "\n")
    token = secrets.token_urlsafe(32)
    config = run_dir / "config.json"
    config.write_text(
        json.dumps(
            {
                "listen_host": "0.0.0.0",
                "listen_port": PORT,
                "upstream": upstream,
                "key_file": "/eval/key",
                "token": token,
                "models": sorted({agent_model, judge_model}),
                "max_requests": max_requests,
                "max_tokens": max_tokens,
            }
        )
    )
    try:
        sh(
            "docker", "network", "create", "--internal", "--ipv6=false",
            "-o", "com.docker.network.bridge.gateway_mode_ipv4=isolated", names["isolated_network"],
        )  # fmt: skip
        sh("docker", "network", "create", names["network"])
        mounts = []
        for source, target in ((PROXY, "proxy.py"), (config, "config.json"), (key_file, "key")):
            mounts += ["--mount", f"type=bind,source={source},target=/eval/{target},readonly"]
        sh(
            "docker", "create", "--pull=never", "--name", names["proxy"], "--network", names["network"],
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "1g",
            "--user", f"{os.getuid()}:{os.getgid()}", *mounts,
            IMAGE, "python3", "-I", "-u", "/eval/proxy.py", "/eval/config.json",
        )  # fmt: skip
        sh("docker", "network", "connect", "--alias", "eval-proxy", names["isolated_network"], names["proxy"])
        sh("docker", "start", names["proxy"])
        wait_listening(names["proxy"])

        path = [str(run_dir / "venv" / "bin"), str(Path(docker).parent), "/usr/local/bin", "/usr/bin", "/bin"]
        env = {
            "PATH": ":".join(dict.fromkeys(path)),
            "HOME": str(run_dir / "home"),
            "TMPDIR": str(run_dir / "tmp"),
            "XDG_STATE_HOME": str(run_dir / "state"),
            "SKILL_EVAL_LLM_PROVIDER": "anthropic",
            "SKILL_EVAL_LLM_MODEL": judge_model,
            "LLM_JUDGE_MODEL": judge_model,
            "ANTHROPIC_API_KEY": token,
            "ANTHROPIC_BASE_URL": f"http://eval-proxy:{PORT}",
            "EVAL_RUNNER_NETWORK": names["isolated_network"],
        }
        (run_dir / "env.json").write_text(json.dumps(env) + "\n")
    except BaseException:
        for error in remove(names):
            print(f"not removed: {error}", file=sys.stderr)
        raise
    return names


def run(run_dir, args):
    run_dir = Path(run_dir).resolve()
    env = json.loads((run_dir / "env.json").read_text())
    evaluator = str(run_dir / "venv" / "bin" / "skillevaluator")
    command = [evaluator, "tier3", "evaluate", *args, "--env-mode", "docker-isolated", "--n-concurrent", "1"]
    os.execve(evaluator, command, env)


def stop(run_dir):
    require_default_socket()
    os.umask(0o077)
    run_dir = Path(run_dir)
    names = json.loads((run_dir / "runner.json").read_text())
    usage = run_dir / "usage.jsonl"
    state = sh("docker", "inspect", "--format", "{{.State.Running}}", names["proxy"], check=False)
    if state.stdout.strip() == "false":
        print("the proxy had already stopped: requests that were open then are missing from the totals", file=sys.stderr)
    sh("docker", "stop", "-t", "1", names["proxy"], check=False)
    logs = sh("docker", "logs", names["proxy"], check=False)
    if logs.returncode == 0:
        usage.write_text(logs.stdout)
    if usage.exists():
        totals, notes = {}, Counter()
        for entry in json_lines(usage):
            if "status" not in entry:
                continue
            if "reason" in entry or entry["status"] != 200:
                notes[entry.get("reason") or f"upstream status {entry['status']}"] += 1
            total = totals.setdefault(str(entry.get("model")), Counter())
            total["requests"] += 1
            total["refused"] += "reason" in entry and entry["status"] not in (200, 502)
            for kind in TOKENS:
                total[kind] += entry.get(kind) or 0
        for model, total in sorted(totals.items()):
            counts = " ".join(f"{key}={total[key]}" for key in ("requests", "refused", *TOKENS))
            print(f"{json.dumps(model)}: {counts}")
        for note, count in notes.most_common():
            print(f"{count}x {note}")
        if not totals:
            print("no requests")
    else:
        print("no proxy log to save", file=sys.stderr)
    if errors := remove(names):
        raise RuntimeError("not removed: " + "; ".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start_args = commands.add_parser("start", help="set up one phase")
    start_args.add_argument("run_dir", help="a new directory outside every Git work tree")
    start_args.add_argument("--key-file", required=True, help="the provider key, mode 0600")
    start_args.add_argument("--agent-model", required=True)
    start_args.add_argument("--judge-model", required=True)
    start_args.add_argument("--max-requests", required=True, type=int)
    start_args.add_argument("--max-tokens", required=True, type=int)
    run_args = commands.add_parser("run", help="run tier3 evaluate in the phase's environment")
    run_args.add_argument("run_dir")
    run_args.add_argument("args", nargs=argparse.REMAINDER, help="passed to skillevaluator tier3 evaluate")
    commands.add_parser("stop", help="save the usage log and clean up").add_argument("run_dir")
    args = vars(parser.parse_args())
    command = args.pop("command")
    try:
        if command == "run":
            run(**args)
        elif command == "stop":
            stop(**args)
        else:
            start(**args)
            print("Ready. Run the study with:")
            print(f"  python3 {shlex.quote(__file__)} run {shlex.quote(args['run_dir'])} <staged skill> ...")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
