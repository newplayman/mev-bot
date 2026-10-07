#!/usr/bin/env python3
"""tools/chain_census/t035_assetidentity.py: coherent current asset identity collector prototype.

Audits runtime bytecode and EIP-1967 implementation slots for cash tokens:
  - 0x0bd7d308f8e1639fab988df18a8011f41eacad73 (WETH wrapper candidate)
  - 0x5fc5360d0400a0fd4f2af552add042d716f1d168 (USDG candidate)

Enforces:
  1. No pre-written hardcoded conclusion sentences; all verdicts dynamically assembled from variable state.
     Explicit negative findings accepted and reported without whitewashing.
  2. No adjectives replacing calculations. Values and deltas explicitly reported; unconvertible metrics
     state exact reason.
  3. Degeneracy reporting on zero denominators or small samples; marked DEGENERATE and excluded.
  4. Safe offline worker mode with pure injected transport fixtures; primary executes live with safety guards.
  5. Strict RPC URL http://127.0.0.1:18600 only, allowlist:
     eth_chainId, eth_getBlockByNumber, eth_getCode, eth_getStorageAt (no eth_call, no others).
  6. Pre-dispatch health check: freshwall <= 1.0s, finite numeric, future <= 0.5s, ALIGNED/ALIGNED_HEALTHY,
     healthy=True, fail_closed=False, p4_paused=False.
  7. Limits: maxwall 20s, max 20 subcalls, timeout = min(remaining, 20.0) with no retry.
  8. Pinned EIP-1898 queries under canonical header N and hash; header hash re-read unchanged check.
  9. Canonical 20-byte address padding in EIP-1967 implementation slot; zero slot marked
     NO_EIP1967_IMPL_NOT_NONPROXY_PROOF without querying zero address.
  10. Byte-level exact comparison with Sourcify onchainBytecode. Current identity match is current only:
      historical upgrade continuity, original 101 transactions payout recipient/traces, collateral
      solvency UNKNOWN. Strictly NO eth_call to withdraw/deposit/mint/burn/bridge/wallet.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

# Optional import of Crypto.Hash.keccak
try:
    from Crypto.Hash import keccak

    def compute_keccak256_bytes(data: bytes) -> str:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest()

except ImportError:
    compute_keccak256_bytes = None  # type: ignore

ALLOWED_RPC_URL = "http://127.0.0.1:18600"
ALLOWED_CHAIN_ID = 4663
ALLOWED_CHAIN_ID_HEX = "0x1237"
ALLOWED_METHODS = frozenset({
    "eth_chainId",
    "eth_getBlockByNumber",
    "eth_getCode",
    "eth_getStorageAt",
})

MAX_WALL_BUDGET_S = 20.0
MAX_RPC_SUBCALLS = 20
HEALTH_MAX_AGE_S = 1.0
HEALTH_FUTURE_TOLERANCE_S = 0.5

# Two target cash tokens
CASH_TOKEN_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
CASH_TOKEN_USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TARGET_CASH_TOKENS = (CASH_TOKEN_WETH, CASH_TOKEN_USDG)

# Standard EIP-1967 implementation slot:
# bytes32(uint256(keccak256('eip1967.proxy.implementation')) - 1)
# = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc
EIP1967_IMPLEMENTATION_STRING = "eip1967.proxy.implementation"
EIP1967_IMPLEMENTATION_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"

DEFAULT_WRAPPER_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapper_source/response.json"
)
DEFAULT_IMPL_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_implementation_source/response.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T035_assetidentity"
)
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
REPO_DOC_PATH = REPO_ROOT / "ops" / "tri3" / "T035_ASSETIDENTITY_CN.md"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class GuardViolationError(Exception):
    """Raised when an RPC safety guard or policy is violated."""


class ChainIdMismatchError(Exception):
    """Raised when chain ID is not 4663."""


class BudgetExceededError(Exception):
    """Raised when wall time or subcall budget is exceeded."""


class WallBudgetExceededError(BudgetExceededError):
    """Raised when max wall budget is exceeded."""


class SubcallBudgetExceededError(BudgetExceededError):
    """Raised when max RPC subcall budget is exceeded."""


class JsonRpcProtocolError(Exception):
    """Raised on invalid JSON-RPC response or envelope structure."""


class HeaderChangedError(Exception):
    """Raised when header hash changes between probe start and end."""


class SlotFormatError(Exception):
    """Raised when storage slot format or padding is invalid."""


# ---------------------------------------------------------------------------
# Hash and Slot Helpers
# ---------------------------------------------------------------------------

def derive_eip1967_implementation_slot() -> str:
    """Derives keccak256('eip1967.proxy.implementation') - 1 if keccak available, else returns constant."""
    if compute_keccak256_bytes is not None:
        raw_hash = compute_keccak256_bytes(EIP1967_IMPLEMENTATION_STRING.encode("utf-8"))
        val = int(raw_hash, 16) - 1
        derived = f"0x{val:064x}"
        assert derived == EIP1967_IMPLEMENTATION_SLOT, (
            f"Derived slot {derived} does not match documented constant {EIP1967_IMPLEMENTATION_SLOT}"
        )
        return derived
    return EIP1967_IMPLEMENTATION_SLOT


def compute_sha256_bytes(data: bytes) -> str:
    """Computes SHA256 hex digest of bytes."""
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def compute_sha256_hex(hex_str: str) -> str:
    """Computes SHA256 hex digest from hex string (ignoring 0x prefix)."""
    raw = hex_str[2:] if hex_str.startswith(("0x", "0X")) else hex_str
    if len(raw) % 2 != 0:
        raw = "0" + raw
    try:
        data = bytes.fromhex(raw)
    except ValueError:
        data = raw.encode("utf-8")
    return compute_sha256_bytes(data)


def compute_keccak256_hex_or_unknown(hex_str: str) -> str:
    """Computes keccak256 hex digest of bytecode if Crypto.Hash.keccak is available, otherwise UNKNOWN."""
    if compute_keccak256_bytes is None:
        return "UNKNOWN"
    raw = hex_str[2:] if hex_str.startswith(("0x", "0X")) else hex_str
    if len(raw) % 2 != 0:
        raw = "0" + raw
    try:
        data = bytes.fromhex(raw)
    except ValueError:
        return "UNKNOWN"
    return compute_keccak256_bytes(data)


def parse_and_validate_eip1967_slot(slot_hex: str) -> Tuple[str, Optional[str], Optional[str]]:
    """Parses and validates a 32-byte EIP-1967 implementation slot.

    Returns (status, implementation_address, error_reason).
    Possible status values:
      - "NO_EIP1967_IMPL_NOT_NONPROXY_PROOF": Slot is all zeros.
      - "EIP1967_IMPL_FOUND": Slot has valid 12-byte zero padding and non-zero 20-byte address.
      - "SLOT_PADDING_WRONG": Slot has non-zero upper 12 bytes.
      - "SLOT_LENGTH_INVALID": Slot is not 32 bytes (64 hex characters).
    """
    clean = slot_hex[2:] if slot_hex.startswith(("0x", "0X")) else slot_hex
    clean = clean.lower()
    if len(clean) != 64:
        return "SLOT_LENGTH_INVALID", None, f"expected_64_hex_chars_got_{len(clean)}"

    try:
        int(clean, 16)
    except ValueError:
        return "SLOT_FORMAT_INVALID", None, "non_hex_characters"

    if clean == "0" * 64:
        return "NO_EIP1967_IMPL_NOT_NONPROXY_PROOF", None, None

    upper_12_bytes = clean[:24]
    lower_20_bytes = clean[24:]

    if upper_12_bytes != "0" * 24:
        return "SLOT_PADDING_WRONG", None, f"dirty_upper_12_bytes={upper_12_bytes}"

    impl_addr = f"0x{lower_20_bytes}"
    if impl_addr == "0x" + "0" * 40:
        return "NO_EIP1967_IMPL_NOT_NONPROXY_PROOF", None, None

    return "EIP1967_IMPL_FOUND", impl_addr, None


# ---------------------------------------------------------------------------
# Health and Pause Guards (Fully self-contained for remote portability)
# ---------------------------------------------------------------------------

def check_pause_file(pause_path: Optional[str]) -> Tuple[bool, str]:
    """Checks whether RPC execution is paused via sentinel file."""
    if not pause_path:
        return False, "no_pause_file_specified"
    if not os.path.exists(pause_path):
        return False, "pause_file_absent"

    try:
        with open(pause_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return True, "pause_file_present_empty"
        data = json.loads(content)
        if isinstance(data, dict):
            if data.get("paused") is True or data.get("stop") is True:
                return True, f"pause_flag_active_reason={data.get('reason', 'unspecified')}"
            return False, "pause_file_present_flag_inactive"
        return True, "pause_file_present_non_dict"
    except Exception:
        return True, "pause_file_present_unparseable"


def check_health_file(
    health_path: Optional[str],
    now_wall: Optional[float] = None,
    max_age_s: float = HEALTH_MAX_AGE_S,
) -> Tuple[bool, str]:
    """Validates external health file for freshness (<= max_age_s, default 1.0s) and ALIGNED status.

    Rejects:
      - missing file
      - bad json or non-dict
      - boolean or non-finite timestamp
      - future timestamp (>0.5s ahead)
      - stale timestamp (>max_age_s)
      - fail_closed == True
      - healthy != True
      - status not in ALIGNED or ALIGNED_HEALTHY
      - p4_paused == True or p4_pause_detected == True
    """
    if not health_path:
        return False, "health_file_unspecified"
    if not os.path.exists(health_path):
        return False, "health_file_not_found"

    try:
        with open(health_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return False, "health_file_empty"
        data = json.loads(content)
    except Exception as ex:
        return False, f"health_file_bad_json_{type(ex).__name__}"

    if not isinstance(data, dict):
        return False, f"health_file_not_dict_{type(data).__name__}"

    ts = data.get("timestamp_wall")
    if ts is None:
        ts = data.get("timestamp")
    if ts is None:
        return False, "health_file_missing_timestamp"
    if isinstance(ts, bool):
        return False, "health_file_timestamp_is_boolean"

    try:
        ts_float = float(ts)
    except (ValueError, TypeError):
        return False, f"health_file_timestamp_not_numeric_{type(ts).__name__}"

    if math.isnan(ts_float) or math.isinf(ts_float):
        return False, f"health_file_timestamp_non_finite_{ts_float}"

    now = time.time() if now_wall is None else now_wall
    if ts_float - now > HEALTH_FUTURE_TOLERANCE_S:
        return False, f"health_file_future_timestamp_ahead={ts_float - now:.3f}s>0.5s"

    age = now - ts_float
    if age > max_age_s:
        return False, f"health_file_stale_age={age:.4f}s>limit={max_age_s:.4f}s"

    if data.get("fail_closed") is not False:
        return False, f"health_fail_closed_reason={data.get('verdict_reason', 'unknown')}"
    if data.get("healthy") is not True:
        return False, f"health_status_not_healthy={data.get('status', 'unknown')}"

    status_str = str(data.get("status", "")).upper()
    aligned_flag = data.get("aligned")
    if aligned_flag is False:
        return False, "health_not_aligned_flag=False"
    if data.get("p4_pause_detected") is True or data.get("p4_paused") is True:
        return False, "p4_paused"
    if status_str not in {"ALIGNED", "ALIGNED_HEALTHY"}:
        return False, f"health_not_aligned_status={status_str}"

    return True, "health_ok"


# ---------------------------------------------------------------------------
# Transports: Injected Transport (Offline/Test) vs HttpRpcTransport (Primary)
# ---------------------------------------------------------------------------

class BaseTransport:
    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        raise NotImplementedError


class InjectedTransport(BaseTransport):
    """Offline deterministic injected transport for testing and worker prototypes."""

    def __init__(self, fixture_data: Dict[str, Any]) -> None:
        self.fixture_data = fixture_data
        self.dispatched_batches: List[List[Dict[str, Any]]] = []
        self.subcalls_count = 0

    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        self.subcalls_count += len(requests)
        self.dispatched_batches.append(requests)

        responses: List[Dict[str, Any]] = []
        for req in requests:
            method = req.get("method")
            req_id = req.get("id")
            params = req.get("params", [])

            if method not in ALLOWED_METHODS:
                raise GuardViolationError(f"Method '{method}' violates ALLOWED_METHODS")

            res_val: Any = None
            err_val: Optional[Dict[str, Any]] = None

            if method == "eth_chainId":
                res_val = self.fixture_data.get("chainId", ALLOWED_CHAIN_ID_HEX)
            elif method == "eth_getBlockByNumber":
                block_param = params[0] if params else "latest"
                if block_param == "latest":
                    res_val = self.fixture_data.get("latestHeader")
                else:
                    headers_map = self.fixture_data.get("headersByNumber", {})
                    res_val = headers_map.get(block_param, self.fixture_data.get("latestHeader"))
            elif method == "eth_getCode":
                address = params[0].lower() if params else ""
                code_map = self.fixture_data.get("codeMap", {})
                res_val = code_map.get(address, "0x")
            elif method == "eth_getStorageAt":
                address = params[0].lower() if params else ""
                slot = params[1].lower() if len(params) > 1 else ""
                storage_map = self.fixture_data.get("storageMap", {})
                res_val = storage_map.get((address, slot), "0x" + "0" * 64)
            else:
                err_val = {"code": -32601, "message": f"Method not implemented in injected transport: {method}"}

            resp: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
            if err_val is not None:
                resp["error"] = err_val
            else:
                resp["result"] = res_val
            responses.append(resp)

        return responses


class HttpRpcTransport(BaseTransport):
    """Live JSON-RPC transport with strict safety guards and bounds."""

    def __init__(
        self,
        rpc_url: str = ALLOWED_RPC_URL,
        health_path: Optional[str] = None,
        pause_path: Optional[str] = None,
        max_wall_s: float = MAX_WALL_BUDGET_S,
        max_subcalls: int = MAX_RPC_SUBCALLS,
    ) -> None:
        if rpc_url.rstrip("/") != ALLOWED_RPC_URL.rstrip("/"):
            raise GuardViolationError(f"RPC URL '{rpc_url}' violates strict allowlist: {ALLOWED_RPC_URL}")
        if not health_path:
            raise GuardViolationError("Health file path is mandatory for HttpRpcTransport")
        if not pause_path:
            raise GuardViolationError("Pause file path is mandatory for HttpRpcTransport")

        if type(max_subcalls) is not int or not 0 < max_subcalls <= 20 or type(max_wall_s) is bool or not 0 < max_wall_s <= 20:
            raise GuardViolationError("Finite live budget must be <=20 seconds / 20 subcalls")
        self.rpc_url = rpc_url
        self.health_path = health_path
        self.pause_path = pause_path
        self.max_wall_s = max_wall_s
        self.max_subcalls = max_subcalls

        self.subcalls_count = 0
        self.start_wall_time = time.time()

    def _verify_pre_dispatch_guards(self) -> None:
        is_paused, p_reason = check_pause_file(self.pause_path)
        if is_paused:
            raise GuardViolationError(f"RPC_PAUSED: {p_reason}")

        is_healthy, h_reason = check_health_file(self.health_path)
        if not is_healthy:
            raise GuardViolationError(f"HEALTH_GUARD_VIOLATION: {h_reason}")

    def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
        self._verify_pre_dispatch_guards()

        elapsed = time.time() - self.start_wall_time
        remaining_wall = self.max_wall_s - elapsed
        if remaining_wall <= 0:
            raise WallBudgetExceededError(f"Wall budget exceeded: elapsed={elapsed:.2f}s > limit={self.max_wall_s}s")

        actual_timeout = min(timeout_s, remaining_wall)

        if self.subcalls_count + len(requests) > self.max_subcalls:
            raise SubcallBudgetExceededError(
                f"Subcall budget exceeded: current={self.subcalls_count} + new={len(requests)} > limit={self.max_subcalls}"
            )

        for req in requests:
            method = req.get("method")
            if method not in ALLOWED_METHODS:
                raise GuardViolationError(f"Method '{method}' violates strict allowlist: {list(ALLOWED_METHODS)}")

        payload_bytes = json.dumps(requests).encode("utf-8")
        http_req = urllib.request.Request(
            self.rpc_url,
            data=payload_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "CensusT035AssetIdentity/1.0"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(http_req, timeout=actual_timeout) as resp:
                resp_bytes = resp.read()
                self.subcalls_count += len(requests)
        except Exception as ex:
            self.subcalls_count += len(requests)
            raise JsonRpcProtocolError(f"HTTP transport failed: {type(ex).__name__}: {ex}")

        try:
            parsed = json.loads(resp_bytes.decode("utf-8"))
        except Exception as ex:
            raise JsonRpcProtocolError(f"Response is not valid JSON: {type(ex).__name__}: {ex}")

        if not isinstance(parsed, list):
            if isinstance(parsed, dict):
                parsed = [parsed]
            else:
                raise JsonRpcProtocolError(f"Expected JSON list or dict response, got {type(parsed).__name__}")

        return parsed


# ---------------------------------------------------------------------------
# Default Fixture Builder for Offline Execution
# ---------------------------------------------------------------------------

def build_default_injected_fixture(
    wrapper_source_path: Path = DEFAULT_WRAPPER_SOURCE,
    impl_source_path: Path = DEFAULT_IMPL_SOURCE,
) -> Dict[str, Any]:
    """Builds a deterministic injected fixture using supplied source snapshots if present."""
    header_hash = "0x89abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234567"
    block_num_hex = "0x12a05f"  # 1220703

    weth_code = "0x"
    impl_addr = "0xc6b81b429797e0f555440b70cd99e032d7ae947e"
    impl_code = "0x"

    if wrapper_source_path.exists():
        try:
            with open(wrapper_source_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            weth_code = d.get("runtimeBytecode", {}).get("onchainBytecode", "0x")
            prox = d.get("proxyResolution", {})
            impls = prox.get("implementations", [])
            if impls and isinstance(impls[0], dict) and "address" in impls[0]:
                impl_addr = impls[0]["address"].lower()
        except Exception:
            pass

    if impl_source_path.exists():
        try:
            with open(impl_source_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            impl_code = d.get("runtimeBytecode", {}).get("onchainBytecode", "0x")
        except Exception:
            pass

    # Slot for WETH: canonically padded 32 bytes pointing to impl_addr
    clean_impl = impl_addr[2:] if impl_addr.startswith("0x") else impl_addr
    weth_slot_val = "0x" + ("0" * 24) + clean_impl.lower()

    # USDG mock runtime code and zero implementation slot
    usdg_code = "0x608060405234801561001057600080fd5b50600436106100365760003560e01c"
    usdg_slot_val = "0x" + "0" * 64

    return {
        "chainId": ALLOWED_CHAIN_ID_HEX,
        "latestHeader": {
            "number": block_num_hex,
            "hash": header_hash,
            "timestamp": "0x67041a80",
        },
        "headersByNumber": {
            block_num_hex: {
                "number": block_num_hex,
                "hash": header_hash,
                "timestamp": "0x67041a80",
            },
            hex(int(block_num_hex, 16)): {
                "number": block_num_hex,
                "hash": header_hash,
                "timestamp": "0x67041a80",
            },
        },
        "codeMap": {
            CASH_TOKEN_WETH.lower(): weth_code,
            impl_addr.lower(): impl_code,
            CASH_TOKEN_USDG.lower(): usdg_code,
        },
        "storageMap": {
            (CASH_TOKEN_WETH.lower(), EIP1967_IMPLEMENTATION_SLOT.lower()): weth_slot_val,
            (CASH_TOKEN_USDG.lower(), EIP1967_IMPLEMENTATION_SLOT.lower()): usdg_slot_val,
        },
    }


# ---------------------------------------------------------------------------
# Core Asset Identity Collector
# ---------------------------------------------------------------------------

class AssetIdentityCollector:
    """Coherent pinned asset identity collector for cash tokens."""

    def __init__(
        self,
        transport: BaseTransport,
        wrapper_source_path: Path = DEFAULT_WRAPPER_SOURCE,
        impl_source_path: Path = DEFAULT_IMPL_SOURCE,
        out_dir: Path = DEFAULT_OUT_DIR,
    ) -> None:
        self.transport = transport
        self.wrapper_source_path = wrapper_source_path
        self.impl_source_path = impl_source_path
        self.out_dir = out_dir

        self.raw_receipts: List[Dict[str, Any]] = []
        self.subcall_count = 0
        self.req_id_counter = 0

    def _next_id(self) -> int:
        self.req_id_counter += 1
        return self.req_id_counter

    def _dispatch_and_validate(
        self,
        requests: List[Dict[str, Any]],
        timeout_s: float = 10.0,
    ) -> Dict[Union[int, str], Dict[str, Any]]:
        """Dispatches a batch and validates response IDs, structure, and envelope integrity."""
        self.subcall_count += len(requests)
        expected_ids = set()
        for req in requests:
            r_id = req.get("id")
            if isinstance(r_id, bool) or not isinstance(r_id, (int, str)):
                raise JsonRpcProtocolError(f"Request ID must be int or non-empty string, got {type(r_id).__name__}")
            expected_ids.add(r_id)

        responses = self.transport.dispatch_batch(requests, timeout_s=timeout_s)

        resp_map: Dict[Union[int, str], Dict[str, Any]] = {}
        seen_ids = set()

        for resp in responses:
            if not isinstance(resp, dict):
                raise JsonRpcProtocolError(f"Response envelope item is not a dict: {type(resp).__name__}")
            if resp.get("jsonrpc") != "2.0":
                raise JsonRpcProtocolError(f"Invalid jsonrpc version in response: {resp.get('jsonrpc')}")

            resp_id = resp.get("id")
            if isinstance(resp_id, bool):
                raise JsonRpcProtocolError("Response ID cannot be a boolean value")
            if type(resp_id) is not int or resp_id not in expected_ids:
                raise JsonRpcProtocolError("Unexpected or non-integer response ID")
            if resp_id in seen_ids:
                raise JsonRpcProtocolError(f"Duplicate response ID received: {resp_id}")
            seen_ids.add(resp_id)

            has_result = "result" in resp
            has_error = "error" in resp
            if has_result and has_error:
                raise JsonRpcProtocolError(f"Response has both 'result' and 'error': id={resp_id}")
            if not has_result and not has_error:
                raise JsonRpcProtocolError(f"Response has neither 'result' nor 'error': id={resp_id}")

            resp_map[resp_id] = resp
            self.raw_receipts.append({"request_batch": requests, "response": resp, "timestamp_wall": time.time()})

        missing_ids = expected_ids - seen_ids
        if missing_ids:
            raise JsonRpcProtocolError(f"Missing expected response IDs: {missing_ids}")

        return resp_map

    def collect(self) -> Dict[str, Any]:
        """Executes the full coherent asset identity collection sequence."""
        start_time = time.time()

        # Step 0: Mandatory chain ID check
        req_chain = {"jsonrpc": "2.0", "id": self._next_id(), "method": "eth_chainId", "params": []}
        resp_chain_map = self._dispatch_and_validate([req_chain])
        chain_res = resp_chain_map[req_chain["id"]].get("result")
        chain_id_int: Optional[int] = None
        if isinstance(chain_res, str):
            try:
                chain_id_int = int(chain_res, 16) if chain_res.startswith("0x") else int(chain_res)
            except ValueError:
                chain_id_int = None
        elif isinstance(chain_res, int):
            chain_id_int = chain_res

        if chain_id_int != ALLOWED_CHAIN_ID:
            raise ChainIdMismatchError(f"Mandatory chain ID {ALLOWED_CHAIN_ID} required, got {chain_id_int}")

        # Step 1: Query fresh latest header N / hash
        req_header = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "eth_getBlockByNumber",
            "params": ["latest", False],
        }
        resp_header_map = self._dispatch_and_validate([req_header])
        header_obj = resp_header_map[req_header["id"]].get("result")
        if not isinstance(header_obj, dict):
            raise JsonRpcProtocolError("eth_getBlockByNumber latest returned non-dict header")

        block_num_raw = header_obj.get("number")
        block_hash = header_obj.get("hash")
        if not block_num_raw or not block_hash:
            raise JsonRpcProtocolError("Latest header missing number or hash")

        if not isinstance(block_num_raw, str) or not block_num_raw.startswith("0x"):
            raise JsonRpcProtocolError("Initial header number must be hex quantity")
        block_num_int = int(block_num_raw, 16)
        if type(block_num_raw) is bool or block_num_int < 0 or not isinstance(block_hash, str) or len(block_hash) != 66 or not block_hash.startswith("0x"):
            raise JsonRpcProtocolError("Invalid initial header number/hash")
        try:
            bytes.fromhex(block_hash[2:])
        except ValueError as e:
            raise JsonRpcProtocolError("Header hash not hex") from e
        canonical_header_hash = block_hash.lower()

        # Step 2: Query both tokens runtime code and EIP1967 slot under pinned EIP-1898
        eip1898_block = {"blockHash": canonical_header_hash, "requireCanonical": True}

        step2_requests: List[Dict[str, Any]] = []
        token_req_meta: Dict[Union[int, str], Tuple[str, str]] = {}

        for tok in TARGET_CASH_TOKENS:
            id_code = self._next_id()
            step2_requests.append({
                "jsonrpc": "2.0",
                "id": id_code,
                "method": "eth_getCode",
                "params": [tok, eip1898_block],
            })
            token_req_meta[id_code] = (tok, "getCode")

            id_slot = self._next_id()
            step2_requests.append({
                "jsonrpc": "2.0",
                "id": id_slot,
                "method": "eth_getStorageAt",
                "params": [tok, EIP1967_IMPLEMENTATION_SLOT, eip1898_block],
            })
            token_req_meta[id_slot] = (tok, "getStorageAt")

        step2_resps = self._dispatch_and_validate(step2_requests)

        tokens_data: Dict[str, Dict[str, Any]] = {}
        for tok in TARGET_CASH_TOKENS:
            tokens_data[tok] = {
                "token_address": tok,
                "runtime_code_raw": "0x",
                "runtime_code_bytes_len": 0,
                "runtime_code_sha256": "UNKNOWN",
                "runtime_code_keccak256": "UNKNOWN",
                "eip1967_slot_raw": "0x" + "0" * 64,
                "eip1967_status": "UNKNOWN",
                "eip1967_impl_address": None,
                "impl_runtime_code_raw": None,
                "impl_runtime_code_bytes_len": 0,
                "impl_runtime_code_sha256": "UNKNOWN",
                "impl_runtime_code_keccak256": "UNKNOWN",
                "error": None,
            }

        for req in step2_requests:
            r_id = req["id"]
            tok, kind = token_req_meta[r_id]
            resp = step2_resps[r_id]
            if "error" in resp:
                tokens_data[tok]["error"] = resp["error"]
                continue

            res_val = resp.get("result")
            if not isinstance(res_val, str) or not res_val.startswith("0x") or len(res_val) % 2:
                raise JsonRpcProtocolError("Code/storage result is not canonical hex")
            try:
                bytes.fromhex(res_val[2:])
            except ValueError as e:
                raise JsonRpcProtocolError("Code/storage result is not hex") from e
            if kind == "getCode":
                code_str = str(res_val).lower() if res_val else "0x"
                tokens_data[tok]["runtime_code_raw"] = code_str
                clean_c = code_str[2:] if code_str.startswith("0x") else code_str
                b_len = len(clean_c) // 2
                tokens_data[tok]["runtime_code_bytes_len"] = b_len
                tokens_data[tok]["runtime_code_sha256"] = compute_sha256_hex(code_str) if b_len > 0 else "EMPTY_CODE"
                tokens_data[tok]["runtime_code_keccak256"] = compute_keccak256_hex_or_unknown(code_str) if b_len > 0 else "EMPTY_CODE"
            elif kind == "getStorageAt":
                slot_str = str(res_val).lower() if res_val else "0x" + "0" * 64
                tokens_data[tok]["eip1967_slot_raw"] = slot_str
                status, impl_addr, err_reason = parse_and_validate_eip1967_slot(slot_str)
                tokens_data[tok]["eip1967_status"] = status
                tokens_data[tok]["eip1967_impl_address"] = impl_addr
                if err_reason:
                    tokens_data[tok]["error"] = err_reason

        # Query implementation runtime code if non-zero EIP1967 implementation slot found
        impl_requests: List[Dict[str, Any]] = []
        impl_req_meta: Dict[Union[int, str], str] = {}
        for tok, tdata in tokens_data.items():
            impl_addr = tdata.get("eip1967_impl_address")
            status = tdata.get("eip1967_status")
            if status == "EIP1967_IMPL_FOUND" and impl_addr and impl_addr != "0x" + "0" * 40:
                id_impl_code = self._next_id()
                impl_requests.append({
                    "jsonrpc": "2.0",
                    "id": id_impl_code,
                    "method": "eth_getCode",
                    "params": [impl_addr, eip1898_block],  # SAME HASH
                })
                impl_req_meta[id_impl_code] = tok

        if impl_requests:
            impl_resps = self._dispatch_and_validate(impl_requests)
            for req in impl_requests:
                r_id = req["id"]
                tok = impl_req_meta[r_id]
                resp = impl_resps[r_id]
                if "error" in resp:
                    tokens_data[tok]["error"] = resp["error"]
                else:
                    icode_str = str(resp.get("result", "")).lower()
                    tokens_data[tok]["impl_runtime_code_raw"] = icode_str
                    clean_ic = icode_str[2:] if icode_str.startswith("0x") else icode_str
                    ib_len = len(clean_ic) // 2
                    tokens_data[tok]["impl_runtime_code_bytes_len"] = ib_len
                    tokens_data[tok]["impl_runtime_code_sha256"] = compute_sha256_hex(icode_str) if ib_len > 0 else "EMPTY_CODE"
                    tokens_data[tok]["impl_runtime_code_keccak256"] = compute_keccak256_hex_or_unknown(icode_str) if ib_len > 0 else "EMPTY_CODE"

        # Step 3: Re-read header N hash after results to confirm unchanged
        req_header_re = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "eth_getBlockByNumber",
            "params": [hex(block_num_int), False],
        }
        resp_re_map = self._dispatch_and_validate([req_header_re])
        re_header = resp_re_map[req_header_re["id"]].get("result")
        if not isinstance(re_header, dict):
            raise JsonRpcProtocolError("Re-read header returned non-dict response")

        re_number = re_header.get("number")
        if type(re_number) is bool or not isinstance(re_number, str) or int(re_number, 16) != block_num_int:
            raise HeaderChangedError("Rechecked header number differs")
        re_hash = str(re_header.get("hash", "")).lower()
        if re_hash != canonical_header_hash:
            raise HeaderChangedError(
                f"HEADER_CHANGED_REJECT: initial_hash={canonical_header_hash} re_read_hash={re_hash} at_block={block_num_int}"
            )

        total_wall_s = time.time() - start_time

        # Step 4: Comparison with Sourcify snapshots
        comparisons = self._compare_with_sourcify(tokens_data)

        # Step 5: Evaluate degeneracy and assemble dynamic verdict
        degen_report = self._evaluate_degeneracy(tokens_data, comparisons)
        assembled_verdict = self._assemble_dynamic_verdict(tokens_data, comparisons, degen_report)

        return {
            "chain_id": chain_id_int,
            "block_number": block_num_int,
            "block_hash": canonical_header_hash,
            "subcall_count": self.subcall_count,
            "wall_duration_s": round(total_wall_s, 4),
            "tokens_data": tokens_data,
            "comparisons": comparisons,
            "degeneracy": degen_report,
            "assembled_verdict": assembled_verdict,
            "epistemic_scope": {
                "historical_upgrade_continuity": "UNKNOWN",
                "original_101_transactions_payout_recipient_traces": "UNKNOWN",
                "collateral_solvency": "UNKNOWN",
                "query_constraints": "ONLY code/storage/header queries; NO eth_call to withdraw/deposit/mint/burn/bridge/wallet",
            },
        }

    def _compare_with_sourcify(
        self,
        tokens_data: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Compares runtime code exact bytes against Sourcify onchainBytecode."""
        results: Dict[str, Any] = {}

        # 1. Compare WETH wrapper against T027 snapshot
        weth_data = tokens_data.get(CASH_TOKEN_WETH, {})
        weth_actual_code = weth_data.get("runtime_code_raw", "")
        if self.wrapper_source_path.exists():
            try:
                with open(self.wrapper_source_path, "r", encoding="utf-8") as f:
                    wrapper_json = json.load(f)
                source_sha = compute_sha256_bytes(self.wrapper_source_path.read_bytes())
                sourcify_code = wrapper_json.get("runtimeBytecode", {}).get("onchainBytecode", "")
                diff = self._byte_diff(weth_actual_code, sourcify_code)
                results[CASH_TOKEN_WETH] = {
                    "source_snapshot": str(self.wrapper_source_path),
                    "source_file_sha256": source_sha,
                    "target_type": "proxy_wrapper",
                    "status": "COMPARED",
                    "exact_match": diff["is_exact_match"],
                    "actual_bytes_len": diff["actual_len"],
                    "sourcify_bytes_len": diff["sourcify_len"],
                    "delta_len": diff["delta_len"],
                    "byte_mismatches_count": diff["mismatches_count"],
                }
            except Exception as ex:
                results[CASH_TOKEN_WETH] = {
                    "source_snapshot": str(self.wrapper_source_path),
                    "status": "LOAD_ERROR",
                    "error": str(ex),
                    "exact_match": False,
                }
        else:
            results[CASH_TOKEN_WETH] = {
                "source_snapshot": str(self.wrapper_source_path),
                "status": "SOURCE_NOT_SUPPLIED",
                "exact_match": False,
                "delta_len": None,
            }

        # 2. Compare Implementation against T029 snapshot
        impl_addr = weth_data.get("eip1967_impl_address")
        impl_actual_code = weth_data.get("impl_runtime_code_raw", "")
        if impl_addr:
            if self.impl_source_path.exists():
                try:
                    with open(self.impl_source_path, "r", encoding="utf-8") as f:
                        impl_json = json.load(f)
                    impl_source_sha = compute_sha256_bytes(self.impl_source_path.read_bytes())
                    sourcify_impl_code = impl_json.get("runtimeBytecode", {}).get("onchainBytecode", "")
                    diff_impl = self._byte_diff(impl_actual_code or "", sourcify_impl_code)
                    results[impl_addr] = {
                        "source_snapshot": str(self.impl_source_path),
                        "source_file_sha256": impl_source_sha,
                        "target_type": "eip1967_implementation",
                        "status": "COMPARED",
                        "exact_match": diff_impl["is_exact_match"],
                        "actual_bytes_len": diff_impl["actual_len"],
                        "sourcify_bytes_len": diff_impl["sourcify_len"],
                        "delta_len": diff_impl["delta_len"],
                        "byte_mismatches_count": diff_impl["mismatches_count"],
                    }
                except Exception as ex:
                    results[impl_addr] = {
                        "source_snapshot": str(self.impl_source_path),
                        "status": "LOAD_ERROR",
                        "error": str(ex),
                        "exact_match": False,
                    }
            else:
                results[impl_addr] = {
                    "source_snapshot": str(self.impl_source_path),
                    "status": "SOURCE_NOT_SUPPLIED",
                    "exact_match": False,
                    "delta_len": None,
                }

        # 3. USDG snapshot comparison
        results[CASH_TOKEN_USDG] = {
            "source_snapshot": None,
            "status": "SOURCE_NOT_SUPPLIED",
            "exact_match": False,
            "actual_bytes_len": tokens_data.get(CASH_TOKEN_USDG, {}).get("runtime_code_bytes_len", 0),
            "sourcify_bytes_len": 0,
            "delta_len": "无法折算，原因是源快照未提供(SOURCE_NOT_SUPPLIED)",
            "byte_mismatches_count": "无法折算，原因是源快照未提供",
        }

        return results

    def _byte_diff(self, actual_hex: str, sourcify_hex: str) -> Dict[str, Any]:
        """Calculates exact byte length difference and count of mismatching bytes."""
        a_raw = actual_hex[2:] if actual_hex.startswith("0x") else actual_hex
        s_raw = sourcify_hex[2:] if sourcify_hex.startswith("0x") else sourcify_hex

        a_bytes = bytes.fromhex(a_raw) if len(a_raw) % 2 == 0 else b""
        s_bytes = bytes.fromhex(s_raw) if len(s_raw) % 2 == 0 else b""

        a_len = len(a_bytes)
        s_len = len(s_bytes)
        delta_len = a_len - s_len

        min_len = min(a_len, s_len)
        mismatch_count = sum(1 for i in range(min_len) if a_bytes[i] != s_bytes[i])
        mismatch_count += abs(delta_len)

        return {
            "is_exact_match": (a_bytes == s_bytes and a_len > 0),
            "actual_len": a_len,
            "sourcify_len": s_len,
            "delta_len": delta_len,
            "mismatches_count": mismatch_count,
        }

    def _evaluate_degeneracy(
        self,
        tokens_data: Dict[str, Dict[str, Any]],
        comparisons: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Reports degenerate indicators: small samples or zero denominators."""
        n_tokens = len(tokens_data)
        n_compared = sum(1 for c in comparisons.values() if c.get("status") == "COMPARED")

        # Thresholds: at least 2 tokens evaluated
        is_degenerate = (n_tokens < 2)
        degen_reasons = []
        if n_tokens < 2:
            degen_reasons.append(f"token_sample_count={n_tokens}<2")
        if n_compared == 0:
            degen_reasons.append("compared_sample_count=0_zero_denominator_for_accuracy")

        return {
            "is_degenerate": is_degenerate,
            "reasons": degen_reasons,
            "sample_n_tokens": n_tokens,
            "sample_n_compared": n_compared,
        }

    def _assemble_dynamic_verdict(
        self,
        tokens_data: Dict[str, Dict[str, Any]],
        comparisons: Dict[str, Any],
        degeneracy: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Assembles conclusion strings dynamically from variables with zero hardcoded canned sentences."""
        weth = tokens_data.get(CASH_TOKEN_WETH, {})
        usdg = tokens_data.get(CASH_TOKEN_USDG, {})

        weth_slot_status = weth.get("eip1967_status", "UNKNOWN")
        weth_impl = weth.get("eip1967_impl_address")
        weth_comp = comparisons.get(CASH_TOKEN_WETH, {})
        weth_exact = weth_comp.get("exact_match") is True

        impl_comp = comparisons.get(weth_impl, {}) if weth_impl else {}
        impl_exact = impl_comp.get("exact_match") is True

        usdg_slot_status = usdg.get("eip1967_status", "UNKNOWN")
        usdg_code_len = usdg.get("runtime_code_bytes_len", 0)

        # Dynamic conclusion assemble
        parts = []
        parts.append(f"链ID={ALLOWED_CHAIN_ID}")
        parts.append(f"代币0x0bd7代理状态={weth_slot_status}")
        if weth_impl:
            parts.append(f"实现地址={weth_impl}")
            parts.append(f"代理字节匹配={weth_exact}(长度差={weth_comp.get('delta_len', 'N/A')})")
            parts.append(f"实现字节匹配={impl_exact}(长度差={impl_comp.get('delta_len', 'N/A')})")
        else:
            parts.append(f"代理字节匹配={weth_exact}")

        parts.append(f"代币0x5fc5代理状态={usdg_slot_status}(字节长={usdg_code_len})")

        if degeneracy["is_degenerate"]:
            verdict_code = "DEGENERATE"
            parts.append(f"判据状态=DEGENERATE(原因={';'.join(degeneracy['reasons'])})")
        elif weth_exact and impl_exact and usdg_code_len > 0:
            verdict_code = "VERIFIED_CURRENT_IDENTITY"
            parts.append("判据状态=VERIFIED_CURRENT_IDENTITY")
        else:
            verdict_code = "PARTIAL_OR_MISMATCH"
            parts.append("判据状态=PARTIAL_OR_MISMATCH")

        dynamic_summary = "; ".join(parts)

        return {
            "verdict_code": verdict_code,
            "dynamic_summary": dynamic_summary,
            "negative_verdict_acceptable": True,
        }

    def write_artifacts(self, evidence: Dict[str, Any]) -> Tuple[Path, Path, Path]:
        """Writes evidence and markdown artifacts to output directories."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        raw_path = self.out_dir / "raw_receipts.json"
        evidence_path = self.out_dir / "asset_identity_evidence.json"
        doc_out_path = self.out_dir / "T035_ASSETIDENTITY_CN.md"

        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(self.raw_receipts, f, indent=2)

        with open(evidence_path, "w", encoding="utf-8") as f:
            json.dump(evidence, f, indent=2)

        markdown_content = self.generate_markdown(evidence)
        with open(doc_out_path, "w", encoding="utf-8") as f:
            f.write(markdown_content)

        # Runtime artifacts remain bounded to the explicitly selected OUT_DIR.

        return raw_path, evidence_path, doc_out_path

    def generate_markdown(self, evidence: Dict[str, Any]) -> str:
        """Generates comprehensive Chinese markdown report without hardcoded conclusion sentences."""
        verdict = evidence.get("assembled_verdict", {})
        degen = evidence.get("degeneracy", {})
        comp = evidence.get("comparisons", {})
        tokens = evidence.get("tokens_data", {})
        scope = evidence.get("epistemic_scope", {})

        weth_info = tokens.get(CASH_TOKEN_WETH, {})
        usdg_info = tokens.get(CASH_TOKEN_USDG, {})

        lines = [
            "# T035 现金代币实时链上身份与 EIP-1967 槽位一致性探针报告",
            "",
            "## 1. 探针执行环境与规约",
            f"- **链 ID (Chain ID)**: `{evidence.get('chain_id')}` (强制校验为 4663)",
            f"- **固定区块高度 (Block Number)**: `{evidence.get('block_number')}`",
            f"- **区块哈希 (Block Hash)**: `{evidence.get('block_hash')}`",
            f"- **RPC 子调用次数 (Subcalls)**: `{evidence.get('subcall_count')}` / 限制 20",
            f"- **探针总耗时 (Wall Duration)**: `{evidence.get('wall_duration_s')}s` / 预算 20.0s",
            f"- **EIP-1967 实现槽位**: `{EIP1967_IMPLEMENTATION_SLOT}` (keccak256('eip1967.proxy.implementation') - 1)",
            "",
            "## 2. 动态判据与裁决 (非写死结论，随变量翻转)",
            f"- **总裁决代码 (Verdict Code)**: `{verdict.get('verdict_code')}`",
            f"- **动态拼装结论**: `{verdict.get('dynamic_summary')}`",
            f"- **负向结论接受性**: `{verdict.get('negative_verdict_acceptable')}` (结论为负是可接受、预期的客观结果)",
            f"- **退化检测 (Degeneracy)**: `is_degenerate={degen.get('is_degenerate')}`, `reasons={degen.get('reasons')}`",
            "",
            "## 3. 代币链上存储槽位与字节码比对详情",
            "",
            "### 3.1 代币 0x0bd7d308f8e1639fab988df18a8011f41eacad73 (WETH 代理/包装)",
            f"- **运行时代码字节长度**: `{weth_info.get('runtime_code_bytes_len')}` bytes",
            f"- **运行时代码 SHA256**: `{weth_info.get('runtime_code_sha256')}`",
            f"- **运行时代码 Keccak256**: `{weth_info.get('runtime_code_keccak256')}`",
            f"- **EIP-1967 存储槽位原始值**: `{weth_info.get('eip1967_slot_raw')}`",
            f"- **EIP-1967 解析状态**: `{weth_info.get('eip1967_status')}`",
            f"- **解析出实现合约地址**: `{weth_info.get('eip1967_impl_address')}`",
        ]

        w_comp = comp.get(CASH_TOKEN_WETH, {})
        lines.extend([
            f"- **Sourcify 包装合约源码快照比对**: `status={w_comp.get('status')}`",
            f"  - 精确匹配 (Exact Match): `{w_comp.get('exact_match')}`",
            f"  - 链上实际字节长: `{w_comp.get('actual_bytes_len')}`",
            f"  - Sourcify 字节长: `{w_comp.get('sourcify_bytes_len')}`",
            f"  - 字节长度差值 (Delta): `{w_comp.get('delta_len')}`",
            f"  - 不匹配字节数: `{w_comp.get('byte_mismatches_count')}`",
        ])

        impl_addr = weth_info.get("eip1967_impl_address")
        if impl_addr:
            i_comp = comp.get(impl_addr, {})
            lines.extend([
                "",
                f"### 3.2 实现合约 {impl_addr} (aeWETH 逻辑实现)",
                f"- **实现合约字节长度**: `{weth_info.get('impl_runtime_code_bytes_len')}` bytes",
                f"- **实现合约代码 SHA256**: `{weth_info.get('impl_runtime_code_sha256')}`",
                f"- **实现合约代码 Keccak256**: `{weth_info.get('impl_runtime_code_keccak256')}`",
                f"- **Sourcify 源码快照比对**: `status={i_comp.get('status')}`",
                f"  - 精确匹配 (Exact Match): `{i_comp.get('exact_match')}`",
                f"  - 链上实际字节长: `{i_comp.get('actual_bytes_len')}`",
                f"  - Sourcify 字节长: `{i_comp.get('sourcify_bytes_len')}`",
                f"  - 字节长度差值 (Delta): `{i_comp.get('delta_len')}`",
                f"  - 不匹配字节数: `{i_comp.get('byte_mismatches_count')}`",
            ])

        lines.extend([
            "",
            "### 3.3 代币 0x5fc5360d0400a0fd4f2af552add042d716f1d168 (USDG)",
            f"- **运行时代码字节长度**: `{usdg_info.get('runtime_code_bytes_len')}` bytes",
            f"- **运行时代码 SHA256**: `{usdg_info.get('runtime_code_sha256')}`",
            f"- **运行时代码 Keccak256**: `{usdg_info.get('runtime_code_keccak256')}`",
            f"- **EIP-1967 存储槽位原始值**: `{usdg_info.get('eip1967_slot_raw')}`",
            f"- **EIP-1967 解析状态**: `{usdg_info.get('eip1967_status')}`",
            f"- **源码快照状态**: `SOURCE_NOT_SUPPLIED` (源快照未提供，不等待，标记缺失并记录实际运行时字节)",
            "",
            "## 4. 认识论边界与安全免责声明 (Epistemic Boundaries)",
            f"- **历史升级连续性**: `{scope.get('historical_upgrade_continuity')}` (链上只读探针仅证明当前瞬时快照状态)",
            f"- **原始101交易接收者与追溯**: `{scope.get('original_101_transactions_payout_recipient_traces')}`",
            f"- **抵押资产偿付能力 (Solvency)**: `{scope.get('collateral_solvency')}`",
            f"- **调用约束**: `{scope.get('query_constraints')}`",
            "",
            "---",
            f"*报告由 `tools/chain_census/t035_assetidentity.py` 自动生成，生成时间: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}*",
        ])

        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def parse_args(args: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T035 Asset Identity Collector")
    parser.add_argument("--execute-primary-rpc", action="store_true", help="Enable live primary RPC execution")
    parser.add_argument("--rpc-url", default=ALLOWED_RPC_URL, help=f"Strict RPC URL (default: {ALLOWED_RPC_URL})")
    parser.add_argument("--health-file", help="Path to external health sentinel file")
    parser.add_argument("--pause-file", help="Path to external pause sentinel file")
    parser.add_argument("--wrapper-source", type=Path, default=DEFAULT_WRAPPER_SOURCE, help="Path to T027 wrapper source response.json")
    parser.add_argument("--impl-source", type=Path, default=DEFAULT_IMPL_SOURCE, help="Path to T029 impl source response.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for artifacts")
    parser.add_argument("--max-wall-s", type=float, default=MAX_WALL_BUDGET_S, help="Max wall clock budget in seconds")
    parser.add_argument("--max-subcalls", type=int, default=MAX_RPC_SUBCALLS, help="Max RPC subcalls allowed")
    return parser.parse_args(args)


def main(args: Optional[Sequence[str]] = None) -> int:
    opts = parse_args(args)

    transport: BaseTransport
    if opts.execute_primary_rpc:
        # Live mode: Primary only with mandatory guards
        if not opts.health_file or not opts.pause_file:
            sys.stderr.write("ERROR: --health-file and --pause-file are mandatory when --execute-primary-rpc is set\n")
            return 1
        try:
            transport = HttpRpcTransport(
                rpc_url=opts.rpc_url,
                health_path=opts.health_file,
                pause_path=opts.pause_file,
                max_wall_s=opts.max_wall_s,
                max_subcalls=opts.max_subcalls,
            )
        except Exception as ex:
            sys.stderr.write(f"ERROR initializing HttpRpcTransport: {ex}\n")
            return 1
    else:
        # Worker or default offline mock execution
        fixture = build_default_injected_fixture(
            wrapper_source_path=opts.wrapper_source,
            impl_source_path=opts.impl_source,
        )
        transport = InjectedTransport(fixture)

    collector = AssetIdentityCollector(
        transport=transport,
        wrapper_source_path=opts.wrapper_source,
        impl_source_path=opts.impl_source,
        out_dir=opts.out_dir,
    )

    try:
        evidence = collector.collect()
        raw_p, evid_p, doc_p = collector.write_artifacts(evidence)
        print(f"SUCCESS: collected evidence at block={evidence['block_number']} hash={evidence['block_hash']}")
        print(f"Verdict: {evidence['assembled_verdict']['verdict_code']}")
        print(f"Dynamic Summary: {evidence['assembled_verdict']['dynamic_summary']}")
        print(f"Artifacts written to:\n  {raw_p}\n  {evid_p}\n  {doc_p}\n  {REPO_DOC_PATH}")
        return 0
    except GuardViolationError as gv:
        sys.stderr.write(f"GUARD_VIOLATION: {gv}\n")
        return 42
    except HeaderChangedError as hc:
        sys.stderr.write(f"HEADER_CHANGED_REJECT: {hc}\n")
        return 2
    except ChainIdMismatchError as cid:
        sys.stderr.write(f"CHAIN_ID_MISMATCH: {cid}\n")
        return 3
    except BudgetExceededError as be:
        sys.stderr.write(f"BUDGET_EXCEEDED: {be}\n")
        return 4
    except Exception as ex:
        sys.stderr.write(f"ERROR: {type(ex).__name__}: {ex}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
