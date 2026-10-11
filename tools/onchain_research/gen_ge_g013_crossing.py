#!/usr/bin/env python3
"""gen_ge_g013_crossing: One-off G013 Condition Crossing Observation for Morpho Blue.

Strict constraints & design principles:
- Strictly read-only, 0 real money, 0 new recurring fixed costs.
- No transactions, no signing, no touching private keys/bridges/nodes/production/cron/systemd.
- Free public RPC endpoints only:
    Ethereum: https://ethereum.publicnode.com
    Base: https://mainnet.base.org
- Global request rate <= 0.5 rps (interval >= 2.1s).
- Total HTTP calls <= 10000:
    Initialization/baseline: <= 1000 (actual baseline <= 100)
    ETH window: <= 4500
    Base window: <= 4500
- Every HTTP dispatch (including every retry attempt) enforces budget before call.
- Budget accounting persists from ledger.jsonl across restarts (old calls strictly accumulated).
- Complete raw response bodies persisted externally to .body files with relative pointers and SHA256.
- Response ID mismatch rejected. HTTP errors also persist raw bodies; timeout without body marked UNKNOWN.
- State-change-only notifications via t2-notify (T2_NAME=gen).
- Official EventsLib.sol event parameter layouts and topics/selectors dynamically computed via runtime Keccak.
- WithdrawCollateral: caller parsed from data[0:64], onBehalf from topic2, receiver from topic3.
- Real IRM borrowRateView queried on fixed block state; pure integer WadMath/Taylor compounding.
  If IRM unqueryable, hf_accrued marked UNKNOWN. No hardcoded APY, no float exp.
  Settled HF and accrued HF strictly separated; crossing evidence points to raw source.
- Log scanning preserves unbroken verified cursors; RPC gaps never skip missed ranges.
- Zero RPC during scheduler wait; window startup chain/bytecode verified upon window entry.
- Hard stop at 2026-10-23T03:05:00Z; cancel.marker supported; completed windows skipped on restart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

# -----------------------------------------------------------------------------
# Runtime Keccak-256 (Crypto.Hash with pure-Python 24-round sponge fallback)
# -----------------------------------------------------------------------------
try:
    from Crypto.Hash import keccak as _pycryptodome_keccak

    def keccak256(data: bytes) -> bytes:
        k = _pycryptodome_keccak.new(digest_bits=256)
        k.update(data)
        return k.digest()

except ImportError:
    _RC = [
        0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
        0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
        0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
        0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
        0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
        0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
    ]
    _ROT = [
        [0, 36, 3, 41, 18],
        [1, 44, 10, 45, 2],
        [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56],
        [27, 20, 39, 8, 14],
    ]
    _M = (1 << 64) - 1

    def _rol(x: int, n: int) -> int:
        n %= 64
        return ((x << n) | (x >> (64 - n))) & _M if n else x

    def _keccak_f(a: List[List[int]]) -> List[List[int]]:
        for rnd in range(24):
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= _RC[rnd]
        return a

    def keccak256(data: bytes) -> bytes:
        rate = 136
        msg = bytearray(data)
        msg.append(0x01)
        while len(msg) % rate:
            msg.append(0x00)
        msg[-1] |= 0x80
        state = [[0] * 5 for _ in range(5)]
        for off in range(0, len(msg), rate):
            block = msg[off:off + rate]
            for i in range(rate // 8):
                lane = int.from_bytes(block[i * 8:(i + 1) * 8], "little")
                x, y = i % 5, i // 5
                state[x][y] ^= lane
            state = _keccak_f(state)
        out = b""
        for i in range(4):
            x, y = i % 5, i // 5
            out += state[x][y].to_bytes(8, "little")
        return out[:32]


def compute_selector(signature: str) -> str:
    """Computes standard 4-byte EVM function selector: 0x + first 4 bytes of keccak256."""
    return "0x" + keccak256(signature.encode("utf-8"))[:4].hex()


def compute_topic0(signature: str) -> str:
    """Computes 32-byte event topic0 hash: 0x + 32 bytes of keccak256."""
    return "0x" + keccak256(signature.encode("utf-8")).hex()


# -----------------------------------------------------------------------------
# Protocol Constants, Selectors, and Event Signatures
# -----------------------------------------------------------------------------
WAD = 10 ** 18
ORACLE_PRICE_SCALE = 10 ** 36
VIRTUAL_SHARES = 10 ** 6
VIRTUAL_ASSETS = 1
LIQUIDATION_CURSOR = 0.3
MAX_LIF = 1.15

MORPHO_ADDR = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"

# Dynamic runtime selector calculation from official ABI signatures
SEL_MARKET = compute_selector("market(bytes32)")                                                                     # 0x5c60e39a
SEL_POSITION = compute_selector("position(bytes32,address)")                                                         # 0x93c52062
SEL_ID_TO_PARAMS = compute_selector("idToMarketParams(bytes32)")                                                     # 0x2c3c9157
SEL_PRICE = compute_selector("price()")                                                                              # 0xa035b1fe
SEL_BORROW_RATE_VIEW = compute_selector("borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))") # 0x8c00bf6b

# Dynamic runtime event topic0 calculation from official EventsLib.sol
TOPIC_LIQUIDATE = compute_topic0("Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)")
TOPIC_REPAY = compute_topic0("Repay(bytes32,address,address,uint256,uint256)")
TOPIC_SUPPLY_COLLATERAL = compute_topic0("SupplyCollateral(bytes32,address,address,uint256)")
TOPIC_WITHDRAW_COLLATERAL = compute_topic0("WithdrawCollateral(bytes32,address,address,address,uint256)")

DEFAULT_ETH_RPC = "https://ethereum.publicnode.com"
DEFAULT_BASE_RPC = "https://mainnet.base.org"

NOTIFIER_BIN = "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
T2_NAME = "gen"

DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ge_g013_crossing/out"

# Fixed Sample Definitions
SAMPLES: Dict[str, Dict[str, Any]] = {
    "ETH": {
        "key": "ETH",
        "pair": "ynETHx/msETH",
        "collateral_asset": "ynETHx",
        "borrow_asset": "msETH",
        "chain_id": 1,
        "market_id": "0xd2630c0ebf33ba83c82e8cd400a8e6345370238ca695ce58773b2d3e43de1b0a",
        "borrower": "0x14bCD9da052Cdc6fE0b9446d5a616D5b7B4d4550",
        "predicted_crossing_utc": "2026-10-12T01:58:35Z",
        "window_start_utc": "2026-10-11T22:58:35Z",
        "window_end_utc": "2026-10-12T04:58:35Z",
        "poll_interval_s": 120,
        "oracle_type": "monotonic_vault",
        "budget_limit": 4500,
        "env_rpc": "ETH_RPC_URL",
        "default_rpc": DEFAULT_ETH_RPC,
    },
    "BASE": {
        "key": "BASE",
        "pair": "USDe/USDC",
        "collateral_asset": "USDe",
        "borrow_asset": "USDC",
        "chain_id": 8453,
        "market_id": "0x54cf9be57fdfa6457a660991907434ff9d295c465a603a50126ff647d50b7354",
        "borrower": "0x60753E8622a6CFEA1Df449A9625a9778BB922b72",
        "predicted_crossing_utc": "2026-10-22T23:58:43Z",
        "window_start_utc": "2026-10-22T20:58:43Z",
        "window_end_utc": "2026-10-23T02:58:43Z",
        "poll_interval_s": 120,
        "oracle_type": "pure_fixed",
        "budget_limit": 4500,
        "env_rpc": "BASE_RPC_URL",
        "default_rpc": DEFAULT_BASE_RPC,
    },
}

ARMED_DEADLINE_UTC = "2026-10-11T22:50:00Z"
HARD_STOP_UTC = "2026-10-23T03:05:00Z"

TOTAL_BUDGET_MAX = 10000
INIT_BUDGET_MAX = 1000


# -----------------------------------------------------------------------------
# Time & Notification Utilities
# -----------------------------------------------------------------------------
def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


_LAST_NOTIFIED_STATE: Optional[str] = None


def send_notify(msg: str, state_key: Optional[str] = None) -> bool:
    """Send notification via t2-notify (T2_NAME=gen) only on state transitions/anomalies."""
    global _LAST_NOTIFIED_STATE
    dedup_key = state_key or msg
    if _LAST_NOTIFIED_STATE == dedup_key:
        return True
    _LAST_NOTIFIED_STATE = dedup_key

    if not os.path.exists(NOTIFIER_BIN) or not os.access(NOTIFIER_BIN, os.X_OK):
        print(f"[NOTIFY_LOCAL_FALLBACK] {msg}")
        return False
    try:
        env = os.environ.copy()
        env["T2_NAME"] = T2_NAME
        res = subprocess.run([NOTIFIER_BIN, msg], env=env, capture_output=True, text=True, timeout=10)
        return res.returncode == 0
    except Exception as e:
        print(f"[NOTIFY_ERROR] {e}")
        return False


# -----------------------------------------------------------------------------
# Morpho Math & Pure Integer Taylor Accrual
# -----------------------------------------------------------------------------
def calc_lif(lltv_wad: int) -> float:
    """LIF = min(MAX_LIF, 1 / (1 - LIQUIDATION_CURSOR * (1 - LLTV)))."""
    lltv = (lltv_wad / 1e18) if lltv_wad > 1e10 else float(lltv_wad)
    denom = 1.0 - LIQUIDATION_CURSOR * (1.0 - lltv)
    if denom <= 0:
        return MAX_LIF
    return min(MAX_LIF, 1.0 / denom)


def to_assets_up(shares: int, total_assets: int, total_shares: int) -> int:
    """Morpho SharesMathLib.toAssetsUp: mulDivUp(shares, totalAssets + 1, totalShares + 1e6)."""
    num = shares * (total_assets + VIRTUAL_ASSETS)
    den = total_shares + VIRTUAL_SHARES
    return (num + den - 1) // den


def to_shares_up(assets: int, total_assets: int, total_shares: int) -> int:
    """Morpho SharesMathLib.toSharesUp: mulDivUp(assets, totalShares + 1e6, totalAssets + 1)."""
    num = assets * (total_shares + VIRTUAL_SHARES)
    den = total_assets + VIRTUAL_ASSETS
    return (num + den - 1) // den


def to_assets_down(shares: int, total_assets: int, total_shares: int) -> int:
    """Morpho SharesMathLib.toAssetsDown: mulDivDown(shares, totalAssets + 1, totalShares + 1e6)."""
    num = shares * (total_assets + VIRTUAL_ASSETS)
    den = total_shares + VIRTUAL_SHARES
    return num // den


def w_mul_down(x: int, y: int) -> int:
    """Solidity Math.mulDivDown with WAD scale: (x * y) / 1e18."""
    return (x * y) // WAD


def w_taylor_compounded(rate_per_sec_wad: int, elapsed_seconds: int) -> int:
    """Morpho Blue MathLib.wTaylorCompounded pure integer 3rd-order Taylor expansion:

    Calculates (e^(rate * dt) - 1) in WAD:
    x = rate * dt
    return x + (x^2 / 2*WAD) + (x^3 / 6*WAD^2)
    Zero float approximations used.
    """
    if rate_per_sec_wad <= 0 or elapsed_seconds <= 0:
        return 0
    x = rate_per_sec_wad * elapsed_seconds
    x2 = w_mul_down(x, x)
    x3 = w_mul_down(x2, x)
    return x + (x2 // 2) + (x3 // 6)


def calc_max_borrow(collateral: int, price: int, lltv_wad: int) -> int:
    """Morpho._isHealthy maxBorrow: (col * price / 1e36) * lltv / 1e18 with floor."""
    col_quoted = (collateral * price) // ORACLE_PRICE_SCALE
    return (col_quoted * lltv_wad) // WAD


def is_position_healthy(collateral: int, borrow_shares: int, total_assets: int, total_shares: int,
                        price: int, lltv_wad: int) -> Tuple[bool, int, int]:
    """True if maxBorrow >= borrowed."""
    if borrow_shares == 0:
        return True, 0, 0
    borrowed = to_assets_up(borrow_shares, total_assets, total_shares)
    max_b = calc_max_borrow(collateral, price, lltv_wad)
    return max_b >= borrowed, max_b, borrowed


def accrue_borrow_interest_integer(total_borrow_assets: int, total_borrow_shares: int,
                                   rate_per_sec_wad: int, dt_seconds: int) -> Tuple[int, int]:
    """Simulates borrow interest accrual to timestamp using pure integer Morpho Taylor compound.

    Fee in Morpho mints supply shares to feeRecipient; totalBorrowShares remains unchanged.
    """
    if dt_seconds <= 0 or rate_per_sec_wad <= 0:
        return total_borrow_assets, total_borrow_shares
    factor = w_taylor_compounded(rate_per_sec_wad, dt_seconds)
    interest = w_mul_down(total_borrow_assets, factor)
    return total_borrow_assets + interest, total_borrow_shares


# -----------------------------------------------------------------------------
# ABI Decoders
# -----------------------------------------------------------------------------
def decode_market(hex_str: Optional[str]) -> Optional[Dict[str, int]]:
    if not isinstance(hex_str, str) or len(hex_str) < 2 + 64 * 6:
        return None
    w = lambda i: int(hex_str[2 + i * 64: 2 + (i + 1) * 64], 16)
    return {
        "totalSupplyAssets": w(0),
        "totalSupplyShares": w(1),
        "totalBorrowAssets": w(2),
        "totalBorrowShares": w(3),
        "lastUpdate": w(4),
        "fee": w(5)
    }


def decode_position(hex_str: Optional[str]) -> Optional[Dict[str, int]]:
    if not isinstance(hex_str, str) or len(hex_str) < 2 + 64 * 3:
        return None
    w = lambda i: int(hex_str[2 + i * 64: 2 + (i + 1) * 64], 16)
    return {
        "supplyShares": w(0),
        "borrowShares": w(1),
        "collateral": w(2)
    }


def decode_params(hex_str: Optional[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(hex_str, str) or len(hex_str) < 2 + 64 * 5:
        return None
    w = lambda i: int(hex_str[2 + i * 64: 2 + (i + 1) * 64], 16)
    return {
        "loanToken": "0x" + hex_str[2 + 24: 2 + 64].lower(),
        "collateralToken": "0x" + hex_str[2 + 64 + 24: 2 + 128].lower(),
        "oracle": "0x" + hex_str[2 + 128 + 24: 2 + 192].lower(),
        "irm": "0x" + hex_str[2 + 192 + 24: 2 + 256].lower(),
        "lltv": w(4)
    }


def clean_address(val: Any) -> str:
    if not isinstance(val, str):
        return "UNKNOWN"
    s = val.lower().replace("0x", "")
    if len(s) >= 40:
        return "0x" + s[-40:]
    return "0x" + s.zfill(40)


# -----------------------------------------------------------------------------
# RPC Client with Persistent Ledger Recovery & Pre/Post Body Accounting
# -----------------------------------------------------------------------------
class RPCClient:
    def __init__(self, out_dir: str, eth_rpc: str, base_rpc: str, min_interval_s: float = 2.1):
        self.out_dir = out_dir
        self.eth_rpc = eth_rpc
        self.base_rpc = base_rpc
        self.min_interval_s = min_interval_s
        self.last_call_time = time.time()

        self.run_id = f"run_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        self.seq = 0

        self.total_http_count = 0
        self.window_http_counts = {"INIT": 0, "ETH": 0, "BASE": 0}
        self.current_window = "INIT"

        self.ledger_path = os.path.join(out_dir, "ledger.jsonl")
        self.raw_path = os.path.join(out_dir, "raw_responses.jsonl")
        self.bodies_dir = os.path.join(out_dir, "bodies")
        os.makedirs(self.bodies_dir, exist_ok=True)

        self._recover_counts_from_ledger()

    def _recover_counts_from_ledger(self) -> None:
        """Restores persisted budget consumption across restarts without resetting to zero."""
        if not os.path.exists(self.ledger_path):
            return
        try:
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        self.total_http_count += 1
                        win = rec.get("window", "INIT")
                        self.window_http_counts[win] = self.window_http_counts.get(win, 0) + 1
                    except Exception:
                        pass
            print(f"[{utc_now_str()}] Recovered ledger counts: total={self.total_http_count}, "
                  f"windows={self.window_http_counts}")
        except Exception as e:
            print(f"[{utc_now_str()}] Warning: failed recovering ledger: {e}")

        journal = os.path.join(self.out_dir, "dispatch_journal.jsonl")
        if os.path.exists(journal):
            completed = set()
            if os.path.exists(self.ledger_path):
                with open(self.ledger_path) as f:
                    completed = {json.loads(line).get("attempt_id") for line in f if line.strip()}
            with open(journal) as f:
                for line in f:
                    rec = json.loads(line)
                    if rec["attempt_id"] not in completed:
                        self.total_http_count += 1
                        win = rec["window"]
                        self.window_http_counts[win] = self.window_http_counts.get(win, 0) + 1

    def set_window(self, win: str) -> None:
        self.current_window = win
        if win not in self.window_http_counts:
            self.window_http_counts[win] = 0

    def rpc_endpoint(self, chain_id: int) -> str:
        return self.eth_rpc if chain_id == 1 else self.base_rpc

    def _save_body(self, body_bytes: bytes, sha256_hex: str) -> str:
        """Saves raw response body bytes to external .body file and returns relative pointer."""
        filename = f"{sha256_hex}.body"
        target_path = os.path.join(self.bodies_dir, filename)
        if not os.path.exists(target_path):
            try:
                with open(target_path, "wb") as f:
                    f.write(body_bytes)
            except Exception as e:
                print(f"[BODY_SAVE_ERROR] {e}")
        return os.path.relpath(target_path, self.out_dir)

    def call(self, chain_id: int, method: str, params: List[Any],
             max_retries: int = 1) -> Tuple[Optional[Any], Optional[str]]:
        """Executes JSON-RPC call with strict pre-call budget checks on EVERY attempt.

        Guarantees:
        - Budget limit verified BEFORE dispatching each HTTP attempt (no 999->1001 or 9999->10001).
        - Raw response body bytes written to .body file with relative pointer & SHA256.
        - Response ID mismatch rejected.
        - HTTP error bodies also read and saved.
        - Timeout without body recorded as UNKNOWN.
        """
        endpoint = self.rpc_endpoint(chain_id)
        req_id = int(time.time() * 1000) % 1000000

        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        payload_bytes = json.dumps(payload).encode("utf-8")
        req_sha256 = hashlib.sha256(payload_bytes).hexdigest()

        retries = 0
        last_error = None

        while retries <= max_retries:
            current_win = self.current_window
            win_count = self.window_http_counts.get(current_win, 0)
            win_limit = INIT_BUDGET_MAX if current_win == "INIT" else 4500

            # STRICT PRE-DISPATCH BUDGET CHECK
            if self.total_http_count >= TOTAL_BUDGET_MAX:
                return None, "TOTAL_BUDGET_EXCEEDED"
            if win_count >= win_limit:
                return None, f"WINDOW_BUDGET_EXCEEDED_{current_win}"

            # Strict global rate limiter (interval >= 2.1s)
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < self.min_interval_s:
                time.sleep(self.min_interval_s - elapsed)

            self.last_call_time = time.time()
            self.total_http_count += 1
            self.window_http_counts[current_win] += 1
            self.seq += 1
            attempt_id = f"{self.run_id}_{self.seq:06d}"

            ts_utc = utc_now_str()
            with open(os.path.join(self.out_dir, "dispatch_journal.jsonl"), "a") as journal:
                journal.write(json.dumps({"attempt_id": attempt_id, "window": current_win,
                    "request_utc": ts_utc, "chain_id": chain_id, "method": method,
                    "params": params, "request_id": req_id}) + "\n")
                journal.flush()
                os.fsync(journal.fileno())
            req = urllib.request.Request(
                endpoint,
                data=payload_bytes,
                headers={"Content-Type": "application/json", "User-Agent": "ge-g013-crossing/2.0"}
            )

            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    resp_bytes = resp.read()
                    http_status = resp.status

                resp_sha256 = hashlib.sha256(resp_bytes).hexdigest()
                body_pointer = self._save_body(resp_bytes, resp_sha256)

                try:
                    resp_obj = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                except Exception as parse_err:
                    err_msg = f"MALFORMED_JSON_RESPONSE: {parse_err}"
                    self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                        req_sha256, None, resp_sha256, body_pointer, http_status, err_msg)
                    return None, err_msg

                resp_id = resp_obj.get("id")

                # REJECT RESPONSE ID MISMATCH
                if resp_id != req_id:
                    err_msg = f"RESPONSE_ID_MISMATCH (expected {req_id}, got {resp_id})"
                    self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                        req_sha256, resp_id, resp_sha256, body_pointer, http_status, err_msg)
                    return None, err_msg

                # Record raw response summary
                with open(self.raw_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "ts_utc": ts_utc,
                        "attempt_id": attempt_id,
                        "chain_id": chain_id,
                        "endpoint": endpoint,
                        "method": method,
                        "req_sha256": req_sha256,
                        "resp_sha256": resp_sha256,
                        "body_pointer": body_pointer,
                        "request_id": req_id,
                        "response_id": resp_id,
                        "raw_snippet": str(resp_obj)[:200]
                    }) + "\n")

                if "error" in resp_obj:
                    err_msg = str(resp_obj["error"])
                    self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                        req_sha256, resp_id, resp_sha256, body_pointer, http_status, err_msg)
                    if "429" in err_msg or "rate limit" in err_msg.lower():
                        return None, "429_RATE_LIMITED"
                    return None, err_msg

                self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                    req_sha256, resp_id, resp_sha256, body_pointer, http_status, None)
                return resp_obj.get("result"), None

            except urllib.error.HTTPError as e:
                http_status = e.code
                last_error = f"HTTP_{e.code}"
                try:
                    err_body = e.read()
                    err_sha256 = hashlib.sha256(err_body).hexdigest()
                    body_pointer = self._save_body(err_body, err_sha256)
                except Exception:
                    err_sha256 = "UNKNOWN"
                    body_pointer = "UNKNOWN"

                self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                    req_sha256, None, err_sha256, body_pointer, http_status, last_error)

                if e.code == 429:
                    return None, "429_RATE_LIMITED"
                retries += 1

            except Exception as e:
                last_error = str(e)
                # Network timeout or failure without body
                self._record_ledger(ts_utc, attempt_id, chain_id, endpoint, method, params, req_id,
                                    req_sha256, None, "UNKNOWN", "UNKNOWN", 0, last_error)
                retries += 1

        return None, last_error or "UNKNOWN_RPC_ERROR"

    def _record_ledger(self, ts_utc: str, attempt_id: str, chain_id: int, endpoint: str, method: str,
                       params: List[Any], req_id: int, req_sha256: str, resp_id: Any,
                       resp_sha256: str, body_pointer: str, http_status: int, error: Optional[str]) -> None:
        rec = {
            "ts_utc": ts_utc,
            "attempt_id": attempt_id,
            "chain_id": chain_id,
            "endpoint": endpoint,
            "method": method,
            "params": params,
            "request_id": req_id,
            "request_sha256": req_sha256,
            "response_id": resp_id,
            "response_sha256": resp_sha256,
            "body_pointer": body_pointer,
            "http_status": http_status,
            "error": error,
            "window": self.current_window,
            "http_count_window": self.window_http_counts[self.current_window],
            "http_count_total": self.total_http_count,
            "total_budget_remaining": TOTAL_BUDGET_MAX - self.total_http_count
        }
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


# -----------------------------------------------------------------------------
# On-Chain State Reading with Fixed Block Binding & Real IRM
# -----------------------------------------------------------------------------
def verify_chain_and_code(client: RPCClient, sample: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Checks chainId matches and Morpho contract bytecode exists."""
    cid = sample["chain_id"]
    res, err = client.call(cid, "eth_chainId", [])
    if err or not res:
        return False, f"eth_chainId failed: {err}"
    actual_cid = int(res, 16)
    if actual_cid != cid:
        return False, f"chainId mismatch: expected {cid}, got {actual_cid}"

    code_res, code_err = client.call(cid, "eth_getCode", [MORPHO_ADDR, "latest"])
    if code_err or not code_res or code_res == "0x":
        return False, f"Morpho getCode failed or empty: {code_err}"

    return True, None


