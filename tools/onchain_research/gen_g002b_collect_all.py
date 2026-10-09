#!/usr/bin/env python3
"""Checkpointed full-window ERC20 Transfer-topic scan without an address filter."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.onchain_research.gen_g002b_collect import (
    CheckpointScan, MAX_BASE_SPAN, MAX_DRPC_WORKERS, MIN_SPLIT_SPAN, RunLock,
    ScanIncompleteError,
)

SCOPE_KIND = "all_erc20_transfer_topic_logs"
ALL_SCOPE_BASE_SPAN = 500
MAX_ALL_SCOPE_BASE_SPAN = MAX_BASE_SPAN


def verify_frozen_inputs(run_dir: Path, source_window: Dict[str, Any]) -> Dict[str, Any]:
    saved_window = json.loads((run_dir / "window.json").read_text())
    if saved_window != source_window:
        raise RuntimeError("resume source window differs from frozen all-transfer window")
    scope = json.loads((run_dir / "tokens.json").read_text())
    if scope.get("scope_kind") != SCOPE_KIND or scope.get("addresses") != []:
        raise RuntimeError("resume all-transfer scope differs from frozen scope mode")
    return saved_window


def freeze_new_run(run_dir: Path, source_window_path: Path) -> Dict[str, Any]:
    if run_dir.exists():
        raise RuntimeError("all-transfer run directory already exists; resume only with matching frozen inputs")
    run_dir.mkdir(parents=True, exist_ok=False)
    source_bytes = source_window_path.read_bytes()
    window = json.loads(source_bytes)
    (run_dir / "window.json").write_bytes(source_bytes)
    (run_dir / "tokens.json").write_text(json.dumps({
        "scope_kind": SCOPE_KIND,
        "addresses": [],
        "query_semantics": "all logs matching the standard ERC20 Transfer topic; eth_getLogs address filter omitted",
    }, indent=2) + "\n")
    return window


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--source-window-file", required=True,
                        help="Existing frozen window.json copied from the stopped 8-token scan")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--base-span", type=int, default=ALL_SCOPE_BASE_SPAN,
                        help=f"Initial block chunk size, 64..{MAX_ALL_SCOPE_BASE_SPAN} (default: {ALL_SCOPE_BASE_SPAN}); RPC guard splits remain active")
    parser.add_argument("--include-drpc", action="store_true",
                        help="Enable a third worker using shared-pacer dRPC requests capped to 100-block leaves")
    parser.add_argument("--drpc-workers", type=int, default=1,
                        help=f"dRPC worker threads when enabled (1..{MAX_DRPC_WORKERS}; default: 1)")
    args = parser.parse_args()
    if not MIN_SPLIT_SPAN <= args.base_span <= MAX_ALL_SCOPE_BASE_SPAN:
        parser.error(f"--base-span must be between 64 and {MAX_ALL_SCOPE_BASE_SPAN}")
    if not 1 <= args.drpc_workers <= MAX_DRPC_WORKERS:
        parser.error(f"--drpc-workers must be between 1 and {MAX_DRPC_WORKERS}")
    if not args.include_drpc and args.drpc_workers != 1:
        parser.error("--drpc-workers greater than one requires --include-drpc")
    run_dir, source_window_path = Path(args.run_dir), Path(args.source_window_file)
    source_window = json.loads(source_window_path.read_text())
    if args.resume:
        window = verify_frozen_inputs(run_dir, source_window)
    else:
        window = freeze_new_run(run_dir, source_window_path)
    with RunLock(run_dir):
        print(json.dumps({"resume": args.resume, "scope_kind": SCOPE_KIND,
                          "address_filter": None, "window": window}, sort_keys=True), flush=True)
        scan = CheckpointScan(run_dir, window, None, resume=args.resume,
                              base_span=args.base_span, include_drpc=args.include_drpc,
                              drpc_workers=args.drpc_workers, require_full_coverage=True)
        try:
            summary = scan.run()
        except ScanIncompleteError as exc:
            summary = exc.summary
        summary.update({"scope_kind": SCOPE_KIND, "address_filter": None,
                        "base_span": args.base_span,
                        "drpc_enabled": args.include_drpc,
                        "drpc_leaf_span": 100 if args.include_drpc else None,
                        "drpc_workers": args.drpc_workers if args.include_drpc else 0,
                        "token_semantics": "standard ERC20 Transfer-topic log candidates; not profit or complete cross-asset value"})
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps({"FINAL": summary}, sort_keys=True), flush=True)
        if not summary.get("ready_for_analysis"):
            raise SystemExit(2)


if __name__ == "__main__":
    main()
