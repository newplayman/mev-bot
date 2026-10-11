#!/usr/bin/env python3
"""Bounded, source-bound lookup of V4 Initialize events for observed pool IDs."""
import argparse
import fcntl
import hashlib
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from keccak_topic import keccak256
from lh1_head_gate import probe

MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
EVENT_SOURCE = "https://github.com/Uniswap/v4-core/blob/main/src/interfaces/IPoolManager.sol"
TOPIC0 = "0x" + keccak256(b"Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").hex()


def _word_address(word):
    if len(word) != 64 or any(c not in "0123456789abcdefABCDEF" for c in word):
        raise ValueError("malformed ABI word")
    if word[:24] != "0" * 24:
        raise ValueError("noncanonical address padding")
    return "0x" + word[24:].lower()


def _decode_int24(word):
    if word >> 24 == 0:
        if word & (1 << 23):
            raise ValueError("noncanonical int24 sign extension")
        return word
    if word >> 24 == (1 << 232) - 1:
        if not (word & (1 << 23)):
            raise ValueError("noncanonical int24 sign extension")
        return word - (1 << 256)
    raise ValueError("noncanonical int24 sign extension")


def parse_initialize(log, expected_ids):
    if not isinstance(log, dict) or log.get("removed") is not False:
        raise ValueError("invalid or removed log")
    topics = log.get("topics")
    if (not isinstance(topics, list) or len(topics) != 4 or
            any(not isinstance(t, str) for t in topics) or topics[0].lower() != TOPIC0):
        raise ValueError("Initialize topic shape mismatch")
    pool_id = topics[1].lower()
    if pool_id not in expected_ids or any(not t.startswith("0x") or len(t) != 66 or
                                          any(c not in "0123456789abcdefABCDEF" for c in t[2:])
                                          for t in topics):
        raise ValueError("unexpected or malformed indexed identity")
    currency0, currency1 = _word_address(topics[2][2:]), _word_address(topics[3][2:])
    data = log.get("data")
    if not isinstance(data, str) or not data.startswith("0x") or len(data) != 322:
        raise ValueError("Initialize data must contain exactly five words")
    raw = data[2:]
    if any(c not in "0123456789abcdefABCDEF" for c in raw):
        raise ValueError("malformed Initialize hex")
    fee, tick_word = int(raw[:64], 16), int(raw[64:128], 16)
    if fee >= 1 << 24:
        raise ValueError("out-of-range fee")
    tick_spacing = _decode_int24(tick_word)
    if not -(1 << 23) <= tick_spacing < (1 << 23):
        raise ValueError("out-of-range int24")
    hooks = _word_address(raw[128:192])
    sqrt_price_x96 = int(raw[192:256], 16)
    initial_tick_word = int(raw[256:320], 16)
    initial_tick = _decode_int24(initial_tick_word)
    if not -(1 << 23) <= initial_tick < (1 << 23) or sqrt_price_x96 >= 1 << 160:
        raise ValueError("out-of-range initial price or tick")
    try:
        block = int(log["blockNumber"], 16)
        tx_index = int(log["transactionIndex"], 16)
        index = int(log["logIndex"], 16)
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("missing log identity") from exc
    if any(not isinstance(log.get(k), str) or len(log[k]) != 66 or not log[k].startswith("0x")
           for k in ("blockHash", "transactionHash")):
        raise ValueError("missing canonical block/transaction hash")
    if not isinstance(log.get("address"), str) or not log["address"].startswith("0x") or len(log["address"]) != 42:
        raise ValueError("missing emitter identity")
    return {"pool_id": pool_id, "currency0": currency0, "currency1": currency1,
            "fee_raw": fee, "tick_spacing": tick_spacing, "hooks": hooks,
            "initial_sqrt_price_x96": sqrt_price_x96, "initial_tick": initial_tick,
            "block_number": block, "block_hash": log["blockHash"].lower(),
            "transaction_hash": log["transactionHash"].lower(), "transaction_index": tx_index,
            "log_index": index,
            "emitter": log.get("address", "").lower()}


def _rpc(url, method, params, timeout=20):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                      separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    obj = json.loads(raw)
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or obj.get("id") != 1 or "error" in obj:
        raise ValueError("malformed RPC response")
    return raw, obj.get("result")


