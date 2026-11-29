# Runner for another author's PR code (live tester, verifiers, proof checker).
# Build once:  docker build -t full-review-runner:py3.12 -f runner.Dockerfile .
# Run:         docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -v <worktree>:/w:ro -v <scratch dir>:/out full-review-runner:py3.12 <cmd>
# Dependencies come from the worktree's own .venv (installed from the lockfile) through
# PYTHONPATH=<project>/.venv/lib/python3.12/site-packages, so the container needs no network.
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg git
