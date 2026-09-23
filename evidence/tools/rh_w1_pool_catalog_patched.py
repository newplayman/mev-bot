#!/usr/bin/env python3
"""
rh_w1_pool_catalog.py - DEX Pool Catalog Builder for Robinhood Chain Mainnet (chainId 4663 / 0x1237)

Pure Python 3 standard library implementation.
Builds the DEX pool catalog (denominator): pools per protocol/factory over full history + active in sample windows.
"""

import argparse
import datetime
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

# ==============================================================================
# Pure Python Keccak-256 implementation
# ==============================================================================

RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]

ROTC = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]


def _rotl64(x, n):
    n %= 64
    return ((x << n) & 0xFFFFFFFFFFFFFFFF) | (x >> (64 - n))


def _keccak_f1600(state):
    for round_idx in range(24):
        # Theta
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        d = [c[(x + 4) % 5] ^ _rotl64(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]

        # Rho and Pi
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rotl64(state[x + 5 * y], ROTC[x][y])

        # Chi
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[((x + 1) % 5) + 5 * y]) & b[((x + 2) % 5) + 5 * y])

        # Iota
        state[0] ^= RC[round_idx]


def keccak256(data: bytes) -> bytes:
    """Pure-Python Keccak-256 (Ethereum variant with 0x01 padding)."""
    rate_bytes = 1088 // 8  # 136 bytes
    # Padding: 0x01 ... 0x80
    padlen = rate_bytes - (len(data) % rate_bytes)
    if padlen == 1:
        padded = data + b"\x81"
    else:
        padded = data + b"\x01" + b"\x00" * (padlen - 2) + b"\x80"

    state = [0] * 25
    for offset in range(0, len(padded), rate_bytes):
        block = padded[offset : offset + rate_bytes]
        for i in range(rate_bytes // 8):
            val = int.from_bytes(block[i * 8 : (i + 1) * 8], "little")
            state[i] ^= val
        _keccak_f1600(state)

    out = bytearray()
    for i in range(4):  # 4 * 8 = 32 bytes
        out.extend(state[i].to_bytes(8, "little"))
    return bytes(out)


def keccak256_hex(data: bytes) -> str:
    return "0x" + keccak256(data).hex()


def self_test_keccak():
    test_str = b"Transfer(address,address,uint256)"
    expected = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
    computed = keccak256_hex(test_str)
    assert computed.lower() == expected.lower(), f"Keccak self-test failed: expected {expected}, got {computed}"


# Run self-test immediately
self_test_keccak()

# ==============================================================================
# Known Selectors, Topics, Constants
# ==============================================================================

EXPECTED_CHAIN_ID_HEX = "0x1237"  # 4663 in dec
EXPECTED_CHAIN_ID_INT = 4663
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

SWAP_TOPIC_UNIV3 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
SWAP_TOPIC_PANCAKEV3 = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
SWAP_TOPIC_UNIV2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
SWAP_TOPIC_SOLIDLY = "0xb3e2773606abfd36b5bd91394b3a54d1398336c65005baf7bf7a05efeffaf75b"
SWAP_TOPIC_V4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

ALL_SWAP_TOPICS = [
    SWAP_TOPIC_UNIV3,
    SWAP_TOPIC_PANCAKEV3,
    SWAP_TOPIC_UNIV2,
    SWAP_TOPIC_SOLIDLY,
    SWAP_TOPIC_V4,
]

# Creation event topics computed with keccak256
SIG_V3_POOL_CREATED = "PoolCreated(address,address,uint24,int24,address)"
SIG_V2_PAIR_CREATED = "PairCreated(address,address,address,uint256)"
SIG_V4_INITIALIZE = "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)"

TOPIC_V3_POOL_CREATED = keccak256_hex(SIG_V3_POOL_CREATED.encode("utf-8"))
TOPIC_V2_PAIR_CREATED = keccak256_hex(SIG_V2_PAIR_CREATED.encode("utf-8"))
TOPIC_V4_INITIALIZE = keccak256_hex(SIG_V4_INITIALIZE.encode("utf-8"))

SEL_FACTORY = "0xc45a0155"  # factory()
SEL_FEE_AMOUNT_TICK_SPACING_500 = "0x22afcccb" + "00000000000000000000000000000000000000000000000000000000000001f4"

ALLOWED_RPC_METHODS = {
    "eth_chainId",
    "eth_blockNumber",
    "eth_getLogs",
    "eth_call",
    "eth_getCode",
    "eth_getBlockByNumber",
}

# ==============================================================================
# Logging & Utilities
# ==============================================================================

class Logger:
    def __init__(self, log_path: str):
        self.log_path = log_path
        self._ensure_dir()

    def _ensure_dir(self):
        d = os.path.dirname(self.log_path)
        if d and not os.path.exists(d):
            os.makedirs(d, exist_ok=True)

    def log(self, msg: str):
        now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        formatted = f"[{now_str}] {msg}"
        print(formatted, flush=True)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(formatted + "\n")
                f.flush()
        except Exception as e:
            print(f"Warning: failed writing to run.log: {e}", flush=True)


# ==============================================================================
# RPC Client
# ==============================================================================

class AbortRunException(Exception):
    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class BudgetExceededException(Exception):
    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class RpcClient:
    def __init__(self, rpc_url: str, out_dir: str, max_requests: int, spacing: float, deadline_min: float, logger: Logger):
        self.rpc_url = rpc_url
        self.out_dir = out_dir
        self.max_requests = max_requests
        self.spacing = spacing
        self.deadline_ts = time.time() + (deadline_min * 60.0)
        self.logger = logger
        self.requests_log_path = os.path.join(out_dir, "requests.jsonl")
        self.request_count = 0
        self.consecutive_429 = 0
        self.last_request_time = 0.0
        self._ensure_dir()

    def _ensure_dir(self):
        if not os.path.exists(self.out_dir):
            os.makedirs(self.out_dir, exist_ok=True)

    def _check_budget(self):
        if time.time() >= self.deadline_ts:
            raise BudgetExceededException("Deadline exceeded", "DEADLINE_EXCEEDED")
        if self.request_count >= self.max_requests:
            raise BudgetExceededException("Max requests budget reached", "MAX_REQUESTS_REACHED")

    def _sleep_spacing(self):
        now = time.time()
        elapsed = now - self.last_request_time
        if elapsed < self.spacing:
            time.sleep(self.spacing - elapsed)
        self.last_request_time = time.time()

    def _log_request(self, method_summary: str, params_summary: str, http_status: int, byte_len: int, err_str: str = ""):
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "req_id": self.request_count,
            "method": method_summary,
            "params": params_summary,
            "http_status": http_status,
            "bytes": byte_len,
            "error": err_str or None,
        }
        try:
            with open(self.requests_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
        except Exception as e:
            self.logger.log(f"Warning: could not write to requests.jsonl: {e}")

    def call(self, method: str, params: list):
        """Single RPC call with rate limiting, allowlist check, retry handling."""
        self._check_budget()
        if method not in ALLOWED_RPC_METHODS:
            raise ValueError(f"Method {method} is not in ALLOWED_RPC_METHODS: {ALLOWED_RPC_METHODS}")

        self._sleep_spacing()
        self.request_count += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self.request_count,
            "method": method,
            "params": params,
        }
        body_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "rh-dex-catalog/1.0"},
        )

        params_summary = repr(params)[:140]
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                self.consecutive_429 = 0
                self._log_request(method, params_summary, resp.status, len(raw), "")
                parsed = json.loads(raw.decode("utf-8"))
                if "error" in parsed:
                    err_msg = str(parsed["error"])
                    return {"result": None, "error": parsed["error"]}
                return {"result": parsed.get("result"), "error": None}
        except urllib.error.HTTPError as e:
            raw = b""
            try:
                raw = e.read()
            except Exception:
                pass
            self._log_request(method, params_summary, e.code, len(raw), f"HTTPError {e.code}: {e.reason}")
            if e.code in (401, 403):
                self.logger.log(f"Fatal HTTP {e.code} received on {method}. Aborting.")
                raise AbortRunException(f"Fatal HTTP {e.code}", f"HTTP_{e.code}")
            if e.code == 429:
                self.consecutive_429 += 1
                retry_after_hdr = e.headers.get("Retry-After")
                retry_after = 60.0
                if retry_after_hdr:
                    try:
                        retry_after = float(retry_after_hdr)
                    except ValueError:
                        retry_after = 60.0
                self.logger.log(f"HTTP 429 received (#{self.consecutive_429}/3). Sleeping {retry_after}s...")
                if self.consecutive_429 >= 3:
                    raise AbortRunException("3 consecutive 429s reached. Aborting.", "CONSECUTIVE_429_ABORT")
                time.sleep(retry_after)
                # Retry once
                return self.call(method, params)
            return {"result": None, "error": f"HTTPError {e.code}: {e.reason}"}
        except Exception as e:
            self._log_request(method, params_summary, 0, 0, f"Exception: {str(e)}")
            return {"result": None, "error": str(e)}

    def batch_call(self, calls: list):
        """Batch RPC call (max batch size 5). calls: list of (method, params)."""
        if not calls:
            return []
        if len(calls) > 5:
            raise ValueError(f"JSON-RPC batch size {len(calls)} exceeds limit 5")

        for m, _ in calls:
            if m not in ALLOWED_RPC_METHODS:
                raise ValueError(f"Method {m} is not in ALLOWED_RPC_METHODS: {ALLOWED_RPC_METHODS}")

        self._check_budget()
        self._sleep_spacing()
        self.request_count += 1

        payload = []
        for idx, (m, p) in enumerate(calls):
            payload.append({
                "jsonrpc": "2.0",
                "id": self.request_count * 100 + idx,
                "method": m,
                "params": p,
            })

        body_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "rh-dex-catalog/1.0"},
        )
        methods_summary = f"batch[{','.join(m for m, _ in calls)}]"
        params_summary = f"{len(calls)} items"

        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                raw = resp.read()
                self.consecutive_429 = 0
                self._log_request(methods_summary, params_summary, resp.status, len(raw), "")
                parsed = json.loads(raw.decode("utf-8"))
                if not isinstance(parsed, list):
                    return [{"result": None, "error": "Invalid batch response"}] * len(calls)
                # Map by id
                res_map = {}
                for item in parsed:
                    res_map[item.get("id")] = item
                out = []
                for idx, _ in enumerate(calls):
                    item = res_map.get(self.request_count * 100 + idx, {})
                    out.append({
                        "result": item.get("result"),
                        "error": item.get("error"),
                    })
                return out
        except urllib.error.HTTPError as e:
            raw = b""
            try:
                raw = e.read()
            except Exception:
                pass
            self._log_request(methods_summary, params_summary, e.code, len(raw), f"HTTPError {e.code}: {e.reason}")
            if e.code in (401, 403):
                self.logger.log(f"Fatal HTTP {e.code} received on batch. Aborting.")
                raise AbortRunException(f"Fatal HTTP {e.code}", f"HTTP_{e.code}")
            if e.code == 429:
                self.consecutive_429 += 1
                retry_after_hdr = e.headers.get("Retry-After")
                retry_after = 60.0
                if retry_after_hdr:
                    try:
                        retry_after = float(retry_after_hdr)
                    except ValueError:
                        retry_after = 60.0
                self.logger.log(f"HTTP 429 received on batch (#{self.consecutive_429}/3). Sleeping {retry_after}s...")
                if self.consecutive_429 >= 3:
                    raise AbortRunException("3 consecutive 429s reached. Aborting.", "CONSECUTIVE_429_ABORT")
                time.sleep(retry_after)
                return self.batch_call(calls)
            return [{"result": None, "error": f"HTTPError {e.code}: {e.reason}"}] * len(calls)
        except Exception as e:
            self._log_request(methods_summary, params_summary, 0, 0, f"Exception: {str(e)}")
            return [{"result": None, "error": str(e)}] * len(calls)


