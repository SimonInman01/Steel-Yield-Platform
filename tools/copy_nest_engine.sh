#!/bin/sh
# Copy the bevel nest app's engine into Steel Yield, unchanged.
#   tools/copy_nest_engine.sh [path to LinearNest]
set -e
LN="${1:-$(dirname "$0")/../../Bevel_Nesting_with_BA/LinearNest}"
OUT="$(dirname "$0")/../quoting/static/nest_engine.js"
{
  printf '/* Linear Nest engine, from the bevel nest app (LinearNest v%s, src/nest.js), unchanged.\n   Copied by tools/copy_nest_engine.sh: edit it there, not here. NC_GROUP is from its src/names.js. */\n' "$(cat "$LN/VERSION")"
  grep "^const NC_GROUP = " "$LN/src/names.js"
  cat "$LN/src/nest.js"
} > "$OUT"
echo "wrote $OUT"
VOUT="$(dirname "$0")/../quoting/static/nc_viewer.js"
{
  printf '/* NC viewer, from the bevel nest app (LinearNest v%s, src/viewer.js), unchanged.\n   Copied by tools/copy_nest_engine.sh: edit it there, not here. */\n' "$(cat "$LN/VERSION")"
  cat "$LN/src/viewer.js"
} > "$VOUT"
echo "wrote $VOUT"
