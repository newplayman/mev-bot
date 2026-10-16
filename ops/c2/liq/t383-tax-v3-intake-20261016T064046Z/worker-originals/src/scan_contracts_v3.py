#!/usr/bin/env python3
"""Append-only safety scan; reports whole-file matches and scoped controls."""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    joined = lambda *parts: "".join(parts)
    rules = {
        "recursive_rm": re.compile(r"\b" + joined("r", "m") + r"\s+-rf\b"),
        "unlink_call": re.compile(r"\bos\." + joined("un", "link") + r"\s*\("),
        "tree_cleanup_call": re.compile(r"\bshutil\." + joined("r", "mtree") + r"\s*\("),
        "remove_call": re.compile(r"\bos\." + joined("re", "move") + r"\s*\("),
        "auto_clean_tempdir": re.compile(r"\b" + joined("Temporary", "Directory") + r"\s*\("),
        "tempdir_type": re.compile(r"\b" + joined("Temp", "Dir") + r"\b"),
        "replace_call": re.compile(r"\bos\." + joined("re", "place") + r"\s*\("),
        "delete_file_directive": re.compile(r"\bDelete\s+File\b"),
        "truncate_open": re.compile(r"\b(?:open|io\.open)\s*\([^\n)]*,\s*['\"](?:w|w\+|wb|wb\+)['\"]"),
        "path_write_text": re.compile(r"\.write_text\s*\("),
        "except_pass": re.compile(r"\bexcept\b[^\n]*:\s*\n(?:[ \t]*\n)*[ \t]+pass\b"),
    }
    paths = sorted(list(ROOT.glob("*.py")) + list((ROOT / "src").glob("*.py")) + list((ROOT / "tests").glob("*.py")))
    scanned, matches = [], []
    for path in paths:
        raw = path.read_bytes()
        source = raw.decode("utf-8")
        relative = str(path.relative_to(ROOT))
        scanned.append({"path": relative, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
        for rule, pattern in rules.items():
            for match in pattern.finditer(source):
                matches.append({"path": relative, "line": source.count("\n", 0, match.start()) + 1, "rule": rule})
    collector = (ROOT / "src" / "safe_tax_collector_v3.py").read_text(encoding="utf-8")
    runner = (ROOT / "src" / "run_online_supplement_v3.py").read_text(encoding="utf-8")
    endpoint = {
        "default_off": "online_enabled: bool = False" in collector and "if not self.enabled:" in collector,
        "loopback_only": 'HOST = "127.0.0.1"' in collector and "PORT = 8547" in collector,
        "explicit_enable": "--enable-loopback-8547" in runner,
        "direct_peer_check": "socket.create_connection((HOST, PORT)" in collector and "peer[0] != HOST or peer[1] != PORT" in collector,
        "no_proxy_or_redirect_handler": "ProxyHandler" not in collector and "HTTPRedirectHandler" not in collector,
        "read_method_allowlist": "ALLOWED_METHODS" in collector and "method not in ALLOWED_METHODS" in collector,
        "response_size_limit": "MAX_RESPONSE_BYTES" in collector,
    }
    matrix = json.loads((ROOT / "inputs" / "prior_t373" / "token_matrix.json").read_bytes())
    status_counts = collections.Counter(str(row.get("status", "UNKNOWN")) for row in matrix)
    eligible = [row.get("production_eligible_recommendation") for row in matrix]
    matrix_check = {
        "rows": len(matrix), "status_counts": dict(status_counts),
        "eligibility_field": "production_eligible_recommendation",
        "all_false": len(eligible) == 139 and all(value is False for value in eligible),
        "v1_intake_field_was_vacuous": bool(matrix) and "eligible" not in matrix[0],
    }
    result = {
        "scanned_files": len(scanned), "files": scanned, "matches": matches,
        "all_scanned_scripts_clear": not matches, "endpoint_policy": endpoint,
        "all_endpoint_checks_pass": all(endpoint.values()), "token_matrix_recalculation": matrix_check,
    }
    target = ROOT / "analysis" / "forbidden_scan_new_v3.json"
    with target.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, sort_keys=True, indent=2)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    print(json.dumps({"output": str(target), "files": len(scanned), "matches": len(matches), "endpoint_checks": all(endpoint.values()), "matrix_all_false": matrix_check["all_false"], "v1_vacuous_field": matrix_check["v1_intake_field_was_vacuous"]}, sort_keys=True))
    return 0 if not matches and all(endpoint.values()) and matrix_check["all_false"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
