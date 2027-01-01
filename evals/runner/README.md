# Isolated eval runner

Runs SkillEvaluator trials without giving them the model key or the network.

```text
trial container -- isolated Docker network -- proxy container -- normal network -- api.anthropic.com
trial token only   no route, no host address   holds the real key
```

## What it protects

- The trial gets a random token for this phase, never the real key. The key is mounted only in the proxy container.
- The trial can reach the proxy and nothing else. Its network is internal and has no IPv4 gateway address on the host, and its container has no raw sockets (`NET_RAW`), which could reach the host over IPv6. The `docker-isolated` mode checks the network settings before the container starts and what is attached to the network after; `check.py` proves that raw sockets are blocked.
- The proxy allows only the Messages and token-count endpoints for the agent and judge models. It refuses server-side tools, remote MCP servers, URL and file sources, and content block types it does not know, so the agent cannot read the web through the provider.
- The proxy stops at a request limit and a token limit, and logs token counts but no bodies or keys. It refuses server-side compaction, because those tokens are missing from the counts it reads.
- Before the graders are copied in, the trial container restarts, which ends ordinary processes that the agent left running, and `/tests` is emptied.

## What it does not protect

- Container or kernel escapes.
- Graders against deliberate sabotage. Files that the agent changed as root in its own container, for example `/usr/local/bin/python3`, stay changed when the graders run. An agent that replaces a program the container starts with, such as `/bin/sleep`, can also start its own process again after the restart, and then read or change the graders.
- Two `run` commands at once in one phase. The mode refuses to start a trial while another one is attached, but a second trial can join while the first builds its image. Then they share the network until the mode notices after the start and stops one or both. `run` passes `--n-concurrent 1`, so a single `run` never does this.
- The image build. It runs before the trial, with normal network access, so only build Dockerfiles you trust.
- Spending. The proxy limits are a second stop. A prompt is counted only when its answer arrives, so the requests in flight (at most 4 per model) can pass the token limit by the size of their prompts. A request that gets no answer counts only as its `max_tokens`. The real ceiling is the spend limit on the key at the provider, so use a separate key that has one.
- The judge against open agent calls when both use the same model. Calls that an agent left open at its timeout can hold all 4 slots, and the judge gives up after about a minute. Use different models.

## Use

You need Docker 28 or newer on the default local socket (no `DOCKER_HOST` and no other Docker context, because trials would not find it; `start` and `stop` refuse both), Docker Compose installed system-wide (not in `~/.docker/cli-plugins`; `start` checks this), `uv`, `skillevaluator` 1.4.0 with Harbor 0.27.0 (`start` refuses other versions, because the mode depends on their internals), and the proxy image (`docker pull` the digest in `runner.py` once). Put the key in a file with mode 0600. Then:

```bash
python3 evals/runner/runner.py start ~/eval-runs/smoke --key-file ~/.config/eval-key \
  --agent-model <exact ID> --judge-model <exact ID> --max-requests 200 --max-tokens 2000000

python3 evals/runner/runner.py run ~/eval-runs/smoke <staged skill> \
  -a claude-code --agent-model claude-code=<exact ID> ...

python3 evals/runner/runner.py stop ~/eval-runs/smoke
```

The run directory must be new and outside every Git work tree, and its parent must exist. SkillEvaluator also refuses to run when it is inside the staged skill's tree, which for it starts at the closest folder with a `.git`, even an empty one. So run `git init -q <staged skill>` first. Tasks with several steps or their own `docker-compose.yaml` are refused. Use one run directory per phase.

`run` starts `skillevaluator tier3 evaluate` with your arguments and only the phase's environment, so your own keys and settings stay out. It adds `--env-mode docker-isolated --n-concurrent 1` last, so they win over earlier values.

`stop` saves the proxy log to `usage.jsonl` in the run directory, prints the totals per model and why requests were refused or failed, and removes the containers and networks, also a trial container that a killed run left behind. Delete the run directory yourself. After `token limit`, `request limit`, `open requests hold the remaining tokens` or `stopped`, the later trials are incomplete, not failed: don't count them. After `no usage: phase stopped`, `no answer` or `stopped before the answer`, the totals are too low. The same holds when `stop` says that the proxy had already stopped, for example because it reached its 1 GB memory limit.

## Check

```bash
python3 evals/runner/check.py ~/eval-runs/check
```

This proves the points above with dummy data: a fake key, a fake upstream in a container and a fake `claude`. It needs what a run needs and internet access, but no key: one control opens a connection to 1.1.1.1 and resolves two names, and nothing calls a provider. It takes a few minutes. It runs the real `skillevaluator tier3 evaluate` in both arms, and controls that must fail: a normal network, an internal network without the isolated gateway, Docker's default capabilities, the key put in the trial and a runner without the restart. It prints one line per check and exits 0 only when all of them ran and passed. It removes what it made in Docker and keeps the directory, which must be new. Don't run other Docker work meanwhile: anything new in Docker afterwards counts as left behind.

To check an already staged study, add `--staged <skill dir>`, once per study. Its first case then runs with its own Dockerfile and grader and the real Claude Code against the fake upstream. It fails when Claude Code ends with an error, the proxy refuses a request or the grader crashes; the score means nothing. **That build downloads packages and Claude Code.** The output lists why requests were refused.

## Judges

The case judges run inside the trial container and use the proxy. SkillEvaluator's report-level judges (insights and case findings) run on the host, where the proxy's name does not resolve, so the report shows fixed fallback text for them.
