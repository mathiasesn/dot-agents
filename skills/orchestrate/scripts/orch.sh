#!/bin/sh
# Starts orch.py from any folder. uv reads the settings and runs the .venv of the current folder, and a branch
# of someone else can hold both: --no-config and a Python that is looked up from / leave them alone.
python=$(cd / && uv python find --system --no-config '>=3.11') || exit
exec uv run --no-config --python "$python" --script "$(dirname "$0")/orch.py" "$@"
