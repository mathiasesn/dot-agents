#!/bin/sh
# Starts orch.py from any folder. uv reads the settings and runs the .venv of the current folder, and a branch
# of someone else can hold both: --no-config and a Python that is looked up from / leave them alone.
# uv python find downloads nothing, uv run does.
python=$(cd / && unset VIRTUAL_ENV CONDA_PREFIX && { uv python find --system --no-config '>=3.11' 2>/dev/null ||
  uv run --no-project --no-config --python '>=3.11' python -c 'import sys; print(sys.executable)'; }) || exit
exec uv run --no-config --python "$python" --script "$(dirname "$0")/orch.py" "$@"
