# A trial on the isolated runner can't download. Harbor skips its own install when this version is there.
RUN bash -c 'set -euo pipefail; \
    curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh | bash -s -- 2.1.292; \
    echo "export PATH=\"\$HOME/.local/bin:\$PATH\"" >> ~/.bashrc; \
    export PATH="$HOME/.local/bin:$PATH"; \
    [[ "$(claude --version)" == "2.1.292 "* ]]'
