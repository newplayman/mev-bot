#!/usr/bin/env python3
"""Recompute every entry in a T378 complete manifest."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
manifest = json.loads((root / "MANIFEST.json").read_bytes())
checked = 0
for item in manifest["files"]:
    path = root / item["path"]
    raw = path.read_bytes()
    if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise SystemExit("MANIFEST_ENTRY_MISMATCH:" + item["path"])
    checked += 1
print(json.dumps({"verified_entries": checked, "manifest_file_count": manifest["file_count"],
                  "match": checked == manifest["file_count"]}, sort_keys=True))
