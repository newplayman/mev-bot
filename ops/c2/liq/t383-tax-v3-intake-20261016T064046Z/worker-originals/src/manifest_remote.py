#!/usr/bin/env python3
"""Create a complete append-only file manifest for one exclusive AMDROOT."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: manifest_remote.py AMDROOT")
    root = Path(sys.argv[1]).resolve(strict=True)
    target = root / "MANIFEST.json"
    rows = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        files.sort()
        for name in dirs:
            path = Path(current) / name
            if path.is_symlink():
                raise RuntimeError("symlink in AMDROOT: " + str(path.relative_to(root)))
        for name in files:
            path = Path(current) / name
            if path == target:
                continue
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("non-regular file in AMDROOT: " + str(path.relative_to(root)))
            raw = path.read_bytes()
            rows.append({
                "path": path.relative_to(root).as_posix(),
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
    manifest = {
        "root": str(root),
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "files_excluding_manifest": len(rows),
        "total_bytes_excluding_manifest": sum(row["size_bytes"] for row in rows),
        "files": rows,
        "manifest_self_hash_excluded": True,
    }
    with target.open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"manifest": str(target), "files": len(rows), "bytes": manifest["total_bytes_excluding_manifest"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
