#!/usr/bin/env python3
"""Read V4 tick bitmaps/TickInfo through the verified PoolManager extsload layout."""
import argparse
import fcntl
import hashlib
import json
import math
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from keccak_topic import keccak256
from lh1_head_gate import probe
from lh1_collect_state import slot_base

MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
EXTSLOAD = "0x" + keccak256(b"extsload(bytes32)").hex()[:8]
DECIMALS = "0x313ce567"
SYMBOL = "0x95d89b41"
NAME = "0x06fdde03"
STATE_LIBRARY_SOURCE = "https://github.com/Uniswap/v4-core/blob/main/src/libraries/StateLibrary.sol"


def _word(value):
    return f"{value % (1 << 256):064x}"


def tick_bitmap_slot(pool_id, word_position):
    base = slot_base(pool_id)
    mapping_slot = (base + 5) % (1 << 256)
    return int.from_bytes(keccak256(int(word_position).to_bytes(32, "big", signed=True)
                                    + mapping_slot.to_bytes(32, "big")), "big")


def tick_info_slot(pool_id, tick):
    base = slot_base(pool_id)
    mapping_slot = (base + 4) % (1 << 256)
    return int.from_bytes(keccak256(int(tick).to_bytes(32, "big", signed=True)
                                    + mapping_slot.to_bytes(32, "big")), "big")


def decode_slot0(value):
    if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
        raise ValueError("invalid slot0 bytes32")
    packed = int(value, 16)
    sqrt_price = packed & ((1 << 160) - 1)
    tick_word = (packed >> 160) & ((1 << 24) - 1)
    tick = tick_word - (1 << 24) if tick_word & (1 << 23) else tick_word
    protocol_fee = (packed >> 184) & ((1 << 24) - 1)
    lp_fee = (packed >> 208) & ((1 << 24) - 1)
    return {"sqrt_price_x96": sqrt_price, "tick": tick,
            "protocol_fee_raw": protocol_fee, "lp_fee_raw": lp_fee}


def price_tick_bounds(tick):
    return tick + math.floor(math.log(0.95) / math.log(1.0001)), \
        tick + math.ceil(math.log(1.05) / math.log(1.0001))