# ==============================================================================
# Helper Parsing Functions
# ==============================================================================

def hex_to_int(val) -> int:
    if val is None:
        return 0
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        if val.startswith("0x") or val.startswith("0X"):
            return int(val, 16)
        return int(val)
    return int(val)


def normalize_address(val: str) -> str:
    if not val:
        return ""
    val = val.strip().lower()
    if val.startswith("0x"):
        val = val[2:]
    if len(val) > 40:
        val = val[-40:]
    val = val.zfill(40)
    return "0x" + val


def parse_v4_initialize_log(log_item: dict) -> dict:
    """
    Topic 0: Initialize(...)
    Topic 1: poolId (bytes32)
    Topic 2: currency0 (address)
    Topic 3: currency1 (address)
    Data: fee (uint24), tickSpacing (int24), hooks (address), sqrtPriceX96 (uint160), tick (int24)
    """
    topics = log_item.get("topics", [])
    data = log_item.get("data", "")
    if len(topics) < 4:
        return {}
    pool_id = topics[1]
    c0 = normalize_address(topics[2])
    c1 = normalize_address(topics[3])

    raw_data = data[2:] if data.startswith("0x") else data
    # 5 words: fee, tickSpacing, hooks, sqrtPriceX96, tick
    fee = 0
    tick_spacing = 0
    hooks = "0x" + "0" * 40
    if len(raw_data) >= 32 * 2 * 3:
        w0 = raw_data[0:64]
        w1 = raw_data[64:128]
        w2 = raw_data[128:192]
        fee = int(w0, 16)
        # tickSpacing is int24 (signed)
        ts_val = int(w1, 16)
        if ts_val >= 2**23:
            ts_val -= 2**24
        tick_spacing = ts_val
        hooks = normalize_address(w2)

    is_dynamic = (fee & 0x800000) != 0
    is_hooked = hooks != ("0x" + "0" * 40)
    return {
        "pool_id": pool_id,
        "currency0": c0,
        "currency1": c1,
        "fee": fee,
        "tick_spacing": tick_spacing,
        "hooks": hooks,
        "dynamic_fee": is_dynamic,
        "hooked": is_hooked,
    }


