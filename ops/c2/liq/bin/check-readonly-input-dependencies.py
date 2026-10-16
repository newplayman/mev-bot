#!/usr/bin/env python3
"""Read-only assembly check for every declared cross-sender source file."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def check_cross_sources(cross_path: Path) -> dict:
    parent = cross_path.resolve(strict=True).parent
    doc = json.loads(cross_path.read_text())
    entries = doc.get("source_files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("CROSS_SOURCE_FILES_MISSING")
    checked = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("CROSS_SOURCE_ENTRY_INVALID")
        name, expected = entry.get("path"), entry.get("sha256")
        if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("CROSS_SOURCE_PATH_INVALID")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("CROSS_SOURCE_SHA_INVALID")
        source = parent / name
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(parent):
            raise ValueError("CROSS_SOURCE_MISSING_OR_UNSAFE:" + name)
        actual = hashlib.sha256(source.read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError("CROSS_SOURCE_SHA_MISMATCH:" + name)
        checked.append({"path": name, "sha256": actual, "size_bytes": source.stat().st_size})
    return {"status": "PASS", "source_count": len(checked), "sources": checked}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cross_sender_ledger", type=Path)
    args = parser.parse_args()
    try:
        result = check_cross_sources(args.cross_sender_ledger)
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
