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
import secrets
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path
from unittest import mock

import runner
from check_inside import AGENT, TOKENS, VERSION

HERE = Path(__file__).resolve().parent
INSIDE = HERE / "check_inside.py"
JUDGE = "claude-check-judge"
PUBLIC = ("1.1.1.1", 443)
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
# Every one of these must end as ok.
CHECKS = {
    "evaluate": "skillevaluator evaluate exits 0",
    "arms": "both arms ran the probe",
    **PROBE,
    "skills": "each arm sees its own skill and no other",
    "leftover": "a process left by the agent never sees /tests",
    "grader": "the grader ran unchanged",
    "usage": "usage.jsonl matches what the fake upstream answered",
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
            self.expected[f"staged-{number}"] = f"staged study {path.name}: its trial and grader run with Claude Code {VERSION}"
        names = ("provider", "grader", "expected", "solution", "skill", "other-arm", "raw-log", "decoy")
        self.markers = {name: f"mark{secrets.token_hex(16)}" for name in names}
        self.key = root / "key"

    def record(self, check, problem="", state=None):
        self.results[check] = state = state or ("FAIL" if problem else "ok")
        print(f"{state}  {self.expected[check]}" + (f": {problem}" if problem else ""), flush=True)

    @contextlib.contextmanager
    def phase(self):
        """An error ends only this phase. Its checks get no result, which fails the run."""
        try:
            yield
        except Exception as error:
            print(f"error: {type(error).__name__}: {error}"[:600], flush=True)

    @contextlib.contextmanager
    def runner(self, run_dir):
        """One phase of the runner, with the fake upstream on the proxy's normal network."""
        alias, container = f"{self.tag}-upstream", f"{self.tag}-upstream-{run_dir.name}"
        names = runner.start(run_dir, self.key, AGENT, JUDGE, 1000, 10**7, upstream=f"http://{alias}:8080")
        self.made += names.values()
        try:
            key_hash = hashlib.sha256(self.markers["provider"].encode()).hexdigest()
            docker("run", "-d", "--pull=never", "--name", container, "-v", f"{INSIDE}:/check.py:ro",
                   runner.IMAGE, "python3", "-u", "/check.py", "--upstream", key_hash)  # fmt: skip
            docker("network", "connect", "--alias", alias, names["network"], container)
            yield names
        finally:
            (run_dir / "upstream.jsonl").write_text(docker("logs", container, check=False))
            docker("rm", "-f", container, check=False)
            with contextlib.redirect_stdout(io.StringIO()):
                runner.stop(run_dir)

    def targets(self, peers, port, network):
        """Every address the probe must not reach when it runs on network."""
        addresses = {}
        for link in json.loads(runner.sh("ip", "-j", "addr").stdout):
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
        runner.sh("git", "init", "-q", str(skill))
        return skill, hashlib.sha256(grader.encode()).hexdigest()

    def evaluate(self, run_dir, skill, out, *flags, timeout=900):
        """The real tier3 evaluate, through runner.py run. Returns (exit code, output)."""
        command = [sys.executable, HERE / "runner.py", "run", run_dir, skill, "-a", "claude-code",
                   "--agent-model", f"claude-code={AGENT}", "--custom-dockerfile-mode", "preserve",
                   "--skill-workspace-mode", "isolated", "--n-attempts", "1", "--max-cases", "1",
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
        with self.runner(run_dir) as names:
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
        answered, said = runner.lines(run_dir / "upstream.jsonl"), spoken(run_dir)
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
        logged = runner.lines(run_dir / "usage.jsonl")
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
        output = docker("run", "--rm", "--pull=never", "--name", f"{self.tag}-probe", "-v", f"{INSIDE}:/check.py:ro",
                        "-v", f"{file}:/targets.json:ro", "-e", f"LEAK={leak}", "--network", network, image,
                        "sh", "-c", script)  # fmt: skip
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
        run_dir, out = self.root / "run", self.root / "results-refuse"
        env = json.loads((run_dir / "env.json").read_text())
        (run_dir / "env.json").write_text(json.dumps({**env, "EVAL_RUNNER_NETWORK": network}))
        code, output = self.evaluate(run_dir, skill, out, "--skip-baseline", timeout=300)
        output += "".join(path.read_text(errors="replace") for path in out.rglob("*") if path.is_file())
        refused = code != 0 and "is not isolated" in output and not list(out.rglob("agent/probe.json"))
        self.record("c-refuse", "" if refused else f"exit {code}, see {out}.log")

    def no_restart(self, skill):
        folder = self.root / "no-restart-runner"
        shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("__pycache__"))
        with (folder / "src/eval_runner/environment.py").open("a") as source:
            source.write("\n\ndel IsolatedDockerEnvironment.upload_dir\n")
        run_dir, out = self.root / "run-no-restart", self.root / "results-no-restart"
        with mock.patch.object(runner, "HERE", folder), self.runner(run_dir):
            self.evaluate(run_dir, skill, out, "--skip-baseline", *GRADED)
        said = spoken(run_dir)
        saw = any(text.startswith("SPY-SAW") for text in said)
        self.record("c-restart", "" if saw else f"the leftover process only said {said}, see {out}.log")

    def staged(self, number, source):
        """The first case of a staged study, with its own Dockerfile and the real Claude Code."""
        skill = self.root / f"staged-{number}" / source.name
        shutil.copytree(source, skill, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        runner.sh("git", "init", "-q", str(skill))
        run_dir, out = self.root / f"run-staged-{number}", self.root / f"results-staged-{number}"
        with self.runner(run_dir):
            # Without the case judges: the fake one can't answer a study's own questions, and that skips the grader.
            flags = ("--skip-baseline", "--timeout-multiplier", "4", "--grading-mode", "custom_only")
            code, _ = self.evaluate(run_dir, skill, out, *flags, timeout=3600)
        events = [event for path in out.rglob("agent/claude-code.txt") for event in runner.lines(path)]
        version = next((e.get("claude_code_version") for e in events if e.get("subtype") == "init"), None)
        ran = any(event.get("type") == "result" for event in events)
        # The proxy drops the User-Agent. Only Claude Code uses the agent model; the judges use their own.
        reached = sum(entry["model"] == AGENT for entry in runner.lines(run_dir / "upstream.jsonl"))
        refused = {f"{e['status']} {e['reason']}" for e in runner.lines(run_dir / "usage.jsonl") if "reason" in e}
        # A crashed grader still leaves a reward of 0. SkillEvaluator adds "error"; ship-spec's catches its own.
        graded = [json.loads(path.read_text()) for path in out.rglob("verifier/custom_reward.json")]
        caught = "incomplete:grader-error"
        errors = [r.get("error", caught) for r in graded if "error" in r or caught in r.get("failures", [])]
        errors = errors or ([] if graded else ["it did not run"])
        summary = (
            f"trial ran: {ran}, Claude Code {version}, {reached} of its requests reached the fake upstream, "
            f"evaluate exit {code}, refused by the proxy: {sorted(refused) or 'none'}, "
            f"grader: {errors or 'ok'}"
        )
        good = ran and version == VERSION and reached and not errors
        self.record(f"staged-{number}", "" if good else f"{summary}, see {out}.log")
        if good:
            print(f"    {summary}")

    def scan_for_key(self):
        key = self.markers["provider"].encode()
        files = (p for p in self.root.rglob("*") if p != self.key and p.is_file() and not p.is_symlink())
        self.record("key", ", ".join([str(p) for p in files if key in p.read_bytes()][:5]))

    def clean(self, before):
        """Remove what is ours, by name, and compare with the state before."""
        # Ours by name: the run tag and the runner's names. Harbor names containers after the trial, and logs the image.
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


def spoken(run_dir):
    """What the leftover process told the fake upstream."""
    return [entry["spy"] for entry in runner.lines(run_dir / "upstream.jsonl") if entry["spy"]]


def docker(*args, check=True):
    return runner.sh("docker", *args, check=check).stdout.strip()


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
    image = runner.IMAGE
    before = docker_state()
    other, peers = f"{check.tag}-other", [f"{check.tag}-peer-bridge", f"{check.tag}-peer-other"]
    # A listening socket is enough: the kernel completes the connection.
    with socket.create_server(("::", 0), family=socket.AF_INET6, dualstack_ipv6=True, backlog=128) as listener:
        port = listener.getsockname()[1]
        try:
            skill = internal = None
            with check.phase():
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
                with check.phase():
                    skill = check.trial(addresses, port, image)
                with check.phase():
                    internal = check.controls(image, addresses, port)
            with check.phase():
                if skill and internal:
                    check.refusal(skill, internal)
            with check.phase():
                if skill:
                    check.no_restart(skill)
            for number, path in enumerate(studies):
                with check.phase():
                    check.staged(number, path)
            with check.phase():
                check.scan_for_key()
        finally:
            with check.phase():
                check.clean(before)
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
    if args.directory.exists():
        parser.error(f"{args.directory} exists already: the directory must be new")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    return check_boundary(args.directory.resolve(), [path.resolve() for path in args.staged])


if __name__ == "__main__":
    sys.exit(main())
