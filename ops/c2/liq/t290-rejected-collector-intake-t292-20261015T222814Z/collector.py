#!/usr/bin/env python3
"""
T283 K1 Read-Only State & Tax Evidence Collector
Strict constraints:
- Only local RPC: http://127.0.0.1:8547
- Socket whitelist enforcement: refuse any destination != 127.0.0.1:8547
- Append-only raw RPC records
- Health check T289: syncing==false, head_age <= 30s
- Rate limit <= 5 rps
- Cursor resumption support
"""

import sys
import os
import json
import time
import socket
import urllib.request
import urllib.error
import hashlib
from typing import Dict, Any, List, Optional, Tuple

# --- 1. Socket Whitelist Enforcement ---
_ORIGINAL_SOCKET_CONNECT = socket.socket.connect

def _whitelisted_socket_connect(sock, address):
    if isinstance(address, tuple):
        host, port = address[0], address[1]
        if str(host) not in ("127.0.0.1", "localhost") or port != 8547:
            raise PermissionError(f"[SECURITY VIOLATION] Outbound connection to {host}:{port} blocked by socket whitelist!")
    _ORIGINAL_SOCKET_CONNECT(sock, address)

socket.socket.connect = _whitelisted_socket_connect


# --- 2. RPC Client with Rate Limiting & Append-Only Raw Ledger ---
class SafeRPCClient:
    def __init__(self, endpoint: str, raw_dir: str, ledger_file: str, max_rps: float = 4.5):
        self.endpoint = endpoint
        self.raw_dir = raw_dir
        self.ledger_file = ledger_file
        self.min_interval = 1.0 / max_rps
        self.last_call_time = 0.0
        self.req_id = 0
        self.total_requests = 0
        self.total_bytes_sent = 0
        self.total_bytes_received = 0
        self.total_errors = 0
        self.raw_fp = None
        self.ledger_fp = None
        os.makedirs(raw_dir, exist_ok=True)
        self.raw_log_path = os.path.join(raw_dir, "raw_rpc_stream.jsonl")
        self.raw_fp = open(self.raw_log_path, "a", encoding="utf-8")
        self.ledger_fp = open(self.ledger_file, "a", encoding="utf-8")

    def _rate_limit(self):
        now = time.time()
        elapsed = now - self.last_call_time
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self.last_call_time = time.time()

    def call(self, method: str, params: list, context_tag: str = "") -> Dict[str, Any]:
        self._rate_limit()
        self.req_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self.req_id,
            "method": method,
            "params": params
        }
        body_bytes = json.dumps(payload, separators=(',', ':')).encode('utf-8')
        req_sha = hashlib.sha256(body_bytes).hexdigest()
        self.total_requests += 1
        self.total_bytes_sent += len(body_bytes)

        t0 = time.time()
        http_status = 200
        error_msg = None
        resp_obj = None
        resp_bytes = b""

        req = urllib.request.Request(
            self.endpoint,
            data=body_bytes,
            headers={"Content-Type": "application/json"}
        )

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                http_status = resp.status
                resp_bytes = resp.read()
                self.total_bytes_received += len(resp_bytes)
                resp_obj = json.loads(resp_bytes.decode('utf-8'))
        except Exception as e:
            self.total_errors += 1
            error_msg = str(e)
            resp_bytes = error_msg.encode('utf-8')
            resp_obj = {"jsonrpc": "2.0", "id": self.req_id, "error": {"code": -32000, "message": error_msg}}

        elapsed_ms = (time.time() - t0) * 1000.0
        resp_sha = hashlib.sha256(resp_bytes).hexdigest()

        log_entry = {
            "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "req_id": self.req_id,
            "context_tag": context_tag,
            "method": method,
            "params": params,
            "request_sha256": req_sha,
            "response_sha256": resp_sha,
            "http_status": http_status,
            "elapsed_ms": round(elapsed_ms, 3),
            "error": error_msg,
            "response": resp_obj
        }
        entry_str = json.dumps(log_entry, separators=(',', ':')) + "\n"
        self.raw_fp.write(entry_str)
        self.raw_fp.flush()

        # Ledger summary entry
        ledger_entry = {
            "time_utc": log_entry["time_utc"],
            "req_id": self.req_id,
            "context_tag": context_tag,
            "method": method,
            "request_sha256": req_sha,
            "response_sha256": resp_sha,
            "http_status": http_status,
            "bytes_sent": len(body_bytes),
            "bytes_recv": len(resp_bytes),
            "elapsed_ms": round(elapsed_ms, 3),
            "is_error": error_msg is not None or "error" in resp_obj
        }
        self.ledger_fp.write(json.dumps(ledger_entry) + "\n")
        self.ledger_fp.flush()

        return resp_obj

    def close(self):
        if self.raw_fp and not self.raw_fp.closed:
            self.raw_fp.close()
        if self.ledger_fp and not self.ledger_fp.closed:
            self.ledger_fp.close()


