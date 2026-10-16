#!/usr/bin/env python3
"""Hash every regular file under one isolated T378 root, without replacing output."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime, timezone

root = Path(sys.argv[1]).resolve()
target = root / "MANIFEST.json"
if target.exists():
    raise SystemExit("MANIFEST_ALREADY_EXISTS")
entries = []
for path in sorted(root.rglob("*")):
    if path == target or not path.is_file():
        continue
    if path.is_symlink() or root not in path.resolve().parents:
        raise SystemExit("MANIFEST_PATH_NOT_REGULAR")
    raw = path.read_bytes()
    entries.append({"path": path.relative_to(root).as_posix(), "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest()})
payload = {"schema": "t378.complete-manifest.v1", "root": str(root),
           "created_utc": datetime.now(timezone.utc).isoformat(), "file_count": len(entries),
           "files": entries}
raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
with target.open("xb") as stream:
    stream.write(raw)
    stream.flush()
print(json.dumps({"manifest": str(target), "file_count": len(entries),
                  "manifest_bytes": len(raw), "manifest_sha256": hashlib.sha256(raw).hexdigest()}, sort_keys=True))
