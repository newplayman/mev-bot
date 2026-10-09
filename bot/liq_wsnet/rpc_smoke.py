"""One-request, read-only RPC connectivity smoke; never run automatically."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .rpc import ReadOnlyRpc


def main() -> int:
    parser = argparse.ArgumentParser(description="single eth_getBlockByNumber read-only smoke")
    parser.add_argument("--rpc-url-env", default="LIQ_READ_RPC_URL")
    parser.add_argument("--rpc-gate-path", type=Path, required=True)
    parser.add_argument("--rpc-rps", type=float, default=0.3)
    args = parser.parse_args()
    if not 0 < args.rpc_rps <= 0.3:
        parser.error("RPC budget must be within the parent-approved 0.3 requests/second")
    rpc = ReadOnlyRpc(args.rpc_url_env, args.rpc_rps, args.rpc_gate_path)
    snapshot = rpc.snapshot()
    print(json.dumps({key: snapshot[key] for key in
                      ("block_number", "block_hash", "block_timestamp")}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
