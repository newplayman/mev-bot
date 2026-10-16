#!/usr/bin/env python3
"""Create the task ROOT manifest using exclusive output creation."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKTREE = ROOT.parent
REPO = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], check=True, capture_output=True, text=True).stdout.strip())


def file_row(path: Path, label: str) -> dict[str, object]:
    raw = path.read_bytes()
    return {"label": label, "path": str(path), "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def main() -> int:
    target = ROOT / "MANIFEST.json"
    rows = []
    for current, dirs, files in os.walk(ROOT, followlinks=False):
        dirs.sort()
        files.sort()
        for name in dirs:
            path = Path(current) / name
            if path.is_symlink():
                raise RuntimeError("symlink in evidence ROOT: " + str(path.relative_to(ROOT)))
        for name in files:
            path = Path(current) / name
            if path == target:
                continue
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("non-regular artifact: " + str(path.relative_to(ROOT)))
            raw = path.read_bytes()
            rows.append({
                "path": path.relative_to(ROOT).as_posix(),
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
    dispatch_path = Path("/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/evidence-v3-luna-20261016T055950Z/T377/dispatch.json")
    dispatch = json.loads(dispatch_path.read_bytes())
    t377_spec = Path(dispatch["spec"])
    old_spec = REPO / "ops/c2/liq/specs/T373-DIRECTED-R2-20261016T054054Z.md"
    t376_check = REPO / "ops/c2/liq/t376-tax-posthoc-r2-intake-20261016T055732Z/TAX-ROOT-CHECK.json"
    task_report = WORKTREE / "ops/t2/cliq/REPORT-T377.md"
    external = [
        file_row(dispatch_path, "dispatch_identity"),
        file_row(t377_spec, "task_spec"),
        file_row(old_spec, "prior_task_spec"),
        file_row(task_report, "required_task_report"),
    ]
    missing = [{"label": "requested_T376_root_check", "path": str(t376_check), "present": False}]
    manifest = {
        "task": "T377",
        "root": str(ROOT),
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "files_excluding_manifest": len(rows),
        "total_bytes_excluding_manifest": sum(row["size_bytes"] for row in rows),
        "files": rows,
        "external_inputs_and_reports": external,
        "missing_requested_inputs": missing,
        "manifest_self_hash_excluded": True,
        "manifest_generation_log": {
            "path": str(WORKTREE / "ops/t2/cliq/T377-MANIFEST-CMD.jsonl"),
            "excluded_reason": "the recorder appends its real subprocess result after this manifest is created",
        },
    }
    with target.open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"manifest": str(target), "files": len(rows), "bytes": manifest["total_bytes_excluding_manifest"], "external_refs": len(external), "missing_refs": len(missing)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
