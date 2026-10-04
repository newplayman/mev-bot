#!/usr/bin/env python3
"""
tools/live/analyze_v2_skips.py -- Post-hoc analysis for ArbExecutorV2 ArbSkipped transactions.

Answers two key operational questions about ArbSkipped transactions:
1. How many were caused by benign small swaps moving pool state slightly, where the arbitrage
   would still have been profitable (OK_PROFIT) if guard bands were wider?
2. How many opportunities were actually depleted/eaten (REVERT_MIN_PROFIT / REVERT_NO_EDGE)?

Purely read-only offline tool. No transactions are signed or broadcasted.
All RPC endpoints and secrets are strictly redacted from stdout, logs, and output files.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import urllib.request
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.arbplan import (
    _extract_leg_target_info,
    encode_execute_arb,
    load_algebra_pools,
    POOL_MANAGER,
)
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.receipt_ledger import ARB_SKIPPED_TOPIC0, parse_arb_skipped
from tools.live.verify_arbplan_calldata import classify_rpc_error
from tools.shadow.provider import ProviderConfig, load_provider_config

logger = logging.getLogger("analyze_v2_skips")

REDACTED = "<redacted>"
UINT256_MAX = (1 << 256) - 1

# Simulation outcome classes
OK_PROFIT = "OK_PROFIT"
REVERT_MIN_PROFIT = "REVERT_MIN_PROFIT"
REVERT_NO_EDGE = "REVERT_NO_EDGE"
HISTORICAL_STATE_UNAVAILABLE = "HISTORICAL_STATE_UNAVAILABLE"
REVERT_MAX_BLOCK = "REVERT_MAX_BLOCK"
REVERT_DEADLINE = "REVERT_DEADLINE"
REVERT_OTHER = "REVERT_OTHER"
RPC_ERROR = "RPC_ERROR"

BUCKETS = ("<0.01%", "0.01-0.1%", "0.1-1%", ">1%")

# Event topics for intermediate event attribution
# Uniswap V2 Pair events (Sync, Swap, Mint, Burn)
# Event signatures:
#   Sync(uint112 reserve0, uint112 reserve1)
#   Swap(address sender, uint256 amount0In, uint256 amount1In, uint256 amount0Out, uint256 amount1Out, address to)
#   Mint(address sender, uint256 amount0, uint256 amount1)
#   Burn(address sender, uint256 amount0, uint256 amount1, address to)
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"


def _compute_topic0(signature: str) -> str:
    from Crypto.Hash import keccak
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


V2_MINT_TOPIC = _compute_topic0("Mint(address,uint256,uint256)")
V2_BURN_TOPIC = _compute_topic0("Burn(address,uint256,uint256,address)")

# Uniswap V3 / Pancakeswap V3 Pool events (Swap, Mint, Burn)
# Event signatures:
#   Swap(address sender, address recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick)
#   Swap(address sender, address recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint128 protocolSwapFee0, uint128 protocolSwapFee1)
#   Mint(address sender, address owner, int24 tickLower, int24 tickUpper, uint128 amount, uint256 amount0, uint256 amount1)
#   Burn(address owner, int24 tickLower, int24 tickUpper, uint128 amount, uint256 amount0, uint256 amount1)
V3_SWAP_TOPIC_UNISWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
V3_SWAP_TOPIC_PANCAKE = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
V3_SWAP_TOPICS = (V3_SWAP_TOPIC_UNISWAP, V3_SWAP_TOPIC_PANCAKE)
V3_MINT_TOPIC = "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
V3_BURN_TOPIC = "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"

# Uniswap V4 PoolManager events (Swap, ModifyLiquidity)
# Event signatures:
#   Swap(bytes32 id, address sender, int128 amount0, int128 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint24 fee)
#   ModifyLiquidity(bytes32 id, address sender, int24 tickLower, int24 tickUpper, int256 liquidityDelta, bytes32 salt)
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V4_MODIFY_LIQUIDITY_TOPIC = "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"

# Attribution classification constants
ATTR_EATEN_BY_COMPETITOR = "EATEN_BY_COMPETITOR"
ATTR_EATEN_BY_OTHER_ARB = "EATEN_BY_OTHER_ARB"
ATTR_UNRELATED_SWAPS_ONLY = "UNRELATED_SWAPS_ONLY"
ATTR_NO_INTERVENING_EVENTS = "NO_INTERVENING_EVENTS"
ATTR_UNKNOWN = "UNKNOWN"
ATTRIBUTION_CLASSES = (
    ATTR_EATEN_BY_COMPETITOR,
    ATTR_EATEN_BY_OTHER_ARB,
    ATTR_UNRELATED_SWAPS_ONLY,
    ATTR_NO_INTERVENING_EVENTS,
    ATTR_UNKNOWN,
)

DEFAULT_COMPETITOR = "0x2b833798b5f89885" + "83bd3aff2aa1a88cbe9206bf"
DEFAULT_COMPETITORS = (DEFAULT_COMPETITOR,)


class SecretRedactor:
    """Tracks secrets (URLs, API keys) and strips them from any string."""

    def __init__(self) -> None:
        self._secrets: Set[str] = set()

    def add(self, secret: Optional[str]) -> None:
        if not secret:
            return
        clean = secret.strip()
        if len(clean) >= 4:
            self._secrets.add(clean)
            for part in clean.replace("//", "/").split("/"):
                sub = part.split("?")[0].strip()
                if len(sub) >= 12:
                    self._secrets.add(sub)
            if "?" in clean:
                qs = clean.split("?", 1)[1]
                for param in qs.split("&"):
                    if "=" in param:
                        val = param.split("=", 1)[1].strip()
                        if len(val) >= 6:
                            self._secrets.add(val)

    def redact(self, text: str) -> str:
        if not text:
            return text
        res = text
        for s in sorted(self._secrets, key=len, reverse=True):
            if s in res:
                res = res.replace(s, REDACTED)
        return res


class RpcBudgetExceeded(RuntimeError):
    """Raised when the configured RPC call budget is exhausted."""


class ReadOnlyRpcClient:
    """Minimal, strictly read-only RPC client enforcing a call limit and method whitelist."""

    ALLOWED_METHODS = frozenset({
        "eth_getTransactionByHash",
        "eth_getTransactionReceipt",
        "eth_call",
        "eth_getLogs",
        "eth_getBlockByNumber",
    })

    def __init__(self, endpoint_url: str, max_calls: int = 1500, timeout: float = 15.0) -> None:
        self._url = endpoint_url
        self._max_calls = max(1, max_calls)
        self._timeout = timeout
        self.call_count = 0
        self.calls_by_method: Dict[str, int] = {}
        self._id = 0

    def call(self, method: str, params: Sequence[Any]) -> Any:
        if method not in self.ALLOWED_METHODS:
            raise ValueError(f"RPC method {method!r} is not in the read-only whitelist")
        if self.call_count >= self._max_calls:
            raise RpcBudgetExceeded(
                f"RPC budget exhausted ({self.call_count}/{self._max_calls} calls sent)"
            )

        self.call_count += 1
        self.calls_by_method[method] = self.calls_by_method.get(method, 0) + 1
        self._id += 1
        req_payload = {
            "jsonrpc": "2.0",
            "id": self._id,
            "method": method,
            "params": list(params),
        }
        body = json.dumps(req_payload).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "analyze-v2-skips/1.0"},
        )

        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
                res = json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                res = json.loads(err_body)
            except Exception:
                raise RuntimeError(f"HTTP {exc.code}: {err_body[:200]}") from exc
        except Exception as exc:
            raise RuntimeError(f"RPC transport error on {method}: {type(exc).__name__}") from exc

        if isinstance(res, dict) and "error" in res and res["error"] is not None:
            return {"ok": False, "error": res["error"]}
        if isinstance(res, dict) and "result" in res:
            return {"ok": True, "result": res["result"]}
        return {"ok": False, "error": f"Invalid JSON-RPC response: {res!r}"[:200]}


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def parse_order_sources(run_dirs: Sequence[Path]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Parses sent orders and quote blocks from run directories:
    Returns (sent_orders, order_id_to_quote_block).
    """
    sent_orders: List[Dict[str, Any]] = []
    order_quote_blocks: Dict[str, int] = {}

    for r_dir in run_dirs:
        p_orders = r_dir / "runner_orders.jsonl"
        p_sim = r_dir / "simulate.jsonl"

        # 1. Read quote_block from simulate.jsonl
        if p_sim.is_file():
            for rec in read_jsonl(p_sim):
                oid = rec.get("order_id")
                qb = rec.get("quote_block")
                if oid and qb is not None:
                    try:
                        order_quote_blocks[str(oid)] = int(qb)
                    except (ValueError, TypeError):
                        pass

        # 2. Read runner_orders.jsonl
        if p_orders.is_file():
            # First pass: map settled results per order_id in this run dir
            settled_results: Dict[str, str] = {}
            for rec in read_jsonl(p_orders):
                if rec.get("outcome") == "settled" and rec.get("order_id"):
                    settled_results[str(rec["order_id"])] = str(rec.get("result", ""))

            for rec in read_jsonl(p_orders):
                if rec.get("outcome") == "sent" and rec.get("tx_hash"):
                    oid = str(rec.get("order_id", ""))
                    sent_orders.append({
                        "order_id": oid,
                        "tx_hash": str(rec["tx_hash"]).lower(),
                        "nonce": rec.get("nonce"),
                        "run_dir": str(r_dir),
                        "settled_result": settled_results.get(oid),
                    })

    return sent_orders, order_quote_blocks


