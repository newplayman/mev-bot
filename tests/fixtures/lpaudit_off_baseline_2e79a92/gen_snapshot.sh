#!/bin/sh
# Regenerates snapshot.json from the BASELINE commit 2e79a92 (pre-R20-LPAUDIT).
# Usage: sh gen_snapshot.sh   (needs a git checkout containing 2e79a92)
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
TMP="$(mktemp -d)"
git -C "$REPO" archive 2e79a92 | tar -x -C "$TMP"
cp "$HERE/scenario.py" "$TMP/_scenario_under_test.py"
( cd "$TMP" && python3 - "$HERE/snapshot.json" <<'PY'
import json, sys, tempfile
from pathlib import Path
import _scenario_under_test as sc
out = sc.run(Path(tempfile.mkdtemp()))
Path(sys.argv[1]).write_text(json.dumps(out, indent=1, sort_keys=True, default=str), encoding="utf-8")
PY
)
rm -rf "$TMP"
