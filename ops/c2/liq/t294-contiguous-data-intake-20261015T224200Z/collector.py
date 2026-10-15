#!/usr/bin/env python3
"""
Contiguous 6-Block Family Capture Collector (R2 Second Run)
Target blocks: 88142047 .. 88142052 (parent: 88142046)
Endpoint: strictly http://127.0.0.1:8547
Strictly adheres to:
- No deletion (append-only / unique files).
- Socket whitelist locked to 127.0.0.1:8547.
- T289 Health rule: syncing != false or headage > 30s -> pause data reading, recheck every 60s; 2 consecutive normal to resume; >15min abort.
- Rate limiting <= 3 rps (minimum 0.35s delay between RPCs).
- Nice 10, memory limit <= 4 GiB.
- Single response cap <= 16 MiB, soft checkpoint <= 256 MiB.
- Raw HTTP bytes & SHA256 preserved for all calls.
- Dynamic verdict assembly without hardcoded conclusion sentences or uncalculated adjectives.
"""

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import socket
import sys
import time
import urllib.error
import urllib.request

EXPECTED_CHAIN_ID = 4663
PARENT_BLOCK = 88142046
TARGET_BLOCKS = [88142047, 88142048, 88142049, 88142050, 88142051, 88142052]

V3_POOL = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()
V2_POOL = "0x8803c117ccae7b5146297876c2a25df135141c4d".lower()

SINGLE_RESP_CAP = 16 * 1024 * 1024      # 16 MiB
TOTAL_RESP_SOFT_CAP = 256 * 1024 * 1024 # 256 MiB
MIN_RPC_INTERVAL = 0.35                 # <= 3 rps (delay 0.35s gives ~2.85 rps)
PER_RPC_TIMEOUT = 15                    # 15s timeout
HEALTH_CHECK_INTERVAL = 60.0            # 60s
MAX_ABNORMAL_HEALTH_DURATION = 900.0    # 15 minutes


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError(f"HTTP redirect blocked by socket policy: {newurl}")


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def append_jsonl(path: pathlib.Path, record: dict):
    line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


