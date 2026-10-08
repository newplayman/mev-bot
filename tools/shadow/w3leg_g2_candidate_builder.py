#!/usr/bin/env python3
"""Offline builder for a pinned, unsigned G2 exact-ring eth_call request."""
import argparse
import hashlib
import json
import re
from pathlib import Path

D = Path(__file__).resolve().parent
HELPER = "0x0000000000000000000000000000000000004663"
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
WETH_SLOT51_KEY = "0x49b8509a260f0928e384fcf182b881525dafbf8a09d547eaea145b050f5d29e7"
RUN_SELECTOR = "0x0a3395f5"
POOL_RUNTIME_SHA256 = "8b5db55fa9ab3b9527508d4abe0b39eb588bf310270c8e04b3f38214e8ba63b4"
ROUTES = {
    "forward": {
        "pools": ["0x8803c117ccae7b5146297876c2a25df135141c4d", "0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d", "0xd95e8e2cd04c207625c6f23c974d365a5f3a91d3"],
        "tokens": [WETH, "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31", WETH],
        "reverse": False,
    },
    "reverse": {
        "pools": ["0xd95e8e2cd04c207625c6f23c974d365a5f3a91d3", "0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d", "0x8803c117ccae7b5146297876c2a25df135141c4d"],
        "tokens": [WETH, "0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31", "0x5fc5360d0400a0fd4f2af552add042d716f1d168", WETH],
        "reverse": True,
    },
}


def _valid_hex(value: str, byte_len: int) -> bool:
    return isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{" + str(byte_len * 2) + r"}", value) is not None


def build_request(candidate: dict) -> dict:
    if candidate.get("schema") != "g2-exact-ring-candidate/1":
        raise ValueError("unsupported candidate schema")
    if not isinstance(candidate.get("candidate_id"), str) or not candidate["candidate_id"].strip():
        raise ValueError("candidate_id is required")
    if candidate.get("chain_id") != "0x1237":
        raise ValueError("chain_id mismatch")
    caller = candidate.get("caller")
    if not _valid_hex(caller, 20):
        raise ValueError("caller must be a 20-byte address")
    amount_source = candidate.get("amount_source")
    if not isinstance(amount_source, str) or not amount_source.strip():
        raise ValueError("amount_source is required to bind the candidate amount")
    head = candidate.get("head") or {}
    if not isinstance(head.get("number"), str) or re.fullmatch(r"0x[0-9a-fA-F]{1,64}", head["number"]) is None or int(head["number"], 16) <= 0:
        raise ValueError("head.number must be a positive hex block tag")
    if not _valid_hex(head.get("hash"), 32):
        raise ValueError("head.hash must be 32-byte hex")
    route_id = candidate.get("route_id")
    if route_id not in ROUTES:
        raise ValueError("route_id must name a measured direction")
    route = ROUTES[route_id]
    if [x.lower() for x in candidate.get("pool_path", [])] != route["pools"]:
        raise ValueError("candidate pool_path differs from the measured route")
    if [x.lower() for x in candidate.get("token_path", [])] != route["tokens"]:
        raise ValueError("candidate token_path differs from the measured route")
    amount_text = candidate.get("amount_in_weth")
    if not isinstance(amount_text, str) or re.fullmatch(r"[0-9]+", amount_text) is None:
        raise ValueError("amount_in_weth must be an integer base-unit string")
    amount = int(amount_text)
    if amount <= 0 or amount >= 1 << 256:
        raise ValueError("amount_in_weth outside uint256 positive domain")
    runtime_hex = globals().get("G2_RUNTIME_HEX")
    if not runtime_hex:
        runtime_hex = (D.parent.parent / "config" / "ExactRingSim.runtime.hex").read_text().strip()
    runtime = bytes.fromhex(runtime_hex)
    runtime_hash = hashlib.sha256(runtime).hexdigest()
    candidate_digest = hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    calldata = RUN_SELECTOR + format(amount, "064x") + format(int(route["reverse"]), "064x")
    return {
        "schema": "g2-exact-ring-call-plan/1",
        "candidate_id": candidate["candidate_id"],
        "mode": "unsigned_eth_call_only",
        "formal_candidate_qualified": False,
        "rpc_methods": [
            {"method": "eth_getBlockByNumber", "params": [head["number"], False], "must_match_hash": head["hash"]},
            *[{"method": "eth_getCode", "params": [pool, head["number"]], "must_match_sha256": POOL_RUNTIME_SHA256} for pool in route["pools"]],
            {"method": "eth_call", "params": [
                {"from": caller.lower(), "to": HELPER, "data": calldata, "gas": "0x989680"},
                head["number"],
                {HELPER: {"code": "0x" + runtime_hex}, WETH: {"stateDiff": {WETH_SLOT51_KEY: "0x" + format(amount, "064x")}}},
            ]},
            {"method": "eth_getBlockByNumber", "params": [head["number"], False], "must_match_hash": head["hash"]},
        ],
        "candidate": {"chain_id": candidate["chain_id"], "caller": caller.lower(), "head": head, "amount_in_weth": str(amount),
                      "amount_source": amount_source, "candidate_plan_sha256": candidate_digest,
                      "route_id": route_id, "pool_path": route["pools"], "token_path": route["tokens"]},
        "runtime": {"helper_sha256": runtime_hash, "pool_runtime_sha256_expected": POOL_RUNTIME_SHA256},
        "constraints": ["verify both returned block hashes before accepting the eth_call result",
                        "verify all three pool code hashes at the same pinned block",
                        "only helper code and starting WETH balance are overridden",
                        "output is diagnostic simulation; overridden starting balance is not real funds or realized P&L"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    result = build_request(json.loads(args.input.read_text()))
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
