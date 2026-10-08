#!/usr/bin/env python3
"""Collect a bounded, read-only latest-swap sample from one verified Base pair."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from t003_pair_inventory import _endpoint
from t003_pooltogether_census import CensusError, RpcClient, enrich_transaction

PAIR = "0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9"
SWAP_TOPIC = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"


def _selector(client: RpcClient, signature: str) -> str:
    return client.call("web3_sha3", ["0x" + signature.encode().hex()])[:10]


def _block(client: RpcClient, number: int) -> dict:
    value = client.call("eth_getBlockByNumber", [hex(number), False])
    if not isinstance(value, dict):
        raise CensusError("Block result missing")
    return value


def _timestamp(client: RpcClient, number: int) -> int:
    return int(_block(client, number)["timestamp"], 16)


def _find_timestamp_block(client: RpcClient, target: int, high: int) -> int:
    low = 0
    # lower_bound: first block whose timestamp is >= target
    while low < high:
        mid = (low + high) // 2
        if _timestamp(client, mid) < target:
            low = mid + 1
        else:
            high = mid
    return low


def decode_pair_swap(log: dict) -> dict:
    topics = log.get("topics", [])
    if len(topics) < 3 or topics[0].lower() != SWAP_TOPIC:
        raise CensusError("Pair swap log has unexpected topics")
    raw = log.get("data", "0x")[2:]
    words = [raw[i:i + 64] for i in range(0, len(raw), 64)]
    if len(words) < 4:
        raise CensusError("Pair swap log data is truncated")
    return {"pair": log["address"], "sender": "0x" + topics[1][-40:],
            "receiver": "0x" + topics[2][-40:], "amount_out_raw": str(int(words[0], 16)),
            "amount_in_max_raw": str(int(words[1], 16)), "amount_in_raw": str(int(words[2], 16)),
            "flash_swap_data": "0x" + raw[128:]}


def collect(out_dir: Path) -> dict:
    url, alias = _endpoint("base")
    client = RpcClient(url, rps=0.5, call_budget=5000,
                       usage_path=out_dir / "rpc_usage_state.json", provider_alias=alias)
    try:
        if int(client.call("eth_chainId", []), 16) != 8453:
            raise CensusError("Endpoint chain id mismatch")
        head = int(client.call("eth_blockNumber", []), 16)
        selector = _selector(client, "lastAuctionAt()")
        auction_at = int(client.call("eth_call", [{"to": PAIR, "data": selector}, "latest"]), 16)
        token_in = "0x" + client.call("eth_call", [{"to": PAIR, "data": _selector(client, "tokenIn()")}, "latest"])[-40:]
        token_out = "0x" + client.call("eth_call", [{"to": PAIR, "data": _selector(client, "tokenOut()")}, "latest"])[-40:]
        target_block = _find_timestamp_block(client, auction_at, head)
        lo, hi = max(0, target_block - 5), min(head, target_block + 4)
        if hi - lo + 1 > 10:
            hi = lo + 9
        logs = client.call("eth_getLogs", [{"fromBlock": hex(lo), "toBlock": hex(hi),
                                             "address": PAIR, "topics": [SWAP_TOPIC]}])
        if not isinstance(logs, list):
            raise CensusError("eth_getLogs returned a non-list result")
        decoded = []
        for log in logs:
            row = decode_pair_swap(log)
            row.update(enrich_transaction(client, log))
            row["block_timestamp_utc"] = datetime.fromtimestamp(row["timestamp"], timezone.utc).isoformat()
            decimals_selector = _selector(client, "decimals()")
            decimals_in = int(client.call("eth_call", [{"to": token_in, "data": decimals_selector},
                                                         log["blockNumber"]]), 16)
            decimals_out = int(client.call("eth_call", [{"to": token_out, "data": decimals_selector},
                                                          log["blockNumber"]]), 16)
            row.update({"token_in": token_in, "token_in_decimals": decimals_in,
                        "amount_in": int(row["amount_in_raw"]) / (10 ** decimals_in),
                        "token_out": token_out, "token_out_decimals": decimals_out,
                        "amount_out": int(row["amount_out_raw"]) / (10 ** decimals_out),
                        "raw_log": log})
            historical_at = int(client.call("eth_call", [{"to": PAIR, "data": selector},
                                                          hex(max(0, int(log["blockNumber"], 16) - 1))]), 16)
            row["last_auction_at_before_swap"] = historical_at
            row["auction_age_seconds"] = row["timestamp"] - historical_at
            row["gross_profit_usd"] = None
            row["net_profit_usd"] = None
            row["pricing_status"] = "unpriced"
            row["unknown_reason"] = "No verified same-block DEX conversion and USD native-gas price joined."
            decoded.append(row)
        result = {"provider_alias": alias, "chain_id": 8453, "head_block": head,
            "pair": PAIR, "last_auction_at_current": auction_at,
            "token_in": token_in, "token_out": token_out,
                  "searched_block_window": [lo, hi], "window_size": hi - lo + 1,
                  "pair_swap_logs": len(logs), "rpc_calls": client.calls,
                  "calls_total": client.calls_total,
                  "sample_scope": "single pair around lastAuctionAt timestamp",
                  "historical_coverage": "not complete",
                  "records": decoded}
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "base_pair_swap_sample.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result
    finally:
        del client


if __name__ == "__main__":
    try:
        print(json.dumps(collect(Path(sys.argv[1])), ensure_ascii=False))
    except CensusError as exc:
        print("sample_error=" + str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("sample_error_type=" + type(exc).__name__)
        raise SystemExit(2)
