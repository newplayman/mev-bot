#!/usr/bin/env python3
"""Reparse raw getLogs responses with the current strict Initialize ABI parser."""
import argparse
import json
from pathlib import Path

from lh1_v4_initialize import MANAGER, parse_initialize


def rebuild(ledger_path, pool_ids, output_path):
    expected = {p.lower() for p in pool_ids}
    found, ranges, malformed, log_count = {}, 0, 0, 0
    for line in Path(ledger_path).read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if row.get("kind") != "getLogs":
            continue
        ranges += 1
        try:
            envelope = json.loads(row["response"])
            logs = envelope["result"]
            if not isinstance(logs, list):
                raise ValueError("result not array")
        except (KeyError, TypeError, ValueError):
            malformed += 1
            continue
        log_count += len(logs)
        for log in logs:
            try:
                parsed = parse_initialize(log, expected)
            except (TypeError, ValueError, AttributeError):
                continue
            if parsed["emitter"] != MANAGER:
                continue
            parsed["source_request_sha256"] = row.get("request_sha256")
            parsed["source_response_sha256"] = row.get("response_sha256")
            old = found.get(parsed["pool_id"])
            if old is not None and old != parsed:
                raise ValueError("conflicting Initialize source for pool ID")
            found[parsed["pool_id"]] = parsed
    Path(output_path).write_text("".join(json.dumps(found[k], sort_keys=True, separators=(",", ":")) + "\n"
                                                  for k in sorted(found)))
    return {"getlogs_ranges": ranges, "rpc_logs": log_count, "malformed_rows": malformed,
            "pool_bindings": len(found), "bound_pool_ids": sorted(found)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--pool-id", action="append", required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(rebuild(a.ledger, a.pool_id, a.output), sort_keys=True))


if __name__ == "__main__":
    main()
