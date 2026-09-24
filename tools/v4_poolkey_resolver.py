#!/usr/bin/env python3
"""
Uniswap V4 PoolKey Resolver for Robinhood Chain (R14-V4KEY Round 2).

Resolves V4_UNRESOLVED pools in data/pool_registry.json using:
1. Method C (Default Method): Full-history Initialize event scan on Official Robinhood RPC
   - Queries PoolManager (0x8366a39cc670b4001a1121b8f6a443a643e40951) with topics=[Initialize topic0]
   - Scans from --from-block (default 0) to latest block with adaptive windowing
   - Initial window --logs-span (default 1,000,000 blocks)
   - On RPC error / range limits, window halves (AIMD multiplicative decrease) and retries
   - On consecutive successes, window doubles up to --max-logs-span (ceiling 4,000,000 blocks)
   - Decodes all Initialize logs into PoolKeys, verifies keccak256(abi.encode(key)) == poolId
   - All verified keys are written to data/v4_poolkeys.json (full store, not limited to candidates)
   - Rate limited to <= 0.1 calls/sec (interval >= 10s), max 400 calls by default
2. Method A (Legacy / PositionManager): PositionManager.poolKeys(bytes25(poolId))
   - Disabled by default (--enable-position-manager to enable)
   - Address is read exclusively from config/contracts.toml's [protocols.uniswap_v4].position_manager
     (the verified V4 PositionManager; see config/contracts.toml comments for the on-chain
     verification evidence). This tool never falls back to [protocols.uniswap_v3].position_manager
     (the V3 NonfungiblePositionManager, a different contract without a poolKeys(bytes25) selector)
   - This tool performs no independent on-chain selector re-verification at call time, hence
     Method A remains opt-in; see POSITION_MANAGER_METHOD_A_NOTE_MSG for the exact runtime note
3. Method B (Legacy / Alchemy segmented logs):
   - Optional fallback, limited by Alchemy free-tier 10-block log range

Anti-Fabrication Rules Compliance:
1. Purely variable-assembled conclusions; negative outcomes accepted without glossing.
2. Every qualitative term quantified with exact numbers and deltas.
3. Sub-threshold brackets (n < 5 or denominator == 0) marked DEGENERATE and isolated.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.pool_registry import compute_pool_id, encode_pool_key
from tools.robinhood_audit_client import (
    OFFICIAL_RH_ALLOWED_HOST,
    OFFICIAL_RH_DEFAULT_URL,
    RobinhoodAuditClient,
)

DEFAULT_REGISTRY_PATH = ROOT / "data" / "pool_registry.json"
DEFAULT_POOLKEYS_PATH = ROOT / "data" / "v4_poolkeys.json"
DEFAULT_CHECKPOINT_PATH = ROOT / "data" / "v4_poolkey_checkpoint.json"
DEFAULT_REPORT_PATH = ROOT / "reports" / "audit8" / "V4_POOLKEY_RESOLUTION.json"
DEFAULT_CONTRACTS_TOML = ROOT / "config" / "contracts.toml"
DEFAULT_OBSERVATION_TOML = ROOT / "config" / "observation.toml"

DEFAULT_MAX_CALLS = 400
HARD_CAP_MAX_CALLS = 20000
DEFAULT_MIN_SWAPS = 10
DEFAULT_LOGS_SPAN = 1000000
DEFAULT_MAX_LOGS_SPAN = 4000000
MAX_BATCH_OR_TOPICS = 100
DEGENERATE_MIN_SAMPLE_SIZE = 5

ZERO_ADDR = "0x" + ("0" * 40)
ZERO_BYTES32 = "0x" + ("0" * 64)

INITIALIZE_EVENT_SIG = "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)"
POOLKEYS_FUNC_SIG = "poolKeys(bytes25)"

POSITION_MANAGER_METHOD_A_NOTE_MSG = (
    "Method A 默认关闭：position_manager 地址读取自 config/contracts.toml 的 "
    "[protocols.uniswap_v4].position_manager（不再读取 [protocols.uniswap_v3] 段），"
    "本工具未在运行时执行独立链上选择器校验"
)


def keccak256_bytes(data: bytes) -> bytes:
    """Computes raw 32-byte keccak-256 digest."""
    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()


def compute_function_selector(signature: str) -> bytes:
    """Computes 4-byte function selector dynamically via keccak-256."""
    return keccak256_bytes(signature.encode("utf-8"))[:4]


def compute_event_topic0(signature: str) -> str:
    """Computes 0x-prefixed 32-byte event topic0 dynamically via keccak-256."""
    return "0x" + keccak256_bytes(signature.encode("utf-8")).hex()


def pool_id_to_bytes25(pool_id: str) -> bytes:
    """
    Extracts the first 25 bytes (bytes25) of a 32-byte Uniswap V4 poolId.
    Raises ValueError if poolId is not a valid 32-byte hex string.
    """
    clean = pool_id.strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"Invalid 32-byte poolId length ({len(clean)} hex chars): {pool_id}")
    raw32 = bytes.fromhex(clean)
    return raw32[:25]


def build_poolkeys_calldata(pool_id: str) -> str:
    """
    Builds calldata for PositionManager.poolKeys(bytes25(poolId)).
    - 4-byte selector from keccak256('poolKeys(bytes25)')[:4]
    - 32-byte ABI-encoded bytes25 (25 leading bytes of poolId right-padded with 7 zero bytes)
    """
    selector = compute_function_selector(POOLKEYS_FUNC_SIG)
    b25 = pool_id_to_bytes25(pool_id)
    abi_word = b25.ljust(32, b"\x00")
    return "0x" + (selector + abi_word).hex()


def decode_poolkeys_return(ret_hex: str) -> Optional[Dict[str, Any]]:
    """
    Decodes return data of PositionManager.poolKeys(bytes25):
    Returns (address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks).
    If return is empty or all zeros (unregistered), returns None.
    """
    if not ret_hex:
        return None
    clean = ret_hex.strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if not clean or len(clean) < 320:
        return None

    raw = bytes.fromhex(clean[:320])
    if raw == b"\x00" * 160:
        return None

    c0 = "0x" + raw[12:32].hex().lower()
    c1 = "0x" + raw[44:64].hex().lower()
    fee = int.from_bytes(raw[64:96], "big", signed=False)
    tick_spacing = int.from_bytes(raw[96:128], "big", signed=True)
    hooks = "0x" + raw[140:160].hex().lower()

    if c0 == ZERO_ADDR and c1 == ZERO_ADDR and fee == 0 and tick_spacing == 0 and hooks == ZERO_ADDR:
        return None

    return {
        "currency0": c0,
        "currency1": c1,
        "fee": fee,
        "tickSpacing": tick_spacing,
        "hooks": hooks,
    }


def decode_initialize_log(log_entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Decodes PoolManager Initialize event log:
    Initialize(bytes32 indexed id, address indexed currency0, address indexed currency1,
               uint24 fee, int24 tickSpacing, address hooks, uint160 sqrtPriceX96, int24 tick)
    """
    topics = log_entry.get("topics", [])
    data_hex = log_entry.get("data", "")
    if not isinstance(topics, list) or len(topics) < 4:
        return None

    expected_topic0 = compute_event_topic0(INITIALIZE_EVENT_SIG)
    if str(topics[0]).lower() != expected_topic0.lower():
        return None

    pool_id_raw = str(topics[1]).strip().lower()
    if not pool_id_raw.startswith("0x"):
        pool_id_raw = "0x" + pool_id_raw
    if len(pool_id_raw) != 66:
        return None

    t2 = str(topics[2]).strip().lower().replace("0x", "").zfill(64)
    t3 = str(topics[3]).strip().lower().replace("0x", "").zfill(64)
    c0 = "0x" + t2[-40:]
    c1 = "0x" + t3[-40:]

    clean_data = str(data_hex).strip().lower()
    if clean_data.startswith("0x"):
        clean_data = clean_data[2:]
    if len(clean_data) < 192:
        return None

    raw_data = bytes.fromhex(clean_data)
    fee = int.from_bytes(raw_data[0:32], "big", signed=False)
    tick_spacing = int.from_bytes(raw_data[32:64], "big", signed=True)
    hooks = "0x" + raw_data[64:96][12:32].hex().lower()

    sqrt_price_x96 = int.from_bytes(raw_data[96:128], "big", signed=False) if len(raw_data) >= 128 else 0
    tick = int.from_bytes(raw_data[128:160], "big", signed=True) if len(raw_data) >= 160 else 0

    block_raw = log_entry.get("blockNumber")
    block_num: Optional[int] = None
    if isinstance(block_raw, int):
        block_num = block_raw
    elif isinstance(block_raw, str) and block_raw.strip():
        b_str = block_raw.strip().lower()
        block_num = int(b_str, 16) if b_str.startswith("0x") else int(b_str)

    return {
        "pool_id": pool_id_raw,
        "currency0": c0,
        "currency1": c1,
        "fee": fee,
        "tickSpacing": tick_spacing,
        "hooks": hooks,
        "sqrtPriceX96": sqrt_price_x96,
        "tick": tick,
        "block_number": block_num,
        "transaction_hash": log_entry.get("transactionHash"),
    }


