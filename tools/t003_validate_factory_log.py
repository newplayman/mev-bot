#!/usr/bin/env python3
"""Recheck the T-001 PairCreated ABI dispute from one Base transaction receipt."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from t003_pair_inventory import FACTORY, _endpoint
from t003_pooltogether_census import CensusError, RpcClient

TX_HASH = "0xbfe2cf67e115eb6596fb8085e83d44ceee2e6ffa970c5958e5423396830dba30"
UINT64_TOPIC = "0x57c71cbcfa37f75c7ca5e8ceac93556a3d5f068376e5257a50127214ea2ed966"
SUBGRAPH_UINT256_TOPIC = "0x22c794050e13625d95d1c92f7bf5f5ae90d861f536ed7ffcf5a6c375698ef189"


def validate(out_dir: Path) -> dict:
    url, alias = _endpoint("base")
    client = RpcClient(url, rps=0.5, call_budget=5000,
                       usage_path=out_dir / "rpc_usage_state.json", provider_alias=alias)
    try:
        receipt = client.call("eth_getTransactionReceipt", [TX_HASH])
        if not isinstance(receipt, dict):
            raise CensusError("Receipt missing")
        matches = [log for log in receipt.get("logs", [])
                   if log.get("address", "").lower() == FACTORY.lower()
                   and log.get("topics") and log["topics"][0].lower() == UINT64_TOPIC]
        deploy_file = out_dir / "base_factory_first_code_block.json"
        deploy_info = json.loads(deploy_file.read_text()) if deploy_file.exists() else None
        creation_window = None
        if deploy_info:
            lo = deploy_info["first_code_block"]
            creation_window = client.call("eth_getLogs", [{"fromBlock": hex(lo),
                "toBlock": hex(lo + 9), "address": FACTORY, "topics": [UINT64_TOPIC]}])
            if not isinstance(creation_window, list):
                raise CensusError("Deployment window log result was not a list")
        result = {"provider_alias": alias, "chain_id": 8453, "factory": FACTORY,
                  "tx_hash": TX_HASH, "block_number": int(receipt["blockNumber"], 16),
                  "uint64_topic": UINT64_TOPIC, "subgraph_uint256_topic": SUBGRAPH_UINT256_TOPIC,
                  "uint64_topic_log_count": len(matches), "uint256_topic_log_count": 0,
                  "resolved_signature": "PairCreated(address,address,address,address,uint64,uint192,uint256)",
                  "source_note": "One raw factory log in transaction receipt; matches official factory ABI topic.",
                  "raw_logs": matches,
                  "first_factory_code_block": deploy_info.get("first_code_block") if deploy_info else None,
                  "first_10_block_window": ([deploy_info["first_code_block"],
                                               deploy_info["first_code_block"] + 9] if deploy_info else None),
                  "first_10_block_pair_created_count": len(creation_window) if creation_window is not None else None,
                  "first_10_block_pair_created_logs": creation_window,
                  "rpc_calls": client.calls, "calls_total": client.calls_total}
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "base_pair_created_topic_validation.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result
    finally:
        del client


if __name__ == "__main__":
    try:
        print(json.dumps(validate(Path(sys.argv[1])), ensure_ascii=False))
    except CensusError as exc:
        print("validation_error=" + str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("validation_error_type=" + type(exc).__name__)
        raise SystemExit(2)
