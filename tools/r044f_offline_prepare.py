#!/usr/bin/env python3
"""Offline R044F input and semantic-order auditor; never starts an engine."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

REQUIRED = [
    "formal/decisions.jsonl", "formal/tri_decisions.jsonl",
    "formal/run_config.json", "formal/metrics.json",
    "formal/bridge.range_ledger.jsonl", "formal/rpc.responses.jsonl.gz",
    "pack/inputs/watchlist.json", "pack/inputs/tax_cache.json",
    "pack/inputs/INPUTS_MANIFEST.json",
]
SEMANTIC = ("block", "pools", "path", "state_complete", "reason", "signal", "order", "amount", "profit", "gas")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def audit(root):
    root = Path(root)
    pin = json.loads((root / "FROZEN_SHA256.json").read_text())
    rows = []
    for name in REQUIRED:
        p = root / name
        expected = pin.get(name)
        actual = digest(p) if p.is_file() else None
        status = ("MISSING" if actual is None else
                  "OK" if expected is not None and actual == expected else
                  "SUPPLEMENTAL_PRESENT" if expected is None else "HASH_MISMATCH")
        rows.append({"path": name, "required": True, "expected_sha256": expected,
                     "actual_sha256": actual, "status": status})
    for name, expected in sorted(pin.items()):
        if name not in REQUIRED:
            p = root / name
            actual = digest(p) if p.is_file() else None
            rows.append({"path": name, "required": False, "expected_sha256": expected,
                         "actual_sha256": actual, "status": "OK" if actual == expected else "MISSING_OR_HASH_MISMATCH"})
    replay_fields = set()
    response_rows = 0
    rpc = root / "formal/rpc.responses.jsonl.gz"
    if rpc.is_file():
        with gzip.open(rpc, "rt", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                response_rows += 1
                obj = json.loads(line)
                replay_fields.update(obj)
    missing_rpc = sorted({"params", "request_id"} - replay_fields)
    replayable = not missing_rpc
    corpus_files = list(root.rglob("corpus.jsonl")) + list(root.rglob("corpus.jsonl.gz"))
    tape_files = list(root.rglob("tape.jsonl")) + list(root.rglob("tape.jsonl.gz"))
    return {"frozen_root": str(root), "pinned_count": len(pin), "checks": rows,
            "all_hashes_ok": bool(rows) and all(r["status"] in ("OK", "SUPPLEMENTAL_PRESENT") for r in rows),
            "rpc_response_rows": response_rows, "rpc_fields": sorted(replay_fields),
            "replay_missing_fields": missing_rpc, "replayable_from_rpc_tape": replayable,
            "corpus_files": [str(p) for p in corpus_files], "tape_files": [str(p) for p in tape_files],
            "corpus_available": bool(corpus_files), "tape_available": bool(tape_files),
            "replay_verdict": "REPLAY_INPUTS_PRESENT" if replayable else "NOT_REPLAYABLE"}


def compare(left_path, right_path, out_path):
    def load(path):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    left, right = load(left_path), load(right_path)
    diffs = []
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else None
        b = right[i] if i < len(right) else None
        changed = [k for k in sorted(set(a or {}) | set(b or {})) if (a or {}).get(k) != (b or {}).get(k)]
        if a is None or b is None or changed:
            diffs.append({"index": i, "left_present": a is not None, "right_present": b is not None,
                          "semantic_fields": ";".join(changed),
                          "left": json.dumps(a, sort_keys=True, separators=(",", ":")) if a is not None else "",
                          "right": json.dumps(b, sort_keys=True, separators=(",", ":")) if b is not None else ""})
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["index", "left_present", "right_present", "semantic_fields", "left", "right"])
        w.writeheader(); w.writerows(diffs)
    return {"left_records": len(left), "right_records": len(right), "semantic_diff_records": len(diffs),
            "left_missing": max(0, len(right) - len(left)), "right_missing": max(0, len(left) - len(right)),
            "comparison_verdict": "DEGENERATE" if not left and not right else ("MATCH" if not diffs else "DIFFERENT")}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit"); a.add_argument("frozen")
    c = sub.add_parser("compare"); c.add_argument("left"); c.add_argument("right"); c.add_argument("csv")
    n = sub.add_parser("not-replayable"); n.add_argument("audit_json")
    args = ap.parse_args()
    if args.cmd == "audit": result = audit(args.frozen)
    elif args.cmd == "compare": result = compare(args.left, args.right, args.csv)
    else:
        evidence = json.loads(Path(args.audit_json).read_text())
        missing = evidence.get("replay_missing_fields", [])
        missing_inputs = [name for name, present in (("corpus", evidence.get("corpus_available", False)),
                                                      ("tape", evidence.get("tape_available", False))) if not present]
        replay_possible = evidence.get("replayable_from_rpc_tape", False) and not missing_inputs
        result = {"darwin_engine_execution": False, "linux_records_compared": 0,
                  "darwin_records_compared": 0, "semantic_diff_records": 0,
                  "left_missing": 0, "right_missing": 0,
                  "comparison_verdict": "NOT_RUN" if replay_possible else "NOT_REPLAYABLE",
                  "degenerate": not replay_possible,
                  "degenerate_reason": "; ".join(missing + missing_inputs) if not replay_possible else ""}
    print(json.dumps(result, sort_keys=True, indent=2))
    if args.cmd == "audit" and not result["all_hashes_ok"]: raise SystemExit(2)
    if args.cmd == "compare" and result["comparison_verdict"] != "MATCH": raise SystemExit(3)


if __name__ == "__main__": main()