def bitmap_words(tick, spacing):
    if not isinstance(spacing, int) or spacing <= 0:
        raise ValueError("tick spacing must be positive")
    lo, hi = price_tick_bounds(tick)
    c_lo, c_hi = lo // spacing, hi // spacing
    return list(range(c_lo // 256, c_hi // 256 + 1)), lo, hi


def initialized_ticks(bitmap_values, spacing, lo, hi):
    result = []
    for word_position, value in bitmap_values.items():
        if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
            raise ValueError("invalid tick bitmap word")
        bits = int(value, 16)
        while bits:
            least = bits & -bits
            bit = least.bit_length() - 1
            tick = (int(word_position) * 256 + bit) * spacing
            if lo <= tick <= hi:
                result.append(tick)
            bits ^= least
    return sorted(set(result))


def decode_tick_info(value):
    if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
        raise ValueError("invalid TickInfo first word")
    word = int(value, 16)
    gross = word & ((1 << 128) - 1)
    net = word >> 128
    if net & (1 << 127):
        net -= 1 << 128
    return {"liquidity_gross": gross, "liquidity_net": net}


def decode_abi_string(value):
    if not isinstance(value, str) or not value.startswith("0x") or len(value) < 130 or len(value) % 2:
        return None
    try:
        raw = bytes.fromhex(value[2:])
        offset = int.from_bytes(raw[:32], "big")
        if offset != 32 or len(raw) < 64:
            return None
        length = int.from_bytes(raw[32:64], "big")
        if length > len(raw) - 64 or length > 128:
            return None
        payload = raw[64:64 + length]
        padded_length = (length + 31) // 32 * 32
        if len(raw) != 64 + padded_length:
            return None
        return payload.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _batch(url, calls):
    reqs = [{"jsonrpc": "2.0", "id": i + 1, "method": m, "params": p}
            for i, (m, p, _) in enumerate(calls)]
    body = json.dumps(reqs, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("batch response is not an array")
    by_id = {x.get("id"): x for x in parsed if isinstance(x, dict)}
    rows = []
    for req_obj, (_, _, label) in zip(reqs, calls):
        response = by_id.get(req_obj["id"])
        rows.append({"label": label, "request": req_obj, "response": response,
                     "result": response.get("result") if response and "error" not in response else None,
                     "id_match": bool(response and response.get("id") == req_obj["id"])})
    return body.decode(), raw.decode(), rows


def _guarded_batch(url, calls, checkpoint, deadline, lease_path, ledger_path):
    while time.time() < deadline:
        with lease_path.open("a+") as lease:
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(60)
                continue
            gate = probe(url, checkpoint=checkpoint)
            if gate.state != "PASS":
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                if time.time() + 60 >= deadline:
                    return None, {"state": "PAUSED", "reason": gate.reason}
                time.sleep(60)
                continue
            try:
                request_body, response_body, rows = _batch(url, calls)
            except Exception as exc:
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                return None, {"state": "RPC_ERROR", "error_type": type(exc).__name__}
            with ledger_path.open("a") as ledger:
                ledger.write(json.dumps({"kind": "batch", "checkpoint": checkpoint,
                                         "gate": gate.__dict__, "request": request_body,
                                         "request_sha256": hashlib.sha256(request_body.encode()).hexdigest(),
                                         "response": response_body,
                                         "response_sha256": hashlib.sha256(response_body.encode()).hexdigest()},
                                        sort_keys=True, separators=(",", ":")) + "\n")
            fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
            if any(not row["id_match"] for row in rows):
                return None, {"state": "BAD_RESPONSE_ID"}
            return rows, {"state": "OK", "gate_age_seconds": gate.age_seconds}
    return None, {"state": "DEADLINE"}


def collect(state_path, initialize_path, out_dir, deadline_utc, url="http://127.0.0.1:8547"):
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path, checkpoint_path = out_dir / "tick-state.jsonl", out_dir / "tick-checkpoint.json"
    ledger_path = out_dir / "tick-rpc-ledger.jsonl"
    init = {r["pool_id"]: r for r in (json.loads(line) for line in initialize_path.read_text().splitlines())}
    states = [json.loads(line) for line in state_path.read_text().splitlines()]
    done = set()
    if checkpoint_path.exists():
        done = set(json.loads(checkpoint_path.read_text()).get("completed", []))
    deadline = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00")).timestamp()
    lease = Path.home() / "mev-research/liq/family-node-shared.lock"
    completed = 0
    for state in states:
        tx = state["tx"]
        for pool in state["pools"]:
            if pool.get("protocol") != "v4":
                continue
            pool_id = pool["pool_id"]
            binding = init.get(pool_id)
            if not binding:
                continue
            if binding["hooks"] != "0x" + "00" * 20:
                continue
            for snap in ("tminus60_approx_b528", "liquidation_preblock"):
                key = tx + "/" + pool_id + "/" + snap
                if key in done:
                    continue
                if time.time() >= deadline:
                    return {"state": "DEADLINE", "completed": len(done)}
                prefix = snap + ":v4_slot0:" + pool_id
                try:
                    slot0 = decode_slot0(state["state_values"][prefix])
                except (KeyError, ValueError, TypeError):
                    continue
                block = state["block"] - 528 if snap == "tminus60_approx_b528" else state["block"] - 1
                words, lo, hi = bitmap_words(slot0["tick"], int(binding["tick_spacing"]))
                base = slot_base(pool_id)
                calls = [("eth_call", [{"to": MANAGER, "data": EXTSLOAD + _word(tick_bitmap_slot(pool_id, word))}, hex(block)],
                          "bitmap:" + str(word)) for word in words]
                if snap == "tminus60_approx_b528":
                    for label, token in (("currency0", binding["currency0"]), ("currency1", binding["currency1"])):
                        if int(token, 16) != 0:
                            calls.append(("eth_call", [{"to": token, "data": DECIMALS}, hex(block)],
                                          "decimals:" + label))
                            calls.append(("eth_call", [{"to": token, "data": SYMBOL}, hex(block)],
                                          "symbol:" + label))
                            calls.append(("eth_call", [{"to": token, "data": NAME}, hex(block)],
                                          "name:" + label))
                            calls.append(("eth_getCode", [token, hex(block)], "code:" + label))
                    calls.append(("eth_getCode", [MANAGER, hex(block)], "code:pool_manager"))
                rows, status = _guarded_batch(url, calls, key + "/bitmap", deadline, lease, ledger_path)
                if rows is None:
                    return {"state": status["state"], "reason": status.get("reason"), "completed": len(done)}
                bitmap_values = {int(row["label"].split(":")[1]): row["result"]
                                 for row in rows if row["label"].startswith("bitmap:")}
                token_metadata = {}
                for label in ("currency0", "currency1"):
                    decimal_result = next((r["result"] for r in rows if r["label"] == "decimals:" + label), None)
                    code_result = next((r["result"] for r in rows if r["label"] == "code:" + label), None)
                    if decimal_result is not None or code_result is not None:
                        decimals = None
                        if isinstance(decimal_result, str) and len(decimal_result) == 66 and decimal_result.startswith("0x"):
                            word = int(decimal_result, 16)
                            if word <= 255:
                                decimals = word
                        symbol = decode_abi_string(next((r["result"] for r in rows if r["label"] == "symbol:" + label), None))
                        token_name = decode_abi_string(next((r["result"] for r in rows if r["label"] == "name:" + label), None))
                        code_hash = None
                        if isinstance(code_result, str) and code_result.startswith("0x") and len(code_result) % 2 == 0:
                            try:
                                code_hash = "0x" + keccak256(bytes.fromhex(code_result[2:])).hex()
                            except ValueError:
                                pass
                        token_metadata[label] = {"address": binding[label], "decimals": decimals,
                                                 "symbol": symbol, "name": token_name,
                                                 "code_hash_keccak256": code_hash,
                                                 "metadata_block": block}
                manager_code = next((r["result"] for r in rows if r["label"] == "code:pool_manager"), None)
                manager_code_hash = None
                if isinstance(manager_code, str) and manager_code.startswith("0x") and len(manager_code) % 2 == 0:
                    try:
                        manager_code_hash = "0x" + keccak256(bytes.fromhex(manager_code[2:])).hex()
                    except ValueError:
                        pass
                try:
                    ticks = initialized_ticks(bitmap_values, int(binding["tick_spacing"]), lo, hi)
                except ValueError:
                    return {"state": "BAD_BITMAP", "completed": len(done)}
                if len(ticks) > 90:
                    record = {"tx": tx, "pool_id": pool_id, "snapshot": snap, "state": "TICK_COUNT_LIMIT",
                              "tick_count": len(ticks), "tick_spacing": binding["tick_spacing"],
                              "tick_bounds": [lo, hi], "initialized_ticks": ticks, "liquidity_net": None}
                else:
                    calls = [("eth_call", [{"to": MANAGER, "data": EXTSLOAD + _word(tick_info_slot(pool_id, tick))}, hex(block)],
                              "tick:" + str(tick)) for tick in ticks]
                    tick_rows = []
                    for offset in range(0, len(calls), 90):
                        part, status = _guarded_batch(url, calls[offset:offset + 90], key + "/ticks/" + str(offset),
                                                      deadline, lease, ledger_path)
                        if part is None:
                            return {"state": status["state"], "reason": status.get("reason"), "completed": len(done)}
                        tick_rows.extend(part)
                    parsed = []
                    for row in tick_rows:
                        if row["result"] is None:
                            return {"state": "MISSING_TICK_INFO", "tx": tx, "pool_id": pool_id,
                                    "snapshot": snap, "tick": row["label"]}
                        parsed.append({"tick": int(row["label"].split(":")[1]), **decode_tick_info(row["result"])})
                    record = {"tx": tx, "pool_id": pool_id, "snapshot": snap, "state": "COLLECTED",
                              "source_block": state["block"], "snapshot_block": block,
                              "snapshot_block_hash": state["state_values"].get(snap + ":header", {}).get("hash"),
                              "pool_id_init_tx": binding["transaction_hash"], "tick_spacing": binding["tick_spacing"],
                              "hooks": binding["hooks"], "token_metadata": token_metadata,
                              "pool_manager_code_hash_keccak256": manager_code_hash,
                              "slot0": slot0, "tick_bounds": [lo, hi],
                              "bitmap_words": {str(k): v for k, v in bitmap_values.items()},
                              "initialized_ticks": ticks, "tick_liquidity_net": parsed,
                              "state_library_source": STATE_LIBRARY_SOURCE}
                with output_path.open("a") as output:
                    output.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
                done.add(key)
                checkpoint_path.write_text(json.dumps({"completed": sorted(done), "last_key": key,
                                                       "updated_utc_ns": time.time_ns()}, sort_keys=True) + "\n")
                completed += 1
    return {"state": "COMPLETE", "completed": len(done), "new_rows": completed}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--initialize", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--deadline-utc", required=True)
    args = p.parse_args()
    print(json.dumps(collect(args.state, args.initialize, args.out, args.deadline_utc), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
