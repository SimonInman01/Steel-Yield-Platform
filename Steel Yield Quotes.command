#!/bin/sh
# Steel Yield Quotes. Double-click to start; your browser opens on it.
# Quotes are kept in ~/Documents/Steel Yield Quotes, with rates.yaml beside them.
# Close this window to stop it.
cd "$(dirname "$0")" || exit 1
if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python3; fi
exec "$PY" -m quoting.server "$@"
