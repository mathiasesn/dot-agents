FROM python:3.12-slim
# Same apt packages as SkillEvaluator's default image (a custom Dockerfile replaces it),
# plus pytest.
RUN apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends bash curl git jq procps ripgrep && \
    rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir pytest