def read_sample_state(client: RPCClient, sample: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Reads latest block, market, position, params, oracle price, and real IRM rate on fixed block."""
    cid = sample["chain_id"]
    mid = sample["market_id"]
    borrower = sample["borrower"]

    # 1. Get latest block header to bind all subsequent calls to identical block number & hash
    blk_res, blk_err = client.call(cid, "eth_getBlockByNumber", ["latest", False])
    if blk_err or not blk_res:
        return None, f"eth_getBlockByNumber failed: {blk_err}"
    block_num = int(blk_res["number"], 16)
    block_hash = blk_res.get("hash", "UNKNOWN")
    block_ts = int(blk_res["timestamp"], 16)
    block_hex = hex(block_num)

    # 2. Call market(bytes32)
    mid_clean = mid[2:] if mid.startswith("0x") else mid
    m_raw, m_err = client.call(cid, "eth_call", [{"to": MORPHO_ADDR, "data": SEL_MARKET + mid_clean}, block_hex])
    if m_err or not m_raw:
        return None, f"market call failed: {m_err}"
    m_dec = decode_market(m_raw)
    if not m_dec:
        return None, "market decode failed"

    # 3. Call position(bytes32,address)
    u_hex = borrower[2:].lower().zfill(64)
    pos_raw, pos_err = client.call(cid, "eth_call", [
        {"to": MORPHO_ADDR, "data": SEL_POSITION + mid_clean + u_hex},
        block_hex
    ])
    if pos_err or not pos_raw:
        return None, f"position call failed: {pos_err}"
    pos_dec = decode_position(pos_raw)
    if not pos_dec:
        return None, "position decode failed"

    # 4. Call idToMarketParams(bytes32)
    param_raw, param_err = client.call(cid, "eth_call", [
        {"to": MORPHO_ADDR, "data": SEL_ID_TO_PARAMS + mid_clean},
        block_hex
    ])
    if param_err or not param_raw:
        return None, f"idToMarketParams call failed: {param_err}"
    params_dec = decode_params(param_raw)
    if not params_dec:
        return None, "params decode failed"

    # 5. Call oracle.price()
    oracle_addr = params_dec["oracle"]
    price_raw, price_err = client.call(cid, "eth_call", [
        {"to": oracle_addr, "data": SEL_PRICE},
        block_hex
    ])
    if price_err or not price_raw or len(price_raw) < 66:
        return None, f"oracle.price call failed: {price_err}"
    price_val = int(price_raw, 16)

    # 6. Read real IRM borrowRateView on fixed block
    irm_addr = params_dec["irm"]
    borrow_rate_wad: Optional[int] = None
    borrow_rate_err: Optional[str] = None

    if irm_addr == "0x0000000000000000000000000000000000000000":
        borrow_rate_wad = 0
    else:
        # Build calldata for IRM.borrowRateView(marketParams, market)
        # marketParams: 5 words (offset 2..2+5*64)
        # market: 6 words (offset 2..2+6*64)
        irm_calldata = SEL_BORROW_RATE_VIEW + param_raw[2:2 + 5 * 64] + m_raw[2:2 + 6 * 64]
        rate_res, r_err = client.call(cid, "eth_call", [{"to": irm_addr, "data": irm_calldata}, block_hex])
        if r_err and "429" in r_err:
            return None, "429_RATE_LIMITED"
        if r_err or not rate_res or len(rate_res) < 66:
            borrow_rate_err = f"irm.borrowRateView failed: {r_err}"
        else:
            try:
                borrow_rate_wad = int(rate_res, 16)
            except Exception as e:
                borrow_rate_err = f"irm.borrowRateView parse error: {e}"

    lltv_wad = params_dec["lltv"]
    lif = calc_lif(lltv_wad)

    # 7. Calculate settled Health Factor
    col = pos_dec["collateral"]
    bs = pos_dec["borrowShares"]
    healthy_settled, max_b, borrowed_settled = is_position_healthy(
        col, bs, m_dec["totalBorrowAssets"], m_dec["totalBorrowShares"], price_val, lltv_wad
    )
    hf_settled = (max_b / borrowed_settled) if borrowed_settled > 0 else (999.0 if bs == 0 else 0.0)

    # 8. Calculate accurate accrued Health Factor via pure integer WadMath/Taylor
    dt_seconds = max(0, block_ts - m_dec["lastUpdate"])
    if borrow_rate_wad is not None:
        accrued_tba, accrued_tbs = accrue_borrow_interest_integer(
            m_dec["totalBorrowAssets"], m_dec["totalBorrowShares"], borrow_rate_wad, dt_seconds
        )
        borrowed_accrued = to_assets_up(bs, accrued_tba, accrued_tbs) if bs > 0 else 0
        hf_accrued: Any = (max_b / borrowed_accrued) if borrowed_accrued > 0 else (999.0 if bs == 0 else 0.0)
        accrued_details: Dict[str, Any] = {
            "dt_seconds": dt_seconds,
            "borrow_rate_wad": str(borrow_rate_wad),
            "accrued_total_borrow_assets": str(accrued_tba),
            "accrued_total_borrow_shares": str(accrued_tbs),
            "borrowed_assets": str(borrowed_accrued),
            "hf": hf_accrued,
            "status": "CALCULATED_INTEGER_TAYLOR",
            "label": "[accurate_accrued]"
        }
    else:
        accrued_details = {
            "dt_seconds": dt_seconds,
            "borrow_rate_wad": "UNKNOWN",
            "accrued_total_borrow_assets": "UNKNOWN",
            "accrued_total_borrow_shares": "UNKNOWN",
            "borrowed_assets": "UNKNOWN",
            "hf": "UNKNOWN",
            "status": f"UNKNOWN_RATE ({borrow_rate_err})",
            "label": "[accurate_accrued]"
        }

    return {
        "sample": sample["key"],
        "chain_id": cid,
        "market_id": mid,
        "borrower": borrower,
        "block_number": block_num,
        "block_hash": block_hash,
        "block_timestamp": block_ts,
        "block_utc": datetime.fromtimestamp(block_ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ts_utc": utc_now_str(),
        "market": m_dec,
        "position": pos_dec,
        "params": params_dec,
        "oracle_price": str(price_val),
        "lltv_wad": str(lltv_wad),
        "lif": lif,
        "onchain_settled": {
            "borrowed_assets": str(borrowed_settled),
            "max_borrow_assets": str(max_b),
            "hf": hf_settled,
            "label": "[onchain_settled]"
        },
        "accurate_accrued": accrued_details
    }, None


# -----------------------------------------------------------------------------
# Official EventsLib Log Parser & Continuous Cursor Scanning
# -----------------------------------------------------------------------------
def parse_event_log(log: Dict[str, Any], target_market_id: str, target_borrower: str) -> Optional[Dict[str, Any]]:
    """Strictly parses event log matching official Morpho Blue EventsLib.sol specification.

    Layouts:
    1. Liquidate:
       topics: [topic0, id, caller, borrower]
       data: [repaidAssets, repaidShares, seizedAssets, badDebtAssets, badDebtShares]
    2. Repay:
       topics: [topic0, id, caller, onBehalf]
       data: [assets, shares]
    3. SupplyCollateral:
       topics: [topic0, id, caller, onBehalf]
       data: [assets]
    4. WithdrawCollateral:
       topics: [topic0, id, onBehalf, receiver]
       data: [caller (data 0..64), assets (data 64..128)]
    """
    if log.get("removed"):
        return None

    address = (log.get("address") or "").lower()
    if address != MORPHO_ADDR.lower():
        return None

    topics = log.get("topics") or []
    if len(topics) < 2:
        return None

    t0 = topics[0].lower()
    m_id = topics[1].lower()
    if m_id != target_market_id.lower():
        return None

    data_hex = (log.get("data") or "").replace("0x", "")
    target_b = target_borrower.lower()

    if t0 == TOPIC_LIQUIDATE.lower():
        if len(topics) < 4 or len(data_hex) < 320:
            return None
        caller = clean_address(topics[2])
        borrower = clean_address(topics[3])
        if borrower.lower() != target_b:
            return None
        return {
            "event_type": "Liquidate",
            "market_id": m_id,
            "caller": caller,
            "borrower": borrower,
            "details": {
                "repaidAssets": int(data_hex[0:64], 16),
                "repaidShares": int(data_hex[64:128], 16),
                "seizedAssets": int(data_hex[128:192], 16),
                "badDebtAssets": int(data_hex[192:256], 16),
                "badDebtShares": int(data_hex[256:320], 16)
            }
        }

    elif t0 == TOPIC_REPAY.lower():
        if len(topics) < 4 or len(data_hex) < 128:
            return None
        caller = clean_address(topics[2])
        on_behalf = clean_address(topics[3])
        if on_behalf.lower() != target_b:
            return None
        return {
            "event_type": "Repay",
            "market_id": m_id,
            "caller": caller,
            "borrower": on_behalf,
            "details": {
                "assets": int(data_hex[0:64], 16),
                "shares": int(data_hex[64:128], 16)
            }
        }

    elif t0 == TOPIC_SUPPLY_COLLATERAL.lower():
        if len(topics) < 4 or len(data_hex) < 64:
            return None
        caller = clean_address(topics[2])
        on_behalf = clean_address(topics[3])
        if on_behalf.lower() != target_b:
            return None
        return {
            "event_type": "SupplyCollateral",
            "market_id": m_id,
            "caller": caller,
            "borrower": on_behalf,
            "details": {
                "assets": int(data_hex[0:64], 16)
            }
        }

    elif t0 == TOPIC_WITHDRAW_COLLATERAL.lower():
        # Official EventsLib: caller is non-indexed in data[0:64]!
        # topics: [topic0, id, onBehalf, receiver]
        if len(topics) < 4 or len(data_hex) < 128:
            return None
        on_behalf = clean_address(topics[2])
        receiver = clean_address(topics[3])
        caller = clean_address(data_hex[0:64])
        if on_behalf.lower() != target_b:
            return None
        return {
            "event_type": "WithdrawCollateral",
            "market_id": m_id,
            "caller": caller,
            "borrower": on_behalf,
            "receiver": receiver,
            "details": {
                "receiver": receiver,
                "assets": int(data_hex[64:128], 16)
            }
        }

    return None


def scan_events_continuous(client: RPCClient, sample: Dict[str, Any], from_block: int,
                           to_block: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, Optional[str]]:
    """Polls logs on Morpho contract continuously from from_block to to_block without skipping gaps.

    Returns: (detected_events, coverage_gaps, highest_verified_block, error)
    If RPC fails on a sub-range, highest_verified_block stops at the end of the last successful range.
    """
    cid = sample["chain_id"]
    mid = sample["market_id"]
    target_borrower = sample["borrower"].lower()
    mid_topic = mid.lower()

    detected_events: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    seen_log_keys: Set[Tuple[str, int]] = set()

    highest_verified = from_block - 1

    topics_to_scan = [
        ("Liquidate", TOPIC_LIQUIDATE),
        ("Repay", TOPIC_REPAY),
        ("SupplyCollateral", TOPIC_SUPPLY_COLLATERAL),
        ("WithdrawCollateral", TOPIC_WITHDRAW_COLLATERAL)
    ]

    # Query logs in chunked contiguous range
    step = 2000
    cur_start = from_block
    while cur_start <= to_block:
        cur_end = min(to_block, cur_start + step - 1)
        subrange_ok = True

        for evt_name, topic0 in topics_to_scan:
            log_filter = {
                "address": MORPHO_ADDR,
                "fromBlock": hex(cur_start),
                "toBlock": hex(cur_end),
                "topics": [topic0, mid_topic]
            }
            res, err = client.call(cid, "eth_getLogs", [log_filter])
            if err:
                subrange_ok = False
                gaps.append({
                    "ts_utc": utc_now_str(),
                    "chain_id": cid,
                    "sample": sample["key"],
                    "event_type": evt_name,
                    "from_block": cur_start,
                    "to_block": cur_end,
                    "error": err,
                    "coverage_status": "GAP_RECORDED"
                })
                if "429" in err:
                    return detected_events, gaps, highest_verified, "429_RATE_LIMITED"
                break

            if isinstance(res, list):
                for log in res:
                    tx_hash = log.get("transactionHash", "UNKNOWN")
                    log_idx = int(log.get("logIndex", "0x0"), 16)
                    key = (tx_hash, log_idx)
                    if key in seen_log_keys:
                        continue
                    seen_log_keys.add(key)

                    parsed = parse_event_log(log, mid, target_borrower)
                    if not parsed:
                        continue

                    blk_num = int(log.get("blockNumber", "0x0"), 16)
                    blk_hash = log.get("blockHash", "UNKNOWN")

                    # Fetch Transaction Receipt to bind exact execution cost and identities
                    rcpt_res, rcpt_err = client.call(cid, "eth_getTransactionReceipt", [tx_hash])
                    tx_index: Any = "UNKNOWN"
                    gas_used: Any = "UNKNOWN"
                    eff_gas_price: Any = "UNKNOWN"
                    tx_from: Any = "UNKNOWN"

                    if rcpt_err and "429" in rcpt_err:
                        return detected_events, gaps, highest_verified, "429_RATE_LIMITED"
                    receipt_bound = (isinstance(rcpt_res, dict) and not rcpt_err and
                        rcpt_res.get("transactionHash", "").lower() == tx_hash.lower() and
                        rcpt_res.get("blockHash", "").lower() == str(blk_hash).lower() and
                        int(rcpt_res.get("blockNumber", "-1"), 16) == blk_num and
                        rcpt_res.get("status") == "0x1" and
                        any(all(other.get(k) == log.get(k) for k in
                            ("address", "topics", "data", "logIndex", "transactionHash", "blockHash"))
                            for other in rcpt_res.get("logs", [])))
                    if receipt_bound:
                        tx_index = int(rcpt_res["transactionIndex"], 16) if rcpt_res.get("transactionIndex") else "UNKNOWN"
                        gas_used = int(rcpt_res["gasUsed"], 16) if rcpt_res.get("gasUsed") else "UNKNOWN"
                        eff_gas_price = int(rcpt_res["effectiveGasPrice"], 16) if rcpt_res.get("effectiveGasPrice") else "UNKNOWN"
                        tx_from = rcpt_res.get("from", "UNKNOWN")
                    else:
                        gaps.append({
                            "ts_utc": utc_now_str(),
                            "chain_id": cid,
                            "tx_hash": tx_hash,
                            "error": f"receipt_unbound_or_failed: {rcpt_err}",
                            "coverage_status": "RECEIPT_GAP"
                        })

                    parsed.update({
                        "ts_utc": utc_now_str(),
                        "chain_id": cid,
                        "block_number": blk_num,
                        "block_hash": blk_hash,
                        "log_index": log_idx,
                        "tx_hash": tx_hash,
                        "transaction_index": tx_index,
                        "gas_used": gas_used,
                        "effective_gas_price": eff_gas_price,
                        "tx_from": tx_from,
                        "is_self_action": (parsed["caller"].lower() == target_borrower.lower())
                    })
                    detected_events.append(parsed)

        if not subrange_ok:
            # DO NOT ADVANCE CURSOR PAST UNVERIFIED RANGE
            print(f"[{utc_now_str()}] Log gap encountered on [{cur_start}, {cur_end}]. Halting cursor advancement.")
            break

        highest_verified = cur_end
        cur_start = cur_end + 1

    return detected_events, gaps, highest_verified, None


# -----------------------------------------------------------------------------
# State Management & Cancellation Marker
# -----------------------------------------------------------------------------
def load_state(out_dir: str) -> Dict[str, Any]:
    st_path = os.path.join(out_dir, "state.json")
    if os.path.exists(st_path):
        try:
            with open(st_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "status": "INITIALIZED",
        "baseline_done": False,
        "eth_window_status": "PENDING",
        "base_window_status": "PENDING",
        "first_hf_le_1_eth": None,
        "first_hf_le_1_base": None,
        "last_checked_block_eth": None,
        "last_checked_block_base": None,
        "missing_ranges_eth": [],
        "missing_ranges_base": []
    }


def save_state(out_dir: str, state: Dict[str, Any]) -> None:
    st_path = os.path.join(out_dir, "state.json")
    state["updated_at_utc"] = utc_now_str()
    with open(st_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def is_cancel_requested(out_dir: str, marker_file: Optional[str] = None) -> bool:
    target = marker_file or os.path.join(out_dir, "cancel.marker")
    return os.path.exists(target)


def generate_sha256_manifest(out_dir: str) -> None:
    manifest_lines = []
    for root, _, files in os.walk(out_dir):
        for fn in sorted(files):
            if fn == "SHA256SUMS.txt":
                continue
            fp = os.path.join(root, fn)
            try:
                with open(fp, "rb") as f:
                    h = hashlib.sha256(f.read()).hexdigest()
                rel = os.path.relpath(fp, out_dir)
                manifest_lines.append(f"{h}  {rel}")
            except Exception:
                pass
    manifest_path = os.path.join(out_dir, "SHA256SUMS.txt")
    with open(manifest_path, "w", encoding="utf-8") as f:
        f.write("\n".join(manifest_lines) + "\n")


# -----------------------------------------------------------------------------
# Primary Workflows
# -----------------------------------------------------------------------------
def run_baseline(client: RPCClient, out_dir: str) -> Dict[str, Any]:
    """Runs bounded read-only baseline for both samples (<= 100 new HTTP calls)."""
    print(f"[{utc_now_str()}] Starting baseline observation for ETH and Base samples...")
    client.set_window("INIT")
    state = load_state(out_dir)

    results = {}
    for key, sample in SAMPLES.items():
        ok, v_err = verify_chain_and_code(client, sample)
        if not ok:
            print(f"Verification error for {key}: {v_err}")
            results[key] = {"error": v_err}
            continue

        s_state, s_err = read_sample_state(client, sample)
        if s_err or not s_state:
            print(f"Read error for {key}: {s_err}")
            results[key] = {"error": s_err}
            continue

        results[key] = s_state
        state[f"last_checked_block_{key.lower()}"] = s_state["block_number"]

        # Track first settled HF <= 1.0 (with disclaimer: not proof of liquidation on its own)
        if isinstance(s_state.get("accurate_accrued", {}).get("hf"), (int, float)) and s_state["accurate_accrued"]["hf"] <= 1.0 and state.get(f"first_hf_le_1_{key.lower()}") is None:
            state[f"first_hf_le_1_{key.lower()}"] = s_state["block_number"]

    state["baseline_done"] = True
    save_state(out_dir, state)

    baseline_report_path = os.path.join(out_dir, "baseline_report.json")
    report_data = {
        "generated_utc": utc_now_str(),
        "http_calls_total_accumulated": client.total_http_count,
        "http_calls_window_init": client.window_http_counts["INIT"],
        "samples": results
    }
    with open(baseline_report_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)

    generate_sha256_manifest(out_dir)
    print(f"[{utc_now_str()}] Baseline finished. Cumulative HTTP total: {client.total_http_count} / {TOTAL_BUDGET_MAX}.")
    return results


def run_window_polling(client: RPCClient, sample_key: str, out_dir: str,
                       mock_time_fn=None, sleep_fn=time.sleep) -> str:
    """Executes observation window polling for a single sample."""
    sample = SAMPLES[sample_key]
    client.set_window(sample_key)
    state = load_state(out_dir)

    win_start_ts = parse_utc(sample["window_start_utc"])
    win_end_ts = parse_utc(sample["window_end_utc"])
    hard_stop_ts = parse_utc(HARD_STOP_UTC)
    interval = sample["poll_interval_s"]

    obs_path = os.path.join(out_dir, "observations.jsonl")
    events_path = os.path.join(out_dir, "events.jsonl")
    gaps_path = os.path.join(out_dir, "coverage_gaps.jsonl")

    # Strictly do not poll before window_start_utc
    get_t = mock_time_fn or time.time
    if get_t() < win_start_ts:
        print(f"[{utc_now_str()}] Window {sample_key} poll invoked before start time. Aborting call.")
        return "BEFORE_WINDOW_START"

    # Startup chain & bytecode verification on window entry
    ok, v_err = verify_chain_and_code(client, sample)
    if not ok:
        send_notify(f"[STARTUP_ERROR] Window {sample_key} startup check failed: {v_err}")
        state[f"{sample_key.lower()}_window_status"] = "STARTUP_FAILED"
        save_state(out_dir, state)
        return "STARTUP_FAILED"

    cursor = state.get(f"last_checked_block_{sample_key.lower()}")

    print(f"[{utc_now_str()}] Entering polling window for {sample_key} "
          f"({sample['window_start_utc']} to {sample['window_end_utc']})...")

    while True:
        if is_cancel_requested(out_dir):
            print(f"[{utc_now_str()}] Cancellation marker detected. Exiting window {sample_key}.")
            return "CANCELLED"

        now_ts = get_t()
        if now_ts >= win_end_ts or now_ts >= hard_stop_ts:
            print(f"[{utc_now_str()}] Window {sample_key} reached end or hard stop timestamp.")
            break

        # Read latest sample state on fixed block
        s_state, s_err = read_sample_state(client, sample)
        if s_err:
            if "429" in s_err:
                send_notify(f"[429_ABORT] Window {sample_key} halted due to 429 rate limit.", state_key=f"429_{sample_key}")
                state[f"{sample_key.lower()}_window_status"] = "RATE_LIMITED_429"
                save_state(out_dir, state)
                return "RATE_LIMITED_429"
            print(f"[{utc_now_str()}] Error reading state in {sample_key}: {s_err}")
        elif s_state:
            curr_block = s_state["block_number"]
            hf_val = s_state.get("accurate_accrued", {}).get("hf", "UNKNOWN")
            if isinstance(hf_val, (int, float)) and hf_val <= 1.0 and state.get(f"first_hf_le_1_{sample_key.lower()}") is None:
                state[f"first_hf_le_1_{sample_key.lower()}"] = curr_block

            # Append to observations
            with open(obs_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(s_state) + "\n")

            # Check continuous event logs without skipping
            scan_from = (cursor + 1) if (cursor is not None) else curr_block
            if curr_block >= scan_from:
                evts, gaps, high_verified, evt_err = scan_events_continuous(client, sample, scan_from, curr_block)
                if evt_err and "429" in evt_err:
                    send_notify(f"[429_ABORT] Window {sample_key} halted due to 429 during log scan.", state_key=f"429_{sample_key}")
                    state[f"{sample_key.lower()}_window_status"] = "RATE_LIMITED_429"
                    save_state(out_dir, state)
                    return "RATE_LIMITED_429"

                for g in gaps:
                    with open(gaps_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(g) + "\n")

                first_hf = state.get(f"first_hf_le_1_{sample_key.lower()}")
                for ev in evts:
                    ev["first_hf_le_1_block"] = first_hf
                    ev["block_delta_from_first_breach"] = (ev["block_number"] - first_hf) if first_hf else "UNKNOWN"
                    with open(events_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(ev) + "\n")
                    send_notify(f"[EVENT_DETECTED] {sample_key} {ev['event_type']} at block {ev['block_number']}",
                                state_key=f"EVT_{ev['tx_hash']}_{ev['log_index']}")

                if high_verified >= scan_from:
                    cursor = high_verified
                    state[f"last_checked_block_{sample_key.lower()}"] = cursor
                save_state(out_dir, state)

        # Budget check
        if client.window_http_counts[sample_key] >= sample["budget_limit"]:
            send_notify(f"[BUDGET_STOP] Window {sample_key} budget limit reached.", state_key=f"BUDGET_{sample_key}")
            state[f"{sample_key.lower()}_window_status"] = "BUDGET_EXHAUSTED"
            save_state(out_dir, state)
            return "BUDGET_EXHAUSTED"

        # Wait interval
        sleep_fn(interval)

    state[f"{sample_key.lower()}_window_status"] = "COMPLETED"
    save_state(out_dir, state)
    send_notify(f"[WINDOW_DONE] Window {sample_key} completed successfully.", state_key=f"DONE_{sample_key}")
    return "COMPLETED"


def arm_scheduler(out_dir: str, script_path: str) -> Dict[str, Any]:
    """Generates armed.json metadata file with PID, schedule windows, and script SHA256."""
    with open(script_path, "rb") as f:
        src_sha = hashlib.sha256(f.read()).hexdigest()

    armed_data = {
        "armed_at_utc": utc_now_str(),
        "armed_deadline_utc": ARMED_DEADLINE_UTC,
        "pid": os.getpid(),
        "source_sha256": src_sha,
        "script_path": os.path.abspath(script_path),
        "out_dir": os.path.abspath(out_dir),
        "hard_stop_utc": HARD_STOP_UTC,
        "budget": {
            "init_max": INIT_BUDGET_MAX,
            "eth_window_max": SAMPLES["ETH"]["budget_limit"],
            "base_window_max": SAMPLES["BASE"]["budget_limit"],
            "total_max": TOTAL_BUDGET_MAX
        },
        "windows": [
            {
                "key": "ETH",
                "pair": SAMPLES["ETH"]["pair"],
                "collateral_asset": SAMPLES["ETH"]["collateral_asset"],
                "borrow_asset": SAMPLES["ETH"]["borrow_asset"],
                "start_utc": SAMPLES["ETH"]["window_start_utc"],
                "end_utc": SAMPLES["ETH"]["window_end_utc"],
                "poll_interval_s": SAMPLES["ETH"]["poll_interval_s"]
            },
            {
                "key": "BASE",
                "pair": SAMPLES["BASE"]["pair"],
                "collateral_asset": SAMPLES["BASE"]["collateral_asset"],
                "borrow_asset": SAMPLES["BASE"]["borrow_asset"],
                "start_utc": SAMPLES["BASE"]["window_start_utc"],
                "end_utc": SAMPLES["BASE"]["window_end_utc"],
                "poll_interval_s": SAMPLES["BASE"]["poll_interval_s"]
            }
        ]
    }
    armed_path = os.path.join(out_dir, "armed.json")
    with open(armed_path, "w", encoding="utf-8") as f:
        json.dump(armed_data, f, indent=2)

    generate_sha256_manifest(out_dir)
    return armed_data


def run_scheduler_detached(client: RPCClient, out_dir: str, script_path: str,
                           mock_time_fn=None, sleep_fn=time.sleep) -> None:
    """Executes the detached scheduler:

    1. Arms and writes armed.json
    2. Runs baseline if not yet done
    3. Pure sleep wait until ETH window (ZERO RPC calls)
    4. Runs ETH window polling
    5. Pure sleep wait until Base window (ZERO RPC calls)
    6. Runs Base window polling
    7. Hard stops at 2026-10-23T03:05:00Z and sends completion notify
    """
    armed_data = arm_scheduler(out_dir, script_path)
    print(f"[{utc_now_str()}] Scheduler successfully armed. PID={armed_data['pid']}")

    state = load_state(out_dir)
    if not state.get("baseline_done"):
        run_baseline(client, out_dir)
        state = load_state(out_dir)

    def get_time():
        return mock_time_fn() if mock_time_fn else time.time()

    # 1. Zero-RPC sleep wait until ETH window start
    eth_start_ts = parse_utc(SAMPLES["ETH"]["window_start_utc"])
    curr_t = get_time()
    if curr_t < eth_start_ts and state.get("eth_window_status") != "COMPLETED":
        wait_s = eth_start_ts - curr_t
        print(f"[{utc_now_str()}] ZERO-RPC waiting until ETH window start "
              f"({SAMPLES['ETH']['window_start_utc']}, {wait_s:.1f}s)...")
        while get_time() < eth_start_ts:
            if is_cancel_requested(out_dir):
                print(f"[{utc_now_str()}] Cancel marker detected during wait. Exiting.")
                return
            to_sleep = min(60.0, eth_start_ts - get_time())
            if to_sleep > 0:
                sleep_fn(to_sleep)

    # 2. Run ETH window if pending
    state = load_state(out_dir)
    if state.get("eth_window_status") in ("PENDING", None):
        res = run_window_polling(client, "ETH", out_dir, mock_time_fn=mock_time_fn, sleep_fn=sleep_fn)
        if res == "RATE_LIMITED_429":
            print(f"[{utc_now_str()}] ETH window aborted due to 429.")
            return

    # 3. Zero-RPC sleep wait until Base window start
    base_start_ts = parse_utc(SAMPLES["BASE"]["window_start_utc"])
    curr_t = get_time()
    state = load_state(out_dir)
    if curr_t < base_start_ts and state.get("base_window_status") != "COMPLETED":
        wait_s = base_start_ts - curr_t
        print(f"[{utc_now_str()}] ZERO-RPC waiting until Base window start "
              f"({SAMPLES['BASE']['window_start_utc']}, {wait_s:.1f}s)...")
        while get_time() < base_start_ts:
            if is_cancel_requested(out_dir):
                print(f"[{utc_now_str()}] Cancel marker detected during wait. Exiting.")
                return
            to_sleep = min(60.0, base_start_ts - get_time())
            if to_sleep > 0:
                sleep_fn(to_sleep)

    # 4. Run Base window if pending
    state = load_state(out_dir)
    if state.get("base_window_status") in ("PENDING", None):
        res = run_window_polling(client, "BASE", out_dir, mock_time_fn=mock_time_fn, sleep_fn=sleep_fn)
        if res == "RATE_LIMITED_429":
            print(f"[{utc_now_str()}] Base window aborted due to 429.")
            return

    # 5. Finalize
    generate_sha256_manifest(out_dir)
    send_notify("[ALL_WINDOWS_DONE] G013 Crossing observation schedule successfully finalized.", state_key="ALL_DONE")
    print(f"[{utc_now_str()}] All observation windows completed.")


# -----------------------------------------------------------------------------
# Main CLI Entrypoint
# -----------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="G013 Condition Crossing Observation Runner")
    parser.add_argument("--mode", choices=["baseline", "schedule", "poll-window", "arm-only"],
                        default="baseline", help="Execution mode (default: baseline)")
    parser.add_argument("--window", choices=["ETH", "BASE"], default="ETH",
                        help="Specific window for poll-window mode")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                        help="Output artifact directory")
    parser.add_argument("--eth-rpc", default=os.environ.get("ETH_RPC_URL", DEFAULT_ETH_RPC),
                        help="Ethereum RPC URL")
    parser.add_argument("--base-rpc", default=os.environ.get("BASE_RPC_URL", DEFAULT_BASE_RPC),
                        help="Base RPC URL")

    args = parser.parse_args()
    client = RPCClient(args.out_dir, args.eth_rpc, args.base_rpc)

    if args.mode == "baseline":
        run_baseline(client, args.out_dir)
    elif args.mode == "arm-only":
        arm_scheduler(args.out_dir, __file__)
        print(f"Scheduler armed metadata written to {os.path.join(args.out_dir, 'armed.json')}")
    elif args.mode == "poll-window":
        run_window_polling(client, args.window, args.out_dir)
    elif args.mode == "schedule":
        run_scheduler_detached(client, args.out_dir, __file__)


if __name__ == "__main__":
    main()