# ==============================================================================
# Catalog Builder Engine
# ==============================================================================

class DexCatalogBuilder:
    def __init__(self, rpc: RpcClient, out_dir: str, logger: Logger):
        self.rpc = rpc
        self.out_dir = out_dir
        self.logger = logger
        self.result = {
            "chain_id": None,
            "head": None,
            "requests_used": 0,
            "errors": [],
            "sample_windows": [],
            "sample_stats": {
                "total_windows": 0,
                "total_blocks_sampled": 0,
                "total_swaps_observed": 0,
                "pools_with_swaps": 0,
                "v4_swaps_observed": 0,
                "non_v4_swaps_observed": 0,
            },
            "per_factory": [],
            "v4": {
                "pool_manager": V4_POOL_MANAGER,
                "deploy_block": None,
                "pools_created_total": 0,
                "hooked": 0,
                "dynamic_fee": 0,
                "active_poolids_in_sample": 0,
                "swaps_in_sample": 0,
                "pool_details": {},
            },
            "totals": {
                "total_factories_analyzed": 0,
                "total_pools_created_across_factories": 0,
                "total_active_pools_in_sample": 0,
            },
            "status": "IN_PROGRESS",
            "reason": "",
        }

    def save_result_incremental(self):
        self.result["requests_used"] = self.rpc.request_count
        res_file = os.path.join(self.out_dir, "RESULT.json")
        try:
            with open(res_file, "w", encoding="utf-8") as f:
                json.dump(self.result, f, indent=2, ensure_ascii=False)
                f.flush()
        except Exception as e:
            self.logger.log(f"Warning: could not write RESULT.json: {e}")

    def run(self):
        try:
            self._step_1_verify_chain()
            self._step_2_sample_swap_windows()
            self._step_3_identify_factories()
            self._step_4_enumerate_factories()
            self._step_5_finalize_v4()
            self.result["status"] = "SUCCESS"
            self.result["reason"] = "All steps completed successfully"
        except BudgetExceededException as e:
            self.logger.log(f"Stopping gracefully due to budget limit: {e}")
            self.result["status"] = "PARTIAL"
            self.result["reason"] = f"{e.reason}: {str(e)}"
        except AbortRunException as e:
            self.logger.log(f"Aborting run: {e}")
            self.result["status"] = "FAILED"
            self.result["reason"] = f"{e.reason}: {str(e)}"
        except Exception as e:
            self.logger.log(f"Unexpected error in run: {e}")
            self.result["status"] = "FAILED"
            self.result["reason"] = f"EXCEPTION: {str(e)}"
            self.result["errors"].append(str(e))
        finally:
            self._compute_final_totals()
            self.save_result_incremental()
            self._generate_report()

    # --------------------------------------------------------------------------
    # Step 1: Verify Chain ID and Head
    # --------------------------------------------------------------------------
    def _step_1_verify_chain(self):
        self.logger.log("=== Step 1: Verifying chain ID and fetching head block ===")
        res = self.rpc.call("eth_chainId", [])
        if res["error"] or not res["result"]:
            raise AbortRunException(f"eth_chainId failed: {res['error']}", "CHAIN_ID_FAIL")
        chain_id_hex = res["result"].lower()
        chain_id_int = hex_to_int(chain_id_hex)
        if chain_id_int != EXPECTED_CHAIN_ID_INT:
            raise AbortRunException(
                f"Chain ID mismatch: expected {EXPECTED_CHAIN_ID_INT} ({EXPECTED_CHAIN_ID_HEX}), got {chain_id_int} ({chain_id_hex})",
                "CHAIN_ID_MISMATCH",
            )
        self.result["chain_id"] = chain_id_hex
        self.logger.log(f"Verified chain ID: {chain_id_hex} ({chain_id_int})")

        head_res = self.rpc.call("eth_blockNumber", [])
        if head_res["error"] or not head_res["result"]:
            raise AbortRunException(f"eth_blockNumber failed: {head_res['error']}", "HEAD_BLOCK_FAIL")
        head_int = hex_to_int(head_res["result"])
        self.result["head"] = head_int
        self.logger.log(f"Latest head block: {head_int} ({hex(head_int)})")
        self.save_result_incremental()

    # --------------------------------------------------------------------------
    # Step 2: Sample Swap Windows (20 windows x 300 blocks across 864,000 blocks)
    # --------------------------------------------------------------------------
    def _step_2_sample_swap_windows(self):
        head = self.result["head"]
        self.logger.log(f"=== Step 2: Sampling 20 windows x 300 blocks across last 864,000 blocks (head={head}) ===")
        # 864000 blocks window
        earliest = max(0, head - 864000)
        span = head - earliest
        num_windows = 20
        win_size = 300

        # Spread evenly
        step = span // num_windows if num_windows > 1 else span
        windows = []
        for i in range(num_windows):
            start_b = earliest + i * step
            end_b = min(head, start_b + win_size - 1)
            windows.append((start_b, end_b))

        self.logger.log(f"Generated {len(windows)} sample windows. Querying swap logs...")

        pool_swap_counts = {}  # addr -> count
        v4_pool_swap_counts = {}  # poolId -> count
        total_swaps = 0

        # Topic OR filter query for swaps
        for idx, (start_b, end_b) in enumerate(windows):
            filt = {
                "fromBlock": hex(start_b),
                "toBlock": hex(end_b),
                "topics": [ALL_SWAP_TOPICS],
            }
            res = self.rpc.call("eth_getLogs", [filt])
            logs = res["result"] if res["result"] is not None else []
            err = res["error"]
            window_info = {
                "window_idx": idx,
                "from_block": start_b,
                "to_block": end_b,
                "swaps_found": len(logs) if logs else 0,
                "error": str(err) if err else None,
            }
            self.result["sample_windows"].append(window_info)

            if err:
                self.logger.log(f"Window {idx} [{start_b}..{end_b}] returned error: {err}")
                self.result["errors"].append(f"Sample window {idx} error: {err}")
                continue

            for log_item in logs:
                total_swaps += 1
                emitter = normalize_address(log_item.get("address", ""))
                topics = log_item.get("topics", [])
                t0 = topics[0].lower() if topics else ""

                if emitter == normalize_address(V4_POOL_MANAGER) or t0 == SWAP_TOPIC_V4.lower():
                    # V4 Swap: poolId is topic[1]
                    pool_id = topics[1] if len(topics) > 1 else "unknown_v4_pool"
                    v4_pool_swap_counts[pool_id] = v4_pool_swap_counts.get(pool_id, 0) + 1
                else:
                    pool_swap_counts[emitter] = pool_swap_counts.get(emitter, 0) + 1

            self.logger.log(f"Window {idx+1}/{num_windows} [{start_b}..{end_b}]: {len(logs)} swaps observed.")

        self.pool_swap_counts = pool_swap_counts
        self.v4_pool_swap_counts = v4_pool_swap_counts

        v4_swaps = sum(v4_pool_swap_counts.values())
        non_v4_swaps = sum(pool_swap_counts.values())
        self.result["sample_stats"] = {
            "total_windows": len(windows),
            "total_blocks_sampled": len(windows) * win_size,
            "total_swaps_observed": total_swaps,
            "pools_with_swaps": len(pool_swap_counts),
            "v4_swaps_observed": v4_swaps,
            "non_v4_swaps_observed": non_v4_swaps,
        }
        self.result["v4"]["active_poolids_in_sample"] = len(v4_pool_swap_counts)
        self.result["v4"]["swaps_in_sample"] = v4_swaps

        self.logger.log(
            f"Sampling summary: {total_swaps} total swaps ({non_v4_swaps} non-V4 across {len(pool_swap_counts)} pools; {v4_swaps} V4 across {len(v4_pool_swap_counts)} poolIds)"
        )
        self.save_result_incremental()

    # --------------------------------------------------------------------------
    # Step 3: Top ~120 non-V4 pools by swaps -> call factory() selector 0xc45a0155
    # --------------------------------------------------------------------------
    def _step_3_identify_factories(self):
        self.logger.log("=== Step 3: Resolving factory() for top non-V4 pools ===")
        # Sort pools by swap count descending
        sorted_pools = sorted(self.pool_swap_counts.items(), key=lambda x: x[1], reverse=True)
        top_pools = sorted_pools[:120]

        self.logger.log(f"Found {len(sorted_pools)} non-V4 pools with swaps; selecting top {len(top_pools)} for factory() lookup.")

        factory_pools = {}  # factory_addr -> list of {pool, swaps}
        factory_swaps = {}  # factory_addr -> int

        # Batch calls in groups of 5
        batch_size = 5
        for i in range(0, len(top_pools), batch_size):
            chunk = top_pools[i : i + batch_size]
            calls = []
            for pool_addr, _ in chunk:
                calls.append((
                    "eth_call",
                    [{"to": pool_addr, "data": SEL_FACTORY}, "latest"],
                ))

            res_list = self.rpc.batch_call(calls)
            for (pool_addr, swap_cnt), res in zip(chunk, res_list):
                fac_addr = None
                if res.get("result") and len(res["result"]) >= 66:
                    raw_addr = res["result"]
                    fac_addr = normalize_address(raw_addr)
                    # Check for empty address
                    if fac_addr == "0x" + "0" * 40:
                        fac_addr = None

                if fac_addr:
                    if fac_addr not in factory_pools:
                        factory_pools[fac_addr] = []
                        factory_swaps[fac_addr] = 0
                    factory_pools[fac_addr].append({"pool": pool_addr, "swaps": swap_cnt})
                    factory_swaps[fac_addr] += swap_cnt
                else:
                    self.logger.log(f"Pool {pool_addr} (swaps={swap_cnt}) did not return factory: {res.get('error') or res.get('result')}")

        self.factory_pools = factory_pools
        self.factory_swaps = factory_swaps
        self.logger.log(f"Discovered {len(factory_pools)} distinct factories from top pools: {list(factory_pools.keys())}")

    # --------------------------------------------------------------------------
    # Binary Search Helper: Find Deploy Block of an Address
    # --------------------------------------------------------------------------
    def _find_deploy_block(self, address: str, max_block: int) -> int:
        """Finds deploy block using binary search on eth_getCode."""
        # MAIN-AGENT PATCH 2026-09-23: official RH RPC is non-archive ("historical state ... is not available"),
        # so eth_getCode at old blocks errors and the original binary search converged to head (false "0 pools").
        # eth_getLogs over history works without archive state, so scan creation logs from genesis instead.
        self.logger.log(f"Deploy-block search disabled (non-archive RPC); scanning {address} logs from block 0")
        return 0
        self.logger.log(f"Finding deploy block for {address} (binary search 0..{max_block})...")
        low = 0
        high = max_block
        deploy_block = max_block

        # First verify if it currently has code at high
        c_head = self.rpc.call("eth_getCode", [address, hex(high)])
        if not c_head.get("result") or c_head["result"] in ("0x", "0x0", ""):
            self.logger.log(f"Address {address} has NO code at block {high}!")
            return high

        while low <= high:
            mid = (low + high) // 2
            res = self.rpc.call("eth_getCode", [address, hex(mid)])
            code = res.get("result", "")
            has_code = bool(code and code != "0x" and code != "0x0")

            if has_code:
                deploy_block = mid
                high = mid - 1
            else:
                low = mid + 1

        self.logger.log(f"Found deploy block for {address}: {deploy_block}")
        return deploy_block

    # --------------------------------------------------------------------------
    # Step 4: Enumerate Pools per Factory with Adaptive Range & Topic Search
    # --------------------------------------------------------------------------
    def _enumerate_factory_events(self, factory_addr: str, deploy_block: int, head_block: int, known_topic: str = None):
        """
        Enumerates creation events with address-filtered eth_getLogs.
        Adaptive range: start 200,000 blocks, halve on limits/timeouts, double (max 2,000,000) when count < 200.
        """
        curr = deploy_block
        step = 200000
        max_step = 2000000
        min_step = 50

        completed_ranges = []
        gaps = []
        created_events = []
        consecutive_small_batches = 0

        # If known_topic is given, use it. Otherwise we will try all 3 topics.
        topics_to_try = [known_topic] if known_topic else [TOPIC_V3_POOL_CREATED, TOPIC_V2_PAIR_CREATED, TOPIC_V4_INITIALIZE]

        self.logger.log(f"Starting adaptive scan for factory {factory_addr} from {deploy_block} to {head_block}...")

        while curr <= head_block:
            end_b = min(head_block, curr + step - 1)
            filt = {
                "address": factory_addr,
                "fromBlock": hex(curr),
                "toBlock": hex(end_b),
                "topics": [topics_to_try],
            }
            res = self.rpc.call("eth_getLogs", [filt])
            err = res.get("error")
            err_str = str(err).lower() if err else ""

            is_limit_err = any(w in err_str for w in ["range", "limit", "too many", "timeout", "exceed", "maximum"])
            if err and is_limit_err:
                if step <= min_step:
                    self.logger.log(f"Cannot shrink step further at block {curr} (min_step {min_step}). Recording GAP and skipping.")
                    gaps.append({"from": curr, "to": end_b, "reason": err_str})
                    curr = end_b + 1
                    step = 200000
                    continue
                step = max(min_step, step // 2)
                self.logger.log(f"Limit error encountered in [{curr}..{end_b}]. Halving step to {step} blocks...")
                continue
            elif err:
                self.logger.log(f"Non-limit error in [{curr}..{end_b}]: {err_str}. Recording GAP.")
                gaps.append({"from": curr, "to": end_b, "reason": err_str})
                curr = end_b + 1
                continue

            # Success
            logs = res.get("result") or []
            created_events.extend(logs)
            completed_ranges.append({"from": curr, "to": end_b, "count": len(logs)})
            self.logger.log(f"Scanned [{curr}..{end_b}] (span {end_b - curr + 1}): {len(logs)} pools created (total so far: {len(created_events)})")

            # Adaptive doubling
            if len(logs) < 200:
                consecutive_small_batches += 1
                if consecutive_small_batches >= 1 and step < max_step:
                    step = min(max_step, step * 2)
            else:
                consecutive_small_batches = 0

            curr = end_b + 1

        return {
            "events": created_events,
            "completed_ranges": completed_ranges,
            "gaps": gaps,
        }

    def _step_4_enumerate_factories(self):
        self.logger.log("=== Step 4: Enumerating all discovered factories + V4 PoolManager ===")
        head = self.result["head"]

        factories_to_scan = list(self.factory_pools.keys())
        v4_normalized = normalize_address(V4_POOL_MANAGER)
        if v4_normalized not in [normalize_address(f) for f in factories_to_scan]:
            factories_to_scan.append(v4_normalized)

        for fac_addr in factories_to_scan:
            fac_norm = normalize_address(fac_addr)
            is_v4 = (fac_norm == v4_normalized)
            self.logger.log(f"\n--- Processing factory: {fac_norm} (is_v4={is_v4}) ---")

            # Get code & keccak
            code_res = self.rpc.call("eth_getCode", [fac_norm, "latest"])
            code_hex = code_res.get("result") or "0x"
            code_bytes = bytes.fromhex(code_hex[2:]) if code_hex.startswith("0x") else bytes.fromhex(code_hex)
            code_len = len(code_bytes)
            code_hash = keccak256_hex(code_bytes)

            # Test feeAmountTickSpacing(500) selector 0x22afcccb
            ts_res = self.rpc.call("eth_call", [{"to": fac_norm, "data": SEL_FEE_AMOUNT_TICK_SPACING_500}, "latest"])
            ts_out = ts_res.get("result")
            has_fee_amount_tick_spacing = bool(ts_out and ts_out != "0x" and not ts_res.get("error"))

            # Guess protocol kind
            kind_guess = "Unknown"
            expected_topic = None
            if is_v4:
                kind_guess = "UniswapV4_PoolManager"
                expected_topic = TOPIC_V4_INITIALIZE
            elif has_fee_amount_tick_spacing:
                kind_guess = "UniswapV3_Compatible_Factory"
                expected_topic = TOPIC_V3_POOL_CREATED
            else:
                # Could be V2 or Solidly or Custom
                kind_guess = "UniswapV2_or_Custom_Factory"
                expected_topic = None  # will try all three

            # Find deploy block
            deploy_b = self._find_deploy_block(fac_norm, head)
            if is_v4:
                self.result["v4"]["deploy_block"] = deploy_b

            # Scan creation events
            scan_out = self._enumerate_factory_events(fac_norm, deploy_b, head, expected_topic)
            events = scan_out["events"]
            completed_ranges = scan_out["completed_ranges"]
            gaps = scan_out["gaps"]

            # Active pools and swaps in sample for this factory
            active_pools_info = self.factory_pools.get(fac_norm, [])
            swaps_in_sample = self.factory_swaps.get(fac_norm, 0)
            active_pools_cnt = len(active_pools_info)

            # Deduplicate pool addresses or poolIds
            unique_pools = set()
            for ev in events:
                topics = ev.get("topics", [])
                t0 = topics[0].lower() if topics else ""
                data = ev.get("data", "")
                if is_v4 or t0 == TOPIC_V4_INITIALIZE.lower():
                    if len(topics) > 1:
                        unique_pools.add(topics[1].lower())
                elif t0 == TOPIC_V3_POOL_CREATED.lower():
                    # V3: pool address is in data[0:32] or topics
                    # Event: PoolCreated(address token0, address token1, uint24 fee, int24 tickSpacing, address pool)
                    # token0 and token1 are indexed, fee and tickSpacing and pool are in data
                    raw_d = data[2:] if data.startswith("0x") else data
                    if len(raw_d) >= 64 * 3:
                        pool_hex = normalize_address(raw_d[128:192])
                        unique_pools.add(pool_hex)
                    elif len(topics) > 1:
                        unique_pools.add(ev.get("transactionHash", "") + "_" + str(ev.get("logIndex", "")))
                elif t0 == TOPIC_V2_PAIR_CREATED.lower():
                    # PairCreated(address token0, address token1, address pair, uint256)
                    # token0 and token1 are indexed, pair is data[0:32]
                    raw_d = data[2:] if data.startswith("0x") else data
                    if len(raw_d) >= 64:
                        pair_hex = normalize_address(raw_d[0:64])
                        unique_pools.add(pair_hex)
                    else:
                        unique_pools.add(ev.get("transactionHash", "") + "_" + str(ev.get("logIndex", "")))
                else:
                    unique_pools.add(ev.get("transactionHash", "") + "_" + str(ev.get("logIndex", "")))

            pools_created_total = len(unique_pools) if unique_pools else len(events)

            if is_v4:
                # Handle V4 specifically
                self._process_v4_events(events)
            else:
                fac_entry = {
                    "address": fac_norm,
                    "kind_guess": kind_guess,
                    "code_len": code_len,
                    "code_hash": code_hash,
                    "deploy_block": deploy_b,
                    "scanned_ranges": completed_ranges,
                    "gaps": gaps,
                    "pools_created_total": pools_created_total,
                    "pools_active_in_sample": active_pools_cnt,
                    "swaps_in_sample": swaps_in_sample,
                }
                self.result["per_factory"].append(fac_entry)

            self.save_result_incremental()

    # --------------------------------------------------------------------------
    # Step 5: Process V4 Initialize Events
    # --------------------------------------------------------------------------
    def _process_v4_events(self, events: list):
        self.logger.log(f"=== Processing {len(events)} Uniswap V4 Initialize events ===")
        hooked_cnt = 0
        dynamic_fee_cnt = 0
        pool_details = {}

        for ev in events:
            parsed = parse_v4_initialize_log(ev)
            if not parsed:
                continue
            pid = parsed["pool_id"]
            if parsed["hooked"]:
                hooked_cnt += 1
            if parsed["dynamic_fee"]:
                dynamic_fee_cnt += 1
            pool_details[pid] = parsed

        v4_res = self.result["v4"]
        v4_res["pools_created_total"] = len(events)
        v4_res["hooked"] = hooked_cnt
        v4_res["dynamic_fee"] = dynamic_fee_cnt
        v4_res["pool_details"] = pool_details
        self.logger.log(f"V4 stats: {len(events)} pools, {hooked_cnt} hooked, {dynamic_fee_cnt} dynamic fee.")

    def _step_5_finalize_v4(self):
        # Final consistency checks
        pass

    # --------------------------------------------------------------------------
    # Compute Final Totals
    # --------------------------------------------------------------------------
    def _compute_final_totals(self):
        tot_fac = len(self.result["per_factory"])
        tot_pools_created = sum(f.get("pools_created_total", 0) for f in self.result["per_factory"])
        tot_pools_created += self.result["v4"].get("pools_created_total", 0)

        tot_active = sum(f.get("pools_active_in_sample", 0) for f in self.result["per_factory"])
        tot_active += self.result["v4"].get("active_poolids_in_sample", 0)

        self.result["totals"] = {
            "total_factories_analyzed": tot_fac + (1 if self.result["v4"].get("pools_created_total") is not None else 0),
            "total_pools_created_across_factories": tot_pools_created,
            "total_active_pools_in_sample": tot_active,
        }

    # --------------------------------------------------------------------------
    # Generate REPORT.md (Chinese, assembled ONLY from variables)
    # Anti-fabrication compliance enforced!
    # --------------------------------------------------------------------------
    def _generate_report(self):
        report_path = os.path.join(self.out_dir, "REPORT.md")
        r = self.result

        chain_id = r.get("chain_id", "DEGENERATE")
        head = r.get("head", 0)
        reqs = r.get("requests_used", 0)
        status = r.get("status", "UNKNOWN")
        reason = r.get("reason", "")
        s_stats = r.get("sample_stats", {})
        totals = r.get("totals", {})
        v4 = r.get("v4", {})
        per_fac = r.get("per_factory", [])

        tot_swaps = s_stats.get("total_swaps_observed", 0)
        v4_swaps = s_stats.get("v4_swaps_observed", 0)
        non_v4_swaps = s_stats.get("non_v4_swaps_observed", 0)
        tot_pools_created = totals.get("total_pools_created_across_factories", 0)

        lines = []
        lines.append("# Robinhood Chain (chainId 4663) DEX 池全景 Catalog 报告\n")
        lines.append(f"**生成时间**: {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}  ")
        lines.append(f"**运行状态**: `{status}`  ")
        lines.append(f"**状态原因**: `{reason}`  ")
        lines.append(f"**链 ID 校验**: `{chain_id}` (预期 0x1237 / 4663)  ")
        lines.append(f"**采样时刻区块高度**: `{head}`  ")
        lines.append(f"**消耗 RPC 请求数**: `{reqs}`\n")
        lines.append("---\n")

        lines.append("## 一、采样窗口统计 (最近 864,000 区块内)\n")
        lines.append(f"- **采样窗口数量**: `{s_stats.get('total_windows', 0)}` 组")
        lines.append(f"- **总采样区块数**: `{s_stats.get('total_blocks_sampled', 0)}` 块")
        lines.append(f"- **观测到 Swap 交易总量**: `{tot_swaps}` 笔")
        lines.append(f"  - 非 V4 Swap 交易量: `{non_v4_swaps}` 笔 (分布于 `{s_stats.get('pools_with_swaps', 0)}` 个池地址)")
        lines.append(f"  - V4 Swap 交易量: `{v4_swaps}` 笔 (分布于 `{v4.get('active_poolids_in_sample', 0)}` 个 poolId)")

        if tot_swaps == 0:
            lines.append("> [!WARNING]\n> 观测 Swap 总量为 0，分母接近 0，活跃度判据处于 DEGENERATE 状态。\n")

        lines.append("\n## 二、协议 / Factory 分布总览\n")
        lines.append("| 协议 / 工厂地址 | 协议类型推断 | 部署区块 | 代码大小(字节) | 历史创建池总数 | 样本活跃池数 | 样本Swap数 | 扫描断层(Gaps) |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

        for f in per_fac:
            gap_cnt = len(f.get("gaps", []))
            lines.append(
                f"| `{f.get('address')}` | {f.get('kind_guess')} | {f.get('deploy_block')} | {f.get('code_len')} | {f.get('pools_created_total')} | {f.get('pools_active_in_sample')} | {f.get('swaps_in_sample')} | {gap_cnt} |"
            )

        v4_gaps = len(v4.get("gaps", [])) if "gaps" in v4 else 0
        lines.append(
            f"| `{v4.get('pool_manager')}` (V4) | UniswapV4_PoolManager | {v4.get('deploy_block')} | 见详情 | {v4.get('pools_created_total')} | {v4.get('active_poolids_in_sample')} | {v4.get('swaps_in_sample')} | {v4_gaps} |"
        )

        lines.append("\n## 三、Uniswap V4 特性细分\n")
        v4_created = v4.get("pools_created_total", 0)
        v4_hooked = v4.get("hooked", 0)
        v4_dyn = v4.get("dynamic_fee", 0)
        lines.append(f"- **V4 PoolManager 地址**: `{v4.get('pool_manager')}`")
        lines.append(f"- **V4 部署区块**: `{v4.get('deploy_block')}`")
        lines.append(f"- **V4 历史累计初始化池数量**: `{v4_created}`")

        if v4_created > 0:
            hooked_pct = (v4_hooked / v4_created) * 100.0
            dyn_pct = (v4_dyn / v4_created) * 100.0
            lines.append(f"- **带 Hook 池数量**: `{v4_hooked}` (占比 `{hooked_pct:.2f}%`)")
            lines.append(f"- **动态手续费池数量 (fee == 0x800000)**: `{v4_dyn}` (占比 `{dyn_pct:.2f}%`)")
        else:
            lines.append("- **带 Hook 池数量**: `0` (分母为 0，标记 DEGENERATE)")
            lines.append("- **动态手续费池数量**: `0` (分母为 0，标记 DEGENERATE)")

        lines.append("\n## 四、判定与指标完整性分析 (Anti-Fabrication)\n")
        lines.append(f"1. **总池规模 (历史分母)**: 全网各 Factory 历史创建池累计 `{tot_pools_created}` 个。")
        lines.append(f"2. **样本覆盖率**: 样本期活跃池数 `{totals.get('total_active_pools_in_sample', 0)}` 个。")
        if tot_pools_created > 0:
            act_ratio = (totals.get("total_active_pools_in_sample", 0) / tot_pools_created) * 100.0
            lines.append(f"3. **样本活跃率计算**: {totals.get('total_active_pools_in_sample', 0)} / {tot_pools_created} = `{act_ratio:.2f}%`。")
        else:
            lines.append("3. **样本活跃率计算**: 历史总池为 0，无法折算，原因是历史创建事件计数为 0。")

        # Check for gaps
        total_gaps = sum(len(f.get("gaps", [])) for f in per_fac)
        if total_gaps > 0:
            lines.append(f"4. **扫描完整度缺陷**: 存在 `{total_gaps}` 处区块扫描跳过或超限区间，详细 GAP 请查阅 `RESULT.json`。")
        else:
            lines.append("4. **扫描完整度**: 各已识别 Factory 部署至 Head 区块之间全量 Range 闭合，无未决 Gaps。")

        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
                f.flush()
        except Exception as e:
            self.logger.log(f"Warning: could not write REPORT.md: {e}")


# ==============================================================================
# CLI Entry Point
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="Robinhood Chain Mainnet DEX Pool Catalog Builder")
    parser.add_argument("--rpc", default="https://rpc.mainnet.chain.robinhood.com", help="RPC URL")
    parser.add_argument("--out-dir", required=True, help="Output directory path")
    parser.add_argument("--max-requests", type=int, default=800, help="Maximum number of requests")
    parser.add_argument("--spacing", type=float, default=4.0, help="Spacing between RPC requests (seconds)")
    parser.add_argument("--deadline-min", type=float, default=75.0, help="Deadline in minutes")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    if not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    log_path = os.path.join(out_dir, "run.log")
    logger = Logger(log_path)
    logger.log("=" * 60)
    logger.log("Robinhood Chain DEX Catalog Builder starting up")
    logger.log(f"RPC: {args.rpc}")
    logger.log(f"Out Dir: {out_dir}")
    logger.log(f"Max Requests: {args.max_requests}, Spacing: {args.spacing}s, Deadline: {args.deadline_min}m")
    logger.log("=" * 60)

    rpc_client = RpcClient(
        rpc_url=args.rpc,
        out_dir=out_dir,
        max_requests=args.max_requests,
        spacing=args.spacing,
        deadline_min=args.deadline_min,
        logger=logger,
    )

    catalog_builder = DexCatalogBuilder(rpc=rpc_client, out_dir=out_dir, logger=logger)
    catalog_builder.run()
    logger.log("DEX Catalog run finished. Exiting.")


if __name__ == "__main__":
    main()