def load_ledger_entries(state_dir: Path) -> Dict[str, Dict[str, Any]]:
    """
    Loads order entries from state_dir (receipt_ledger_snapshot.json and/or receipt_ledger.jsonl).
    Returns mapping: order_id -> entry_dict.
    """
    entries: Dict[str, Dict[str, Any]] = {}
    snap_path = state_dir / "receipt_ledger_snapshot.json"
    log_path = state_dir / "receipt_ledger.jsonl"

    if snap_path.is_file():
        try:
            data = json.loads(snap_path.read_text(encoding="utf-8"))
            for oid, ent in (data.get("entries") or {}).items():
                entries[str(oid)] = ent
        except Exception as exc:
            logger.warning("Failed to load snapshot %s: %s", snap_path, exc)

    if log_path.is_file():
        try:
            for rec in read_jsonl(log_path):
                ev = rec.get("event")
                oid = str(rec.get("order_id", ""))
                if not oid:
                    continue
                if ev == "register":
                    entries.setdefault(oid, {"order_id": oid, "state": "reserved"})
                elif ev == "bind_tx":
                    ent = entries.setdefault(oid, {"order_id": oid})
                    ent["tx_hash"] = rec.get("tx_hash")
                    ent["nonce"] = rec.get("nonce")
                    ent["state"] = "submitted"
                elif ev == "settle":
                    ent = entries.setdefault(oid, {"order_id": oid})
                    ent["state"] = "settled"
                    ent["settlement"] = rec.get("settlement")
        except Exception as exc:
            logger.warning("Failed to parse log %s: %s", log_path, exc)

    return entries


def cross_check_order_with_ledger(
    order: Dict[str, Any], ledger_entries: Dict[str, Dict[str, Any]]
) -> Tuple[str, Optional[str]]:
    """
    Cross-checks sent order with ledger entry.
    Returns (status_str, ledger_result).
    """
    oid = order.get("order_id")
    if not oid or oid not in ledger_entries:
        return "NOT_IN_LEDGER", None

    lent = ledger_entries[oid]
    tx_hash = order.get("tx_hash", "").lower()
    ltx = str(lent.get("tx_hash", "")).lower()

    if ltx and ltx != tx_hash:
        return f"TX_HASH_MISMATCH(ledger={ltx})", None

    settlement = lent.get("settlement") or {}
    l_res = settlement.get("result")
    s_res = order.get("settled_result")
    if l_res and s_res and l_res != s_res:
        return f"RESULT_MISMATCH(ledger={l_res}, runner={s_res})", l_res

    return "OK", (l_res or s_res)


ZERO_ADDR = "0x" + "0" * 40
WETH_ADDR_DEFAULT = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()


def _norm_token_addr(addr: Any) -> str:
    if not addr:
        return ""
    s = str(addr).lower()
    return WETH_ADDR_DEFAULT if s == ZERO_ADDR else s


def _addr_word_hex(word: bytes) -> str:
    return "0x" + word[12:].hex().lower()


def resolve_plan_leg_direction(
    plan: Any,
    leg_index: int,
) -> Tuple[str, Optional[bool]]:
    """
    Resolves (venue_kind, zero_for_one) for leg 0 (legA) or leg 1 (legB).
    Matches ArbExecutorV2 / tools/live/range_guard.py resolution:
    - direction == 1: legA is firstLeg (quote -> base), legB is secondLeg (base -> quote)
    - direction != 1 (standard 2 or 0): legB is firstLeg (quote -> base), legA is secondLeg (base -> quote)
    Returns (venue_kind, zero_for_one). If direction or leg info cannot be determined, zero_for_one is None.
    """
    if leg_index not in (0, 1):
        return "unknown", None

    if isinstance(plan, dict):
        direction = plan.get("direction")
        token_quote = plan.get("tokenQuote")
        token_base = plan.get("tokenBase")
        leg_raw = plan.get("legA" if leg_index == 0 else "legB", b"")
    else:
        direction = getattr(plan, "direction", None)
        token_quote = getattr(plan, "token_quote", None)
        token_base = getattr(plan, "token_base", None)
        leg_raw = getattr(plan, "leg_a" if leg_index == 0 else "leg_b", b"")

    if not token_quote or not token_base or direction is None:
        return "unknown", None

    if direction == 1:
        token_in = token_quote if leg_index == 0 else token_base
        token_out = token_base if leg_index == 0 else token_quote
    else:
        token_in = token_base if leg_index == 0 else token_quote
        token_out = token_quote if leg_index == 0 else token_base

    if isinstance(leg_raw, str):
        hex_str = leg_raw[2:] if leg_raw.startswith("0x") else leg_raw
        try:
            leg_bytes = bytes.fromhex(hex_str)
        except ValueError:
            return "unknown", None
    elif isinstance(leg_raw, (bytes, bytearray)):
        leg_bytes = bytes(leg_raw)
    else:
        return "unknown", None

    venue_kind, target, _ = _extract_leg_target_info(leg_bytes)

    if venue_kind == "v4":
        if len(leg_bytes) < 160:
            return "v4", None
        currency0 = _addr_word_hex(leg_bytes[0:32])
        zero_for_one = (_norm_token_addr(token_in) == _norm_token_addr(currency0))
        return "v4", zero_for_one

    if venue_kind in ("v2", "v3"):
        try:
            t0 = min(
                _norm_token_addr(token_quote),
                _norm_token_addr(token_base),
                key=lambda x: int(x, 16),
            )
            zero_for_one = (_norm_token_addr(token_in) == t0)
            return venue_kind, zero_for_one
        except Exception:
            return venue_kind, None

    return "unknown", None


def map_guard_to_leg(
    plan: Any,
    guard_index: int,
) -> Tuple[Optional[int], Optional[str], Optional[bool], Optional[int]]:
    """
    Maps guard_index to (leg_index, venue_kind, zero_for_one, which).
    Matches build_guards_for_plan construction order:
    - V2 legs generate 2 guards: (which=0: reserve0, which=1: reserve1)
    - V3/V4 legs generate 1 guard: (which=0: sqrtPriceX96)
    Returns (leg_index, venue_kind, zero_for_one, which) or (None, None, None, None) if unresolvable.
    """
    if plan is None or guard_index is None or guard_index < 0:
        return None, None, None, None

    if isinstance(plan, dict):
        leg_a_raw = plan.get("legA", b"")
        leg_b_raw = plan.get("legB", b"")
    else:
        leg_a_raw = getattr(plan, "leg_a", b"")
        leg_b_raw = getattr(plan, "leg_b", b"")

    def _to_bytes(raw: Any) -> bytes:
        if isinstance(raw, str):
            h = raw[2:] if raw.startswith("0x") else raw
            try:
                return bytes.fromhex(h)
            except ValueError:
                return b""
        elif isinstance(raw, (bytes, bytearray)):
            return bytes(raw)
        return b""

    leg_a_bytes = _to_bytes(leg_a_raw)
    leg_b_bytes = _to_bytes(leg_b_raw)

    guard_leg_specs: List[Tuple[int, str, Optional[bool], int]] = []
    for leg_idx, l_bytes in enumerate((leg_a_bytes, leg_b_bytes)):
        v_kind, target, _ = _extract_leg_target_info(l_bytes)
        _, zfo = resolve_plan_leg_direction(plan, leg_idx)
        if v_kind == "v2":
            guard_leg_specs.append((leg_idx, "v2", zfo, 0))
            guard_leg_specs.append((leg_idx, "v2", zfo, 1))
        elif v_kind in ("v3", "v4"):
            guard_leg_specs.append((leg_idx, v_kind, zfo, 0))
        else:
            guard_leg_specs.append((leg_idx, "unknown", None, 0))

    if guard_index < len(guard_leg_specs):
        leg_idx, v_kind, zfo, leg_which = guard_leg_specs[guard_index]
        return leg_idx, v_kind, zfo, leg_which
    return None, None, None, None


