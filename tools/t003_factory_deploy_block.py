#!/usr/bin/env python3
"""Binary-search first block with factory runtime code using read-only eth_getCode."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from t003_pair_inventory import FACTORY, _endpoint
from t003_pooltogether_census import CensusError, RpcClient


def first_code_block(out_dir: Path) -> dict:
    url, alias = _endpoint("base")
    client = RpcClient(url, rps=0.5, call_budget=5000,
                       usage_path=out_dir / "rpc_usage_state.json", provider_alias=alias)
    try:
        chain_id = int(client.call("eth_chainId", []), 16)
        if chain_id != 8453:
            raise CensusError("Endpoint chain id mismatch")
        head = int(client.call("eth_blockNumber", []), 16)

        def has_code(block: int) -> bool:
            code = client.call("eth_getCode", [FACTORY, hex(block)])
            if not isinstance(code, str) or not code.startswith("0x"):
                raise CensusError("Malformed eth_getCode result")
            return len(code) > 2

        if has_code(0):
            raise CensusError("Factory already has code at genesis; lower bound is ambiguous")
        if not has_code(head):
            raise CensusError("Factory code absent at head")
        lo, hi = 0, head
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if has_code(mid):
                hi = mid
            else:
                lo = mid
        result = {"provider_alias": alias, "chain_id": chain_id, "factory": FACTORY,
                  "first_code_block": hi, "previous_block_without_code": lo,
                  "head_block": head, "runtime_code_bytes_at_head": (len(client.call(
                      "eth_getCode", [FACTORY, hex(head)]) ) - 2) // 2,
                  "rpc_calls": client.calls, "calls_total": client.calls_total,
                  "scope_note": "First code block for the currently documented factory only; older factory versions remain unverified."}
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "base_factory_first_code_block.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result
    finally:
        del client


if __name__ == "__main__":
    try:
        print(json.dumps(first_code_block(Path(sys.argv[1])), ensure_ascii=False))
    except CensusError as exc:
        print("factory_block_error=" + str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("factory_block_error_type=" + type(exc).__name__)
        raise SystemExit(2)
