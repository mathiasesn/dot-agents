FROM python:3.12-slim
# Same apt packages as SkillEvaluator's default image (a custom Dockerfile replaces it),
# plus pytest for the specs' acceptance criteria. gh is left out on purpose: the
# skill's "gh not logged in" fallback is exercised instead.
COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /uvx /bin/
RUN apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends bash curl git jq procps ripgrep && \
    rm -rf /var/lib/apt/lists/*
RUN uv pip install --system --no-cache pytest
