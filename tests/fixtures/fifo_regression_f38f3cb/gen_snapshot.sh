#!/bin/sh
# Regenerates snapshot.json from the BASELINE commit f38f3cb (pre-R20-QSCHED).
# Usage: sh gen_snapshot.sh   (from anywhere; needs a git checkout containing f38f3cb)
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
TMP="$(mktemp -d)"
git -C "$REPO" archive f38f3cb | tar -x -C "$TMP"
cp "$HERE/scenario.py" "$TMP/_scenario_under_test.py"
( cd "$TMP" && python3 - "$HERE/snapshot.json" <<'PY'
import json, sys, tempfile
from pathlib import Path
import _scenario_under_test as sc
out = sc.run(Path(tempfile.mkdtemp()))
Path(sys.argv[1]).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
PY
)
rm -rf "$TMP"
