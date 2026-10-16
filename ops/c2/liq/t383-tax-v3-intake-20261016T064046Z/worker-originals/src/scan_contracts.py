#!/usr/bin/env python3
"""Scan task code for prohibited filesystem actions and record the matrix correction."""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    patterns = {
        "recursive_rm": re.compile(r"\b" + "rm" + r"\s+-rf\b"),
        "unlink_call": re.compile(r"\bos\." + "unlink" + r"\s*\("),
        "tree_cleanup_call": re.compile(r"\b" + "shutil" + r"\." + "rmtree" + r"\s*\("),
        "remove_call": re.compile(r"\bos\." + "remove" + r"\s*\("),
        "auto_clean_tempdir": re.compile(r"\b" + "Temporary" + "Directory" + r"\s*\("),
        "tempdir_type": re.compile(r"\b" + "Temp" + "Dir" + r"\b"),
        "replace_call": re.compile(r"\bos\." + "replace" + r"\s*\("),
        "delete_file_directive": re.compile(r"\b" + "Delete" + r"\s+" + "File\b"),
        "overwrite_open": re.compile(r"\bopen\s*\([^\n)]*,\s*['\"]w['\"]"),
        "except_pass": re.compile(r"\bexcept\b[^\n]*:\s*\n\s*pass\b"),
    }
    source_paths = sorted(list(ROOT.glob("*.py")) + list((ROOT / "src").glob("*.py")) + list((ROOT / "tests").glob("*.py")))
    files = []
    matches = []
    for path in source_paths:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        files.append({"path": str(path.relative_to(ROOT)), "sha256": digest(raw), "size_bytes": len(raw)})
        for line_number, line in enumerate(text.splitlines(), 1):
            for name, pattern in patterns.items():
                if pattern.search(line):
                    matches.append({"path": str(path.relative_to(ROOT)), "line": line_number, "rule": name})
    collector = (ROOT / "src" / "safe_tax_collector_v3.py").read_text()
    online_runner = (ROOT / "src" / "run_online_supplement_v3.py").read_text()
    endpoint_policy = {
        "default_online_disabled": "online_enabled: bool = False" in collector and "if not self.enabled:" in collector,
        "single_loopback_endpoint": "HOST = \"127.0.0.1\"" in collector and "PORT = 8547" in collector,
        "explicit_enable_flag": "--enable-loopback-8547" in online_runner,
        "direct_socket_whitelist": "socket.create_connection((HOST, PORT)" in collector and "peer[0] != HOST or peer[1] != PORT" in collector,
        "no_proxy_or_redirect_handler": "ProxyHandler" not in collector and "HTTPRedirectHandler" not in collector,
        "http_urls": sorted(set(re.findall(r"https?://[^\s\"']+", collector + "\n" + online_runner))),
    }
    matrix_path = ROOT / "inputs" / "prior_t373" / "token_matrix.json"
    matrix = json.loads(matrix_path.read_bytes())
    statuses = collections.Counter(str(row.get("status", "UNKNOWN")) for row in matrix)
    eligible_values = [row.get("production_eligible_recommendation") for row in matrix]
    matrix_check = {
        "rows": len(matrix), "status_counts": dict(statuses),
        "eligibility_field": "production_eligible_recommendation",
        "all_false": len(eligible_values) == 139 and all(value is False for value in eligible_values),
        "v1_intake_field_was_vacuous": "eligible" not in matrix[0],
    }
    result = {
        "scanned_files": len(files), "files": files, "matches": matches,
        "all_scanned_scripts_clear": not matches, "endpoint_policy": endpoint_policy,
        "token_matrix_recalculation": matrix_check,
    }
    target = ROOT / "analysis" / "forbidden_scan_new.json"
    with target.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"output": str(target), "files": len(files), "matches": len(matches), "matrix_all_false": matrix_check["all_false"], "v1_vacuous_field": matrix_check["v1_intake_field_was_vacuous"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
