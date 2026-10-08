#!/usr/bin/env python3
"""Enumerate the current PoolTogether Base factory inventory using official ABI."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from t003_pooltogether_census import CensusError, RpcClient

FACTORY = "0x8557a9a33b573dc4403708c5a8746a52648374ea"
ENV_KEYS = {"base": "RPC_BASE_ALCHEMY_HTTP"}
PUBLIC = {"base": "https://mainnet.base.org"}


def _endpoint(chain: str) -> tuple[str, str]:
    key = ENV_KEYS[chain]
    direct = os.environ.get(key, "").strip()
    if direct:
        return direct, "env:" + key
    env_path = Path.home() / ".config/mev-research/base_rpc.env"
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("export "):
                s = s[7:].strip()
            name, sep, value = s.partition("=")
            if sep and name.strip() == key:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                if value:
                    return value, "env-file:" + key
    except OSError:
        pass
    return PUBLIC[chain], "base_public"


def selector(client: RpcClient, signature: str) -> str:
    digest = client.call("web3_sha3", ["0x" + signature.encode().hex()])
    return digest[:10]


def call_uint(client: RpcClient, data: str, block: str = "latest") -> int:
    result = client.call("eth_call", [{"to": FACTORY, "data": data}, block])
    return int(result, 16)


def enumerate_pairs(*, out_dir: Path, max_calls: int = 5000) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    url, alias = _endpoint("base")
    client = RpcClient(url, rps=0.5, call_budget=max_calls,
                       usage_path=out_dir / "rpc_usage_state.json", provider_alias=alias)
    try:
        chain_id = int(client.call("eth_chainId", []), 16)
        if chain_id != 8453:
            raise CensusError("Endpoint chain id mismatch")
        head = int(client.call("eth_blockNumber", []), 16)
        total_sel = selector(client, "totalPairs()")
        pair_sel = selector(client, "allPairs(uint256)")
        count = call_uint(client, total_sel)
        stream = out_dir / "base_current_factory_pairs.jsonl"
        checkpoint = out_dir / "base_current_factory_pairs.checkpoint.json"
        known: dict[int, dict] = {}
        if stream.exists():
            for line in stream.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                known[int(row["index"])] = row
        for idx in range(count):
            if idx in known:
                continue
            address_word = client.call("eth_call", [{"to": FACTORY,
                "data": pair_sel + format(idx, "064x")}, "latest"])
            address = "0x" + address_word[-40:]
            row = {"chain_id": chain_id, "factory": FACTORY, "index": idx,
                   "pair": address, "observed_at_head": head, "inventory_scope": "current_factory_allPairs"}
            with stream.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            known[idx] = row
            tmp = checkpoint.with_suffix(".tmp")
            tmp.write_text(json.dumps({"chain_id": chain_id, "factory": FACTORY,
                "head_block": head, "total_pairs": count, "next_index": idx + 1,
                "enumerated": len(known), "rpc_calls": client.calls}, indent=2) + "\n")
            os.replace(tmp, checkpoint)
        summary = {"provider_alias": alias, "chain_id": chain_id, "head_block": head,
                   "total_pairs": count, "enumerated": len(known), "rpc_calls": client.calls,
                   "calls_total": client.calls_total,
                   "pair_file": str(stream), "historical_coverage": "not established"}
        (out_dir / "base_current_factory_pairs.summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        return summary
    finally:
        del client


if __name__ == "__main__":
    try:
        summary = enumerate_pairs(out_dir=Path(sys.argv[1]),
                                  max_calls=int(sys.argv[2]) if len(sys.argv) > 2 else 5000)
        print(json.dumps(summary, ensure_ascii=False))
    except CensusError as exc:
        print("inventory_error=" + str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("inventory_error_type=" + type(exc).__name__)
        raise SystemExit(2)
