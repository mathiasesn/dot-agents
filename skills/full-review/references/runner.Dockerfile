# Runner for another author's PR code (live tester, verifiers, proof checker).
# Build once:  docker build -t full-review-runner:py3.12 -f runner.Dockerfile .
# Install:     docker run --rm --memory=4g --label review=1 --name fr-install-<n> --user "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv -v <worktree>:/w -w /w full-review-runner:py3.12 uv sync --frozen --no-install-project
# Run:         docker run --rm --memory=4g --label review=1 --name fr-<n> --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -v <worktree>:/w:ro -v <scratch dir>:/out full-review-runner:py3.12 <cmd>
# Install is the only step with network and a writable worktree; it builds .venv from the
# lockfile without installing the project itself. Run then reads it through
# PYTHONPATH=<project>/.venv/lib/python3.12/site-packages. Remove leftovers with
# docker ps -aq --filter label=review=1 --filter name=fr- | xargs -r docker rm -f
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
COPY --from=ghcr.io/astral-sh/uv:0.10.9@sha256:10902f58a1606787602f303954cea099626a4adb02acbac4c69920fe9d278f82 /uv /uvx /bin/
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg git \
 && rm -rf /var/lib/apt/lists/*
