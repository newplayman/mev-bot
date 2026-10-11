#!/usr/bin/env python3
"""Offline R046 manifest gate assessment; this tool never reads runtime secrets."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def assess(manifest: dict) -> dict:
    source_path = manifest.get("source_path")
    actual_hash = None
    if isinstance(source_path, str) and Path(source_path).is_file():
        actual_hash = hashlib.sha256(Path(source_path).read_bytes()).hexdigest()
    checks = {
        "recording_duration": float(manifest.get("elapsed_seconds", 0)) >= 3600,
        "probe_count": manifest.get("probe_count") == 50,
        "route_allocation": manifest.get("route_counts") == {"official": 25, "blockrazor": 25},
        "random_seed": type(manifest.get("random_seed")) is int,
        "source_hash": isinstance(manifest.get("source_sha256"), str)
        and len(manifest["source_sha256"]) == 64
        and actual_hash == manifest.get("source_sha256"),
    }
    bins = {}
    for name, values in manifest.get("metric_bins", {}).items():
        n = values.get("n", 0)
        denominator = values.get("denominator", 0)
        degenerate = type(n) is not int or n < 5 or abs(float(denominator)) < 1e-12
        bins[name] = {"n": n, "denominator": denominator,
                      "status": "DEGENERATE" if degenerate else "INCLUDED",
                      "included_in_total": not degenerate}
    verdict = "PASS" if all(checks.values()) and all(
        row["status"] != "DEGENERATE" for row in bins.values()) else "BLOCKED"
    return {"checks": checks, "metric_bins": bins, "verdict": verdict}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = assess(json.loads(args.manifest.read_text()))
    rendered = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        print(rendered, end="")
    return 0 if result["verdict"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
