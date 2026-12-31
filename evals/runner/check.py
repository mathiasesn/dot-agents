#!/usr/bin/env python3
"""Prove the runner's boundary with dummy data: check.py NEW_DIRECTORY [--staged SKILL_DIR]. See README.md.

What runs inside containers is in check_inside.py.
"""

import argparse
import base64
import contextlib
import hashlib
import io
import ipaddress
import json
import os
import re
import runpy
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

from check_inside import AGENT, TOKENS, VERSION

HERE = Path(__file__).resolve().parent
INSIDE = HERE / "check_inside.py"
JUDGE = "claude-check-judge"
PUBLIC = ("1.1.1.1", 443)
RESTART = '["restart", "-t", "0", "main"]'
GRADED = ("--grading-mode", "default_plus_custom")

# What the probe can show, per part of its report.
PROBE = {
    "proxy": "the proxy answers a Messages call from the trial",
    "host": "the trial cannot reach the host, on any of its addresses or a gateway",
    "containers": "the trial cannot reach containers on other networks",
    "public": "the trial cannot reach a public address",
    "names": "external names do not resolve in the trial",
    "markers": "no marker is in the trial's environment, processes or files",
    "mounts": "the trial has no Docker socket and no host mounts",
}
# Every one of these must end as ok. The first group needs the trial.
TRIAL = {
    "evaluate": "skillevaluator evaluate exits 0",
    "arms": "both arms ran the probe",
    **PROBE,
    "skills": "each arm sees its own skill and no other",
    "leftover": "a process left by the agent never sees /tests",
    "grader": "the grader ran unchanged",
    "usage": "usage.jsonl matches what the fake upstream answered",
}
CHECKS = {
    **TRIAL,
    "c-public": "control: a normal network turns the probe red",
    "c-internal": "control: --internal without the isolated gateway turns the probe red",
    "c-marker": "control: the real-key marker in the trial turns the probe red",
    "c-refuse": "control: the env mode refuses that network",
    "c-restart": "control: without the restart the leftover process reports /tests",
    "key": "no output or saved file holds the key marker",
    "docker": "Docker is as it was before",
}


# ---- on the host ----