class Collector:
    def __init__(self, out_dir: pathlib.Path, endpoint: str = "http://127.0.0.1:8547", max_duration_s: float = 1080.0):
        self.out_dir = out_dir
        self.endpoint = endpoint
        self.max_duration_s = max_duration_s
        self.start_mono = time.monotonic()
        
        # Enforce socket whitelist
        if not (endpoint.startswith("http://127.0.0.1:8547") or endpoint.startswith("http://localhost:8547")):
            raise ValueError(f"Endpoint outside socket whitelist: {endpoint}")

        self.raw_dir = self.out_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        
        self.ledger_file = self.out_dir / "RPC-LEDGER.jsonl"
        self.health_file = self.out_dir / "HEALTH.jsonl"
        self.cursor_file = self.out_dir / "CURSOR.json"
        self.index_file = self.out_dir / "CONTIGUOUS-INPUT-INDEX.json"
        self.manifest_file = self.out_dir / "manifest.json"

        self.req_id_counter = 0
        self.total_resp_bytes = 0
        self.last_rpc_mono = 0.0
        self.last_health_mono = 0.0
        self.consecutive_normal_health = 0
        self.abnormal_health_start_mono = None

        # Build url opener with redirect rejection
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

        # Load cursor if exists
        self.cursor = self._load_cursor()

    def _load_cursor(self) -> dict:
        if self.cursor_file.exists():
            try:
                data = json.loads(self.cursor_file.read_text(encoding="utf-8"))
                self.req_id_counter = data.get("last_req_id", 0)
                self.total_resp_bytes = data.get("total_resp_bytes", 0)
                return data
            except Exception as e:
                sys.stderr.write(f"Warning: Failed to load cursor ({e}), starting new cursor\n")
        return {
            "phase": "INIT",
            "last_req_id": 0,
            "total_resp_bytes": 0,
            "completed_blocks": [],
            "completed_traces": [],
            "pools_captured": False,
            "accounts_captured": False,
            "slots_captured": False,
            "updated_at": utc_now()
        }

    def _save_cursor(self, phase: str, extra: dict = None):
        self.cursor["phase"] = phase
        self.cursor["last_req_id"] = self.req_id_counter
        self.cursor["total_resp_bytes"] = self.total_resp_bytes
        self.cursor["updated_at"] = utc_now()
        if extra:
            self.cursor.update(extra)
        # Safe atomic write without deleting existing
        temp_file = self.out_dir / f"cursor_tmp_{int(time.time())}.json"
        temp_file.write_text(json.dumps(self.cursor, indent=2), encoding="utf-8")
        os.replace(temp_file, self.cursor_file)

    def check_health(self) -> bool:
        """
        T289 Health rule:
        syncing != false or headage > 30s -> pause data reading, recheck every 60s;
        2 consecutive normal to resume;
        abnormal > 15min (900s) -> terminate and report.
        """
        while True:
            t0_mono = time.monotonic()
            wall_now = int(time.time())
            sync_resp = self._raw_rpc_call("eth_syncing", [], req_type="HEALTH_SYNC")
            syncing_val = sync_resp.get("result")
            is_syncing_ok = (syncing_val is False)

            head_resp = self._raw_rpc_call("eth_getBlockByNumber", ["latest", False], req_type="HEALTH_HEAD")
            head_block = head_resp.get("result") or {}
            head_number_hex = head_block.get("number", "0x0")
            head_number = int(head_number_hex, 16) if isinstance(head_number_hex, str) else 0
            head_ts_hex = head_block.get("timestamp", "0x0")
            head_ts = int(head_ts_hex, 16) if isinstance(head_ts_hex, str) else 0
            headage = wall_now - head_ts
            is_headage_ok = (headage <= 30)

            is_healthy = (is_syncing_ok and is_headage_ok)

            record = {
                "utc": utc_now(),
                "mono_ts": t0_mono,
                "wall_epoch": wall_now,
                "syncing_result": syncing_val,
                "is_syncing_ok": is_syncing_ok,
                "head_number": head_number,
                "head_timestamp": head_ts,
                "headage_seconds": headage,
                "is_headage_ok": is_headage_ok,
                "healthy": is_healthy,
                "consecutive_normal": (self.consecutive_normal_health + 1) if is_healthy else 0
            }
            append_jsonl(self.health_file, record)
            self.last_health_mono = time.monotonic()

            if is_healthy:
                self.consecutive_normal_health += 1
                self.abnormal_health_start_mono = None
                return True
            else:
                self.consecutive_normal_health = 0
                if self.abnormal_health_start_mono is None:
                    self.abnormal_health_start_mono = time.monotonic()
                abnormal_elapsed = time.monotonic() - self.abnormal_health_start_mono
                if abnormal_elapsed >= MAX_ABNORMAL_HEALTH_DURATION:
                    sys.stderr.write(f"FATAL: Node unhealthy for {abnormal_elapsed:.1f}s (> 900s). Terminating.\n")
                    sys.exit(10)
                sys.stderr.write(f"Health check failed (syncing={syncing_val}, headage={headage}s). Pausing 60s (elapsed abnormal: {abnormal_elapsed:.1f}s)...\n")
                time.sleep(HEALTH_CHECK_INTERVAL)

    def _raw_rpc_call(self, method: str, params: list, req_type: str = "DATA") -> dict:
        # Rate limit
        elapsed = time.monotonic() - self.last_rpc_mono
        if elapsed < MIN_RPC_INTERVAL:
            time.sleep(MIN_RPC_INTERVAL - elapsed)

        self.req_id_counter += 1
        req_id = self.req_id_counter
        req_obj = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params
        }
        req_bytes = json.dumps(req_obj, separators=(",", ":")).encode("utf-8")
        req_sha = hashlib.sha256(req_bytes).hexdigest()

        t_start_utc = utc_now()
        t_start_mono = time.monotonic()

        http_req = urllib.request.Request(
            self.endpoint,
            data=req_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "liq-contiguous-collector/1.0"}
        )

        resp_bytes = b""
        status_code = None
        error_str = None
        parsed = {}

        try:
            with self.opener.open(http_req, timeout=PER_RPC_TIMEOUT) as response:
                status_code = response.status
                while len(resp_bytes) < SINGLE_RESP_CAP:
                    chunk = response.read(min(65536, SINGLE_RESP_CAP - len(resp_bytes)))
                    if not chunk:
                        break
                    resp_bytes += chunk
                    if len(resp_bytes) > SINGLE_RESP_CAP:
                        raise RuntimeError(f"Single response exceeded cap {SINGLE_RESP_CAP} bytes")
            if len(resp_bytes) >= SINGLE_RESP_CAP:
                raise RuntimeError(f"Single response reached {SINGLE_RESP_CAP} limit")
            parsed = json.loads(resp_bytes.decode("utf-8"))
            if "error" in parsed:
                error_str = f"RPC_ERROR: {parsed['error']}"
        except urllib.error.HTTPError as e:
            status_code = e.code
            resp_bytes = e.read(SINGLE_RESP_CAP)
            error_str = f"HTTPError_{e.code}"
        except Exception as e:
            error_str = f"{type(e).__name__}: {str(e)}"

        t_end_utc = utc_now()
        t_end_mono = time.monotonic()
        elapsed_ms = round((t_end_mono - t_start_mono) * 1000.0, 3)

        self.last_rpc_mono = time.monotonic()
        resp_sha = hashlib.sha256(resp_bytes).hexdigest() if resp_bytes else "EMPTY"
        self.total_resp_bytes += len(resp_bytes)

        # Save raw bytes exclusively
        raw_filename = f"{req_id:05d}_{method}.json"
        raw_path = self.raw_dir / raw_filename
        with raw_path.open("wb") as rf:
            rf.write(resp_bytes)

        ledger_entry = {
            "id": req_id,
            "req_type": req_type,
            "method": method,
            "params": params,
            "req_bytes": len(req_bytes),
            "req_sha256": req_sha,
            "resp_bytes": len(resp_bytes),
            "resp_sha256": resp_sha,
            "raw_file": raw_filename,
            "status_code": status_code,
            "elapsed_ms": elapsed_ms,
            "utc_start": t_start_utc,
            "utc_end": t_end_utc,
            "error": error_str
        }
        append_jsonl(self.ledger_file, ledger_entry)

        if self.total_resp_bytes > TOTAL_RESP_SOFT_CAP:
            sys.stderr.write(f"WARNING: Soft checkpoint reached: total raw bytes {self.total_resp_bytes} > {TOTAL_RESP_SOFT_CAP}\n")

        return parsed

    def rpc(self, method: str, params: list, req_type: str = "DATA") -> dict:
        # Periodic health check
        if time.monotonic() - self.last_health_mono >= HEALTH_CHECK_INTERVAL:
            self.check_health()
        
        # Check overall duration
        if time.monotonic() - self.start_mono >= self.max_duration_s:
            sys.stderr.write(f"Max execution time ({self.max_duration_s}s) reached. Checkpointing.\n")
            self._save_cursor("TIME_LIMIT_REACHED")
            raise TimeoutError(f"Collector max duration {self.max_duration_s}s reached")

        return self._raw_rpc_call(method, params, req_type=req_type)

    def run(self):
        print(f"[{utc_now()}] Starting Collector...")
        print(f"  Target blocks: {TARGET_BLOCKS}")
        print(f"  Parent block: {PARENT_BLOCK}")
        print(f"  Endpoint: {self.endpoint}")
        print(f"  Out dir: {self.out_dir}")

        # Initial Health Check
        print(f"[{utc_now()}] Running initial health check...")
        self.check_health()

        # Step 1: Chain ID verification
        chain_res = self.rpc("eth_chainId", [], req_type="CHAIN_VERIFY")
        chain_id_hex = chain_res.get("result", "0x0")
        chain_id = int(chain_id_hex, 16) if isinstance(chain_id_hex, str) else None
        print(f"[{utc_now()}] Chain ID: {chain_id_hex} ({chain_id})")
        if chain_id != EXPECTED_CHAIN_ID:
            raise RuntimeError(f"Chain ID mismatch: expected {EXPECTED_CHAIN_ID}, got {chain_id}")

        # Step 2: Pool parent state at 88142046
        print(f"[{utc_now()}] Collecting fixed pool slots at parent block {PARENT_BLOCK}...")
        b46_hex = hex(PARENT_BLOCK)
        
        # V3 Pool slot0
        v3_slot0_res = self.rpc("eth_getStorageAt", [V3_POOL, "0x0", b46_hex], req_type="POOL_PARENT")
        v3_slot0_val = v3_slot0_res.get("result", "0x0")
        # V3 Pool slot4
        v3_slot4_res = self.rpc("eth_getStorageAt", [V3_POOL, "0x4", b46_hex], req_type="POOL_PARENT")
        v3_slot4_val = v3_slot4_res.get("result", "0x0")
        # V2 Pool slot8
        v2_slot8_res = self.rpc("eth_getStorageAt", [V2_POOL, "0x8", b46_hex], req_type="POOL_PARENT")
        v2_slot8_val = v2_slot8_res.get("result", "0x0")

        # Decode semantic fields
        v3_slot0_decoded = self._decode_v3_slot0(v3_slot0_val)
        v3_slot4_decoded = self._decode_v3_slot4(v3_slot4_val)
        v2_slot8_decoded = self._decode_v2_slot8(v2_slot8_val)

        pool_parent_data = {
            "v3_pool": {
                "address": V3_POOL,
                "slot0_raw": v3_slot0_val,
                "slot0_decoded": v3_slot0_decoded,
                "slot4_raw": v3_slot4_val,
                "slot4_decoded": v3_slot4_decoded
            },
            "v2_pool": {
                "address": V2_POOL,
                "slot8_raw": v2_slot8_val,
                "slot8_decoded": v2_slot8_decoded
            }
        }
        self._save_cursor("POOLS_CAPTURED", {"pools_captured": True})

        # Step 3: Blocks, Receipts, Prestate Traces
        blocks_data = {}
        transactions_data = []
        touched_accounts_set = set()
        touched_storage_map = {} # addr -> set of slots

        for block_num in TARGET_BLOCKS:
            b_hex = hex(block_num)
            print(f"[{utc_now()}] Processing block {block_num} ({b_hex})...")

            # 3a. Full block
            block_res = self.rpc("eth_getBlockByNumber", [b_hex, True], req_type="BLOCK_FULL")
            block_obj = block_res.get("result") or {}
            block_hash = block_obj.get("hash")
            parent_hash = block_obj.get("parentHash")
            txs = block_obj.get("transactions", [])
            print(f"  Block {block_num}: hash={block_hash}, parent={parent_hash}, txs={len(txs)}")

            # 3b. Receipts
            receipts_res = self.rpc("eth_getBlockReceipts", [b_hex], req_type="BLOCK_RECEIPTS")
            receipts = receipts_res.get("result")
            receipts_method = "eth_getBlockReceipts"
            
            # If eth_getBlockReceipts returns null/None, fallback to per-tx receipts
            if receipts is None:
                print(f"  eth_getBlockReceipts returned null for {block_num}, falling back to per-tx receipts...")
                receipts = []
                receipts_method = "eth_getTransactionReceipt_individual"
                for tx in txs:
                    tx_h = tx.get("hash")
                    r_res = self.rpc("eth_getTransactionReceipt", [tx_h], req_type="TX_RECEIPT")
                    receipts.append(r_res.get("result"))

            receipts_count = len(receipts) if isinstance(receipts, list) else 0

            # 3c. Prestate Traces for each tx in block
            trace_records = []
            for idx, tx in enumerate(txs):
                tx_hash = tx.get("hash")
                tx_type = tx.get("type")
                tx_from = tx.get("from")
                tx_to = tx.get("to")

                trace_res = self.rpc("debug_traceTransaction", [tx_hash, {"tracer": "prestateTracer"}], req_type="TX_PRESTATE_TRACE")
                trace_val = trace_res.get("result")
                trace_err = trace_res.get("error")

                tx_record = {
                    "hash": tx_hash,
                    "block_number": block_num,
                    "tx_index": idx,
                    "type": tx_type,
                    "from": tx_from,
                    "to": tx_to,
                    "trace_status": "SUCCESS" if trace_val is not None else "ERROR",
                    "trace_error": trace_err
                }
                transactions_data.append(tx_record)

                # Extract touched accounts and slots from prestate
                if isinstance(trace_val, dict):
                    for addr, state_obj in trace_val.items():
                        addr_norm = addr.lower()
                        touched_accounts_set.add(addr_norm)
                        if isinstance(state_obj, dict) and "storage" in state_obj and isinstance(state_obj["storage"], dict):
                            if addr_norm not in touched_storage_map:
                                touched_storage_map[addr_norm] = set()
                            for slot in state_obj["storage"].keys():
                                touched_storage_map[addr_norm].add(slot)

            blocks_data[str(block_num)] = {
                "number": block_num,
                "hash": block_hash,
                "parent_hash": parent_hash,
                "tx_count": len(txs),
                "receipts_count": receipts_count,
                "receipts_method": receipts_method
            }

            self._save_cursor(f"BLOCK_{block_num}_COMPLETED", {
                "completed_blocks": list(blocks_data.keys()),
                "total_txs_processed": len(transactions_data)
            })

        print(f"[{utc_now()}] All 6 blocks captured. Total transactions: {len(transactions_data)}")
        print(f"[{utc_now()}] Unique touched accounts across prestate: {len(touched_accounts_set)}")
        total_unique_slots = sum(len(slots) for slots in touched_storage_map.values())
        print(f"[{utc_now()}] Unique touched storage slots across prestate: {total_unique_slots}")

        # Step 4: Parent block 88142046 initial state for touched accounts and slots
        print(f"[{utc_now()}] Querying parent block {PARENT_BLOCK} state for touched accounts...")
        account_parent_data = {}
        for addr in sorted(touched_accounts_set):
            nonce_res = self.rpc("eth_getTransactionCount", [addr, b46_hex], req_type="PARENT_ACCOUNT_NONCE")
            nonce_val = nonce_res.get("result", "0x0")

            bal_res = self.rpc("eth_getBalance", [addr, b46_hex], req_type="PARENT_ACCOUNT_BALANCE")
            bal_val = bal_res.get("result", "0x0")

            code_res = self.rpc("eth_getCode", [addr, b46_hex], req_type="PARENT_ACCOUNT_CODE")
            code_val = code_res.get("result", "0x")
            code_sha = hashlib.sha256(code_val.encode("utf-8")).hexdigest()

            # Storage slots for this account
            slots_data = {}
            if addr in touched_storage_map:
                for slot in sorted(touched_storage_map[addr]):
                    s_res = self.rpc("eth_getStorageAt", [addr, slot, b46_hex], req_type="PARENT_ACCOUNT_STORAGE")
                    slots_data[slot] = s_res.get("result", "0x0")

            account_parent_data[addr] = {
                "nonce": nonce_val,
                "balance": bal_val,
                "code_len": len(code_val) - 2 if code_val.startswith("0x") else len(code_val),
                "code_sha256": code_sha,
                "storage_slots_count": len(slots_data),
                "storage_slots": slots_data
            }

        self._save_cursor("ACCOUNTS_AND_SLOTS_CAPTURED", {
            "accounts_captured": True,
            "slots_captured": True,
            "touched_accounts_count": len(account_parent_data),
            "touched_slots_count": total_unique_slots
        })

        # Step 5: Verification & Dynamic Verdict Assembly (No hardcoded conclusion sentences!)
        verdicts = self._assemble_verdicts(blocks_data, transactions_data, account_parent_data)

        # Assemble CONTIGUOUS-INPUT-INDEX.json
        index_payload = {
            "schema_version": "1.0.0",
            "metadata": {
                "collector": "collector.py (R2 foreground execution)",
                "created_at_utc": utc_now(),
                "chain_id": EXPECTED_CHAIN_ID,
                "endpoint": self.endpoint,
                "parent_block": PARENT_BLOCK,
                "target_blocks": TARGET_BLOCKS
            },
            "pool_parent": pool_parent_data,
            "blocks": blocks_data,
            "transactions": transactions_data,
            "account_parent_summary": {
                "unique_accounts": len(account_parent_data),
                "unique_slots": total_unique_slots
            },
            "account_parent": account_parent_data,
            "verdicts": verdicts
        }

        self.index_file.write_text(json.dumps(index_payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[{utc_now()}] CONTIGUOUS-INPUT-INDEX.json written.")

        # Step 6: Manifest
        manifest_payload = {
            "utc_completion": utc_now(),
            "total_rpc_calls": self.req_id_counter,
            "total_resp_bytes": self.total_resp_bytes,
            "elapsed_seconds": round(time.monotonic() - self.start_mono, 2),
            "all_blocks_captured": (len(blocks_data) == len(TARGET_BLOCKS)),
            "total_transactions_traced": len(transactions_data),
            "total_accounts_initial_state_captured": len(account_parent_data),
            "verdicts_overall_pass": verdicts["overall_pass"]
        }
        self.manifest_file.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")
        print(f"[{utc_now()}] manifest.json written.")

        self._save_cursor("COMPLETED", {"success": True})
        print(f"[{utc_now()}] Collection finished successfully in {manifest_payload['elapsed_seconds']}s!")

    def _assemble_verdicts(self, blocks_data: dict, txs_data: list, accounts_data: dict) -> dict:
        """
        Dynamically assembled verdicts based on numerical checks and exact boolean expressions.
        NO hardcoded text, NO uncalculated adjectives.
        """
        b_keys = [int(k) for k in blocks_data.keys()]
        b_keys.sort()
        
        # Check block continuity
        is_contiguous = True
        contiguity_diffs = []
        for i in range(1, len(b_keys)):
            diff = b_keys[i] - b_keys[i-1]
            contiguity_diffs.append(diff)
            if diff != 1:
                is_contiguous = False

        # Check parent hash linkage
        hash_chain_intact = True
        hash_mismatches = 0
        for i in range(1, len(b_keys)):
            curr = blocks_data[str(b_keys[i])]
            prev = blocks_data[str(b_keys[i-1])]
            if curr["parent_hash"].lower() != prev["hash"].lower():
                hash_chain_intact = False
                hash_mismatches += 1

        # Check total txs vs receipts
        total_txs = len(txs_data)
        total_receipts = sum(b["receipts_count"] for b in blocks_data.values())
        tx_receipt_diff = total_receipts - total_txs
        tx_receipt_match = (tx_receipt_diff == 0)

        # Check prestate traces completeness
        trace_errors = sum(1 for tx in txs_data if tx["trace_status"] != "SUCCESS")
        traces_complete = (trace_errors == 0)

        # Degeneracy checks
        degenerate = False
        degenerate_reasons = []
        if len(b_keys) == 0:
            degenerate = True
            degenerate_reasons.append("zero_blocks_collected")
        if total_txs == 0:
            degenerate = True
            degenerate_reasons.append("zero_transactions_collected")

        overall_pass = (
            is_contiguous and
            hash_chain_intact and
            tx_receipt_match and
            traces_complete and
            not degenerate
        )

        return {
            "overall_pass": overall_pass,
            "is_degenerate": degenerate,
            "degenerate_reasons": degenerate_reasons,
            "continuity_check": {
                "expected_block_count": len(TARGET_BLOCKS),
                "actual_block_count": len(b_keys),
                "block_count_diff": len(b_keys) - len(TARGET_BLOCKS),
                "contiguity_step_diffs": contiguity_diffs,
                "is_contiguous": is_contiguous
            },
            "parent_hash_chain_check": {
                "hash_mismatches_count": hash_mismatches,
                "chain_intact": hash_chain_intact
            },
            "tx_receipt_alignment": {
                "total_txs": total_txs,
                "total_receipts": total_receipts,
                "numerical_difference": tx_receipt_diff,
                "alignment_match": tx_receipt_match
            },
            "trace_integrity": {
                "total_traces": total_txs,
                "trace_error_count": trace_errors,
                "all_traces_successful": traces_complete
            }
        }

    @staticmethod
    def _decode_v3_slot0(hex_val: str) -> dict:
        if not hex_val.startswith("0x"):
            hex_val = "0x" + hex_val
        val = int(hex_val, 16)
        # sqrtPriceX96: uint160 (bits 0..159)
        sqrt_price_x96 = val & ((1 << 160) - 1)
        # tick: int24 (bits 160..183)
        tick_raw = (val >> 160) & ((1 << 24) - 1)
        tick = tick_raw if tick_raw < (1 << 23) else tick_raw - (1 << 24)
        # observationIndex: uint16 (bits 184..199)
        observation_index = (val >> 184) & ((1 << 16) - 1)
        # observationCardinality: uint16 (bits 200..215)
        observation_cardinality = (val >> 200) & ((1 << 16) - 1)
        # observationCardinalityNext: uint16 (bits 216..231)
        observation_cardinality_next = (val >> 216) & ((1 << 16) - 1)
        # feeProtocol: uint8 (bits 232..239)
        fee_protocol = (val >> 232) & ((1 << 8) - 1)
        # unlocked: bool (bit 240)
        unlocked = bool((val >> 240) & 1)

        return {
            "sqrtPriceX96": str(sqrt_price_x96),
            "tick": tick,
            "observationIndex": observation_index,
            "observationCardinality": observation_cardinality,
            "observationCardinalityNext": observation_cardinality_next,
            "feeProtocol": fee_protocol,
            "unlocked": unlocked
        }

    @staticmethod
    def _decode_v3_slot4(hex_val: str) -> dict:
        if not hex_val.startswith("0x"):
            hex_val = "0x" + hex_val
        val = int(hex_val, 16)
        # liquidity: uint128 (bits 0..127)
        liquidity = val & ((1 << 128) - 1)
        return {
            "liquidity": str(liquidity)
        }

    @staticmethod
    def _decode_v2_slot8(hex_val: str) -> dict:
        if not hex_val.startswith("0x"):
            hex_val = "0x" + hex_val
        val = int(hex_val, 16)
        # reserve0: uint112 (bits 0..111)
        reserve0 = val & ((1 << 112) - 1)
        # reserve1: uint112 (bits 112..223)
        reserve1 = (val >> 112) & ((1 << 112) - 1)
        # blockTimestampLast: uint32 (bits 224..255)
        block_timestamp_last = (val >> 224) & ((1 << 32) - 1)
        return {
            "reserve0": str(reserve0),
            "reserve1": str(reserve1),
            "blockTimestampLast": block_timestamp_last
        }


def main():
    parser = argparse.ArgumentParser(description="Contiguous Family Capture Collector")
    parser.add_argument("--out-dir", required=True, help="Target output directory")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8547", help="RPC endpoint")
    parser.add_argument("--max-duration-s", type=float, default=1080.0, help="Max execution duration in seconds")
    args = parser.parse_args()

    # Priority 1: nice 10
    try:
        os.nice(10)
    except Exception:
        pass

    # Priority 2: memory limit <= 4 GiB
    try:
        import resource
        mem_limit = 4 * 1024 * 1024 * 1024  # 4 GiB
        resource.setrlimit(resource.RLIMIT_AS, (mem_limit, mem_limit))
    except Exception:
        pass

    out_path = pathlib.Path(args.out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    collector = Collector(out_dir=out_path, endpoint=args.endpoint, max_duration_s=args.max_duration_s)
    collector.run()


if __name__ == "__main__":
    main()