def determine_favorable_side(
    kind: int,
    zero_for_one: Optional[bool],
    which: int = 0,
) -> Optional[str]:
    """
    Determines favorable boundary side ("lo" or "hi") for a pool guard:
    - V3/V4 (kind in (2, 3)):
        zero_for_one -> "hi" favorable (upper edge: s0 * sqrt(1 + b))
        one_for_zero -> "lo" favorable (lower edge: s0 * sqrt(1 - b))
    - V2 (kind == 1):
        zero_for_one:
            which == 0 (reserve0) -> "lo" favorable (r0 / sqrt(1 + b))
            which == 1 (reserve1) -> "hi" favorable (r1 * sqrt(1 + b))
        one_for_zero:
            which == 0 (reserve0) -> "hi" favorable (r0 * sqrt(1 + b))
            which == 1 (reserve1) -> "lo" favorable (r1 / sqrt(1 + b))
    Returns "lo", "hi", or None if zero_for_one is None.
    """
    if zero_for_one is None:
        return None

    if kind in (2, 3):
        return "hi" if zero_for_one else "lo"
    elif kind == 1:
        if zero_for_one:
            return "lo" if which == 0 else "hi"
        else:
            return "hi" if which == 0 else "lo"
    return None


def infer_guard_s0(
    guard: Dict[str, Any],
    s0_hint: Optional[int] = None,
    plan: Optional[Any] = None,
    guard_index: Optional[int] = None,
    favorable_side: Optional[str] = None,
    zero_for_one: Optional[bool] = None,
) -> Tuple[int, str]:
    """
    Infers quote-time pool state / guard center s0.
    Returns (s0_value, s0_source).
    - If s0_hint is provided or guard contains 's0': returns (s0, "plan").
    - If lo == hi: returns (lo, "plan" if guard.get("from_plan") else "exact").
    - If lo < hi:
        Determines favorable side ("lo" or "hi") from leg direction zeroForOne:
        - Favorable side known: computes single-sided s0 inverse calculation.
        - Favorable side unknown: returns (0, "ambiguous") without guessing.
    """
    if s0_hint is not None and s0_hint > 0:
        return int(s0_hint), "plan"
    if guard.get("s0") is not None and int(guard["s0"]) > 0:
        return int(guard["s0"]), "plan"

    lo = int(guard.get("lo", 0))
    hi = int(guard.get("hi", 0))
    kind = int(guard.get("kind", 1))
    which = int(guard.get("which", 0))

    if lo <= 0 and hi <= 0:
        return 0, "unknown"
    if lo <= 0:
        return hi, "inferred_center"
    if hi <= 0 or lo == hi:
        src = "plan" if guard.get("from_plan") else "exact"
        return lo, src

    # Resolve favorable side
    fav_side: Optional[str] = favorable_side or guard.get("favorable_side")

    zfo: Optional[bool] = zero_for_one if zero_for_one is not None else guard.get("zero_for_one")
    if fav_side is None and zfo is not None:
        fav_side = determine_favorable_side(kind, zfo, which)

    if fav_side is None:
        p = plan or guard.get("plan")
        gi = guard_index if guard_index is not None else guard.get("guard_index")
        if p is not None and gi is not None:
            _, _, leg_zfo, leg_which = map_guard_to_leg(p, int(gi))
            effective_which = which if "which" in guard else (leg_which or 0)
            fav_side = determine_favorable_side(kind, leg_zfo, effective_which)

    if fav_side not in ("lo", "hi"):
        return 0, "ambiguous"

    if kind in (2, 3):
        # V3/V4 sqrtPrice
        if fav_side == "lo":
            # Low side favorable (-500 bps) -> s0 = round(lo / sqrt(0.95))
            s0_lo = math.isqrt((lo * lo * 10000) // 9500)
            return s0_lo, "inferred_center"
        else:
            # High side favorable (+500 bps) -> s0 = round(hi / sqrt(1.05))
            s0_hi = math.isqrt((hi * hi * 10000) // 10500)
            return s0_hi, "inferred_center"
    else:
        # V2 reserve
        if fav_side == "lo":
            # Low side favorable -> s0 = round(lo * sqrt(1.05))
            s0_lo = math.isqrt((lo * lo * 10500) // 10000)
            return s0_lo, "inferred_center"
        else:
            # High side favorable -> s0 = round(hi / sqrt(1.05))
            s0_hi = math.isqrt((hi * hi * 10000) // 10500)
            return s0_hi, "inferred_center"


def compute_relative_diff_vs_s0(
    guard: Dict[str, Any],
    observed: int,
    s0: Optional[int] = None,
    **kwargs: Any,
) -> Optional[float]:
    """
    Computes price relative deviation against quote state s0 / guard center:
    - V2 reserves (kind 1): (observed - s0) / s0
    - V3/V4 sqrtPrice (kind 2, 3): (observed / s0)^2 - 1
    """
    if observed == UINT256_MAX:
        return None
    if s0 is None or s0 <= 0:
        s0_val, s0_src = infer_guard_s0(guard, **kwargs)
        if s0_src == "ambiguous" or s0_val <= 0:
            return None
    else:
        s0_val = s0

    kind = int(guard.get("kind", 1))
    obs_f = float(observed)
    s0_f = float(s0_val)

    if kind == 1:
        return (obs_f - s0_f) / s0_f
    else:
        ratio = obs_f / s0_f
        return (ratio ** 2) - 1.0


class GuardDeviation(tuple):
    """Backwards-compatible 4-tuple (rel_diff, price_rel_diff, abs_rel_diff, bucket) with s0 metadata."""
    rel_diff: Optional[float]
    price_rel_diff: Optional[float]
    abs_rel_diff: Optional[float]
    bucket: str
    rel_diff_vs_s0: Optional[float]
    s0: int
    s0_source: str

    def __new__(
        cls,
        rel_diff: Optional[float],
        price_rel_diff: Optional[float],
        abs_rel_diff: Optional[float],
        bucket: str,
        rel_diff_vs_s0: Optional[float] = None,
        s0: int = 0,
        s0_source: str = "unknown",
    ):
        obj = super().__new__(cls, (rel_diff, price_rel_diff, abs_rel_diff, bucket))
        obj.rel_diff = rel_diff
        obj.price_rel_diff = price_rel_diff
        obj.abs_rel_diff = abs_rel_diff
        obj.bucket = bucket
        obj.rel_diff_vs_s0 = rel_diff_vs_s0
        obj.s0 = s0
        obj.s0_source = s0_source
        return obj


def compute_guard_deviation(
    guard: Dict[str, Any],
    observed: int,
    s0: Optional[int] = None,
    plan: Optional[Any] = None,
    guard_index: Optional[int] = None,
    favorable_side: Optional[str] = None,
    zero_for_one: Optional[bool] = None,
) -> GuardDeviation:
    """
    Computes guard relative deviation:
    - Legacy baseline (guard.lo): rel_diff, price_rel_diff, abs_rel_diff, bucket
    - New s0 baseline: rel_diff_vs_s0, s0, s0_source
    Returns a GuardDeviation tuple subclass (len=4) with attributes for s0 metrics.
    """
    s0_val, s0_src = infer_guard_s0(
        guard,
        s0_hint=s0,
        plan=plan,
        guard_index=guard_index,
        favorable_side=favorable_side,
        zero_for_one=zero_for_one,
    )
    if s0_src == "ambiguous" or s0_val <= 0:
        rel_diff_s0 = None
    else:
        rel_diff_s0 = compute_relative_diff_vs_s0(guard, observed, s0=s0_val)

    if observed == UINT256_MAX:
        return GuardDeviation(None, None, None, "READ_FAILED", rel_diff_vs_s0=None, s0=s0_val, s0_source=s0_src)

    g = int(guard.get("lo", 0))
    if g <= 0:
        return GuardDeviation(0.0, 0.0, 0.0, "<0.01%", rel_diff_vs_s0=rel_diff_s0, s0=s0_val, s0_source=s0_src)

    kind = int(guard.get("kind", 1))
    obs_f = float(observed)
    g_f = float(g)

    if kind == 1:
        # V2 reserve relative deviation
        rel_diff = (obs_f - g_f) / g_f
        price_rel_diff = rel_diff
    else:
        # V3 / V4 sqrtPrice -> price relative deviation
        ratio = obs_f / g_f
        rel_diff = ratio - 1.0
        price_rel_diff = (ratio ** 2) - 1.0

    abs_diff = abs(price_rel_diff)

    if abs_diff < 0.0001:
        bucket = "<0.01%"
    elif abs_diff < 0.001:
        bucket = "0.01-0.1%"
    elif abs_diff < 0.01:
        bucket = "0.1-1%"
    else:
        bucket = ">1%"

    return GuardDeviation(
        rel_diff,
        price_rel_diff,
        abs_diff,
        bucket,
        rel_diff_vs_s0=rel_diff_s0,
        s0=s0_val,
        s0_source=s0_src,
    )


def is_historical_state_unavailable(error: Any) -> bool:
    """Determines whether an eth_call error indicates historical state unavailability."""
    msg = ""
    if isinstance(error, dict):
        msg = f"{error.get('message', '')} {error.get('data', '')}".lower()
    else:
        msg = str(error).lower()
    indicators = (
        "historical state",
        "missing trie node",
        "header not found",
        "unknown block",
        "state at block",
        "state is not available",
        "state not available",
        "archive",
        "pruned",
        "height not found",
    )
    return any(ind in msg for ind in indicators)


def classify_unguarded_call(call_resp: Dict[str, Any]) -> Tuple[str, str]:
    """
    Classifies the outcome of unguarded executeArb eth_call on blockNumber - 1.
    Returns (class_name, reason).
    """
    if call_resp.get("ok"):
        return OK_PROFIT, "eth_call succeeded"

    err = call_resp.get("error")
    if is_historical_state_unavailable(err):
        err_str = err.get("message") if isinstance(err, dict) else str(err)
        return HISTORICAL_STATE_UNAVAILABLE, str(err_str)[:200]

    err_text = ""
    if isinstance(err, dict):
        err_text = f"{err.get('message', '')} {err.get('data', '')}"
    else:
        err_text = str(err)

    cls, reason = classify_rpc_error(err)
    if cls == REVERT_OTHER:
        if "INSUFFICIENT_QUOTE_FOR_REPAY" in err_text:
            return REVERT_NO_EDGE, err_text[:200]
        if "INSUFFICIENT_PROFIT" in err_text:
            return REVERT_MIN_PROFIT, err_text[:200]
        if "BLOCK_TOO_HIGH" in err_text:
            return REVERT_MAX_BLOCK, err_text[:200]
        if "EXPIRED" in err_text:
            return REVERT_DEADLINE, err_text[:200]

    if cls == REVERT_OTHER and "EXPIRED" in reason:
        cls = REVERT_DEADLINE
    return cls, reason[:200]


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    """Computes p-th percentile (0 <= p <= 100) using linear interpolation."""
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    d0 = s[int(f)] * (c - k)
    d1 = s[int(c)] * (k - f)
    return d0 + d1


def decode_event_name_and_post_state(
    log: Dict[str, Any], guard_kind: int, which: int
) -> Tuple[Optional[str], Optional[int]]:
    """
    Decodes the event name and (if applicable) post-state value relevant to the guard:
    - V2 Sync: post-state is reserve0 (which==0) or reserve1 (which==1)
    - V3 Swap: post-state is sqrtPriceX96
    - V4 Swap: post-state is sqrtPriceX96
    Returns (event_name, post_state).
    """
    topics = log.get("topics") or []
    if not topics:
        return None, None
    t0 = str(topics[0]).lower()
    data_hex = log.get("data") or ""
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]

    # V2
    if t0 == V2_SYNC_TOPIC:
        post_state = None
        if len(data_hex) >= 128:
            r0 = int(data_hex[0:64], 16)
            r1 = int(data_hex[64:128], 16)
            post_state = r0 if which == 0 else r1
        return "Sync", post_state
    if t0 == V2_SWAP_TOPIC:
        return "Swap", None
    if t0 == V2_MINT_TOPIC:
        return "Mint", None
    if t0 == V2_BURN_TOPIC:
        return "Burn", None

    # V3
    if t0 in V3_SWAP_TOPICS:
        post_state = None
        if len(data_hex) >= 192:
            post_state = int(data_hex[128:192], 16)
        return "Swap", post_state
    if t0 == V3_MINT_TOPIC:
        return "Mint", None
    if t0 == V3_BURN_TOPIC:
        return "Burn", None

    # V4
    if t0 == V4_SWAP_TOPIC:
        post_state = None
        if len(data_hex) >= 192:
            post_state = int(data_hex[128:192], 16)
        return "Swap", post_state
    if t0 == V4_MODIFY_LIQUIDITY_TOPIC:
        return "ModifyLiquidity", None

    return None, None


def _parse_int_field(val: Any) -> int:
    if isinstance(val, str) and val.startswith("0x"):
        return int(val, 16)
    return int(val or 0)


def _log_sort_key(l: Dict[str, Any]) -> Tuple[int, int, int]:
    bn = _parse_int_field(l.get("blockNumber"))
    ti = _parse_int_field(l.get("transactionIndex"))
    li = _parse_int_field(l.get("logIndex"))
    return (bn, ti, li)


def attribute_intervening_events(
    client: ReadOnlyRpcClient,
    decoded_plan: Dict[str, Any],
    guard_idx: int,
    observed: int,
    quote_block: Optional[int],
    mined_block: int,
    tx_index: int,
    competitors: Sequence[str] = DEFAULT_COMPETITORS,
    tx_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    algebra_pools: Optional[Container[str]] = None,
    trigger_log_index: Optional[int] = None,
    order_id: Optional[str] = None,
    s0: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Pure attribution function:
    1. Extracts plan leg pools and the failed guard pool.
    2. Queries [quote_block-200, quote_block] for the last state event of the failed pool
       to check if guard matched quote state (guard_matches_quote_state) relative to s0 (tolerance 1e-9).
    3. Queries [quote_block, mined_block] (truncated to 50 blocks if larger) for state events
       affecting plan pools, filtered to mined_block transactions < tx_index and quote_block logIndex > trigger_log_index.
    4. Gathers unique intervening transactions via eth_getTransactionByHash (cached).
    5. Checks if the failed pool's last intermediate state matches ArbSkipped observed.
    6. Classifies attribution touching any plan pool:
       - EATEN_BY_COMPETITOR
       - EATEN_BY_OTHER_ARB (touches >= 2 plan pools)
       - UNRELATED_SWAPS_ONLY
       - NO_INTERVENING_EVENTS
       - UNKNOWN
    """
    res: Dict[str, Any] = {
        "attribution": ATTR_UNKNOWN,
        "failed_guard_pool": "",
        "intervening_events": [],
        "guard_matches_quote_state": "unknown",
        "observed_matches_last_event": "unknown",
        "n_intervening_txs": 0,
        "range_truncated": False,
        "range_status": "OK",
    }

    if tx_cache is None:
        tx_cache = {}
    if algebra_pools is None:
        algebra_pools = load_algebra_pools()
    algebra_set = {str(a).lower() for a in algebra_pools}

    if trigger_log_index is None and order_id:
        m = re.search(r"[-_](?:li)?(\d+)[-_]", order_id)
        if m:
            try:
                trigger_log_index = int(m.group(1))
            except ValueError:
                pass

    guards = decoded_plan.get("guards") or []
    if guard_idx >= len(guards):
        return res

    failed_guard = guards[guard_idx]
    failed_kind = int(failed_guard.get("kind", 0))
    target = str(failed_guard.get("target", "")).lower()
    pool_id = str(failed_guard.get("poolId", "")).lower()
    which = int(failed_guard.get("which", 0))
    failed_s0, _ = infer_guard_s0(failed_guard, s0_hint=s0, plan=decoded_plan, guard_index=guard_idx)

    if failed_kind in (1, 2):
        failed_guard_pool = target
    elif failed_kind == 3:
        failed_guard_pool = f"{target}:{pool_id}"
    else:
        return res

    res["failed_guard_pool"] = failed_guard_pool

    # Decode legs
    try:
        leg_a_hex = decoded_plan.get("legA", "")
        leg_b_hex = decoded_plan.get("legB", "")
        leg_a_bytes = bytes.fromhex(leg_a_hex[2:] if leg_a_hex.startswith("0x") else leg_a_hex)
        leg_b_bytes = bytes.fromhex(leg_b_hex[2:] if leg_b_hex.startswith("0x") else leg_b_hex)
        kind_a, addr_a, pid_bytes_a = _extract_leg_target_info(leg_a_bytes)
        kind_b, addr_b, pid_bytes_b = _extract_leg_target_info(leg_b_bytes)
    except Exception:
        return res

    if kind_a == "unknown" or kind_b == "unknown":
        return res
    if addr_a.lower() in algebra_set or addr_b.lower() in algebra_set:
        return res

    def format_pool_key(k: str, addr: str, pid_b: bytes) -> str:
        if k == "v4":
            return f"{addr.lower()}:0x{pid_b.hex().lower()}"
        return addr.lower()

    pool_a_key = format_pool_key(kind_a, addr_a, pid_bytes_a)
    pool_b_key = format_pool_key(kind_b, addr_b, pid_bytes_b)

    if quote_block is None or quote_block <= 0 or mined_block < quote_block:
        return res

    # 1. Check quote-time chain state [quote_block-200, quote_block]
    try:
        q_from = max(0, quote_block - 200)
        q_to = quote_block
        q_topics: List[Any] = []
        if failed_kind == 1:
            q_topics = [[V2_SYNC_TOPIC]]
        elif failed_kind == 2:
            q_topics = [list(V3_SWAP_TOPICS)]
        elif failed_kind == 3:
            q_topics = [[V4_SWAP_TOPIC], [pool_id]]

        q_req = {
            "fromBlock": hex(q_from),
            "toBlock": hex(q_to),
            "address": target,
            "topics": q_topics,
        }
        q_resp = client.call("eth_getLogs", [q_req])
        if q_resp.get("ok") and isinstance(q_resp.get("result"), list):
            q_logs = q_resp["result"]
            sorted_q_logs = sorted(q_logs, key=_log_sort_key)
            if sorted_q_logs:
                last_q_log = sorted_q_logs[-1]
                _, q_post_state = decode_event_name_and_post_state(last_q_log, failed_kind, which)
                if q_post_state is not None:
                    if failed_s0 > 0:
                        rel_err = abs(float(q_post_state) - float(failed_s0)) / float(failed_s0)
                        res["guard_matches_quote_state"] = "true" if rel_err <= 1e-9 else "false"
                    else:
                        res["guard_matches_quote_state"] = "true" if q_post_state == failed_s0 else "false"
    except RpcBudgetExceeded:
        return res
    except Exception as exc:
        logger.debug("Failed to query quote state logs: %s", exc)

    # 2. Query intermediate events [quote_block, mined_block]
    try:
        from_block = quote_block
        to_block = mined_block
        span = to_block - from_block + 1
        if span > 50:
            from_block = mined_block - 49
            res["range_truncated"] = True
            res["range_status"] = "RANGE_TRUNCATED"

        addresses = list({addr_a.lower(), addr_b.lower()})
        logs_req = {
            "fromBlock": hex(from_block),
            "toBlock": hex(to_block),
            "address": addresses,
        }
        logs_resp = client.call("eth_getLogs", [logs_req])
        if not logs_resp.get("ok") or not isinstance(logs_resp.get("result"), list):
            return res
        raw_logs = logs_resp["result"]
    except RpcBudgetExceeded:
        return res
    except Exception as exc:
        logger.debug("Failed to query intervening logs: %s", exc)
        return res

    # 3. Filter logs and identify pool touched
    valid_logs: List[Tuple[Dict[str, Any], str, str, Optional[int]]] = []
    # (log, pool_key, event_name, post_state)

    for l in raw_logs:
        blk = _parse_int_field(l.get("blockNumber"))
        t_idx = _parse_int_field(l.get("transactionIndex"))
        l_idx = _parse_int_field(l.get("logIndex"))

        if blk == mined_block and t_idx >= tx_index:
            continue
        if blk == quote_block and trigger_log_index is not None and l_idx <= trigger_log_index:
            continue
        if blk < from_block or blk > mined_block:
            continue

        l_addr = str(l.get("address", "")).lower()
        topics = l.get("topics") or []
        if not topics:
            continue
        t0 = str(topics[0]).lower()

        matched_pool: Optional[str] = None
        ev_name: Optional[str] = None
        p_state: Optional[int] = None

        for (k_kind, k_addr, k_pid, k_pool_key) in [
            (kind_a, addr_a, pid_bytes_a, pool_a_key),
            (kind_b, addr_b, pid_bytes_b, pool_b_key),
        ]:
            if l_addr != k_addr.lower():
                continue
            if k_kind == "v2":
                if t0 in (V2_SYNC_TOPIC, V2_SWAP_TOPIC, V2_MINT_TOPIC, V2_BURN_TOPIC):
                    matched_pool = k_pool_key
                    ev_name, p_state = decode_event_name_and_post_state(l, 1, which)
                    break
            elif k_kind == "v3":
                if t0 in (*V3_SWAP_TOPICS, V3_MINT_TOPIC, V3_BURN_TOPIC):
                    matched_pool = k_pool_key
                    ev_name, p_state = decode_event_name_and_post_state(l, 2, 0)
                    break
            elif k_kind == "v4":
                if t0 in (V4_SWAP_TOPIC, V4_MODIFY_LIQUIDITY_TOPIC):
                    if len(topics) > 1 and str(topics[1]).lower() == f"0x{k_pid.hex().lower()}":
                        matched_pool = k_pool_key
                        ev_name, p_state = decode_event_name_and_post_state(l, 3, 0)
                        break

        if matched_pool and ev_name:
            valid_logs.append((l, matched_pool, ev_name, p_state))

    valid_logs.sort(key=lambda item: _log_sort_key(item[0]))

    # 4. Gather unique transactions
    competitor_set = {str(c).lower() for c in competitors}
    tx_touched_pools: Dict[str, Set[str]] = {}
    for l, p_key, _, _ in valid_logs:
        tx_h = str(l.get("transactionHash", "")).lower()
        if tx_h:
            tx_touched_pools.setdefault(tx_h, set()).add(p_key)

    try:
        for tx_h in tx_touched_pools:
            if tx_h not in tx_cache:
                t_resp = client.call("eth_getTransactionByHash", [tx_h])
                if t_resp.get("ok") and isinstance(t_resp.get("result"), dict):
                    td = t_resp["result"]
                    tx_cache[tx_h] = {
                        "from": str(td.get("from", "")).lower(),
                        "to": str(td.get("to", "")).lower(),
                    }
                else:
                    tx_cache[tx_h] = {"from": "", "to": ""}
    except RpcBudgetExceeded:
        return res

    intervening_events: List[Dict[str, Any]] = []
    for l, p_key, ev_name, _ in valid_logs:
        tx_h = str(l.get("transactionHash", "")).lower()
        tx_meta = tx_cache.get(tx_h, {"from": "", "to": ""})
        is_comp = (tx_meta["from"] in competitor_set or tx_meta["to"] in competitor_set)
        intervening_events.append({
            "block": _parse_int_field(l.get("blockNumber")),
            "tx_index": _parse_int_field(l.get("transactionIndex")),
            "tx_hash": tx_h,
            "from": tx_meta["from"],
            "to": tx_meta["to"],
            "is_competitor": is_comp,
            "touched_pools": sorted(list(set(tx_touched_pools.get(tx_h, set())))),
            "event_name": ev_name,
        })

    res["intervening_events"] = intervening_events
    res["n_intervening_txs"] = len(tx_touched_pools)

    # 5. Check observed_matches_last_event
    failed_pool_logs = [item for item in valid_logs if item[1] == failed_guard_pool]
    if failed_pool_logs:
        _, _, _, last_post_state = failed_pool_logs[-1]
        if last_post_state is not None:
            res["observed_matches_last_event"] = "true" if last_post_state == observed else "false"
        else:
            res["observed_matches_last_event"] = "unknown"
    else:
        res["observed_matches_last_event"] = "unknown"

    # 6. Attribution classification: check any tx touching any plan pool
    plan_pools = {pool_a_key, pool_b_key}
    plan_touched_tx_hashes = {
        tx_h for tx_h, pools in tx_touched_pools.items() if pools & plan_pools
    }

    if not plan_touched_tx_hashes:
        res["attribution"] = ATTR_NO_INTERVENING_EVENTS
    else:
        # Priority 1: EATEN_BY_COMPETITOR
        has_competitor = any(
            (tx_cache.get(tx_h, {}).get("from") in competitor_set or tx_cache.get(tx_h, {}).get("to") in competitor_set)
            for tx_h in plan_touched_tx_hashes
        )
        if has_competitor:
            res["attribution"] = ATTR_EATEN_BY_COMPETITOR
        else:
            # Priority 2: EATEN_BY_OTHER_ARB (touches >= 2 plan pools)
            has_other_arb = any(
                len(tx_touched_pools.get(tx_h, set()) & plan_pools) >= 2
                for tx_h in plan_touched_tx_hashes
            )
            if has_other_arb:
                res["attribution"] = ATTR_EATEN_BY_OTHER_ARB
            else:
                # Priority 3: UNRELATED_SWAPS_ONLY
                res["attribution"] = ATTR_UNRELATED_SWAPS_ONLY

    return res


def generate_summary_md(
    records: List[Dict[str, Any]],
    redactor: SecretRedactor,
    rpc_calls_by_method: Optional[Dict[str, int]] = None,
) -> str:
    """Generates the Markdown summary report from analyzed skips."""
    n_total = len(records)
    is_degenerate = n_total < 20
    status_label = f"DEGENERATE (n = {n_total} < 20)" if is_degenerate else f"NORMAL (n = {n_total})"

    # Deviation percentile statistics (using new s0 baseline rel_diff_vs_s0, falling back to abs_rel_diff)
    valid_diffs = [
        abs(r["rel_diff_vs_s0"])
        for r in records
        if r.get("rel_diff_vs_s0") is not None and r.get("s0_source") != "ambiguous"
    ]
    if not valid_diffs:
        valid_diffs = [
            r["abs_rel_diff"]
            for r in records
            if r.get("abs_rel_diff") is not None and r.get("s0_source") != "ambiguous"
        ]
    p10_diff = percentile(valid_diffs, 10.0)
    p50_diff = percentile(valid_diffs, 50.0)
    p90_diff = percentile(valid_diffs, 90.0)

    # Delay statistics
    valid_delays = [
        r["block_delay"] for r in records if r.get("block_delay") is not None
    ]
    p10_delay = percentile(valid_delays, 10.0)
    p50_delay = percentile(valid_delays, 50.0)
    p90_delay = percentile(valid_delays, 90.0)

    # Cross tabulation: Bucket -> Sim outcome count
    matrix: Dict[str, Dict[str, int]] = {
        b: {
            "total": 0,
            OK_PROFIT: 0,
            REVERT_MIN_PROFIT: 0,
            REVERT_NO_EDGE: 0,
            HISTORICAL_STATE_UNAVAILABLE: 0,
            "OTHER": 0,
        }
        for b in BUCKETS
    }
    unbucketed_count = 0

    for r in records:
        b = r.get("rel_diff_bucket")
        sim_cls = r.get("unguarded_sim_class", "")
        if b in matrix:
            matrix[b]["total"] += 1
            if sim_cls == OK_PROFIT:
                matrix[b][OK_PROFIT] += 1
            elif sim_cls == REVERT_MIN_PROFIT:
                matrix[b][REVERT_MIN_PROFIT] += 1
            elif sim_cls == REVERT_NO_EDGE:
                matrix[b][REVERT_NO_EDGE] += 1
            elif sim_cls == HISTORICAL_STATE_UNAVAILABLE:
                matrix[b][HISTORICAL_STATE_UNAVAILABLE] += 1
            else:
                matrix[b]["OTHER"] += 1
        else:
            unbucketed_count += 1

    total_ok = sum(m[OK_PROFIT] for m in matrix.values())
    total_min_profit = sum(m[REVERT_MIN_PROFIT] for m in matrix.values())
    total_no_edge = sum(m[REVERT_NO_EDGE] for m in matrix.values())
    total_hist_unavail = sum(m[HISTORICAL_STATE_UNAVAILABLE] for m in matrix.values())
    total_other = sum(m["OTHER"] for m in matrix.values())
    total_in_buckets = sum(m["total"] for m in matrix.values())

    ok_pct_overall = (total_ok / total_in_buckets * 100.0) if total_in_buckets > 0 else 0.0
    depleted_count = total_min_profit + total_no_edge
    depleted_pct_overall = (depleted_count / total_in_buckets * 100.0) if total_in_buckets > 0 else 0.0

    # Attribution statistics
    attr_counts = {c: 0 for c in ATTRIBUTION_CLASSES}
    for r in records:
        a = r.get("attribution") or ATTR_UNKNOWN
        attr_counts[a] = attr_counts.get(a, 0) + 1

    # Attribution x Block Delay cross-tabulation
    # Delay buckets: "1块", "2块", "3-5块", ">5块", "未知/无记录"
    attr_delay_matrix: Dict[str, Dict[str, int]] = {
        c: {"1块": 0, "2块": 0, "3-5块": 0, ">5块": 0, "未知/无记录": 0}
        for c in ATTRIBUTION_CLASSES
    }
    for r in records:
        a = r.get("attribution") or ATTR_UNKNOWN
        delay = r.get("block_delay")
        if delay is None:
            dk = "未知/无记录"
        elif delay == 1:
            dk = "1块"
        elif delay == 2:
            dk = "2块"
        elif 3 <= delay <= 5:
            dk = "3-5块"
        else:
            dk = ">5块"
        if a in attr_delay_matrix:
            attr_delay_matrix[a][dk] += 1

    # guard_matches_quote_state distribution
    quote_state_counts = {"true": 0, "false": 0, "unknown": 0}
    for r in records:
        qs = str(r.get("guard_matches_quote_state", "unknown")).lower()
        quote_state_counts[qs] = quote_state_counts.get(qs, 0) + 1

    lines: List[str] = [
        "# ArbExecutorV2 空操作 (ArbSkipped) 事后分析报告",
        "",
        f"- **分析状态**: {status_label}",
        f"- **总空操作交易数**: {n_total}",
        f"- **有效偏差样本数**: {len(valid_diffs)}",
        "",
        "## 1. 守卫偏差分布",
        "",
    ]

    if valid_diffs:
        lines.extend([
            f"- **p10**: {p10_diff * 100.0:.4f}%",
            f"- **p50 (中位数)**: {p50_diff * 100.0:.4f}%",
            f"- **p90**: {p90_diff * 100.0:.4f}%",
        ])
    else:
        lines.append("- 无有效数值偏差数据")

    lines.extend([
        "",
        "## 2. 偏差分档与历史状态模拟交叉表 (blockNumber - 1 无守卫)",
        "",
        "| 偏差分档 | 总数 | OK_PROFIT (可获利) | REVERT_MIN_PROFIT | REVERT_NO_EDGE | HIST_STATE_UNAVAIL | 其它 | OK_PROFIT 比例 |",
        "|---|---|---|---|---|---|---|---|",
    ])

    for b in BUCKETS:
        m = matrix[b]
        tot = m["total"]
        ok = m[OK_PROFIT]
        min_p = m[REVERT_MIN_PROFIT]
        no_e = m[REVERT_NO_EDGE]
        hist_u = m[HISTORICAL_STATE_UNAVAILABLE]
        oth = m["OTHER"]
        pct = (ok / tot * 100.0) if tot > 0 else 0.0
        lines.append(
            f"| {b} | {tot} | {ok} | {min_p} | {no_e} | {hist_u} | {oth} | {pct:.1f}% |"
        )

    lines.append(
        f"| **合计** | **{total_in_buckets}** | **{total_ok}** | **{total_min_profit}** | **{total_no_edge}** | **{total_hist_unavail}** | **{total_other}** | **{ok_pct_overall:.1f}%** |"
    )

    if unbucketed_count > 0:
        lines.append(f"\n*(注：另有 {unbucketed_count} 笔因读池失败未能进入标准分档)*")

    lines.extend([
        "",
        "## 3. 落块距离分布 (上链块 − 报价块)",
        "",
    ])

    if valid_delays:
        lines.extend([
            f"- **有效记录数**: {len(valid_delays)}",
            f"- **p10**: {p10_delay:.1f} 块",
            f"- **p50 (中位数)**: {p50_delay:.1f} 块",
            f"- **p90**: {p90_delay:.1f} 块",
            f"- **Min / Max**: {min(valid_delays)} / {max(valid_delays)} 块",
        ])
    else:
        lines.append("- 无有效落块距离数据 (缺少 quote_block 记录)")

    # 4. Attribution distribution table
    lines.extend([
        "",
        "## 4. 中间事件归因分布 (Attribution)",
        "",
        "| 归因分类 | 交易数 | 占比 | 判定逻辑与特征 |",
        "|---|---|---|---|",
    ])
    attr_desc = {
        ATTR_EATEN_BY_COMPETITOR: "有对手 tx 触碰失败池",
        ATTR_EATEN_BY_OTHER_ARB: "有非对手 tx 同时触碰本计划 ≥2 个池",
        ATTR_UNRELATED_SWAPS_ONLY: "失败池仅被单池普通交易改动",
        ATTR_NO_INTERVENING_EVENTS: "区间内失败池无任何事件 (守卫值与报价时链上状态不符)",
        ATTR_UNKNOWN: "解码失败 / 不支持池类型 / RPC预算耗尽",
    }
    for c in ATTRIBUTION_CLASSES:
        cnt = attr_counts[c]
        pct = (cnt / n_total * 100.0) if n_total > 0 else 0.0
        lines.append(f"| {c} | {cnt} | {pct:.1f}% | {attr_desc.get(c, '')} |")
    lines.append(f"| **合计** | **{n_total}** | **100.0%** | |")

    # 5. Attribution x Delay Cross-tabulation
    lines.extend([
        "",
        "## 5. 归因 × 落块距离交叉表",
        "",
        "| 归因分类 | 总数 | 1块 | 2块 | 3-5块 | >5块 | 未知/无记录 |",
        "|---|---|---|---|---|---|---|",
    ])
    for c in ATTRIBUTION_CLASSES:
        tot = attr_counts[c]
        d_row = attr_delay_matrix[c]
        lines.append(
            f"| {c} | {tot} | {d_row['1块']} | {d_row['2块']} | {d_row['3-5块']} | {d_row['>5块']} | {d_row['未知/无记录']} |"
        )
    lines.append(
        f"| **合计** | **{n_total}** | "
        f"**{sum(attr_delay_matrix[c]['1块'] for c in ATTRIBUTION_CLASSES)}** | "
        f"**{sum(attr_delay_matrix[c]['2块'] for c in ATTRIBUTION_CLASSES)}** | "
        f"**{sum(attr_delay_matrix[c]['3-5块'] for c in ATTRIBUTION_CLASSES)}** | "
        f"**{sum(attr_delay_matrix[c]['>5块'] for c in ATTRIBUTION_CLASSES)}** | "
        f"**{sum(attr_delay_matrix[c]['未知/无记录'] for c in ATTRIBUTION_CLASSES)}** |"
    )

    # 6. guard_matches_quote_state distribution
    lines.extend([
        "",
        "## 6. 报价时链上状态与守卫匹配分布 (guard_matches_quote_state)",
        "",
        "| 匹配结果 | 交易数 | 占比 | 意义说明 |",
        "|---|---|---|---|",
    ])
    qs_desc = {
        "true": "报价时链上状态与守卫值完全一致 (报价时本地缓存准确)",
        "false": "报价时链上状态与守卫值不一致 (报价依据的本地状态已过期/错误)",
        "unknown": "报价前 200 块区间内无状态事件或无法解析",
    }
    for k in ("true", "false", "unknown"):
        cnt = quote_state_counts[k]
        pct = (cnt / n_total * 100.0) if n_total > 0 else 0.0
        lines.append(f"| {k} | {cnt} | {pct:.1f}% | {qs_desc[k]} |")
    lines.append(f"| **合计** | **{n_total}** | **100.0%** | |")

    # 7. RPC Calls accounting
    if rpc_calls_by_method:
        total_rpc_calls = sum(rpc_calls_by_method.values())
        lines.extend([
            "",
            "## 7. RPC 调用统计 (按方法)",
            "",
            "| RPC 方法 | 调用次数 |",
            "|---|---|",
        ])
        for meth, cnt in sorted(rpc_calls_by_method.items()):
            lines.append(f"| `{meth}` | {cnt} |")
        lines.append(f"| **总计** | **{total_rpc_calls}** |")

    # 8. Dynamic conclusion synthesized from variables
    c_comp = attr_counts[ATTR_EATEN_BY_COMPETITOR]
    c_other = attr_counts[ATTR_EATEN_BY_OTHER_ARB]
    c_unrel = attr_counts[ATTR_UNRELATED_SWAPS_ONLY]
    c_no_ev = attr_counts[ATTR_NO_INTERVENING_EVENTS]
    c_unk = attr_counts[ATTR_UNKNOWN]

    attr_parts: List[str] = []
    if c_comp > 0:
        attr_parts.append(f"{c_comp} 笔被对手吃掉")
    else:
        attr_parts.append("0 笔被对手吃掉")

    if c_other > 0:
        attr_parts.append(f"{c_other} 笔被其他套利吃掉")
    else:
        attr_parts.append("0 笔被其他套利吃掉")

    if c_unrel > 0:
        attr_parts.append(f"{c_unrel} 笔仅被无关 swap 改动")
    else:
        attr_parts.append("0 笔仅被无关 swap 改动")

    if c_no_ev > 0:
        attr_parts.append(f"{c_no_ev} 笔因守卫与链上初始状态不符且无中间事件")
    else:
        attr_parts.append("0 笔无中间事件")

    if c_unk > 0:
        attr_parts.append(f"{c_unk} 笔归因未知")

    attr_conclusion = f"在全部 {n_total} 笔空操作中，" + "、".join(attr_parts) + "。"

    sim_conclusion = (
        f"在已分析的 {total_in_buckets} 笔分档样本中，共有 {total_ok} 笔（{ok_pct_overall:.1f}%）"
        f"在 blockNumber - 1 上去掉守卫后仍为 OK_PROFIT，表明属于池子轻微变动但套利利润仍存的情况（放宽守卫区间可成交）；"
        f"共有 {depleted_count} 笔（{depleted_pct_overall:.1f}%）模拟回滚为 REVERT_MIN_PROFIT 或 REVERT_NO_EDGE，"
        f"表明套利空间已被他人吃掉或价差自然消失。"
    )
    skipped_count = sum(1 for r in records if r.get("unguarded_sim_class") == "SKIPPED")
    if total_hist_unavail > 0:
        sim_conclusion += f" 另外有 {total_hist_unavail} 笔节点未能提供历史状态 (HISTORICAL_STATE_UNAVAILABLE)。"
    if skipped_count > 0:
        sim_conclusion += f" 另外有 {skipped_count} 笔跳过了无守卫模拟 (--skip-unguarded-eth-call)。"
    if is_degenerate:
        sim_conclusion += f" 需要注意：当前样本数 n = {n_total} < 20 处于 DEGENERATE 状态，统计结论需在后续积累更多样本后进一步确认。"

    lines.extend([
        "",
        "## 8. 分析结论",
        "",
        f"> **中间事件归因**: {attr_conclusion}",
        "",
        f"> **历史状态模拟**: {sim_conclusion}",
        "",
    ])

    return redactor.redact("\n".join(lines))


def analyze_skips(
    run_dirs: Sequence[Path],
    state_dir: Path,
    secrets_file: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    max_rpc: int = 1500,
    rpc_client_override: Optional[ReadOnlyRpcClient] = None,
    rpc_url: Optional[str] = None,
    skip_unguarded_eth_call: bool = False,
    competitors: Optional[Sequence[str]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Main analysis pipeline:
    1. Validates endpoint options (--rpc-url vs --secrets-file).
    2. Discovers sent orders from run_dirs and cross-checks with ledger in state_dir.
    3. Queries read-only RPC for tx input, receipt, ArbSkipped logs.
    4. Attributes intermediate events between quote_block and mined_block.
    5. Optionally re-encodes executeArb without guards and simulates via eth_call at blockNumber - 1.
    6. Writes skips.jsonl and summary.md into out_dir.
    """
    if out_dir is None:
        raise ValueError("out_dir must be specified")

    redactor = SecretRedactor()

    # Enforce mutual exclusivity of --rpc-url and --secrets-file when no client override
    if rpc_client_override is None:
        has_secrets = secrets_file is not None
        has_url = bool(rpc_url)
        if has_secrets == has_url:
            raise ValueError("Must specify either --rpc-url or --secrets-file, not both or neither")
        if has_url:
            if not rpc_url.startswith("https://"):
                raise ValueError("--rpc-url must start with https://")
            redactor.add(rpc_url)
            client = ReadOnlyRpcClient(rpc_url, max_calls=max_rpc)
        else:
            if not secrets_file.is_file():
                raise FileNotFoundError(f"Secrets file not found: {secrets_file}")
            try:
                for line in secrets_file.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        _, v = line.split("=", 1)
                        val = v.strip().strip("'").strip('"')
                        redactor.add(val)
            except Exception:
                pass
            provider_cfg = load_provider_config(secrets_file)
            redactor.add(provider_cfg.http_url)
            client = ReadOnlyRpcClient(provider_cfg.http_url, max_calls=max_rpc)
    else:
        client = rpc_client_override
        if hasattr(client, "_url"):
            redactor.add(getattr(client, "_url"))
        if rpc_url:
            redactor.add(rpc_url)
        if secrets_file is not None and secrets_file.is_file():
            try:
                for line in secrets_file.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        _, v = line.split("=", 1)
                        val = v.strip().strip("'").strip('"')
                        redactor.add(val)
            except Exception:
                pass

    active_competitors = competitors or DEFAULT_COMPETITORS

    # Discover orders and ledger
    sent_orders, quote_blocks = parse_order_sources(run_dirs)
    ledger_entries = load_ledger_entries(state_dir)

    skips_records: List[Dict[str, Any]] = []
    tx_cache: Dict[str, Dict[str, Any]] = {}

    for order in sent_orders:
        oid = order["order_id"]
        tx_hash = order["tx_hash"]
        cc_status, ledger_result = cross_check_order_with_ledger(order, ledger_entries)

        try:
            # 1. Fetch transaction input
            tx_resp = client.call("eth_getTransactionByHash", [tx_hash])
            if not tx_resp.get("ok") or not tx_resp.get("result"):
                logger.warning("Failed to fetch tx %s", tx_hash)
                continue
            tx_data = tx_resp["result"]
            tx_input = tx_data.get("input") or ""
            signer_addr = tx_data.get("from") or ""
            v2_contract = tx_data.get("to") or ""

            # 2. Fetch receipt
            rcpt_resp = client.call("eth_getTransactionReceipt", [tx_hash])
            if not rcpt_resp.get("ok") or not rcpt_resp.get("result"):
                logger.warning("Failed to fetch receipt for %s", tx_hash)
                continue
            rcpt_data = rcpt_resp["result"]

            raw_block = rcpt_data.get("blockNumber")
            mined_block = int(raw_block, 16) if isinstance(raw_block, str) and raw_block.startswith("0x") else int(raw_block or 0)
            raw_tx_idx = rcpt_data.get("transactionIndex")
            tx_idx = int(raw_tx_idx, 16) if isinstance(raw_tx_idx, str) and raw_tx_idx.startswith("0x") else int(raw_tx_idx or 0)

            # Parse ArbSkipped event from logs
            logs = tuple(rcpt_data.get("logs") or ())
            skipped_events = parse_arb_skipped(logs)
            if not skipped_events:
                # Not an ArbSkipped transaction
                continue

            # Decode executeArbGuarded calldata
            try:
                decoded_plan = decode_execute_arb_guarded_calldata(tx_input)
            except Exception as dec_exc:
                logger.warning("Failed to decode calldata for %s: %s", tx_hash, dec_exc)
                continue

            guards = decoded_plan.get("guards", [])
            skip_ev = skipped_events[0]
            guard_idx = int(skip_ev["guardIndex"])
            observed = int(skip_ev["observed"])

            guard = guards[guard_idx] if guard_idx < len(guards) else {}
            guard_dev = compute_guard_deviation(guard, observed, plan=decoded_plan, guard_index=guard_idx)
            rel_diff = guard_dev.rel_diff
            price_rel_diff = guard_dev.price_rel_diff
            abs_diff = guard_dev.abs_rel_diff
            bucket = guard_dev.bucket
            rel_diff_vs_s0 = guard_dev.rel_diff_vs_s0
            s0_val = guard_dev.s0
            s0_src = guard_dev.s0_source

            quote_block = quote_blocks.get(oid)
            block_delay = (mined_block - quote_block) if (quote_block is not None and mined_block > 0) else None

            # Intermediate event attribution
            attr_res = attribute_intervening_events(
                client=client,
                decoded_plan=decoded_plan,
                guard_idx=guard_idx,
                observed=observed,
                quote_block=quote_block,
                mined_block=mined_block,
                tx_index=tx_idx,
                competitors=active_competitors,
                tx_cache=tx_cache,
                order_id=oid,
                s0=s0_val,
            )

            # Re-encode unguarded executeArb calldata & simulate (optional)
            sim_block = mined_block - 1
            if skip_unguarded_eth_call:
                sim_cls = "SKIPPED"
                sim_reason = "skipped via --skip-unguarded-eth-call"
            else:
                leg_a_hex = decoded_plan["legA"]
                leg_b_hex = decoded_plan["legB"]
                leg_a_bytes = bytes.fromhex(leg_a_hex[2:] if leg_a_hex.startswith("0x") else leg_a_hex)
                leg_b_bytes = bytes.fromhex(leg_b_hex[2:] if leg_b_hex.startswith("0x") else leg_b_hex)

                unguarded_calldata = encode_execute_arb(
                    leg_a_bytes=leg_a_bytes,
                    leg_b_bytes=leg_b_bytes,
                    token_quote=decoded_plan["tokenQuote"],
                    token_base=decoded_plan["tokenBase"],
                    direction=int(decoded_plan["direction"]),
                    amount_in=int(decoded_plan["amountIn"]),
                    min_profit=int(decoded_plan["minProfit"]),
                    deadline=int(decoded_plan["deadline"]),
                    max_block_number=int(decoded_plan["maxBlockNumber"]),
                )

                sim_block_hex = hex(sim_block)
                eth_call_tx = {
                    "from": signer_addr,
                    "to": v2_contract,
                    "data": unguarded_calldata,
                }

                call_resp = client.call("eth_call", [eth_call_tx, sim_block_hex])
                sim_cls, sim_reason = classify_unguarded_call(call_resp)

            item = {
                "order_id": oid,
                "tx_hash": tx_hash,
                "mined_block": mined_block,
                "tx_index": tx_idx,
                "quote_block": quote_block,
                "block_delay": block_delay,
                "guard_index": guard_idx,
                "guard_kind": guard.get("kind"),
                "guard_target": guard.get("target"),
                "guard_lo": guard.get("lo"),
                "guard_hi": guard.get("hi"),
                "observed": observed,
                "rel_diff": rel_diff,
                "price_rel_diff": price_rel_diff,
                "abs_rel_diff": abs_diff,
                "rel_diff_bucket": bucket,
                "rel_diff_vs_s0": rel_diff_vs_s0,
                "s0": s0_val,
                "s0_source": s0_src,
                "sim_block": sim_block,
                "unguarded_sim_class": sim_cls,
                "unguarded_sim_reason": sim_reason,
                "settled_result": ledger_result or order.get("settled_result"),
                "ledger_cross_check": cc_status,
                "attribution": attr_res["attribution"],
                "failed_guard_pool": attr_res["failed_guard_pool"],
                "intervening_events": attr_res["intervening_events"],
                "guard_matches_quote_state": attr_res["guard_matches_quote_state"],
                "observed_matches_last_event": attr_res["observed_matches_last_event"],
                "n_intervening_txs": attr_res["n_intervening_txs"],
                "range_truncated": attr_res["range_truncated"],
                "range_status": attr_res["range_status"],
            }
            skips_records.append(item)

        except RpcBudgetExceeded:
            logger.warning("Stopping skip analysis: RPC budget exceeded (%d calls)", client.call_count)
            break
        except Exception as exc:
            logger.error("Error analyzing tx %s: %s", tx_hash, exc)

    # Write output
    out_dir.mkdir(parents=True, exist_ok=True)
    skips_path = out_dir / "skips.jsonl"
    with open(skips_path, "w", encoding="utf-8") as f:
        for rec in skips_records:
            line = json.dumps(rec, ensure_ascii=False)
            f.write(redactor.redact(line) + "\n")

    summary_content = generate_summary_md(
        skips_records, redactor, rpc_calls_by_method=getattr(client, "calls_by_method", None)
    )
    summary_path = out_dir / "summary.md"
    summary_path.write_text(summary_content, encoding="utf-8")

    return skips_records, summary_content


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze ArbExecutorV2 ArbSkipped transactions post-hoc.",
        prog="python3 -m tools.live.analyze_v2_skips",
    )
    parser.add_argument(
        "--run-dirs",
        nargs="+",
        required=True,
        help="One or more run directories containing runner_orders.jsonl and simulate.jsonl.",
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        help="State directory containing receipt ledger files.",
    )
    parser.add_argument(
        "--secrets-file",
        default=None,
        help="Path to dotenv-style secrets file containing RPC URL (mutually exclusive with --rpc-url).",
    )
    parser.add_argument(
        "--rpc-url",
        default=None,
        help="Direct HTTPS RPC URL (mutually exclusive with --secrets-file).",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Output directory to write skips.jsonl and summary.md.",
    )
    parser.add_argument(
        "--max-rpc",
        type=int,
        default=1500,
        help="Maximum number of read-only RPC calls allowed (default: 1500).",
    )
    parser.add_argument(
        "--skip-unguarded-eth-call",
        action="store_true",
        default=False,
        help="Skip unguarded executeArb eth_call simulation to save RPC calls.",
    )
    parser.add_argument(
        "--competitor",
        action="append",
        dest="competitors",
        help=f"Competitor address to attribute against (repeatable, default: {DEFAULT_COMPETITOR}).",
    )

    args = parser.parse_args(argv)

    if bool(args.secrets_file) == bool(args.rpc_url):
        parser.error("Must specify either --rpc-url or --secrets-file, not both or neither")
    if args.rpc_url and not args.rpc_url.startswith("https://"):
        parser.error("--rpc-url must start with https://")

    run_dirs = [Path(d).resolve() for d in args.run_dirs]
    state_dir = Path(args.state_dir).resolve()
    secrets_file = Path(args.secrets_file).resolve() if args.secrets_file else None
    out_dir = Path(args.out).resolve()
    competitors = args.competitors or list(DEFAULT_COMPETITORS)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    try:
        skips, summary = analyze_skips(
            run_dirs=run_dirs,
            state_dir=state_dir,
            secrets_file=secrets_file,
            out_dir=out_dir,
            max_rpc=args.max_rpc,
            rpc_url=args.rpc_url,
            skip_unguarded_eth_call=args.skip_unguarded_eth_call,
            competitors=competitors,
        )
        print(f"Analysis complete: {len(skips)} ArbSkipped transactions processed.")
        print(f"Output written to {out_dir}")
        return 0
    except Exception as exc:
        print(f"Fatal error during analysis: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