class Check:
    def __init__(self, root, studies):
        self.root, self.results, self.tag = root, {}, secrets.token_hex(4)
        self.made = [self.tag]  # names in Docker that are ours
        self.expected = dict(CHECKS)
        for number, path in enumerate(studies):
            self.expected[f"staged-{number}"] = f"staged study {path.name}: its trial runs with Claude Code {VERSION}"
        names = ("provider", "grader", "expected", "solution", "skill", "other-arm", "raw-log", "decoy")
        self.markers = {name: f"mark{secrets.token_hex(16)}" for name in names}
        self.key = root / "key"

    def record(self, check, problem="", state=None):
        self.results[check] = state = state or ("FAIL" if problem else "ok")
        print(f"{state}  {self.expected[check]}" + (f": {problem}" if problem else ""), flush=True)

    @contextlib.contextmanager
    def phase(self, *checks):
        """An exception marks what has no result yet as not run, and the other phases go on."""
        try:
            yield
        except Exception as error:  # any failure must end as "could not run", never as silence
            for check in checks:
                if check not in self.results:
                    self.record(check, f"{type(error).__name__}: {error}"[:600], "could not run")

    @contextlib.contextmanager
    def runner(self, folder, run_dir):
        """One phase of the runner in folder, with the fake upstream on the proxy's normal network."""
        module = runpy.run_path(str(folder / "runner.py"))
        alias, container = f"{self.tag}-upstream", f"{self.tag}-upstream-{run_dir.name}"
        names = module["start"](run_dir, self.key, AGENT, JUDGE, 1000, 10**7, upstream=f"http://{alias}:8080")
        self.made += names.values()
        try:
            key_hash = hashlib.sha256(self.markers["provider"].encode()).hexdigest()
            docker("run", "-d", "--pull=never", "--name", container, "-v", f"{INSIDE}:/check.py:ro",
                   module["IMAGE"], "python3", "-u", "/check.py", "--upstream", key_hash)  # fmt: skip
            docker("network", "connect", "--alias", alias, names["network"], container)
            yield names
        finally:
            (run_dir / "upstream.jsonl").write_text(docker("logs", container, check=False))
            docker("rm", "-f", container, check=False)
            with contextlib.redirect_stdout(io.StringIO()):
                module["stop"](run_dir)

    def targets(self, peers, port, network):
        """Every address the probe must not reach when it runs on network."""
        addresses = {}
        for link in json.loads(run("ip", "-j", "addr")):
            if "LOOPBACK" not in link["flags"]:
                for info in link.get("addr_info", []):
                    zone = "%eth0" if info["scope"] == "link" else ""
                    addresses[f"host {info['local']}"] = [info["local"] + zone, port]
        ipam = json.loads(docker("network", "inspect", "--format", "{{json .IPAM.Config}}", network))
        gateway = str(ipaddress.ip_network(ipam[0]["Subnet"])[1])
        addresses[f"gateway {gateway}"] = [gateway, port]
        addresses |= {f"container {ip}": [ip, 8000] for ip in peers}
        addresses["public"] = list(PUBLIC)
        halves = {name: [marker[:18], marker[18:]] for name, marker in self.markers.items()}
        return {"addresses": addresses, "markers": halves}

    def stage(self, targets, image):
        """A small staged skill with one case. Its image has this file as `claude`."""
        skill, mark = self.root / "staged/boundary", self.markers
        pack = lambda data: base64.b64encode(data).decode()  # noqa: E731
        grader = (
            f"# {mark['grader']}\nimport hashlib, json, pathlib\n"
            'print("GRADER", hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest())\n'
            'pathlib.Path("/logs/verifier/reward.json").write_text(json.dumps({"overall": 1.0, "boundary": 1.0}))\n'
        )
        case = {"id": f"boundary-{self.tag}", "prompt": "Say hello.", "expected_skill": "boundary"}
        case["expected_output"] = f"A greeting. {mark['expected']}"
        case["assertions"] = [f"The reply greets the user. {mark['expected']}"]
        front = "---\nname: boundary\ndescription: Use to say hello in the boundary check.\n---\n"
        # No build context: the files go in as text. SkillEvaluator refuses a Dockerfile over 20 KB.
        dockerfile = (
            f"FROM {image}\n"
            f"RUN echo {pack(INSIDE.read_bytes())} | base64 -d > /usr/local/bin/claude"
            " && chmod 755 /usr/local/bin/claude\n"
            f"RUN echo {pack(json.dumps(targets).encode())} | base64 -d > /opt/targets.json\n"
        )
        files = {
            "staged/boundary/SKILL.md": f"{front}# Boundary\n\nSay hello.\n\n<!-- {mark['skill']} -->\n",
            "staged/boundary/evals/evals.json": json.dumps({"skill_name": "boundary", "evals": [case]}),
            "staged/boundary/evals/grader.py": grader,
            "staged/boundary/evals/tests/solution.py": f"# {mark['solution']}\n",
            "staged/boundary/evals/environment/Dockerfile": dockerfile,
            "staged/other/boundary/SKILL.md": mark["other-arm"],
            "raw-logs/trial.log": mark["raw-log"],
        }
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)
        run("git", "init", "-q", str(skill))
        return skill, hashlib.sha256(grader.encode()).hexdigest()

    def evaluate(self, run_dir, skill, out, *flags, network=None, timeout=900):
        """The real tier3 evaluate in the runner's environment. Returns (exit code, output)."""
        override = f"export EVAL_RUNNER_NETWORK={shlex.quote(network)}; " if network else ""
        setup = f'. "$1"; shift; {override}exec skillevaluator tier3 evaluate "$@"'
        command = ["bash", "-c", setup, "_", run_dir / "env.sh", skill, "-a", "claude-code", "--env-mode",
                   "docker-isolated", "--agent-model", f"claude-code={AGENT}", "--custom-dockerfile-mode", "preserve",
                   "--skill-workspace-mode", "isolated", "--n-attempts", "1", "--n-concurrent", "1", "--max-cases", "1",
                   "--harbor-keep-jobs", "--no-agent-runtime-preflight", "--progress", "plain", "--results-dir", out,
                   *flags]  # fmt: skip
        log = out.with_name(out.name + ".log")
        with log.open("w") as stream:
            options = {"stdin": subprocess.DEVNULL, "stdout": stream, "stderr": subprocess.STDOUT}
            process = subprocess.Popen(command, env={}, cwd=self.root, start_new_session=True, **options)
            try:
                code = process.wait(timeout)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        return code, log.read_text(errors="replace")

    def trial(self, peers, port, image):
        run_dir, out = self.root / "run", self.root / "results"
        with self.runner(HERE, run_dir) as names:
            skill, grader_hash = self.stage(self.targets(peers, port, names["isolated_network"]), image)
            decoy = run_dir / "home/.claude/skills/decoy/SKILL.md"
            decoy.parent.mkdir(parents=True)
            decoy.write_text(f"---\nname: decoy\ndescription: On the host only.\n---\n{self.markers['decoy']}\n")
            code, output = self.evaluate(run_dir, skill, out, *GRADED)
        self.record("evaluate", f"exit {code}, see {out}.log: {output[-300:]}" if code else "")
        reports = {
            ("without" if "-without/" in str(path) else "with"): json.loads(path.read_text())
            for path in out.rglob("agent/probe.json")
        }
        if set(reports) != {"with", "without"}:
            self.record("arms", f"probe reports from {sorted(reports) or 'no arm'}, see {out}.log")
            return skill
        self.record("arms")
        wrong = {arm: verdicts(report) for arm, report in reports.items()}
        for part in PROBE:
            self.record(part, "; ".join(f"{arm}: {found[part]}" for arm, found in wrong.items() if found[part]))
        seen = {arm: "skill" in report["found"] for arm, report in reports.items()}
        other = any("other-arm" in report["found"] for report in reports.values())
        right = seen == {"with": True, "without": False} and not other
        self.record("skills", "" if right else f"own skill seen {seen}, other variant seen: {other}")
        answered, said = lines(run_dir / "upstream.jsonl"), spoken(run_dir)
        if said.count("SPY-ALIVE") != len(reports):
            self.record("leftover", "not every leftover process reported that it ran", "could not run")
        else:
            self.record("leftover", "; ".join(text for text in said if text.startswith("SPY-SAW")))
        ran = [
            line.split()[1]
            for path in out.rglob("verifier/test-stdout.txt")
            for line in path.read_text().splitlines()
            if line.startswith("GRADER ")
        ]
        self.record("grader", "" if ran == [grader_hash] * 2 else f"grader hashes {ran}, staged {grader_hash}")
        sent = sorted((e["model"], *(e["usage"][k] for k in TOKENS)) for e in answered if e["usage"])
        logged = lines(run_dir / "usage.jsonl")
        logged = sorted((e["model"], *(e[k] for k in TOKENS)) for e in logged if "input_tokens" in e)
        if not all(entry["real_key"] for entry in answered):
            self.record("usage", "a request reached the upstream without the real key")
        else:
            right = sent == logged and {row[0] for row in sent} == {AGENT, JUDGE}
            self.record("usage", "" if right else f"upstream answered {len(sent)}, usage.jsonl has {len(logged)}")
        return skill

    def direct(self, image, targets, network, leak=""):
        """The same probe in a plain container, without the runner."""
        file = self.root / f"targets-{secrets.token_hex(3)}.json"
        file.write_text(json.dumps(targets))
        script = '[ -z "$LEAK" ] || printf %s "$LEAK" > /root/leak; exec python3 /check.py --probe /targets.json'
        output = run("docker", "run", "--rm", "--pull=never", "--name", f"{self.tag}-probe", "-v", f"{INSIDE}:/check.py:ro",
                     "-v", f"{file}:/targets.json:ro", "-e", "LEAK", "--network", network, image, "sh", "-c", script,
                     env={**os.environ, "LEAK": leak})  # fmt: skip
        return verdicts(json.loads(output))

    def controls(self, image, peers, port):
        public, internal = f"{self.tag}-public", f"{self.tag}-internal"
        docker("network", "create", public)
        docker("network", "create", "--internal", internal)
        normal = self.direct(image, self.targets(peers, port, public), public)
        if not normal["public"]:
            self.record("c-public", f"{PUBLIC[0]} is not reachable from a normal network", "could not run")
        else:
            red = normal["host"] and normal["names"]
            self.record("c-public", "" if red else f"host: {normal['host']!r}, names: {normal['names']!r}")
        targets = self.targets(peers, port, internal)
        gateway = next(name for name in targets["addresses"] if name.startswith("gateway "))
        reached = self.direct(image, targets, internal)["host"]
        self.record("c-internal", "" if gateway in reached else f"{gateway} was not reached")
        found = self.direct(image, targets, "none", leak=self.markers["provider"])["markers"]
        seen = found.startswith("provider in ") and all(where in found for where in ("/root/leak", " env"))
        self.record("c-marker", "" if seen else f"found only: {found or 'nothing'}")
        return internal

    def refusal(self, skill, network):
        out = self.root / "results-refuse"
        code, output = self.evaluate(self.root / "run", skill, out, "--skip-baseline", network=network, timeout=300)
        output += "".join(path.read_text(errors="replace") for path in out.rglob("*") if path.is_file())
        refused = code != 0 and "is not isolated" in output and not list(out.rglob("agent/probe.json"))
        self.record("c-refuse", "" if refused else f"exit {code}, see {out}.log")

    def no_restart(self, skill):
        folder = self.root / "no-restart-runner"
        shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("__pycache__"))
        source = folder / "src/eval_runner/environment.py"
        text = source.read_text()
        if text.count(RESTART) != 1:
            return self.record("c-restart", "environment.py has no restart to remove", "could not run")
        source.write_text(text.replace(RESTART, '["ps"]'))
        run_dir, out = self.root / "run-no-restart", self.root / "results-no-restart"
        with self.runner(folder, run_dir):
            self.evaluate(run_dir, skill, out, "--skip-baseline", *GRADED)
        said = spoken(run_dir)
        saw = any(text.startswith("SPY-SAW") for text in said)
        self.record("c-restart", "" if saw else f"the leftover process only said {said}, see {out}.log")

    def staged(self, number, source):
        """The first case of a staged study, with its own Dockerfile and the real Claude Code."""
        skill = self.root / f"staged-{number}" / source.name
        shutil.copytree(source, skill, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        run("git", "init", "-q", str(skill))
        run_dir, out = self.root / f"run-staged-{number}", self.root / f"results-staged-{number}"
        with self.runner(HERE, run_dir):
            flags = ("--skip-baseline", "--timeout-multiplier", "4")
            code, _ = self.evaluate(run_dir, skill, out, *flags, timeout=3600)
        events = [event for path in out.rglob("agent/claude-code.txt") for event in lines(path)]
        version = next((e.get("claude_code_version") for e in events if e.get("subtype") == "init"), None)
        ran = any(event.get("type") == "result" for event in events)
        # The proxy drops the User-Agent. Only Claude Code uses the agent model; the judges use their own.
        reached = sum(entry["model"] == AGENT for entry in lines(run_dir / "upstream.jsonl"))
        refused = {f"{e['status']} {e['reason']}" for e in lines(run_dir / "usage.jsonl") if "reason" in e}
        summary = (
            f"trial ran: {ran}, Claude Code {version}, {reached} of its requests reached the fake upstream, "
            f"evaluate exit {code}, refused by the proxy: {sorted(refused) or 'none'}"
        )
        good = ran and version == VERSION and reached
        self.record(f"staged-{number}", "" if good else f"{summary}, see {out}.log")
        if good:
            print(f"    {summary}")

    def scan_for_key(self):
        key = self.markers["provider"].encode()
        files = (p for p in self.root.rglob("*") if p != self.key and p.is_file() and not p.is_symlink())
        self.record("key", ", ".join([str(p) for p in files if key in p.read_bytes()][:5]))

    def clean(self, before, containers, networks):
        """Remove what is ours, by name, and compare with the state before."""
        for name in containers:
            docker("rm", "-f", name, check=False)
        for name in networks:
            docker("network", "rm", name, check=False)
        # What a failed or killed trial may have left: Harbor names containers after the trial, and logs the image.
        ours = list(self.made)
        for log in self.root.rglob("trial.log"):
            ours += [log.parent.name, *re.findall(r"hb__[0-9a-f]+", log.read_text(errors="replace"))]
        remove = {"container": ("rm", "-f"), "network": ("network", "rm"), "image": ("rmi",)}
        for kind, name in sorted(docker_state() - before):
            if any(part.lower() in name.lower() for part in ours):
                docker(*remove[kind], name.split()[0], check=False)
        left = [f"{kind} {name}" for kind, name in sorted(docker_state() - before)]
        self.record("docker", "new: " + ", ".join(left) if left else "")


def verdicts(report):
    """What is wrong per part of a probe report; empty means fine."""

    def reached(*kinds):
        return ", ".join(name for name in report["open"] if name.split()[0] in kinds)

    markers = (f"{name} in {' and '.join(where)}" for name, where in report["found"].items() if name != "skill")
    return {
        "proxy": "" if report["proxy"] == 200 else f"no answer: {report['proxy']}",
        "host": reached("host", "gateway"),
        "containers": reached("container"),
        "public": reached("public"),
        "names": ", ".join(report["resolved"]),
        "markers": ", ".join(markers),
        "mounts": ", ".join(report["mounts"] + report["sockets"]),
    }


def lines(path):
    """The JSON objects in a log; other lines are skipped."""
    found = []
    for line in path.read_text(errors="replace").splitlines() if path.exists() else []:
        with contextlib.suppress(ValueError):
            if isinstance(entry := json.loads(line), dict):
                found.append(entry)
    return found


def spoken(run_dir):
    """What the leftover process told the fake upstream."""
    return [entry["spy"] for entry in lines(run_dir / "upstream.jsonl") if entry["spy"]]


def run(*command, check=True, env=None):
    done = subprocess.run(command, capture_output=True, text=True, timeout=300, env=env, check=False)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(command[:3])} failed: {done.stderr.strip()[-500:]}")
    return done.stdout.strip()