def verify_pool_key(pool_id: str, key: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Verifies keccak256(abi.encode(currency0, currency1, fee, tickSpacing, hooks)) == poolId.
    Returns (matches, computed_pool_id).
    """
    computed = compute_pool_id(
        key["currency0"],
        key["currency1"],
        int(key["fee"]),
        int(key["tickSpacing"]),
        key["hooks"],
    )
    return (computed.lower() == pool_id.strip().lower(), computed.lower())


def load_contract_addresses(contracts_toml_path: Path = DEFAULT_CONTRACTS_TOML) -> Dict[str, str]:
    """
    Loads the PositionManager and PoolManager addresses strictly from
    config/contracts.toml's [protocols.uniswap_v4] section.

    Deliberately does NOT fall back to [protocols.uniswap_v3].position_manager:
    that is the V3 NonfungiblePositionManager, a different contract that does not
    implement poolKeys(bytes25) and must never be used for Method A.
    """
    if not contracts_toml_path.exists():
        raise FileNotFoundError(f"Contracts configuration not found: {contracts_toml_path}")
    with open(contracts_toml_path, "rb") as f:
        cfg = tomllib.load(f)

    protocols = cfg.get("protocols", {})
    v4_cfg = protocols.get("uniswap_v4", {})

    position_manager = (v4_cfg.get("position_manager") or "").strip().lower()
    pool_manager = (v4_cfg.get("pool_manager") or "").strip().lower()

    if not position_manager or not pool_manager:
        raise ValueError(
            "Missing protocols.uniswap_v4.position_manager or protocols.uniswap_v4.pool_manager "
            "in config/contracts.toml"
        )

    return {
        "position_manager": position_manager,
        "pool_manager": pool_manager,
    }


def count_report_occurrences(reports_dir: Path) -> Dict[str, int]:
    """Fallback counter scanning reports/ for 32-byte poolId occurrences if swap_events_count is missing."""
    counts: Dict[str, int] = Counter()
    if not reports_dir.exists():
        return counts
    for p in reports_dir.rglob("*.json"):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore").lower()
            idx = 0
            while True:
                pos = text.find("0x", idx)
                if pos == -1 or pos + 66 > len(text):
                    break
                candidate = text[pos : pos + 66]
                if all(c in "0123456789abcdef" for c in candidate[2:]):
                    counts[candidate] += 1
                    idx = pos + 66
                else:
                    idx = pos + 2
        except Exception:
            continue
    return counts


def select_unresolved_v4_pools(
    registry_data: Dict[str, Any],
    min_swaps: int = DEFAULT_MIN_SWAPS,
    max_pools: Optional[int] = None,
    reports_dir: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Extracts unresolved V4 pools:
    Returns (candidate_pools, all_unresolved_v4_pools).
    - candidate_pools: filtered by swap_events_count >= min_swaps, sorted descending by activity.
    - all_unresolved_v4_pools: all 13,952 V4_UNRESOLVED pools in registry.
    """
    pools_map = registry_data.get("pools", {})
    if isinstance(pools_map, dict):
        pool_items = list(pools_map.values())
    elif isinstance(pools_map, list):
        pool_items = pool_items = pools_map
    else:
        pool_items = []

    fallback_counts: Optional[Dict[str, int]] = None
    all_unresolved: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []

    for entry in pool_items:
        if not isinstance(entry, dict):
            continue
        status = entry.get("status", "")
        is_v4 = bool(entry.get("is_v4") or entry.get("venue") == "uniswap_v4")
        if not is_v4 or status != "V4_UNRESOLVED":
            continue

        pid = str(entry.get("pool", "")).strip().lower()
        if not pid.startswith("0x") or len(pid) != 66:
            continue

        if "swap_events_count" in entry and entry["swap_events_count"] is not None:
            activity = int(entry["swap_events_count"])
        else:
            if fallback_counts is None:
                fallback_counts = count_report_occurrences(reports_dir or (ROOT / "reports"))
            activity = int(fallback_counts.get(pid, 0))

        item_copy = dict(entry)
        item_copy["pool"] = pid
        item_copy["activity_score"] = activity
        all_unresolved.append(item_copy)

        if activity >= min_swaps:
            candidates.append(item_copy)

    candidates.sort(key=lambda x: (-int(x["activity_score"]), str(x["pool"])))
    all_unresolved.sort(key=lambda x: (-int(x["activity_score"]), str(x["pool"])))

    if max_pools is not None and max_pools >= 0:
        candidates = candidates[:max_pools]

    return candidates, all_unresolved


def atomic_write_json(target_path: Path, payload: Any) -> None:
    """Atomically writes JSON payload to target_path via temporary file replacement."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp_path, target_path)


def load_existing_poolkeys(poolkeys_path: Path) -> Dict[str, Dict[str, Any]]:
    """Loads existing data/v4_poolkeys.json if present for incremental merge."""
    if not poolkeys_path.exists():
        return {}
    try:
        with open(poolkeys_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if "pools" in data and isinstance(data["pools"], dict):
                return dict(data["pools"])
            return {k.lower(): v for k, v in data.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def save_poolkeys_incremental(
    poolkeys_path: Path,
    new_entries: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Incrementally merges new resolved PoolKey entries and writes atomically."""
    existing = load_existing_poolkeys(poolkeys_path)
    for pid, record in new_entries.items():
        existing[pid.lower()] = record
    payload = {
        "schema_version": "2.0.0",
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_resolved_keys": len(existing),
        "pools": existing,
    }
    atomic_write_json(poolkeys_path, payload)
    return existing


def load_checkpoint(checkpoint_path: Path) -> Dict[str, Any]:
    """Loads checkpoint file for resumable scanning."""
    if checkpoint_path.exists():
        try:
            with open(checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {
                    "method_a_checked": dict(data.get("method_a_checked", {})),
                    "method_b_batches": dict(data.get("method_b_batches", {})),
                    "method_c_last_scanned_block": data.get("method_c_last_scanned_block"),
                    "method_c_window_span": data.get("method_c_window_span"),
                }
        except Exception:
            pass
    return {
        "method_a_checked": {},
        "method_b_batches": {},
        "method_c_last_scanned_block": None,
        "method_c_window_span": None,
    }


def save_checkpoint(checkpoint_path: Path, checkpoint_state: Dict[str, Any]) -> None:
    """Atomically saves checkpoint state."""
    payload = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "method_a_checked": checkpoint_state.get("method_a_checked", {}),
        "method_b_batches": checkpoint_state.get("method_b_batches", {}),
        "method_c_last_scanned_block": checkpoint_state.get("method_c_last_scanned_block"),
        "method_c_window_span": checkpoint_state.get("method_c_window_span"),
    }
    atomic_write_json(checkpoint_path, payload)


def compute_activity_brackets(
    pools_list: List[Dict[str, Any]],
    resolved_pool_ids: Set[str],
) -> Dict[str, Any]:
    """
    Computes resolution rates across swap count brackets.
    Explicitly marks brackets with total < DEGENERATE_MIN_SAMPLE_SIZE (or denominator == 0)
    as DEGENERATE per Anti-Fabrication Rule 3, excluding them from aggregate rate verdicts.
    """
    bracket_defs: List[Tuple[str, Callable[[int], bool]]] = [
        ("swaps_ge_1000", lambda s: s >= 1000),
        ("swaps_100_to_999", lambda s: 100 <= s <= 999),
        ("swaps_10_to_99", lambda s: 10 <= s <= 99),
        ("swaps_1_to_9", lambda s: 1 <= s <= 9),
        ("swaps_eq_0", lambda s: s == 0),
    ]
    brackets_out: Dict[str, Any] = {}
    valid_total = 0
    valid_resolved = 0

    for label, predicate in bracket_defs:
        in_bracket = [p for p in pools_list if predicate(int(p.get("activity_score", 0)))]
        total_n = len(in_bracket)
        resolved_n = sum(1 for p in in_bracket if str(p["pool"]).lower() in resolved_pool_ids)
        swaps_sum = sum(int(p.get("activity_score", 0)) for p in in_bracket)

        if total_n < DEGENERATE_MIN_SAMPLE_SIZE:
            status = "DEGENERATE"
            rate_pct: Optional[float] = None
            reason = (
                f"Sample size n={total_n} is below minimum threshold {DEGENERATE_MIN_SAMPLE_SIZE}; "
                "excluded from aggregate resolution verdict."
            )
        else:
            status = "VALID"
            rate_pct = round((resolved_n / total_n) * 100.0, 4)
            reason = f"n={total_n} >= {DEGENERATE_MIN_SAMPLE_SIZE}"
            valid_total += total_n
            valid_resolved += resolved_n

        brackets_out[label] = {
            "total_pools": total_n,
            "resolved_pools": resolved_n,
            "unresolved_pools": total_n - resolved_n,
            "total_swaps_in_bracket": swaps_sum,
            "resolution_rate_pct": rate_pct,
            "judgment_status": status,
            "judgment_note": reason,
        }

    non_degenerate_rate_pct = (
        round((valid_resolved / valid_total) * 100.0, 4) if valid_total >= DEGENERATE_MIN_SAMPLE_SIZE else None
    )
    return {
        "brackets": brackets_out,
        "non_degenerate_pools_total": valid_total,
        "non_degenerate_pools_resolved": valid_resolved,
        "non_degenerate_resolution_rate_pct": non_degenerate_rate_pct,
        "overall_judgment_status": "VALID" if valid_total >= DEGENERATE_MIN_SAMPLE_SIZE else "DEGENERATE",
    }


def build_dynamic_conclusion(
    candidates_count: int,
    candidates_resolved: int,
    all_unresolved_count: int,
    all_resolved: int,
    total_stored_keys: int,
    count_method_c: int,
    count_method_a: int,
    mismatch_count: int,
    budget_exhausted: bool,
    total_calls: int,
    effective_max_calls: int,
    position_manager_skipped: bool,
) -> str:
    """
    Constructs the diagnostic summary purely from runtime variables (Anti-Fabrication Rules 1 & 2).
    Never uses pre-baked conclusion strings or unquantified adjectives.
    """
    budget_state = "BUDGET_EXHAUSTED" if budget_exhausted else "WITHIN_BUDGET"
    c_rate = (candidates_resolved / candidates_count * 100.0) if candidates_count > 0 else 0.0
    all_rate = (all_resolved / all_unresolved_count * 100.0) if all_unresolved_count > 0 else 0.0

    pm_note = "PositionManager 未校验跳过" if position_manager_skipped else f"method_a={count_method_a}"

    return (
        f"state={budget_state}: candidates={candidates_resolved}/{candidates_count} ({c_rate:.2f}%, "
        f"delta_unresolved={candidates_count - candidates_resolved}); "
        f"all_registry_unresolved={all_resolved}/{all_unresolved_count} ({all_rate:.2f}%, "
        f"delta_unresolved={all_unresolved_count - all_resolved}); "
        f"total_verified_keys_in_store={total_stored_keys}; "
        f"method_c_official_scan={count_method_c}, {pm_note}, "
        f"key_mismatch_discarded={mismatch_count}, rpc_calls={total_calls}/{effective_max_calls} "
        f"(remaining_budget={effective_max_calls - total_calls})."
    )


class V4PoolKeyResolver:
    """
    Executes Uniswap V4 PoolKey resolution via Official Robinhood RPC full-history Initialize scan.
    Maintains adaptive windowing (AIMD), strict rate limiting (<= 0.1 req/s, interval >= 10s),
    and cryptographic verification.
    """

    def __init__(
        self,
        client: Any,
        position_manager: str,
        pool_manager: str,
        max_calls: int = DEFAULT_MAX_CALLS,
        logs_span: int = DEFAULT_LOGS_SPAN,
        max_logs_span: int = DEFAULT_MAX_LOGS_SPAN,
        from_block: int = 0,
        to_block: Optional[int] = None,
        batch_size: int = MAX_BATCH_OR_TOPICS,
        enable_position_manager: bool = False,
        consecutive_success_threshold: int = 2,
        checkpoint_path: Path = DEFAULT_CHECKPOINT_PATH,
        poolkeys_path: Path = DEFAULT_POOLKEYS_PATH,
        report_path: Path = DEFAULT_REPORT_PATH,
    ):
        self.client = client
        self.position_manager = position_manager.lower()
        self.pool_manager = pool_manager.lower()
        self.requested_max_calls = int(max_calls)
        self.effective_max_calls = min(max(0, int(max_calls)), HARD_CAP_MAX_CALLS)
        self.logs_span = max(1, int(logs_span))
        self.max_logs_span = max(self.logs_span, int(max_logs_span))
        self.from_block = max(0, int(from_block))
        self.to_block = to_block
        self.batch_size = min(max(1, int(batch_size)), MAX_BATCH_OR_TOPICS)
        self.enable_position_manager = bool(enable_position_manager)
        self.consecutive_success_threshold = max(1, int(consecutive_success_threshold))
        self.checkpoint_path = checkpoint_path
        self.poolkeys_path = poolkeys_path
        self.report_path = report_path

        self.calls_by_method: Dict[str, int] = Counter()
        self.cu_by_method: Dict[str, int] = Counter()
        self.calls_by_window_size: Dict[int, int] = Counter()
        self.total_calls = 0
        self.total_cu = 0
        self.budget_exhausted = False

        self.failure_counts: Dict[str, int] = Counter()
        self.success_by_method: Dict[str, int] = Counter()

    def _can_make_call(self) -> bool:
        if self.total_calls >= self.effective_max_calls:
            self.budget_exhausted = True
            return False
        return True

    def _dispatch_rpc(self, method: str, params: List[Any]) -> Optional[Dict[str, Any]]:
        if not self._can_make_call():
            return None
        try:
            res = self.client.call_raw(method, params)
        except RuntimeError as exc:
            if "CAP_EXCEEDED" in str(exc) or "ALLOWANCE_EXCEEDED" in str(exc):
                self.budget_exhausted = True
                return None
            raise

        cu_cost = int(res.get("cu_cost", 10))
        self.calls_by_method[method] += 1
        self.cu_by_method[method] += cu_cost
        self.total_calls += 1
        self.total_cu += cu_cost
        return res

    def resolve(
        self,
        candidates: List[Dict[str, Any]],
        all_unresolved: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Runs the V4 PoolKey resolution pipeline."""
        if all_unresolved is None:
            all_unresolved = candidates

        checkpoint = load_checkpoint(self.checkpoint_path)
        existing_keys = load_existing_poolkeys(self.poolkeys_path)
        newly_resolved: Dict[str, Dict[str, Any]] = {}

        # ---------------------------------------------------------
        # Method A: PositionManager.poolKeys (Default: Disabled)
        # ---------------------------------------------------------
        if self.enable_position_manager:
            method_a_checked: Dict[str, str] = checkpoint.get("method_a_checked", {})
            for item in candidates:
                pid = str(item["pool"]).lower()
                if pid in existing_keys and existing_keys[pid].get("verified") is True:
                    continue
                if method_a_checked.get(pid) in ("ALL_ZERO", "KEY_MISMATCH", "RESOLVED"):
                    continue
                if not self._can_make_call():
                    self.failure_counts["BUDGET_EXHAUSTED"] += 1
                    continue

                calldata = build_poolkeys_calldata(pid)
                res = self._dispatch_rpc("eth_call", [{"to": self.position_manager, "data": calldata}, "latest"])
                if res is None:
                    self.failure_counts["BUDGET_EXHAUSTED"] += 1
                    continue
                if not res.get("ok"):
                    self.failure_counts["RPC_ERROR"] += 1
                    continue

                decoded = decode_poolkeys_return(str(res.get("result") or ""))
                if decoded is None:
                    self.failure_counts["NOT_IN_POSITION_MANAGER"] += 1
                    method_a_checked[pid] = "ALL_ZERO"
                    continue

                matches, computed_id = verify_pool_key(pid, decoded)
                if not matches:
                    self.failure_counts["KEY_MISMATCH"] += 1
                    method_a_checked[pid] = "KEY_MISMATCH"
                    continue

                record = {
                    "pool_id": pid,
                    "currency0": decoded["currency0"],
                    "currency1": decoded["currency1"],
                    "fee": decoded["fee"],
                    "tickSpacing": decoded["tickSpacing"],
                    "hooks": decoded["hooks"],
                    "method": "position_manager_poolKeys",
                    "verified": True,
                    "computed_pool_id": computed_id,
                    "block_source": "latest",
                    "resolved_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                newly_resolved[pid] = record
                existing_keys[pid] = record
                method_a_checked[pid] = "RESOLVED"
                self.success_by_method["position_manager_poolKeys"] += 1

            checkpoint["method_a_checked"] = method_a_checked
            save_checkpoint(self.checkpoint_path, checkpoint)
            if newly_resolved:
                save_poolkeys_incremental(self.poolkeys_path, newly_resolved)
        else:
            # Record that PositionManager (Method A) was skipped: it is opt-in and this
            # tool performs no independent runtime selector verification (see
            # POSITION_MANAGER_METHOD_A_NOTE_MSG).
            self.failure_counts["POSITION_MANAGER_SKIPPED"] = len(candidates)

        # ---------------------------------------------------------
        # Method C: Full-History Initialize Scan on Official RH RPC (Default)
        # ---------------------------------------------------------
        if not self.budget_exhausted:
            target_to_block = self.to_block
            if target_to_block is None:
                if self._can_make_call():
                    head_res = self._dispatch_rpc("eth_blockNumber", [])
                    if head_res and head_res.get("ok") and head_res.get("result"):
                        res_str = str(head_res["result"]).strip()
                        target_to_block = int(res_str, 16) if res_str.startswith("0x") else int(res_str)
                if target_to_block is None and self.budget_exhausted:
                    self.failure_counts["BUDGET_EXHAUSTED"] += 1

            if target_to_block is not None and target_to_block >= self.from_block:
                topic0 = compute_event_topic0(INITIALIZE_EVENT_SIG)
                curr_span = self.logs_span
                max_span = self.max_logs_span
                consecutive_successes = 0

                # Resumable progress tracking
                resume_from = checkpoint.get("method_c_last_scanned_block")
                if resume_from is not None and isinstance(resume_from, int):
                    curr_start = max(self.from_block, resume_from + 1)
                else:
                    curr_start = self.from_block

                while curr_start <= target_to_block:
                    if not self._can_make_call():
                        break

                    curr_end = min(curr_start + curr_span - 1, target_to_block)
                    self.calls_by_window_size[curr_span] += 1

                    filter_param = {
                        "address": self.pool_manager,
                        "fromBlock": hex(curr_start),
                        "toBlock": hex(curr_end),
                        "topics": [topic0],
                    }

                    log_res = self._dispatch_rpc("eth_getLogs", [filter_param])
                    if log_res is None:
                        # Budget reached
                        break

                    if not log_res.get("ok"):
                        self.failure_counts["RPC_ERROR"] += 1
                        consecutive_successes = 0
                        # Adaptive halving on error
                        if curr_span > 1:
                            curr_span = max(1, curr_span // 2)
                            # Retry current range with halved window
                            continue
                        else:
                            # Advance past single block failure
                            curr_start += 1
                            continue

                    # Successful response: process logs
                    consecutive_successes += 1
                    logs_list = log_res.get("result") or []
                    if isinstance(logs_list, list):
                        for log_item in logs_list:
                            if not isinstance(log_item, dict):
                                continue
                            parsed = decode_initialize_log(log_item)
                            if parsed is None:
                                continue
                            log_pid = parsed["pool_id"].lower()

                            matches, computed_id = verify_pool_key(log_pid, parsed)
                            if not matches:
                                self.failure_counts["KEY_MISMATCH"] += 1
                                continue

                            # Persist ALL valid decoded PoolKeys (full store)
                            record = {
                                "pool_id": log_pid,
                                "currency0": parsed["currency0"],
                                "currency1": parsed["currency1"],
                                "fee": parsed["fee"],
                                "tickSpacing": parsed["tickSpacing"],
                                "hooks": parsed["hooks"],
                                "method": "official_rh_initialize_scan",
                                "verified": True,
                                "computed_pool_id": computed_id,
                                "block_source": parsed["block_number"],
                                "transaction_hash": parsed.get("transaction_hash"),
                                "resolved_at_utc": datetime.now(timezone.utc).isoformat(),
                            }
                            newly_resolved[log_pid] = record
                            existing_keys[log_pid] = record
                            self.success_by_method["official_rh_initialize_scan"] += 1

                    # Checkpoint progress after successfully scanning range
                    checkpoint["method_c_last_scanned_block"] = curr_end
                    checkpoint["method_c_window_span"] = curr_span
                    save_checkpoint(self.checkpoint_path, checkpoint)
                    if newly_resolved:
                        save_poolkeys_incremental(self.poolkeys_path, newly_resolved)

                    # Advance start block
                    curr_start = curr_end + 1

                    # Adaptive doubling on consecutive successes up to ceiling
                    if consecutive_successes >= self.consecutive_success_threshold:
                        curr_span = min(max_span, curr_span * 2)
                        consecutive_successes = 0

        # Final persistent write of pool keys
        merged_keys = save_poolkeys_incremental(self.poolkeys_path, newly_resolved)
        resolved_set = {
            pid.lower() for pid, rec in merged_keys.items() if isinstance(rec, dict) and rec.get("verified") is True
        }

        # Activity brackets for both candidates and all unresolved pools
        candidates_resolved_cnt = sum(1 for c in candidates if str(c["pool"]).lower() in resolved_set)
        all_resolved_cnt = sum(1 for p in all_unresolved if str(p["pool"]).lower() in resolved_set)

        activity_summary_candidates = compute_activity_brackets(candidates, resolved_set)
        activity_summary_all = compute_activity_brackets(all_unresolved, resolved_set)

        conclusion_text = build_dynamic_conclusion(
            candidates_count=len(candidates),
            candidates_resolved=candidates_resolved_cnt,
            all_unresolved_count=len(all_unresolved),
            all_resolved=all_resolved_cnt,
            total_stored_keys=len(resolved_set),
            count_method_c=int(self.success_by_method.get("official_rh_initialize_scan", 0)),
            count_method_a=int(self.success_by_method.get("position_manager_poolKeys", 0)),
            mismatch_count=int(self.failure_counts.get("KEY_MISMATCH", 0)),
            budget_exhausted=self.budget_exhausted,
            total_calls=self.total_calls,
            effective_max_calls=self.effective_max_calls,
            position_manager_skipped=not self.enable_position_manager,
        )

        report_payload = {
            "schema_version": "2.0.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "BUDGET_EXHAUSTED" if self.budget_exhausted else "COMPLETED",
            "contracts_used": {
                "position_manager": self.position_manager,
                "pool_manager": self.pool_manager,
            },
            "position_manager_audit": {
                "enabled": self.enable_position_manager,
                "selector_verified": False,
                "status_message": POSITION_MANAGER_METHOD_A_NOTE_MSG,
            },
            "parameters": {
                "method": "official_rh_initialize_scan",
                "min_swaps": candidates[-1]["activity_score"] if candidates else 0,
                "candidates_evaluated": len(candidates),
                "all_unresolved_evaluated": len(all_unresolved),
                "from_block": self.from_block,
                "to_block": self.to_block,
                "initial_logs_span": self.logs_span,
                "max_logs_span": self.max_logs_span,
                "requested_max_calls": self.requested_max_calls,
                "effective_max_calls": self.effective_max_calls,
                "hard_cap_max_calls": HARD_CAP_MAX_CALLS,
            },
            "resolution_summary": {
                "candidates_count": len(candidates),
                "candidates_resolved": candidates_resolved_cnt,
                "candidates_resolution_rate_pct": (
                    round((candidates_resolved_cnt / len(candidates)) * 100.0, 4) if candidates else 0.0
                ),
                "all_unresolved_count": len(all_unresolved),
                "all_unresolved_resolved": all_resolved_cnt,
                "all_unresolved_resolution_rate_pct": (
                    round((all_resolved_cnt / len(all_unresolved)) * 100.0, 4) if all_unresolved else 0.0
                ),
                "newly_resolved_this_run": len(newly_resolved),
                "total_verified_in_poolkeys_store": len(resolved_set),
                "success_by_method": {
                    "official_rh_initialize_scan": int(self.success_by_method.get("official_rh_initialize_scan", 0)),
                    "position_manager_poolKeys": int(self.success_by_method.get("position_manager_poolKeys", 0)),
                },
                "failure_distribution": {
                    "KEY_MISMATCH": int(self.failure_counts.get("KEY_MISMATCH", 0)),
                    "RPC_ERROR": int(self.failure_counts.get("RPC_ERROR", 0)),
                    "BUDGET_EXHAUSTED": int(self.failure_counts.get("BUDGET_EXHAUSTED", 0)),
                    "POSITION_MANAGER_SKIPPED": int(self.failure_counts.get("POSITION_MANAGER_SKIPPED", 0)),
                    "NOT_IN_POSITION_MANAGER": int(self.failure_counts.get("NOT_IN_POSITION_MANAGER", 0)),
                },
            },
            "activity_brackets_candidates": activity_summary_candidates,
            "activity_brackets_all_unresolved": activity_summary_all,
            "window_telemetry": {
                "initial_span": self.logs_span,
                "max_span": self.max_logs_span,
                "calls_by_window_size": {
                    str(span): count for span, count in sorted(self.calls_by_window_size.items())
                },
            },
            "rpc_telemetry": {
                "calls_by_method": dict(self.calls_by_method),
                "cu_by_method": dict(self.cu_by_method),
                "total_rpc_calls": self.total_calls,
                "total_cu_estimated": self.total_cu,
                "budget_exhausted": self.budget_exhausted,
            },
            "diagnostic_verdict": conclusion_text,
        }

        atomic_write_json(self.report_path, report_payload)
        return report_payload


def apply_poolkeys_to_registry(
    registry_path: Path,
    poolkeys_path: Path,
    output_registry_path: Path,
) -> Dict[str, Any]:
    """
    Merges verified PoolKeys from data/v4_poolkeys.json into a copy of pool_registry.json
    and writes atomically to output_registry_path.
    Strictly forbids overwriting the source registry_path directly.
    """
    if registry_path.resolve() == output_registry_path.resolve():
        raise ValueError(
            f"Refusing to overwrite source pool_registry.json directly ({registry_path}). "
            "Specify a separate destination path for --apply-to-registry."
        )

    with open(registry_path, "r", encoding="utf-8") as f:
        reg = json.load(f)

    merged_reg = copy.deepcopy(reg)
    pools_map = merged_reg.get("pools", {})
    poolkeys = load_existing_poolkeys(poolkeys_path)

    newly_applied = 0
    for pid, key_rec in poolkeys.items():
        if not isinstance(key_rec, dict) or not key_rec.get("verified"):
            continue
        matches, _ = verify_pool_key(pid, key_rec)
        if not matches:
            continue

        pid_clean = pid.lower()
        existing_entry = pools_map.get(pid_clean) or pools_map.get(pid)
        if existing_entry and existing_entry.get("status") != "RESOLVED":
            newly_applied += 1

        swap_cnt = int(existing_entry.get("swap_events_count", 0)) if isinstance(existing_entry, dict) else 0
        updated_entry = {
            "pool": pid_clean,
            "token0": key_rec["currency0"],
            "token1": key_rec["currency1"],
            "fee": int(key_rec["fee"]),
            "tickSpacing": int(key_rec["tickSpacing"]),
            "hooks": key_rec["hooks"],
            "venue": "uniswap_v4",
            "is_v4": True,
            "status": "RESOLVED",
            "resolved_via_method": key_rec.get("method", "v4_poolkey_resolver"),
            "block_source": key_rec.get("block_source"),
            "swap_events_count": swap_cnt,
        }
        pools_map[pid_clean] = updated_entry

    # Recompute registry coverage metrics
    total_resolvable = 0
    resolvable_swaps = 0
    v4_resolved_cnt = 0
    v4_unresolved_cnt = 0
    total_swaps = int(merged_reg.get("total_swap_events", 0))

    for p_entry in pools_map.values():
        if not isinstance(p_entry, dict):
            continue
        st = p_entry.get("status")
        sw = int(p_entry.get("swap_events_count", 0))
        is_v4 = bool(p_entry.get("is_v4") or p_entry.get("venue") == "uniswap_v4")
        if st == "RESOLVED" or (not is_v4 and p_entry.get("token0") and p_entry.get("token1")):
            total_resolvable += 1
            resolvable_swaps += sw
        if is_v4:
            if st == "RESOLVED":
                v4_resolved_cnt += 1
            else:
                v4_unresolved_cnt += 1

    merged_reg["total_resolvable_pools"] = total_resolvable
    merged_reg["resolvable_swap_events"] = resolvable_swaps
    if total_swaps > 0:
        cov_rate = resolvable_swaps / total_swaps
        merged_reg["coverage_rate"] = round(cov_rate, 4)
        merged_reg["coverage_percentage"] = round(cov_rate * 100.0, 2)

    if isinstance(merged_reg.get("v4_resolution_summary"), dict):
        merged_reg["v4_resolution_summary"]["resolved"] = v4_resolved_cnt
        merged_reg["v4_resolution_summary"]["unresolved"] = v4_unresolved_cnt
        merged_reg["v4_resolution_summary"]["newly_applied_from_v4_poolkeys"] = newly_applied

    atomic_write_json(output_registry_path, merged_reg)
    return {
        "output_registry_path": str(output_registry_path),
        "newly_applied_pools": newly_applied,
        "v4_resolved_total": v4_resolved_cnt,
        "v4_unresolved_total": v4_unresolved_cnt,
        "total_resolvable_pools": total_resolvable,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "R14-V4KEY Round 2: Uniswap V4 PoolKey Resolver via official Robinhood RPC "
            "full history Initialize scan with adaptive windowing and position manager auditing."
        )
    )
    parser.add_argument(
        "--method",
        choices=["official_scan", "position_manager", "all"],
        default="official_scan",
        help="Resolution method: official_scan (Method C, default), position_manager (Method A), or all.",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_PATH,
        help="Path to input pool_registry.json (read-only; never modified in place).",
    )
    parser.add_argument(
        "--output-keys",
        type=Path,
        default=DEFAULT_POOLKEYS_PATH,
        help="Path to incremental PoolKey store (default: data/v4_poolkeys.json).",
    )
    parser.add_argument(
        "--output-report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Path to resolution telemetry report (default: reports/audit8/V4_POOLKEY_RESOLUTION.json).",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=DEFAULT_CHECKPOINT_PATH,
        help="Path to checkpoint file for resumable scanning.",
    )
    parser.add_argument(
        "--contracts-config",
        type=Path,
        default=DEFAULT_CONTRACTS_TOML,
        help="Path to contracts.toml containing PositionManager and PoolManager addresses.",
    )
    parser.add_argument(
        "--min-swaps",
        type=int,
        default=DEFAULT_MIN_SWAPS,
        help=f"Minimum swap_events_count to include unresolved V4 pools in candidate set (default: {DEFAULT_MIN_SWAPS}).",
    )
    parser.add_argument(
        "--max-pools",
        type=int,
        default=None,
        help="Maximum number of prioritized unresolved V4 pools to evaluate.",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=DEFAULT_MAX_CALLS,
        help=f"Maximum RPC calls allowed (default: {DEFAULT_MAX_CALLS}, hard cap: {HARD_CAP_MAX_CALLS}).",
    )
    parser.add_argument(
        "--logs-span",
        type=int,
        default=DEFAULT_LOGS_SPAN,
        help=f"Initial block span per eth_getLogs call in official Initialize scan (default: {DEFAULT_LOGS_SPAN}).",
    )
    parser.add_argument(
        "--max-logs-span",
        type=int,
        default=DEFAULT_MAX_LOGS_SPAN,
        help=f"Maximum adaptive block span ceiling (default: {DEFAULT_MAX_LOGS_SPAN}).",
    )
    parser.add_argument(
        "--from-block",
        type=int,
        default=0,
        help="Starting block number for official Initialize scan (default: 0).",
    )
    parser.add_argument(
        "--to-block",
        type=int,
        default=None,
        help="Ending block number for official scan (default: latest via eth_blockNumber).",
    )
    parser.add_argument(
        "--enable-position-manager",
        action="store_true",
        default=False,
        help=(
            "Enable Method A PositionManager calls (default: False). "
            f"{POSITION_MANAGER_METHOD_A_NOTE_MSG}."
        ),
    )
    parser.add_argument(
        "--official-rpc-url",
        type=str,
        default=None,
        help=f"Official Robinhood RPC endpoint URL (must match host {OFFICIAL_RH_ALLOWED_HOST}).",
    )
    parser.add_argument(
        "--apply-to-registry",
        type=Path,
        default=None,
        help="Optional destination path to write a merged pool_registry JSON copy without modifying the original.",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.apply_to_registry is not None and not args.max_calls:
        res = apply_poolkeys_to_registry(args.registry, args.output_keys, args.apply_to_registry)
        print(json.dumps(res, indent=2))
        return 0

    with open(args.registry, "r", encoding="utf-8") as f:
        registry_data = json.load(f)

    contracts = load_contract_addresses(args.contracts_config)

    candidates, all_unresolved = select_unresolved_v4_pools(
        registry_data=registry_data,
        min_swaps=args.min_swaps,
        max_pools=args.max_pools,
    )

    if not args.enable_position_manager:
        print(f"[AUDIT] {POSITION_MANAGER_METHOD_A_NOTE_MSG}.")

    client = RobinhoodAuditClient(url=args.official_rpc_url)
    resolver = V4PoolKeyResolver(
        client=client,
        position_manager=contracts["position_manager"],
        pool_manager=contracts["pool_manager"],
        max_calls=args.max_calls,
        logs_span=args.logs_span,
        max_logs_span=args.max_logs_span,
        from_block=args.from_block,
        to_block=args.to_block,
        enable_position_manager=args.enable_position_manager,
        checkpoint_path=args.checkpoint,
        poolkeys_path=args.output_keys,
        report_path=args.output_report,
    )

    report = resolver.resolve(candidates=candidates, all_unresolved=all_unresolved)

    if args.apply_to_registry is not None:
        apply_res = apply_poolkeys_to_registry(
            registry_path=args.registry,
            poolkeys_path=args.output_keys,
            output_registry_path=args.apply_to_registry,
        )
        report["applied_registry"] = apply_res
        atomic_write_json(args.output_report, report)

    print(report["diagnostic_verdict"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
