"""Live Shadow CLI for Rh liquidation & arbitrage shadow pipeline.
Defaults strictly to dry-run unless --readonly-live is explicitly given.
Zero signing keys, zero sendRawTransaction methods, zero state override.
Strictly whitelisted endpoints: Ohio internal (http://172.31.20.134:8547) and local (http://127.0.0.1:8545).
"""
from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

# Add current directory to path
sys.path.insert(0, str(Path(__file__).parent))

from shadow_pipeline import (
    RPCBudget,
    ShadowPipelineError,
    ShadowPipelineRunner,
    validate_endpoint,
)
from cache_adapter import (
    extract_executable_registry,
    verify_accepted_cache,
)

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Rh Liquidation Read-Only Shadow Pipeline CLI"
    )
    parser.add_argument(
        "--endpoint",
        type=str,
        default="http://172.31.20.134:8547",
        help="Whitelisted RPC endpoint (default: http://172.31.20.134:8547)",
    )
    parser.add_argument(
        "--readonly-live",
        action="store_true",
        default=False,
        help="Enable live read-only probing (default is dry-run mode)",
    )
    parser.add_argument(
        "--out",
        type=str,
        required=True,
        help="Exclusive output JSONL destination path",
    )
    parser.add_argument(
        "--registry",
        type=str,
        default=None,
        help="Optional path to pre-generated exec_registry.json",
    )
    parser.add_argument(
        "--cache-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/post-create-prep-20261015T154811Z",
        help="Path to accepted offline cache root",
    )
    parser.add_argument(
        "--max-blocks",
        type=int,
        default=3,
        help="Maximum blocks to process (default: 3)",
    )
    parser.add_argument(
        "--max-rpc",
        type=int,
        default=80,
        help="Maximum total RPC calls allowed (default: 80)",
    )
    return parser.parse_args()

def main() -> int:
    args = parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"=== RH SHADOW PIPELINE CLI ===")
    print(f"Endpoint: {args.endpoint}")
    print(f"Readonly-Live Enabled: {args.readonly_live}")
    print(f"Output JSONL: {out_path}")
    print(f"Max Blocks: {args.max_blocks}, Max RPC: {args.max_rpc}")

    # Validate endpoint
    try:
        validate_endpoint(args.endpoint)
    except Exception as e:
        print(f"CRITICAL: Endpoint validation failed: {e}", file=sys.stderr)
        return 1

    # Load registry
    if args.registry and Path(args.registry).exists():
        print(f"Loading registry from {args.registry}...")
        registry = json.loads(Path(args.registry).read_text())
    else:
        print(f"Verifying cache and extracting registry from {args.cache_dir}...")
        cache_path = Path(args.cache_dir)
        verify_accepted_cache(cache_path)
        registry = extract_executable_registry(cache_path)

    print(f"Registry loaded: {len(registry)} EXECUTABLE items.")

    budget = RPCBudget(max_rpc=args.max_rpc, max_blocks=args.max_blocks)
    runner = ShadowPipelineRunner(
        endpoint=args.endpoint,
        out_jsonl=out_path,
        readonly_live=args.readonly_live,
        budget=budget,
    )

    if not args.readonly_live:
        print("DRY-RUN mode active (no live RPC calls to external nodes).")
        print("Completed successfully in safe dry-run mode.")
        return 0

    print("Executing read-only live checks on Ohio node...")
    try:
        binding = runner.verify_onchain_binding("latest")
        print(f"Onchain binding verified: N={binding['N']}, baseFee={binding['base_fee']}, age={binding['block_age_s']:.1f}s")
    except Exception as e:
        print(f"Onchain binding verification failed: {e}", file=sys.stderr)
        return 2

    # Iterate over registry items
    processed = 0
    would_send_count = 0
    for item in registry:
        try:
            record = runner.simulate_shadow_route(item, binding, evidence_domain="CURRENT_READONLY")
            runner.append_record(record)
            processed += 1
            if record.would_send:
                would_send_count += 1
            print(f"Route {item['tx'][:10]}... status={record.status} gross={record.gross} floor={record.floor} would_send={record.would_send}")
        except Exception as e:
            print(f"Error simulating route {item['tx']}: {e}", file=sys.stderr)

    print(f"Execution complete. Processed {processed} routes. would_send count: {would_send_count}.")
    print(f"RPC budget spent: {budget.rpc_count}/{budget.max_rpc}, total bytes: {budget.total_bytes_received}.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
