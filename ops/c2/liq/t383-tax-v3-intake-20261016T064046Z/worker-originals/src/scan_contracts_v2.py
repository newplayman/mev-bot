#!/usr/bin/env python3
"""Whole-file static checks for the task's append-only and network contract."""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sha(data: bytes) -> str:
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
        "truncate_open": re.compile(r"\b(?:open|io\.open)\s*\([^\n)]*,\s*['\"](?:w|w\+|wb|wb\+)['\"]"),
        "path_write_text": re.compile(r"\.write_(?:text|bytes)\s*\("),
        "except_pass": re.compile(r"\bexcept\b[^\n]*:\s*\n(?:[ \t]*\n)*[ \t]+pass\b"),
    }
    paths = sorted(list(ROOT.glob("*.py")) + list((ROOT / "src").glob("*.py")) + list((ROOT / "tests").glob("*.py")))
    files = []
    matches = []
    for path in paths:
        raw = path.read_bytes()
        source = raw.decode("utf-8")
        relative = str(path.relative_to(ROOT))
        files.append({"path": relative, "sha256": sha(raw), "size_bytes": len(raw)})
        for rule, pattern in patterns.items():
            for match in pattern.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                matches.append({"path": relative, "line": line, "rule": rule})

    collector = (ROOT / "src" / "safe_tax_collector_v3.py").read_text(encoding="utf-8")
    online_runner = (ROOT / "src" / "run_online_supplement_v3.py").read_text(encoding="utf-8")
    endpoint_policy = {
        "default_online_disabled": "online_enabled: bool = False" in collector and "if not self.enabled:" in collector,
        "single_loopback_endpoint": 'HOST = "127.0.0.1"' in collector and "PORT = 8547" in collector,
        "explicit_enable_flag": "--enable-loopback-8547" in online_runner,
        "direct_socket_whitelist": "socket.create_connection((HOST, PORT)" in collector and "peer[0] != HOST or peer[1] != PORT" in collector,
        "proxy_redirect_handlers_absent": "ProxyHandler" not in collector and "HTTPRedirectHandler" not in collector,
        "method_allowlist_present": "READ_ONLY_METHODS" in collector,
        "response_cap_present": "MAX_RESPONSE_BYTES" in collector,
    }
    matrix = json.loads((ROOT / "inputs" / "prior_t373" / "token_matrix.json").read_bytes())
    statuses = collections.Counter(str(row.get("status", "UNKNOWN")) for row in matrix)
    values = [row.get("production_eligible_recommendation") for row in matrix]
    matrix_check = {
        "rows": len(matrix),
        "status_counts": dict(statuses),
        "eligibility_field": "production_eligible_recommendation",
        "all_false": len(values) == 139 and all(value is False for value in values),
        "v1_intake_field_was_vacuous": bool(matrix) and "eligible" not in matrix[0],
    }
    result = {
        "scanned_files": len(files),
        "files": files,
        "matches": matches,
        "all_scanned_scripts_clear": not matches,
        "endpoint_policy": endpoint_policy,
        "all_endpoint_checks_pass": all(endpoint_policy.values()),
        "token_matrix_recalculation": matrix_check,
    }
    output = ROOT / "analysis" / "forbidden_scan_new_v2.json"
    with output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({"output": str(output), "files": len(files), "matches": len(matches), "endpoint_checks": all(endpoint_policy.values()), "matrix_all_false": matrix_check["all_false"], "v1_vacuous_field": matrix_check["v1_intake_field_was_vacuous"]}, sort_keys=True))
    return 0 if not matches and all(endpoint_policy.values()) and matrix_check["all_false"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