def scan(pool_ids, start_block, out_dir, deadline_utc, url="http://127.0.0.1:8547", max_ranges=24):
    expected = {p.lower() for p in pool_ids}
    if not expected or any(len(p) != 66 or not p.startswith("0x") for p in expected):
        raise ValueError("pool IDs must be 32-byte hex values")
    out_dir.mkdir(parents=True, exist_ok=True)
    found_path, ledger_path, checkpoint_path = (out_dir / "initialize.jsonl", out_dir / "initialize-ledger.jsonl", out_dir / "initialize-checkpoint.json")
    found = {}
    if found_path.exists():
        for line in found_path.read_text().splitlines():
            row = json.loads(line)
            found[row["pool_id"]] = row
    cp = json.loads(checkpoint_path.read_text()) if checkpoint_path.exists() else {}
    next_to = cp.get("next_to", int(start_block))
    deadline = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00")).timestamp()
    lease_path = Path.home() / "mev-research/liq/family-node-shared.lock"
    scanned = 0
    while len(found) < len(expected) and scanned < max_ranges and next_to >= 0:
        if time.time() >= deadline:
            return {"state": "DEADLINE", "found": len(found), "scanned_ranges": scanned}
        lo, hi = max(0, next_to - 9999), next_to
        with lease_path.open("a+") as lease:
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(60)
                continue
            gate = probe(url, checkpoint=f"v4-initialize-{lo}-{hi}")
            with ledger_path.open("a") as ledger:
                ledger.write(json.dumps({"kind": "gate", **gate.__dict__}, sort_keys=True) + "\n")
            if gate.state != "PASS":
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                if time.time() + 60 >= deadline:
                    return {"state": "PAUSED_AT_DEADLINE", "reason": gate.reason,
                            "found": len(found), "scanned_ranges": scanned}
                time.sleep(60)
                continue
            params = [{"fromBlock": hex(lo), "toBlock": hex(hi), "address": MANAGER,
                       "topics": [TOPIC0, sorted(expected - set(found))]}]
            try:
                raw, logs = _rpc(url, "eth_getLogs", params)
            except Exception as exc:
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                return {"state": "RPC_ERROR", "error_type": type(exc).__name__, "found": len(found)}
            request_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": params},
                                      separators=(",", ":"))
            with ledger_path.open("a") as ledger:
                ledger.write(json.dumps({"kind": "getLogs", "from": lo, "to": hi,
                                         "request": request_body,
                                         "request_sha256": hashlib.sha256(request_body.encode()).hexdigest(),
                                         "response_sha256": hashlib.sha256(raw).hexdigest(),
                                         "response": raw.decode(),
                                         "gate_age_seconds": gate.age_seconds,
                                         "log_count": len(logs) if isinstance(logs, list) else None},
                                        sort_keys=True) + "\n")
            if not isinstance(logs, list):
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                return {"state": "BAD_LOG_RESULT", "found": len(found)}
            for log in logs:
                try:
                    row = parse_initialize(log, expected)
                except (ValueError, AttributeError):
                    continue
                if row["emitter"] != MANAGER:
                    continue
                prior = found.get(row["pool_id"])
                if prior and prior != row:
                    return {"state": "CONFLICTING_INITIALIZE", "pool_id": row["pool_id"], "found": len(found)}
                if not prior:
                    found[row["pool_id"]] = row
                    with found_path.open("a") as dest:
                        dest.write(json.dumps(row, sort_keys=True) + "\n")
            next_to = lo - 1
            checkpoint_path.write_text(json.dumps({"next_to": next_to, "found": sorted(found),
                                                   "scanned_ranges": scanned + 1}, sort_keys=True) + "\n")
            fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
        scanned += 1
    return {"state": "COMPLETE" if len(found) == len(expected) else "RANGE_LIMIT",
            "found": len(found), "expected": len(expected), "scanned_ranges": scanned,
            "next_to": next_to}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pool-id", action="append", required=True)
    p.add_argument("--start-block", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--deadline-utc", required=True)
    p.add_argument("--max-ranges", type=int, default=24)
    args = p.parse_args()
    print(json.dumps(scan(args.pool_id, args.start_block, args.out, args.deadline_utc,
                          max_ranges=args.max_ranges), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