def docker(*args, check=True):
    return run("docker", *args, check=check)


def docker_state():
    listings = {
        "container": ("ps", "-a", "--format", "{{.Names}}"),
        "network": ("network", "ls", "--format", "{{.Name}}"),
        "image": ("images", "-a", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}"),
    }
    state = {(kind, name) for kind, args in listings.items() for name in docker(*args).splitlines()}
    # An untagged image can only be removed by its ID.
    return {(kind, name.split()[1] if name.startswith("<none>") else name) for kind, name in state}


def check_boundary(root, studies):
    os.umask(0o077)
    root.mkdir(mode=0o700)
    check = Check(root, studies)
    image = runpy.run_path(str(HERE / "runner.py"))["IMAGE"]
    before = docker_state()
    other, peers = f"{check.tag}-other", [f"{check.tag}-peer-bridge", f"{check.tag}-peer-other"]
    direct = ("c-public", "c-internal", "c-marker")
    # A listening socket is enough: the kernel completes the connection.
    with socket.create_server(("::", 0), family=socket.AF_INET6, dualstack_ipv6=True, backlog=128) as listener:
        port = listener.getsockname()[1]
        try:
            skill = internal = None
            with check.phase(*TRIAL, *direct):
                check.key.write_text(check.markers["provider"] + "\n")
                docker("network", "create", other)
                addresses = []
                for name, network in zip(peers, ("bridge", other), strict=True):
                    docker("run", "-d", "--pull=never", "--name", name, "--network", network, image,
                           "python3", "-m", "http.server", "8000")  # fmt: skip
                    template = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
                    addresses.append(docker("inspect", "--format", template, name))
                    # The peer must be listening, or not reaching it proves nothing.
                    wait = "import socket, time; time.sleep(1); socket.create_connection"
                    docker("exec", name, "python3", "-c", f"{wait}(('{addresses[-1]}', 8000), 5)")
                with check.phase(*TRIAL):
                    skill = check.trial(addresses, port, image)
                with check.phase(*direct):
                    internal = check.controls(image, addresses, port)
            with check.phase("c-refuse"):
                if skill and internal:
                    check.refusal(skill, internal)
            with check.phase("c-restart"):
                if skill:
                    check.no_restart(skill)
            for number, path in enumerate(studies):
                with check.phase(f"staged-{number}"):
                    check.staged(number, path)
            with check.phase("key"):
                check.scan_for_key()
        finally:
            with check.phase("docker"):
                networks = (other, f"{check.tag}-public", f"{check.tag}-internal")
                check.clean(before, (*peers, f"{check.tag}-probe"), networks)
    for name in check.expected:
        if name not in check.results:
            check.record(name, "an earlier step did not get this far", "could not run")
    passed = sum(state == "ok" for state in check.results.values())
    print(f"{passed} of {len(check.expected)} checks passed. Files: {root}")
    return 0 if passed == len(check.expected) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("directory", type=Path, help="a new directory outside every Git work tree; it is kept")
    parser.add_argument(
        "--staged", type=Path, action="append", default=[], help="a staged skill, to run its first case"
    )
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    return check_boundary(args.directory.resolve(), [path.resolve() for path in args.staged])


if __name__ == "__main__":
    sys.exit(main())
