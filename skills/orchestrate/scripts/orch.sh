#!/bin/sh
# Starts orch.py from any folder. uv reads the settings and runs the virtualenv of the current folder, and a branch of
# someone else can hold both. So: --no-config, and a Python that is looked up from / without the virtualenv that is active.
uv=$(command -v uv) || { echo 'orch needs uv: https://docs.astral.sh/uv' >&2; exit 1; }
case $uv in /*) ;; *) uv=$PWD/$uv ;; esac # PATH can hold a relative folder
# uv python find downloads nothing, uv run does.
python=$(cd / && unset VIRTUAL_ENV CONDA_PREFIX && PATH=/usr/local/bin:/usr/bin:/bin && {
  "$uv" python find --system --no-config '>=3.11' 2>/dev/null ||
    "$uv" run --no-project --no-config --python '>=3.11' python -c 'import sys; print(sys.executable)'
}) || exit
exec "$uv" run --no-config --python "$python" --script "$(dirname "$0")/orch.py" "$@"