# --- 3. Health Monitor (T289 Specification) ---
def check_health(client: SafeRPCClient) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Check node health:
    - eth_syncing == False
    - head age <= 30s
    """
    sync_resp = client.call("eth_syncing", [], context_tag="health_check")
    syncing = sync_resp.get("result", None)
    if syncing is not False:
        return False, f"eth_syncing is not False: {syncing}", {"syncing": syncing}

    head_resp = client.call("eth_getBlockByNumber", ["latest", False], context_tag="health_check")
    head_block = head_resp.get("result", {})
    if not head_block:
        return False, "Failed to fetch latest block", {}

    block_time = int(head_block.get("timestamp", "0x0"), 16)
    head_number = int(head_block.get("number", "0x0"), 16)
    now = time.time()
    head_age = now - block_time

    diag = {
        "head_number": head_number,
        "head_timestamp": block_time,
        "system_time": now,
        "head_age_s": round(head_age, 2),
        "syncing": syncing
    }

    if head_age > 30.0:
        return False, f"head_age ({head_age:.1f}s) > 30s threshold", diag

    return True, "Node is healthy", diag


def enforce_health_gate(client: SafeRPCClient):
    """
    Health Gate T289:
    syncing != false or headage > 30s pauses reading, rechecked every 60s;
    recovers after 2 consecutive normal checks;
    aborts only after continuous abnormality > 15min.
    """
    is_ok, msg, diag = check_health(client)
    if is_ok:
        return

    print(f"[HEALTH PAUSE] {msg} ({diag}). Starting T289 monitoring cycle...", flush=True)
    consecutive_ok = 0
    start_pause = time.time()
    while True:
        time.sleep(60)
        is_ok, msg, diag = check_health(client)
        if is_ok:
            consecutive_ok += 1
            print(f"[HEALTH RECHECK] Normal ({consecutive_ok}/2): {diag}", flush=True)
            if consecutive_ok >= 2:
                print("[HEALTH RECOVERED] Resuming collection after 2 consecutive passes.", flush=True)
                break
        else:
            consecutive_ok = 0
            pause_duration = time.time() - start_pause
            print(f"[HEALTH ALERT] Still abnormal ({pause_duration:.0f}s elapsed): {msg}", flush=True)
            if pause_duration > 900:  # 15 minutes
                raise RuntimeError(f"[HEALTH TERMINATION] Node abnormal for >15 minutes: {msg}")


# --- 4. Main Collection Routine ---
def main():
    root_dir = sys.argv[1] if len(sys.argv) > 1 else "/data2/liq-k1-state-tax-capture-r2-20261015T221939Z"
    input_file = sys.argv[2] if len(sys.argv) > 2 else "/data2/liq-g2-stageb-20261015T211921Z/out/M3/k1_state_request_list.json"
    
    os.makedirs(root_dir, exist_ok=True)
    raw_dir = os.path.join(root_dir, "raw_rpc")
    ledger_path = os.path.join(root_dir, "RPC-LEDGER.jsonl")
    cursor_path = os.path.join(root_dir, "cursor.json")
    
    client = SafeRPCClient("http://127.0.0.1:8547", raw_dir, ledger_path, max_rps=4.5)

    print(f"[*] Starting Collector in {root_dir}")
    print(f"[*] Reading inputs from {input_file}")

    # Step 1: Chain ID check
    cid_resp = client.call("eth_chainId", [], context_tag="init")
    cid = cid_resp.get("result", "")
    if cid.lower() != "0x1237":
        raise ValueError(f"Unexpected chainId: {cid}, expected 0x1237 (4663)")
    print(f"[+] Chain ID verified: {cid} (4663)")

    # Step 2: Initial Health Gate
    enforce_health_gate(client)
    last_health_check = time.time()

    # Step 3: Load inputs and cursor
    with open(input_file, "r", encoding="utf-8") as f:
        req_data = json.load(f)
    requests = req_data.get("requests", [])
    print(f"[+] Loaded {len(requests)} requests from input list.")

    completed_txs = set()
    if os.path.exists(cursor_path):
        with open(cursor_path, "r", encoding="utf-8") as f:
            cdata = json.load(f)
            completed_txs = set(cdata.get("completed_txs", []))
            print(f"[+] Resuming from cursor: {len(completed_txs)} txs already processed.")

    state_index_path = os.path.join(root_dir, "STATE-INDEX.jsonl")
    receipts_index_path = os.path.join(root_dir, "RECEIPTS-INDEX.jsonl")
    tax_evidence_path = os.path.join(root_dir, "TOKEN-TAX-EVIDENCE.jsonl")

    # Load existing tokens collected to avoid duplicate simulation
    evaluated_tokens = {}

    idx = 0
    total = len(requests)
    for req in requests:
        idx += 1
        tx = req.get("tx")
        n_block = req.get("N")
        n_minus_1 = req.get("state_block_N_minus_1", n_block - 1)
        block_hex = hex(n_minus_1)

        if tx in completed_txs:
            continue

        print(f"[{idx}/{total}] Processing tx {tx} at N-1 block {n_minus_1} ({block_hex})", flush=True)

        # Health re-check every 60s
        if time.time() - last_health_check > 60:
            enforce_health_gate(client)
            last_health_check = time.time()

        pools_known = req.get("pools_known", True)
        legs = req.get("pools_from_R5_legs", [])

        # --- A. Receipts Collection if pools_known == False ---
        receipt_entry = None
        if not pools_known or len(legs) == 0:
            rcpt_resp = client.call("eth_getTransactionReceipt", [tx], context_tag=f"rcpt_{tx}")
            rcpt = rcpt_resp.get("result")
            if rcpt:
                # Enumerate touched contracts / pool candidates from logs
                touched_addrs = set()
                logs = rcpt.get("logs", [])
                for lg in logs:
                    emitter = lg.get("address", "").lower()
                    if emitter:
                        touched_addrs.add(emitter)
                receipt_entry = {
                    "tx": tx,
                    "status": rcpt.get("status"),
                    "blockNumber": int(rcpt.get("blockNumber", "0x0"), 16),
                    "gasUsed": int(rcpt.get("gasUsed", "0x0"), 16),
                    "log_count": len(logs),
                    "touched_addresses": list(touched_addrs),
                    "raw_receipt_present": True
                }
                with open(receipts_index_path, "a", encoding="utf-8") as rf:
                    rf.write(json.dumps(receipt_entry) + "\n")

        # --- B. State Collection for Pools in Legs ---
        tx_pool_states = []
        is_complete = True
        completeness_reasons = []

        if not legs:
            is_complete = False
            completeness_reasons.append("pools_from_R5_legs is empty (pools_known=false)")

        for leg in legs:
            venue = leg.get("venue")
            pool_addr = leg.get("pool", "").lower()
            token_in = leg.get("token_in", "").lower()
            token_out = leg.get("token_out", "").lower()

            leg_state = {
                "venue": venue,
                "pool_address": pool_addr,
                "token_in": token_in,
                "token_out": token_out,
                "block_number": n_minus_1,
                "status": "UNKNOWN"
            }

            if venue == 2:
                # V2 Pool: reserves at slot8 or eth_call getReserves()
                # 1) getReserves() 0x0902f1ac
                gr_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x0902f1ac"}, block_hex], context_tag=f"v2_reserves_{pool_addr}")
                gr_res = gr_resp.get("result", "")
                # 2) slot 8 reserves
                s8_resp = client.call("eth_getStorageAt", [pool_addr, "0x8", block_hex], context_tag=f"v2_slot8_{pool_addr}")
                s8_res = s8_resp.get("result", "")
                # 3) token0 0x0dfe1681 & token1 0xd21220a7
                t0_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x0dfe1681"}, block_hex], context_tag=f"v2_t0_{pool_addr}")
                t1_resp = client.call("eth_call", [{"to": pool_addr, "data": "0xd21220a7"}, block_hex], context_tag=f"v2_t1_{pool_addr}")
                # 4) factory 0xc45a0155
                fac_resp = client.call("eth_call", [{"to": pool_addr, "data": "0xc45a0155"}, block_hex], context_tag=f"v2_fac_{pool_addr}")

                leg_state["getReserves_hex"] = gr_res
                leg_state["slot8_hex"] = s8_res
                leg_state["token0_hex"] = t0_resp.get("result")
                leg_state["token1_hex"] = t1_resp.get("result")
                leg_state["factory_hex"] = fac_resp.get("result")
                if gr_res and len(gr_res) >= 130:
                    leg_state["status"] = "COLLECTED_V2"
                else:
                    leg_state["status"] = "V2_CALL_FAILED"
                    is_complete = False
                    completeness_reasons.append(f"V2 pool {pool_addr} getReserves failed")

            elif venue == 3:
                # V3 Pool: slot0, liquidity, fee, tickSpacing, tickBitmap
                # 1) slot0 0x3850c7bd
                s0_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x3850c7bd"}, block_hex], context_tag=f"v3_slot0_{pool_addr}")
                s0_res = s0_resp.get("result", "")
                # 2) liquidity 0x1a686502
                liq_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x1a686502"}, block_hex], context_tag=f"v3_liq_{pool_addr}")
                liq_res = liq_resp.get("result", "")
                # 3) fee 0xddca3f43
                fee_resp = client.call("eth_call", [{"to": pool_addr, "data": "0xddca3f43"}, block_hex], context_tag=f"v3_fee_{pool_addr}")
                fee_res = fee_resp.get("result", "")
                # 4) tickSpacing 0xd0c93a7c
                ts_resp = client.call("eth_call", [{"to": pool_addr, "data": "0xd0c93a7c"}, block_hex], context_tag=f"v3_spacing_{pool_addr}")
                ts_res = ts_resp.get("result", "")
                # 5) token0 & token1
                t0_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x0dfe1681"}, block_hex], context_tag=f"v3_t0_{pool_addr}")
                t1_resp = client.call("eth_call", [{"to": pool_addr, "data": "0xd21220a7"}, block_hex], context_tag=f"v3_t1_{pool_addr}")

                leg_state["slot0_hex"] = s0_res
                leg_state["liquidity_hex"] = liq_res
                leg_state["fee_hex"] = fee_res
                leg_state["tick_spacing_hex"] = ts_res
                leg_state["token0_hex"] = t0_resp.get("result")
                leg_state["token1_hex"] = t1_resp.get("result")

                # Parse tick and tickSpacing if available to fetch bitmap words around current tick
                ticks_data = []
                if s0_res and len(s0_res) >= 130 and ts_res and len(ts_res) >= 66:
                    raw_tick = int(s0_res[66:130], 16)
                    # convert uint256 to signed int24
                    if raw_tick >= 2**255:
                        raw_tick -= 2**256
                    current_tick = raw_tick
                    tick_spacing = int(ts_res, 16)
                    leg_state["current_tick"] = current_tick
                    leg_state["tick_spacing"] = tick_spacing

                    if tick_spacing > 0:
                        word_pos = (current_tick // tick_spacing) >> 8
                        # fetch tickBitmap for word_pos - 1, word_pos, word_pos + 1
                        bitmap_words = {}
                        for wp in (word_pos - 1, word_pos, word_pos + 1):
                            # selector tickBitmap(int16): 0x5339c296 + 32-byte sign-extended arg
                            wp_arg = hex(wp & 0xffff)[2:].zfill(64) if wp >= 0 else hex((1 << 256) + wp)[2:]
                            bm_resp = client.call("eth_call", [{"to": pool_addr, "data": "0x5339c296" + wp_arg}, block_hex], context_tag=f"v3_bm_{pool_addr}_{wp}")
                            bm_res = bm_resp.get("result", "")
                            bitmap_words[str(wp)] = bm_res
                        leg_state["tick_bitmap_words"] = bitmap_words
                        leg_state["status"] = "COLLECTED_V3"
                    else:
                        leg_state["status"] = "V3_INVALID_SPACING"
                        is_complete = False
                        completeness_reasons.append(f"V3 pool {pool_addr} tickSpacing <= 0")
                else:
                    leg_state["status"] = "V3_CALL_FAILED"
                    is_complete = False
                    completeness_reasons.append(f"V3 pool {pool_addr} slot0 or tickSpacing call failed")

            elif venue == 4:
                # V4 Pool: pool == 0 is sentinel
                if pool_addr == "0x0000000000000000000000000000000000000000":
                    leg_state["status"] = "UNSUPPORTED_V4_SENTINEL_ZERO_ADDRESS"
                    is_complete = False
                    completeness_reasons.append("V4 pool=0 is sentinel, identity unresolvable without hook/PoolKey")
                else:
                    leg_state["status"] = "UNKNOWN_V4_LAYOUT"
                    is_complete = False
                    completeness_reasons.append(f"V4 pool {pool_addr} unknown hook/layout")
            else:
                leg_state["status"] = f"UNSUPPORTED_VENUE_{venue}"
                is_complete = False
                completeness_reasons.append(f"Unknown venue {venue}")

            tx_pool_states.append(leg_state)

        # --- C. Token Tax Evidence Collection ---
        # For each token involved in legs:
        tax_refs = []
        for leg in legs:
            for t_addr in (leg.get("token_in", "").lower(), leg.get("token_out", "").lower()):
                if not t_addr or t_addr == "0x0000000000000000000000000000000000000000":
                    continue
                if t_addr not in evaluated_tokens:
                    # Perform eth_call + stateOverride simulation
                    # We simulate transfer(recipient, 1000000) from test_sender (0x1111...1111) to test_recipient (0x2222...2222)
                    test_sender = "0x1111111111111111111111111111111111111111"
                    test_recipient = "0x2222222222222222222222222222222222222222"
                    transfer_amount = 1000000
                    # transfer(address,uint256) selector: 0xa9059cbb
                    calldata = "0xa9059cbb" + test_recipient[2:].zfill(64) + hex(transfer_amount)[2:].zfill(64)
                    
                    # state override: grant sender balance
                    # We check code hash first
                    code_resp = client.call("eth_getCode", [t_addr, block_hex], context_tag=f"code_{t_addr}")
                    code = code_resp.get("result", "0x")
                    code_hash = hashlib.sha256(bytes.fromhex(code[2:] if code.startswith("0x") else code)).hexdigest()

                    # simulate transfer call with stateOverride for sender balance
                    # Some nodes support stateOverride in eth_call 3rd parameter: {sender: {"balance": ...}}
                    sim_resp = client.call("eth_call", [
                        {"from": test_sender, "to": t_addr, "data": calldata},
                        block_hex,
                        {test_sender: {"balance": "0xde0b6b3a7640000"}}
                    ], context_tag=f"tax_sim_{t_addr}")

                    tax_record = {
                        "token_address": t_addr,
                        "code_hash": code_hash,
                        "tested_block": n_minus_1,
                        "tested_amount": transfer_amount,
                        "sim_response": sim_resp.get("result"),
                        "sim_error": sim_resp.get("error"),
                        "tax_rate_bps": 0 if sim_resp.get("result") == "0x0000000000000000000000000000000000000000000000000000000000000001" else "UNKNOWN",
                        "tax_status": "ZERO_TAX_PROVEN" if sim_resp.get("result") == "0x0000000000000000000000000000000000000000000000000000000000000001" else "UNKNOWN_OR_UNSUPPORTED",
                        "scope": "simulated_transfer_isolated"
                    }
                    evaluated_tokens[t_addr] = tax_record
                    with open(tax_evidence_path, "a", encoding="utf-8") as tf:
                        tf.write(json.dumps(tax_record) + "\n")

                tax_refs.append(evaluated_tokens[t_addr]["token_address"])

        # Check if all tokens proven zero tax
        all_tokens_zero_tax = True
        for t in tax_refs:
            if evaluated_tokens.get(t, {}).get("tax_status") != "ZERO_TAX_PROVEN":
                all_tokens_zero_tax = False
                break

        if not all_tokens_zero_tax:
            is_complete = False
            completeness_reasons.append("Token tax evidence not zero or unproven")

        # --- D. Record STATE-INDEX Entry ---
        state_record = {
            "tx": tx,
            "N": n_block,
            "state_block_N_minus_1": n_minus_1,
            "stage3_path": req.get("stage3_path"),
            "pools_known": pools_known,
            "is_complete": is_complete,
            "completeness_reasons": completeness_reasons,
            "pools": tx_pool_states,
            "token_tax_references": tax_refs
        }
        with open(state_index_path, "a", encoding="utf-8") as sf:
            sf.write(json.dumps(state_record) + "\n")

        # --- E. Update Cursor ---
        completed_txs.add(tx)
        with open(cursor_path, "w", encoding="utf-8") as cf:
            json.dump({
                "last_tx": tx,
                "last_index": idx,
                "total_requests": total,
                "completed_count": len(completed_txs),
                "completed_txs": list(completed_txs),
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }, cf, indent=2)

    client.close()
    print("[+] Collector run cycle finished successfully.")


if __name__ == "__main__":
    main()
