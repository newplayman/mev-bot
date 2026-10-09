#!/usr/bin/env python3
"""
tools/chain_census/t010_tri_observer.py -- T010 真实连续三池只读 Observer 实现与连续测量模块。

核心准则：
1. 脚本禁止预先写死任何结论性句子，所有结论句必须由判据变量动态拼装；
2. 禁止用形容词替代计算，任何判定紧跟数值与差值，做不出换算显式注明原因；
3. 判据退化显式报告，连续样本数 n < 5 强制标 DEGENERATE 并排除出总判；
4. 严格三池闭环同 hash 采样，标准 V3 与 Ramses feeABI (uint24) 单位隔离与截断反例；
5. 单区间 bounded math + 跨界 typedUnknown，原 rawgetter 完整保存；
6. 严格连续状态相同计划两方向毛利保留度核算，合成测试桩标 TEST_ONLY 不计入真实频次汇总；
7. 填单/gas/税未知就未知，不以 spot 正或 n0 冒捕获 EV；100–250ms 仅实际测得延迟对齐才能判，否则 CIUnknown；
8. 守护规则：P4/fresh1/consumer2/root85/data85，绑定缺失必须 0 网络请求，无自动 restart，不写 health，不 kill 共享 owner；
9. 实际实现 CLI run 循环，支持 bound 秒/样本/截止/停 own，不触碰 gate 本身。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import concurrent.futures
import hashlib
import itertools
import json
import math
import os
import queue
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import (
        MAX_SQRT_RATIO,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MIN_TICK,
        get_sqrt_ratio_at_tick,
    )
except ImportError as e:
    raise ImportError(f"CANONICAL_AMM_MATH_DEPENDENCY_MISSING: {e}")

# 常量定义
Q96 = 1 << 96
CHAIN_ID_EXPECTED = 4663
CHAIN_ID_HEX_EXPECTED = "0x1237"
NITRO_NEWHEADS_WS_URL = "ws://127.0.0.1:8548"
OWNER_MAX_BLOCKS = 1200
OWNER_MAX_SECONDS = 120.0
NEWHEADS_MAX_PLANNED_NOTIFICATIONS = OWNER_MAX_BLOCKS
NEWHEADS_DEFAULT_PLANNED_NOTIFICATIONS = 6
NEWHEADS_DEFAULT_QUEUE_MAXSIZE = 6
SAMEHASH_GETTER_MAX_WORKERS = 3
T010_READONLY_OWNER_NAME = "T010_READONLY_OBSERVER"
OWNER_ARM_WAIT_MAX_S = 300.0
FEED_REGIME = "DELAYED_FEED_ONLY"
FEED_REGIME_EVENT_UTC = "2026-10-09T00:16:00Z"
FEED_LAG_MS_USER_REPORTED = 500
FEED_REGIME_EVIDENCE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"


def validate_owner_capture_budget(max_blocks: Any, max_seconds: Any) -> Tuple[int, float]:
    if isinstance(max_blocks, bool) or not isinstance(max_blocks, int) or not 1 <= max_blocks <= OWNER_MAX_BLOCKS:
        raise ValueError(f"OWNER_MAX_BLOCKS_OUT_OF_RANGE:1..{OWNER_MAX_BLOCKS}")
    if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)):
        raise ValueError("OWNER_MAX_SECONDS_NOT_NUMERIC")
    max_seconds = float(max_seconds)
    if not math.isfinite(max_seconds) or not 0.0 < max_seconds <= OWNER_MAX_SECONDS:
        raise ValueError(f"OWNER_MAX_SECONDS_OUT_OF_RANGE:(0,{OWNER_MAX_SECONDS:g}]")
    return max_blocks, max_seconds
_RPC_REQUEST_ID_LOCK = threading.Lock()
_RPC_REQUEST_ID_COUNTER = itertools.count(time.time_ns() % 2_000_000_000)
_RPC_HTTP_OPENER_LOCAL = threading.local()

# 三池物理环路代币与池子拓扑 (Top-1 Ramses 真实三池)
TOKEN_A = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TOKEN_B = "0xcef9027c7d6985b85f0ba431125073529a947a68"
TOKEN_C = "0x9b23573b156b52565012f5ce02cdf60afbaa70be"

RAMSES_TOP1_POOLS = {
    "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0": {
        "leg": "LEG_1",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 10000,
        "tick_spacing": 100,
        "abi_type": "ramses_uint24",
    },
    "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3": {
        "leg": "LEG_2",
        "token0": TOKEN_C,
        "token1": TOKEN_B,
        "fee": 10000,
        "tick_spacing": 500,
        "abi_type": "ramses_uint24",
    },
    "0x9b977d504d94cf1efbee30531392545fa55349ab": {
        "leg": "LEG_3",
        "token0": TOKEN_A,
        "token1": TOKEN_C,
        "fee": 10000,
        "tick_spacing": 200,
        "abi_type": "ramses_uint24",
    },
}

GETTER_SELECTORS = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
    "tickBitmap": "0x5339c296",
}

ALLOWED_RPC_METHODS = frozenset({
    "eth_chainId",
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_call",
})


def compute_sha256(filepath: str | Path) -> str:
    """计算文件 SHA256，文件不存在返回 FILE_NOT_FOUND"""
    p = Path(filepath)
    if not p.exists():
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_helper_bundle_sha() -> str:
    """Bind the two canonical math helpers imported by this observer."""
    digest = hashlib.sha256()
    for relative in (
        "tools/shadow/amm_math/swapmath.py",
        "tools/shadow/amm_math/tickmath.py",
        "tools/shadow/fastpath.py",
    ):
        path = ROOT / relative
        if not path.is_file():
            return "HELPER_FILE_MISSING"
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def linux_proc_identity(pid: int) -> Dict[str, Any]:
    """Return a PID's live Linux identity. Unsupported hosts fail closed."""
    if not sys.platform.startswith("linux"):
        raise ResourceGuardError("PROCESS_IDENTITY_UNAVAILABLE: production identity checks require Linux /proc")
    proc = Path("/proc") / str(pid)
    try:
        stat_text = (proc / "stat").read_text(encoding="utf-8")
        # comm is parenthesized and may contain spaces/parentheses; fields after its final ')' begin at state.
        tail = stat_text[stat_text.rfind(")") + 2 :].split()
        if not tail or tail[0] in {"Z", "X"}:
            raise ResourceGuardError(f"PROCESS_IDENTITY_NOT_ALIVE: pid={pid} state={tail[0] if tail else 'MISSING'}")
        start_ticks = int(tail[19])  # proc stat field 22, with pid/comm removed
        argv = (proc / "cmdline").read_bytes().split(b"\0")
        argv_list = [part.decode("utf-8", errors="strict") for part in argv if part]
        exe = os.readlink(proc / "exe")
        cwd = os.readlink(proc / "cwd")
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return {"pid": pid, "start_ticks": start_ticks, "boot_id": boot_id, "argv": argv_list,
                "exe": exe, "cwd": cwd, "alive": True}
    except (OSError, ValueError, UnicodeError, IndexError) as exc:
        raise ResourceGuardError(f"PROCESS_IDENTITY_READ_FAILED: pid={pid}: {exc}") from exc


def _identity_matches(expected: Dict[str, Any], actual: Dict[str, Any], label: str) -> None:
    if actual.get("alive") is not True:
        raise ResourceGuardError(f"PROCESS_IDENTITY_NOT_ALIVE: {label}")
    for key in ("pid", "start_ticks", "boot_id", "argv", "exe", "cwd"):
        if key not in expected or expected[key] != actual.get(key):
            raise ResourceGuardError(f"PROCESS_IDENTITY_MISMATCH: {label}.{key}")


# ---------------------------------------------------------------------------
# Strict ABI Decoders
# ---------------------------------------------------------------------------

def decode_address_word(raw_hex: str) -> str:
    """严格解码 32 字节 EVM 地址字，强制高 12 字节全 0"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    if clean[:24] != "0" * 24:
        raise ValueError(f"INVALID_ADDRESS_PADDING: high 12 bytes not zero ({clean[:24]})")
    return "0x" + clean[24:]


def decode_signed_int24(raw_hex: str) -> int:
    """严格解码 32 字节中的补码 int24"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_INT24_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    sign_bit = (val_256 >> 23) & 1
    if sign_bit == 0:
        if (val_256 >> 23) != 0:
            raise ValueError(f"INVALID_INT24_PADDING: positive int24 has non-zero high bits (val={hex(val_256)})")
        signed_val = val_256
    else:
        expected_high = (1 << 233) - 1
        actual_high = val_256 >> 23
        if actual_high != expected_high:
            raise ValueError(f"INVALID_INT24_PADDING: negative int24 high bits not all 1 (val={hex(val_256)})")
        signed_val = val_256 - (1 << 256)

    if not (-8388608 <= signed_val <= 8388607):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {signed_val}")
    return signed_val


def decode_uint(raw_hex: str, bit_width: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    """严格解码指定宽度的 uint"""
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    if (val_256 >> bit_width) != 0:
        raise ValueError(f"INVALID_UINT{bit_width}_PADDING: high bits non-zero (val={hex(val_256)})")
    if val_256 < min_val:
        raise ValueError(f"UINT{bit_width}_UNDERFLOW: {val_256} < {min_val}")
    if max_val is not None and val_256 > max_val:
        raise ValueError(f"UINT{bit_width}_OVERFLOW: {val_256} > {max_val}")
    return val_256


def decode_ramses_slot0(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    """
    解码 Ramses V3 slot0：feeProtocol 为 uint24 (3 字节)。
    返回: (sqrtPriceX96, tick, obsIdx, obsCard, obsCardNext, feeProtocol, unlocked)
    """
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price_x96 = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)
    # Ramses 使用 uint24 存储 feeProtocol (例如 50000 = 5%)
    fee_protocol = decode_uint(w5, 24)

    unlocked_word = int(w6, 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


def decode_standard_v3_slot0(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    """
    解码标准 Uniswap V3 slot0：feeProtocol 为 uint8 (0..255)。
    若遇到非标准分叉值 (> 255)，严格抛出异常。
    """
    clean = raw_hex.lower().replace("0x", "")
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price_x96 = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)

    fee_proto_word = int(w5, 16)
    if (fee_proto_word >> 8) != 0 or fee_proto_word > 255:
        raise ValueError(
            f"REJECT_NONSTANDARD_FORK_FEE_PROTOCOL: feeProtocol={fee_proto_word} exceeds uint8 standard limit 255"
        )
    fee_protocol = fee_proto_word

    unlocked_word = int(w6, 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


def counterexample_standard_v3_uint8_truncation(fee_protocol_ramses: int = 50000) -> Dict[str, Any]:
    """
    反例测试：证明若使用标准 V3 uint8 解码 Ramses feeProtocol 50000 会发生数据截断与严重误差。
    """
    truncated_uint8 = fee_protocol_ramses & 0xFF
    truncation_diff = fee_protocol_ramses - truncated_uint8
    return {
        "ramses_raw_fee_protocol": fee_protocol_ramses,
        "standard_uint8_max": 255,
        "truncated_uint8": truncated_uint8,
        "truncation_diff": truncation_diff,
        "is_corrupted": truncation_diff > 0,
        "counterexample_passed": truncation_diff == 49920,
    }


# ---------------------------------------------------------------------------
# Multi-Target Route Configuration and Validation (Max 3 Routes)
# ---------------------------------------------------------------------------

MAX_TARGET_ROUTES = 3
KNOWN_EXPLICIT_FACTORIES = frozenset({
    "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",  # Explicit Standard Uniswap V3 Factory
    "0xaaa20d08e59f6561f242b08513d36266c5a29415",  # Verified Ramses Factory
    "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8",  # Ramses V3 CL Factory
})


def is_valid_hex42_address(addr: Any) -> bool:
    if not isinstance(addr, str) or len(addr) != 42 or not addr.startswith("0x"):
        return False
    hex_body = addr[2:]
    if any(c not in "0123456789abcdefABCDEF" for c in hex_body):
        return False
    if hex_body.lower() == "0" * 40:
        return False
    return True


class TargetConfigError(ValueError):
    """Raised when target configuration is missing, malformed, or violates invariants."""
    pass


@dataclass
class TargetPoolSpec:
    address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    factory: str
    abi_type: str = "standard_v3"
    leg: Optional[str] = None
    venue: Optional[str] = None


@dataclass
class TargetRouteSpec:
    route_id: str
    token_loop: List[str]
    pools: List[TargetPoolSpec]
    alias: Optional[str] = None


def load_and_validate_target_config(
    config_path: Path | str,
    expected_config_sha: Optional[str] = None,
) -> Tuple[List[TargetRouteSpec], str]:
    """
    加载并严格验证离线可审 target 配置文件。
    返回: (routes: List[TargetRouteSpec], actual_sha256: str)

    严格验证准则：
    1. 配置文件必须存在且非空；
    2. 计算文件实际 SHA256，若提供 expected_config_sha 必须严格匹配；
    3. JSON 格式正确，根为字典对象，包含 'target_routes' 列表；
    4. 单次最多 3 routes (1 <= len <= MAX_TARGET_ROUTES=3)；
    5. route_id 唯一非空，alias 若存在必须唯一且不与任何 route_id / alias 碰撞；
    6. 缺少任何必选字段严格抛出包含 'TYPED_UNSUPPORTED' 的 TargetConfigError；
    7. 每条 route 必须恰好包含 3 个 pools；
    8. 同一 route 内 3 个 pool 地址互不相同（无重复 pool）；
    9. 每个 pool 的 fee 必须为合理整数 (0 < fee <= 1,000,000)；
    10. 每个 pool 的 factory 必须属于明确已知的 KNOWN_EXPLICIT_FACTORIES，拒绝伪造与未知；
    11. token_loop 必须包含恰好 3 个互不相同的合法 EVM 地址；
    12. 3 pool 的代币对必须与 token_loop 严格形成闭环覆盖 (A-B, B-C, C-A)，错方向或断裂抛异常。
    """
    p = Path(config_path)
    if not p.is_file():
        raise TargetConfigError(f"TYPED_UNSUPPORTED: target config file not found: {config_path}")

    actual_sha = compute_sha256(p)
    if expected_config_sha is not None and actual_sha.lower() != expected_config_sha.lower():
        raise TargetConfigError(
            f"TARGET_CONFIG_SHA_MISMATCH: expected {expected_config_sha.lower()}, got {actual_sha.lower()}"
        )

    try:
        content = p.read_text(encoding="utf-8")
        data = json.loads(content)
    except Exception as exc:
        raise TargetConfigError(f"TYPED_UNSUPPORTED: config json parse error: {exc}") from exc

    if not isinstance(data, dict):
        raise TargetConfigError("TYPED_UNSUPPORTED: target config root must be a JSON object")

    if "target_routes" not in data:
        raise TargetConfigError("TYPED_UNSUPPORTED: missing 'target_routes' in config")

    raw_routes = data["target_routes"]
    if not isinstance(raw_routes, list):
        raise TargetConfigError("TYPED_UNSUPPORTED: 'target_routes' must be a list")

    if len(raw_routes) == 0 or len(raw_routes) > MAX_TARGET_ROUTES:
        raise TargetConfigError(
            f"ROUTE_COUNT_OUT_OF_BOUNDS: got {len(raw_routes)} routes; allowed 1..{MAX_TARGET_ROUTES}"
        )

    seen_ids = set()
    seen_aliases = set()
    for r in raw_routes:
        if not isinstance(r, dict):
            raise TargetConfigError("TYPED_UNSUPPORTED: route entry must be a dictionary")
        if "route_id" not in r or not r["route_id"]:
            raise TargetConfigError("TYPED_UNSUPPORTED: missing or empty 'route_id'")
        rid = str(r["route_id"]).strip()
        if rid in seen_ids:
            raise TargetConfigError(f"DUPLICATE_ROUTE_ID: duplicate route_id '{rid}'")
        if rid in seen_aliases:
            raise TargetConfigError(f"DUPLICATE_ALIAS_OR_ID: route_id '{rid}' collides with existing alias")
        seen_ids.add(rid)

        alias = r.get("alias")
        if alias is not None:
            alias = str(alias).strip()
            if not alias:
                raise TargetConfigError("TYPED_UNSUPPORTED: alias if present must be non-empty")
            if alias in seen_ids:
                raise TargetConfigError(f"DUPLICATE_ALIAS_OR_ID: alias '{alias}' collides with route_id")
            if alias in seen_aliases:
                raise TargetConfigError(f"DUPLICATE_ALIAS_OR_ID: duplicate alias '{alias}'")
            seen_aliases.add(alias)

    routes: List[TargetRouteSpec] = []
    for r in raw_routes:
        rid = str(r["route_id"]).strip()
        if "token_loop" not in r:
            raise TargetConfigError(f"TYPED_UNSUPPORTED: route '{rid}' missing 'token_loop'")
        raw_tokens = r["token_loop"]
        if not isinstance(raw_tokens, list) or len(raw_tokens) != 3:
            raise TargetConfigError(
                f"TYPED_UNSUPPORTED: route '{rid}' token_loop must contain exactly 3 tokens"
            )

        token_loop = []
        for t in raw_tokens:
            if not is_valid_hex42_address(t):
                raise TargetConfigError(f"TYPED_UNSUPPORTED: invalid or zero token address '{t}' in route '{rid}'")
            token_loop.append(t.lower())

        if len(set(token_loop)) != 3:
            raise TargetConfigError(
                f"TYPED_UNSUPPORTED: token_loop in route '{rid}' must have 3 distinct tokens, got {token_loop}"
            )

        if "pools" not in r:
            raise TargetConfigError(f"TYPED_UNSUPPORTED: route '{rid}' missing 'pools'")
        raw_pools = r["pools"]
        if not isinstance(raw_pools, list) or len(raw_pools) != 3:
            raise TargetConfigError(
                f"TYPED_UNSUPPORTED: route '{rid}' pools must contain exactly 3 pools"
            )

        pool_specs: List[TargetPoolSpec] = []
        seen_pools_in_route = set()
        for p_idx, p_raw in enumerate(raw_pools):
            if not isinstance(p_raw, dict):
                raise TargetConfigError(f"TYPED_UNSUPPORTED: pool {p_idx} in route '{rid}' must be a dict")
            for required_f in ("address", "token0", "token1", "fee", "factory", "abi_type"):
                if required_f not in p_raw:
                    raise TargetConfigError(
                        f"TYPED_UNSUPPORTED: pool {p_idx} in route '{rid}' missing '{required_f}'"
                    )

            p_addr = str(p_raw["address"]).lower()
            if not is_valid_hex42_address(p_addr):
                raise TargetConfigError(f"TYPED_UNSUPPORTED: invalid or zero pool address '{p_addr}'")
            if p_addr in seen_pools_in_route:
                raise TargetConfigError(
                    f"DUPLICATE_POOL_ADDRESS_IN_ROUTE: pool '{p_addr}' duplicated in route '{rid}'"
                )
            seen_pools_in_route.add(p_addr)

            t0 = str(p_raw["token0"]).lower()
            t1 = str(p_raw["token1"]).lower()
            if not (is_valid_hex42_address(t0) and is_valid_hex42_address(t1)):
                raise TargetConfigError(f"TYPED_UNSUPPORTED: invalid or zero token0/token1 address in pool '{p_addr}'")
            if t0 == t1:
                raise TargetConfigError(f"TYPED_UNSUPPORTED: pool '{p_addr}' token0 == token1")

            fee = p_raw["fee"]
            if isinstance(fee, bool):
                raise TargetConfigError(
                    f"TYPED_UNSUPPORTED: fee in pool '{p_addr}' cannot be boolean"
                )
            if not isinstance(fee, int):
                raise TargetConfigError(
                    f"INVALID_POOL_FEE: fee in pool '{p_addr}' must be integer, got {type(fee).__name__}"
                )
            if not (0 < fee <= 1_000_000):
                raise TargetConfigError(f"INVALID_POOL_FEE: fee {fee} in pool '{p_addr}' out of bounds (0, 1000000]")

            factory = str(p_raw["factory"]).lower()
            if not is_valid_hex42_address(factory):
                raise TargetConfigError(f"TYPED_UNSUPPORTED: invalid or zero factory address in pool '{p_addr}'")
            if factory not in KNOWN_EXPLICIT_FACTORIES:
                raise TargetConfigError(f"UNKNOWN_FACTORY: pool '{p_addr}' has unknown factory '{factory}'")

            ts = p_raw.get("tick_spacing")
            if ts is not None:
                if isinstance(ts, bool):
                    raise TargetConfigError(f"TYPED_UNSUPPORTED: tick_spacing in pool '{p_addr}' cannot be boolean")
                if not isinstance(ts, int) or ts <= 0:
                    raise TargetConfigError(f"TYPED_UNSUPPORTED: tick_spacing in pool '{p_addr}' must be positive int")
            else:
                fee_to_ts = {100: 1, 500: 10, 3000: 60, 10000: 200}
                ts = fee_to_ts.get(fee, 60)

            # 禁止默认兜底新 ABI 型：必须显式且严格为已核验类型
            abi_type = str(p_raw["abi_type"]).lower()
            if abi_type not in {"standard_v3", "ramses_uint24"}:
                raise TargetConfigError(f"TYPED_UNSUPPORTED: unsupported abi_type '{abi_type}' in pool '{p_addr}'")

            pool_specs.append(TargetPoolSpec(
                address=p_addr,
                token0=t0,
                token1=t1,
                fee=fee,
                tick_spacing=ts,
                factory=factory,
                abi_type=abi_type,
                leg=p_raw.get("leg"),
                venue=p_raw.get("venue"),
            ))

        # 验证 3 pool 与 token_loop 连续闭环
        expected_edges = [
            frozenset({token_loop[0], token_loop[1]}),
            frozenset({token_loop[1], token_loop[2]}),
            frozenset({token_loop[2], token_loop[0]}),
        ]
        actual_edges = [
            frozenset({ps.token0, ps.token1}) for ps in pool_specs
        ]
        for ps in pool_specs:
            if ps.token0 not in token_loop or ps.token1 not in token_loop:
                raise TargetConfigError(
                    f"INVALID_TOKEN_DIRECTION: pool '{ps.address}' tokens [{ps.token0}, {ps.token1}] not in route token_loop"
                )

        from collections import Counter
        if Counter(actual_edges) != Counter(expected_edges):
            raise TargetConfigError(
                f"TOKEN_LOOP_NOT_CLOSED: pools do not form continuous closed loop covering token_loop {token_loop}"
            )

        routes.append(TargetRouteSpec(
            route_id=rid,
            token_loop=token_loop,
            pools=pool_specs,
            alias=r.get("alias"),
        ))

    return routes, actual_sha


def validate_target_config_sha(config_path: Path | str, expected_sha: str) -> None:
    """验证目标配置文件在运行期间未被篡改"""
    p = Path(config_path)
    if not p.is_file():
        raise ResourceGuardError(f"TARGET_CONFIG_FILE_MISSING: {config_path}")
    actual_sha = compute_sha256(p)
    if actual_sha.lower() != expected_sha.lower():
        raise ResourceGuardError(
            f"TARGET_CONFIG_MUTATED_OR_SHA_MISMATCH: expected {expected_sha.lower()}, got {actual_sha.lower()}"
        )


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class PoolRawGetters:
    pool_address: str
    slot0_raw: str
    liquidity_raw: str
    fee_raw: str
    tick_spacing_raw: str
    token0_raw: str
    token1_raw: str
    tick_bitmap_raw: Dict[str, str] = field(default_factory=dict)


@dataclass
class PoolState:
    pool_address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    sqrt_price_x96: int
    tick: int
    observation_index: int
    observation_cardinality: int
    observation_cardinality_next: int
    fee_protocol: int
    liquidity: int
    unlocked: bool
    block_hash: str
    raw_getters: PoolRawGetters


@dataclass
class BlockState:
    chain_id: int
    block_number: int
    block_hash: str
    parent_hash: str
    timestamp: int
    pools: Dict[str, PoolState]
    sample_finished_time_wall: float
    sample_arrived_time_wall: float
    consumer_lag_ms: float
    head_received_time_wall: float = 0.0
    evaluation_start_time_wall: float = 0.0
    consumer_lag_s: float = 0.0
    capture_latency_ms: Optional[float] = None
    head_received_time_monotonic: Optional[float] = None
    evaluation_start_time_monotonic: Optional[float] = None
    queue_delay_s: Optional[float] = None
    head_source_evidence: Optional[Dict[str, Any]] = None
    is_synthetic: bool = False
    synthetic_marker: Optional[str] = None
    raw_calls: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class LegQuote:
    leg_index: int
    pool_address: str
    token_in: str
    token_out: str
    amount_in: int
    amount_out: Optional[int]
    fee_amount: int
    sqrt_price_before: int
    sqrt_price_after: Optional[int]
    tick_before: int
    tick_boundary: int
    status: str  # "SUCCESS" / "TYPED_UNKNOWN"
    rejection_reason: Optional[str] = None


@dataclass
class DirectionQuote:
    direction: str  # "FORWARD" / "REVERSE"
    input_amount: int
    output_amount: Optional[int]
    gross_profit: Optional[int]
    status: str  # "SUCCESS" / "TYPED_UNKNOWN"
    rejection_reason: Optional[str] = None
    legs: List[LegQuote] = field(default_factory=list)


@dataclass
class SizeQuoteResult:
    size_input: int
    forward_quote: DirectionQuote
    reverse_quote: DirectionQuote
    route_id: str = "default_ramses_top1"
    unique_id_forward: Optional[str] = None
    unique_id_reverse: Optional[str] = None


@dataclass
class BlockQuoteResult:
    block_number: int
    block_hash: str
    parent_hash: str
    quotes: List[SizeQuoteResult]
    completed_time_wall: float
    arrived_time_wall: float
    consumer_lag_ms: float
    head_received_time_wall: float = 0.0
    evaluation_start_time_wall: float = 0.0
    consumer_lag_s: float = 0.0
    route_quotes: Dict[str, List[SizeQuoteResult]] = field(default_factory=dict)
    flat_evaluations: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Bounded Math Quoter (Single Interval)
# ---------------------------------------------------------------------------

def quote_single_leg_bounded(pool: PoolState, token_in: str, amount_in: int, leg_index: int) -> LegQuote:
    """
    单区间有界报价：仅在当前活跃 tick 所在的区间 [tick_lower, tick_upper] 内执行兑换。
    如果金额超出单区间导致价格到达或跨越边界，严格返回 TYPED_UNKNOWN / amount_out=None。
    原 rawgetter 保持在 pool 对象中。
    """
    t_in = token_in.lower()
    p_t0 = pool.token0.lower()
    p_t1 = pool.token1.lower()

    if t_in == p_t0:
        zero_for_one = True
        token_out = pool.token1
    elif t_in == p_t1:
        zero_for_one = False
        token_out = pool.token0
    else:
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out="UNKNOWN",
            amount_in=amount_in,
            amount_out=None,
            fee_amount=0,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=0,
            status="TYPED_UNKNOWN",
            rejection_reason=f"INVALID_TOKEN_FOR_POOL: token_in {token_in} not in [{pool.token0}, {pool.token1}]",
        )

    # 计算单区间上下界
    compressed = pool.tick // pool.tick_spacing
    tick_lower = compressed * pool.tick_spacing
    tick_upper = tick_lower + pool.tick_spacing

    if zero_for_one:
        target_tick_bound = tick_lower
    else:
        target_tick_bound = tick_upper

    # 边界限制与 sqrtPrice
    sqrt_target = get_sqrt_ratio_at_tick(target_tick_bound)

    # 执行单步 swap 计算
    sqrt_next, in_used, out_amount, fee_amount = compute_swap_step(
        pool.sqrt_price_x96,
        sqrt_target,
        pool.liquidity,
        amount_in,
        pool.fee,
        zero_for_one,
    )

    # 严格单区间判定：如果到达目标边界价格且输入未完全在区间内部消耗，或者价格触及边界
    if sqrt_next == sqrt_target and in_used < amount_in:
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out=token_out,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=fee_amount,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=target_tick_bound,
            status="TYPED_UNKNOWN",
            rejection_reason=(
                f"LEG_{leg_index}_BOUNDARY_EXCEEDED: pool={pool.pool_address}, "
                f"current_tick={pool.tick}, bound={target_tick_bound}, "
                f"required_in={amount_in}, used_in={in_used}"
            ),
        )

    if sqrt_next == sqrt_target:
        return LegQuote(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=token_in,
            token_out=None,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=fee_amount,
            sqrt_price_before=pool.sqrt_price_x96,
            sqrt_price_after=None,
            tick_before=pool.tick,
            tick_boundary=target_tick_bound,
            status="TYPED_UNKNOWN",
            rejection_reason=(
                f"LEG_{leg_index}_BOUNDARY_EXACT_REACHED: pool={pool.pool_address}, "
                f"tick={pool.tick}, bound={target_tick_bound}"
            ),
        )

    return LegQuote(
        leg_index=leg_index,
        pool_address=pool.pool_address,
        token_in=token_in,
        token_out=token_out,
        amount_in=amount_in,
        amount_out=out_amount,
        fee_amount=fee_amount,
        sqrt_price_before=pool.sqrt_price_x96,
        sqrt_price_after=sqrt_next,
        tick_before=pool.tick,
        tick_boundary=target_tick_bound,
        status="SUCCESS",
        rejection_reason=None,
    )


def quote_three_pool_cycle(
    pools: Dict[str, PoolState],
    direction: str,
    amount_in: int,
    route_spec: Optional[TargetRouteSpec] = None,
) -> DirectionQuote:
    """
    执行三池闭合环路有界报价。
    默认旧单 triplet:
      Pool 1 (0x6bbaaa...): Token A <-> Token B
      Pool 2 (0xcec34d...): Token C <-> Token B
      Pool 3 (0x9b977d...): Token A <-> Token C

    若提供 route_spec:
      依据 route_spec.token_loop = [T0, T1, T2] 与其 3 pools 确定拓扑。
      FORWARD:  T0 -> T1 (pool_01), T1 -> T2 (pool_12), T2 -> T0 (pool_20)
      REVERSE:  T0 -> T2 (pool_20), T2 -> T1 (pool_12), T1 -> T0 (pool_01)

    规则：任何一腿超出单区间边界，整个环路严格返回 TYPED_UNKNOWN，output_amount=None，拒绝假 0。
    """
    dir_upper = direction.upper()
    if dir_upper not in ("FORWARD", "REVERSE"):
        raise ValueError(f"INVALID_DIRECTION: {direction}")

    if route_spec is None:
        p1_addr = "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0"
        p2_addr = "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3"
        p3_addr = "0x9b977d504d94cf1efbee30531392545fa55349ab"

        for p_addr in (p1_addr, p2_addr, p3_addr):
            if p_addr not in pools:
                return DirectionQuote(
                    direction=direction,
                    input_amount=amount_in,
                    output_amount=None,
                    gross_profit=None,
                    status="TYPED_UNKNOWN",
                    rejection_reason=f"MISSING_REQUIRED_POOL: {p_addr}",
                    legs=[],
                )

        if dir_upper == "FORWARD":
            legs_plan = [
                (1, pools[p1_addr], TOKEN_A),
                (2, pools[p2_addr], TOKEN_B),
                (3, pools[p3_addr], TOKEN_C),
            ]
        else:
            legs_plan = [
                (1, pools[p3_addr], TOKEN_A),
                (2, pools[p2_addr], TOKEN_C),
                (3, pools[p1_addr], TOKEN_B),
            ]
    else:
        # 基于 route_spec 解析
        t_loop = [t.lower() for t in route_spec.token_loop]
        t0, t1, t2 = t_loop[0], t_loop[1], t_loop[2]

        edge_map: Dict[frozenset, TargetPoolSpec] = {}
        for ps in route_spec.pools:
            edge = frozenset({ps.token0.lower(), ps.token1.lower()})
            edge_map[edge] = ps

        e01 = frozenset({t0, t1})
        e12 = frozenset({t1, t2})
        e20 = frozenset({t2, t0})

        if e01 not in edge_map or e12 not in edge_map or e20 not in edge_map:
            return DirectionQuote(
                direction=direction,
                input_amount=amount_in,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason="ROUTE_SPEC_EDGES_INCOMPLETE",
                legs=[],
            )

        p01_spec = edge_map[e01]
        p12_spec = edge_map[e12]
        p20_spec = edge_map[e20]

        for ps in (p01_spec, p12_spec, p20_spec):
            if ps.address.lower() not in pools:
                return DirectionQuote(
                    direction=direction,
                    input_amount=amount_in,
                    output_amount=None,
                    gross_profit=None,
                    status="TYPED_UNKNOWN",
                    rejection_reason=f"MISSING_REQUIRED_POOL: {ps.address}",
                    legs=[],
                )

        if dir_upper == "FORWARD":
            legs_plan = [
                (1, pools[p01_spec.address.lower()], t0),
                (2, pools[p12_spec.address.lower()], t1),
                (3, pools[p20_spec.address.lower()], t2),
            ]
        else:
            legs_plan = [
                (1, pools[p20_spec.address.lower()], t0),
                (2, pools[p12_spec.address.lower()], t2),
                (3, pools[p01_spec.address.lower()], t1),
            ]

    curr_amount = amount_in
    leg_quotes: List[LegQuote] = []

    for leg_idx, pool_obj, token_in in legs_plan:
        lq = quote_single_leg_bounded(pool_obj, token_in, curr_amount, leg_idx)
        leg_quotes.append(lq)
        if lq.status != "SUCCESS" or lq.amount_out is None:
            return DirectionQuote(
                direction=direction,
                input_amount=amount_in,
                output_amount=None,
                gross_profit=None,
                status="TYPED_UNKNOWN",
                rejection_reason=f"LEG_{leg_idx}_FAILED: {lq.rejection_reason}",
                legs=leg_quotes,
            )
        curr_amount = lq.amount_out

    gross_profit = curr_amount - amount_in
    return DirectionQuote(
        direction=direction,
        input_amount=amount_in,
        output_amount=curr_amount,
        gross_profit=gross_profit,
        status="SUCCESS",
        rejection_reason=None,
        legs=leg_quotes,
    )


# ---------------------------------------------------------------------------
# Chain Continuity Verifier
# ---------------------------------------------------------------------------

def verify_consecutive_chain(blocks: List[BlockState]) -> Dict[str, Any]:
    """
    严格验证连续区块因果链：
    1. parent_hash 必须与前一区块 block_hash 完全吻合；
    2. block_number 必须单调递增，gaps == 0；
    3. 拒绝 latest 或状态缺失，拒绝以两池替代三池。
    """
    if not blocks:
        return {
            "is_continuous": False,
            "block_count": 0,
            "gaps": [],
            "verdict": "EMPTY_BLOCKS_INPUT",
        }

    is_continuous = True
    gaps = []

    for i in range(1, len(blocks)):
        prev_b = blocks[i - 1]
        curr_b = blocks[i]

        parent_match = (curr_b.parent_hash.lower() == prev_b.block_hash.lower())
        number_step = (curr_b.block_number - prev_b.block_number == 1)

        if not (parent_match and number_step):
            is_continuous = False
            gaps.append({
                "index": i,
                "prev_number": prev_b.block_number,
                "prev_hash": prev_b.block_hash,
                "curr_number": curr_b.block_number,
                "curr_parent_hash": curr_b.parent_hash,
                "curr_hash": curr_b.block_hash,
                "parent_match": parent_match,
                "number_step_valid": number_step,
            })

    verdict = (
        f"CHAIN_CONTINUITY={'CONTINUOUS' if is_continuous else 'GAP_DETECTED'}; "
        f"BLOCKS={len(blocks)}; GAPS={len(gaps)}"
    )
    return {
        "is_continuous": is_continuous,
        "block_count": len(blocks),
        "gaps": gaps,
        "verdict": verdict,
    }


def evaluate_consecutive_block_plan(
    blocks: List[BlockState],
    sizes: List[int],
    target_routes: Optional[List[TargetRouteSpec]] = None,
) -> Dict[str, Any]:
    """
    在连续状态上评估相同有限金额计划两方向毛利是否保留。
    规则：
    - 填单/gas/税未知就未知，不以 spot 正或 n0 冒捕获 EV；
    - 100–250ms 仅实际测得延迟对齐才能判，否则 CIUnknown；
    - 连续样本数 n < 5 标 DEGENERATE 并排除出总判；
    - 若传入 target_routes，所有 <= 3 条 routes 真正独立评估，分母与连续 pair 独立，绝不混淆多路线利润。
    """
    chain_audit = verify_consecutive_chain(blocks)
    n_blocks = len(blocks)
    is_degenerate = (n_blocks < 5)
    degeneracy_status = "DEGENERATE" if is_degenerate else "SUFFICIENT_SAMPLE"
    degeneracy_reason = f"CONSECUTIVE_BLOCK_COUNT={n_blocks} < MIN_SAMPLE_SIZE_5" if is_degenerate else None

    routes_to_eval = target_routes if target_routes else [None]
    per_route_evaluation: Dict[str, Any] = {}

    for r_spec in routes_to_eval:
        r_id = r_spec.route_id if r_spec else "default_ramses_top1"
        block_evals: List[BlockQuoteResult] = []

        for b in blocks:
            quotes_for_b: List[SizeQuoteResult] = []
            for s in sizes:
                if r_spec is not None:
                    fwd = quote_three_pool_cycle(b.pools, "FORWARD", s, route_spec=r_spec)
                    rev = quote_three_pool_cycle(b.pools, "REVERSE", s, route_spec=r_spec)
                else:
                    fwd = quote_three_pool_cycle(b.pools, "FORWARD", s)
                    rev = quote_three_pool_cycle(b.pools, "REVERSE", s)
                quotes_for_b.append(SizeQuoteResult(
                    size_input=s,
                    forward_quote=fwd,
                    reverse_quote=rev,
                    route_id=r_id,
                ))
            block_evals.append(BlockQuoteResult(
                block_number=b.block_number,
                block_hash=b.block_hash,
                parent_hash=b.parent_hash,
                quotes=quotes_for_b,
                completed_time_wall=b.sample_finished_time_wall,
                arrived_time_wall=b.sample_arrived_time_wall,
                consumer_lag_ms=b.consumer_lag_ms,
                head_received_time_wall=b.head_received_time_wall,
                evaluation_start_time_wall=b.evaluation_start_time_wall,
                consumer_lag_s=b.consumer_lag_s,
            ))

        r_retained_analysis = []
        if n_blocks >= 2:
            for s_idx, s in enumerate(sizes):
                fwd_profits = [be.quotes[s_idx].forward_quote.gross_profit for be in block_evals]
                rev_profits = [be.quotes[s_idx].reverse_quote.gross_profit for be in block_evals]

                fwd_all_negative = all(p is not None and p < 0 for p in fwd_profits)
                fwd_has_unknown = any(p is None for p in fwd_profits)
                rev_all_negative = all(p is not None and p < 0 for p in rev_profits)
                rev_has_unknown = any(p is None for p in rev_profits)

                r_retained_analysis.append({
                    "size": s,
                    "forward_profits": fwd_profits,
                    "reverse_profits": rev_profits,
                    "forward_retained_negative": fwd_all_negative,
                    "forward_has_unknown": fwd_has_unknown,
                    "reverse_retained_negative": rev_all_negative,
                    "reverse_has_unknown": rev_has_unknown,
                    "included_in_total_judgment": n_blocks >= 5,
                })

        r_gross_opportunity_windows = []
        r_longest_positive_runs = []
        for s_idx, size in enumerate(sizes):
            for direction in ("FORWARD", "REVERSE"):
                route_quotes = [
                    be.quotes[s_idx].forward_quote if direction == "FORWARD" else be.quotes[s_idx].reverse_quote
                    for be in block_evals
                ]
                positive = [q.status == "SUCCESS" and q.gross_profit is not None and q.gross_profit > 0
                            for q in route_quotes]
                for i in range(max(0, len(block_evals) - 1)):
                    pair_continuous = (
                        block_evals[i + 1].block_number == block_evals[i].block_number + 1
                        and block_evals[i + 1].parent_hash.lower() == block_evals[i].block_hash.lower()
                    )
                    if pair_continuous and positive[i] and positive[i + 1]:
                        r_gross_opportunity_windows.append({
                            "from_block": block_evals[i].block_number,
                            "to_block": block_evals[i + 1].block_number,
                            "from_hash": block_evals[i].block_hash,
                            "to_hash": block_evals[i + 1].block_hash,
                            "input_size": size,
                            "direction": direction,
                            "from_gross": route_quotes[i].gross_profit,
                            "to_gross": route_quotes[i + 1].gross_profit,
                        })
                current_run = best_run = 0
                for i, is_positive in enumerate(positive):
                    if i > 0 and not (
                        block_evals[i].block_number == block_evals[i - 1].block_number + 1
                        and block_evals[i].parent_hash.lower() == block_evals[i - 1].block_hash.lower()
                    ):
                        current_run = 0
                    current_run = current_run + 1 if is_positive else 0
                    best_run = max(best_run, current_run)
                r_longest_positive_runs.append({
                    "input_size": size,
                    "direction": direction,
                    "longest_consecutive_positive_blocks": best_run,
                    "sampled_blocks": len(block_evals),
                })

        r_profitable_count = sum(
            1 for r in r_retained_analysis
            if (any(p is not None and p > 0 for p in r["forward_profits"]) or
                any(p is not None and p > 0 for p in r["reverse_profits"]))
        )
        r_negative_retained_count = sum(
            1 for r in r_retained_analysis
            if r["forward_retained_negative"] or r["reverse_retained_negative"]
        )
        r_unknown_count = sum(
            1 for r in r_retained_analysis
            if r["forward_has_unknown"] or r["reverse_has_unknown"]
        )

        r_block_evals_serialized = [
            {
                "block_number": be.block_number,
                "block_hash": be.block_hash,
                "parent_hash": be.parent_hash,
                "completed_time_wall": be.completed_time_wall,
                "arrived_time_wall": be.arrived_time_wall,
                "consumer_lag_ms": be.consumer_lag_ms,
                "head_received_time_wall": be.head_received_time_wall,
                "evaluation_start_time_wall": be.evaluation_start_time_wall,
                "consumer_lag_s": be.consumer_lag_s,
                "quotes": [
                    {
                        "size_input": sq.size_input,
                        "forward_status": sq.forward_quote.status,
                        "forward_gross_profit": sq.forward_quote.gross_profit,
                        "reverse_status": sq.reverse_quote.status,
                        "reverse_gross_profit": sq.reverse_quote.gross_profit,
                        "route_id": sq.route_id,
                    }
                    for sq in be.quotes
                ],
            }
            for be in block_evals
        ]

        per_route_evaluation[r_id] = {
            "route_id": r_id,
            "continuous_pair_denominator": max(0, n_blocks - 1),
            "retained_analysis": r_retained_analysis,
            "profitable_count": r_profitable_count,
            "negative_retained_count": r_negative_retained_count,
            "unknown_count": r_unknown_count,
            "our_expected_ev": "Unknown",
            "gross_opportunity_persistence": {
                "definition": "Adjacent sampled blocks, same input size and direction, both route statuses SUCCESS and gross_profit > 0.",
                "adjacent_positive_pair_count": len(r_gross_opportunity_windows),
                "adjacent_positive_pairs": r_gross_opportunity_windows,
                "longest_positive_runs": r_longest_positive_runs,
                "net_profit_verdict": "UNKNOWN_COSTS_NOT_INCLUDED",
            },
            "block_evals": r_block_evals_serialized,
            "_raw_block_evals": block_evals,
        }

    # Primary route evaluation used for backwards compatibility
    primary_id = routes_to_eval[0].route_id if routes_to_eval[0] else "default_ramses_top1"
    primary_eval = per_route_evaluation[primary_id]
    retained_analysis = primary_eval["retained_analysis"]
    gross_opportunity_windows = primary_eval["gross_opportunity_persistence"]["adjacent_positive_pairs"]
    longest_positive_runs = primary_eval["gross_opportunity_persistence"]["longest_positive_runs"]
    block_evals = primary_eval["_raw_block_evals"]
    for p_val in per_route_evaluation.values():
        p_val.pop("_raw_block_evals", None)

    measured_latency_ms = [
        float(b.capture_latency_ms) for b in blocks
        if b.capture_latency_ms is not None and math.isfinite(float(b.capture_latency_ms))
    ]
    latency_aligned_n = len(measured_latency_ms)
    capture_latency_sufficient = latency_aligned_n >= 5
    capture_latency_in_band = capture_latency_sufficient and all(100.0 <= x <= 250.0 for x in measured_latency_ms)
    capture_100_250ms_verdict = (
        "MEASURED_IN_RANGE" if capture_latency_in_band else
        "MEASURED_OUTSIDE_RANGE" if capture_latency_sufficient else "CIUnknown"
    )
    if measured_latency_ms:
        out_of_band_delta_ms = max(max(100.0 - x, 0.0, x - 250.0) for x in measured_latency_ms)
        capture_100_250ms_reason = (
            f"aligned_latency_n={latency_aligned_n}; min_ms={min(measured_latency_ms):.3f}; "
            f"max_ms={max(measured_latency_ms):.3f}; max_out_of_band_delta_ms={out_of_band_delta_ms:.3f}; "
            f"required_n>=5 and each_ms in [100,250]"
        )
    else:
        capture_100_250ms_reason = "无法折算，原因是没有实测并与报价头对齐的延迟观测，aligned_latency_n=0"

    verdict = (
        f"CONSECUTIVE_EVAL_STATUS={'VALID' if chain_audit['is_continuous'] else 'CHAIN_GAP'}; "
        f"BLOCKS_EVALUATED={n_blocks}; SIZES_COUNT={len(sizes)}; "
        f"DEGENERACY={degeneracy_status}; "
        f"CAPTURE_100_250MS={capture_100_250ms_verdict}"
    )

    return {
        "chain_audit": chain_audit,
        "blocks_evaluated_count": n_blocks,
        "is_degenerate": is_degenerate,
        "degeneracy_status": degeneracy_status,
        "degeneracy_reason": degeneracy_reason,
        "capture_100_250ms_verdict": capture_100_250ms_verdict,
        "capture_100_250ms_reason": capture_100_250ms_reason,
        "retained_analysis": retained_analysis,
        "gross_opportunity_persistence": {
            "definition": "Adjacent sampled blocks, same input size and direction, both route statuses SUCCESS and gross_profit > 0. The run separately reports chain continuity; this is gross-only and does not include gas/fill/tax/net costs.",
            "adjacent_positive_pair_count": len(gross_opportunity_windows),
            "adjacent_positive_pairs": gross_opportunity_windows,
            "longest_positive_runs": longest_positive_runs,
            "net_profit_verdict": "UNKNOWN_COSTS_NOT_INCLUDED",
        },
        "latency_alignment_evidence": {
            "aligned_latency_n": latency_aligned_n,
            "measured_latency_ms": measured_latency_ms,
            "included_in_total_judgment": capture_latency_sufficient and not is_degenerate,
        },
        "block_evals": [
            {
                "block_number": be.block_number,
                "block_hash": be.block_hash,
                "parent_hash": be.parent_hash,
                "completed_time_wall": be.completed_time_wall,
                "arrived_time_wall": be.arrived_time_wall,
                "consumer_lag_ms": be.consumer_lag_ms,
                "head_received_time_wall": be.head_received_time_wall,
                "evaluation_start_time_wall": be.evaluation_start_time_wall,
                "consumer_lag_s": be.consumer_lag_s,
                "sizes_results": [
                    {
                        "size": q.size_input,
                        "forward_status": q.forward_quote.status,
                        "forward_out": q.forward_quote.output_amount,
                        "forward_gross": q.forward_quote.gross_profit,
                        "forward_reason": q.forward_quote.rejection_reason,
                        "reverse_status": q.reverse_quote.status,
                        "reverse_out": q.reverse_quote.output_amount,
                        "reverse_gross": q.reverse_quote.gross_profit,
                        "reverse_reason": q.reverse_quote.rejection_reason,
                    }
                    for q in be.quotes
                ],
            }
            for be in block_evals
        ],
        "per_route_evaluation": per_route_evaluation,
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# Guards and Resource Checkers (Fail-Closed)
# ---------------------------------------------------------------------------

class ResourceGuardError(Exception):
    pass


class NewHeadsStreamError(ResourceGuardError):
    """A local WS newHeads stream ended or violated the bounded queue contract."""


def parse_newheads_notification(raw_message: str, expected_subscription_id: str) -> Dict[str, Any]:
    """Validate one newHeads notification and preserve its exact frame text."""
    try:
        message = json.loads(raw_message)
    except (TypeError, json.JSONDecodeError) as exc:
        raise NewHeadsStreamError(f"WS_FRAME_JSON_INVALID: {exc}") from exc
    if not isinstance(message, dict) or message.get("method") != "eth_subscription":
        raise NewHeadsStreamError("WS_UNEXPECTED_FRAME: expected eth_subscription notification")
    params = message.get("params")
    if not isinstance(params, dict) or params.get("subscription") != expected_subscription_id:
        raise NewHeadsStreamError("WS_SUBSCRIPTION_ID_MISMATCH")
    header = params.get("result")
    if not isinstance(header, dict):
        raise NewHeadsStreamError("WS_NEWHEADS_RESULT_NOT_OBJECT")
    try:
        number = int(str(header["number"]), 0)
        timestamp = int(str(header["timestamp"]), 0)
    except (KeyError, TypeError, ValueError) as exc:
        raise NewHeadsStreamError("WS_NEWHEADS_NUMBER_OR_TIMESTAMP_INVALID") from exc
    block_hash = str(header.get("hash", "")).lower()
    parent_hash = str(header.get("parentHash", "")).lower()
    if number <= 0 or timestamp <= 0:
        raise NewHeadsStreamError("WS_NEWHEADS_NUMBER_OR_TIMESTAMP_NONPOSITIVE")
    for label, value in (("hash", block_hash), ("parentHash", parent_hash)):
        if len(value) != 66 or not value.startswith("0x") or any(c not in "0123456789abcdef" for c in value[2:]):
            raise NewHeadsStreamError(f"WS_NEWHEADS_{label.upper()}_INVALID")
    return {"header": header, "number": number, "hash": block_hash, "parent_hash": parent_hash,
            "raw_frame": raw_message}


def _newheads_guard_check(
    gate_path: Path,
    health_path: Path,
    p4_path: Path,
    expected_source_sha: str,
    expected_owner: str,
    expected_helper_sha: str,
    expected_run: str,
    identity_provider=None,
) -> Dict[str, Any]:
    guard = check_gate_and_p4_guards(
        gate_path=gate_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=expected_source_sha, expected_owner=expected_owner,
        expected_helper_sha=expected_helper_sha, expected_run=expected_run,
        identity_provider=identity_provider,
    )
    if not guard["network_allowed"]:
        raise NewHeadsStreamError(f"WS_GUARD_FAIL_CLOSED: {guard['reason']}")
    check_disk_and_resource_guards(strict_node_root85=True)
    return guard


class NitroNewHeadsStream:
    """Single-connection, local-only WS producer with a strict bounded queue."""

    def __init__(
        self,
        *,
        url: str,
        deadline_epoch: float,
        gate_path: Path,
        health_path: Path,
        p4_path: Path,
        expected_source_sha: str,
        expected_owner: str,
        expected_helper_sha: str,
        expected_run: str,
        identity_provider=None,
        queue_maxsize: int = NEWHEADS_DEFAULT_QUEUE_MAXSIZE,
        max_notifications: int = NEWHEADS_DEFAULT_PLANNED_NOTIFICATIONS,
    ) -> None:
        if url != NITRO_NEWHEADS_WS_URL:
            raise ValueError(f"NEWHEADS_URL_MUST_BE_LOCAL_NITRO: expected {NITRO_NEWHEADS_WS_URL}")
        if type(queue_maxsize) is not int or queue_maxsize <= 0:
            raise ValueError("NEWHEADS_QUEUE_MAXSIZE_MUST_BE_POSITIVE")
        if type(max_notifications) is not int or not 1 <= max_notifications <= NEWHEADS_MAX_PLANNED_NOTIFICATIONS:
            raise ValueError(f"NEWHEADS_NOTIFICATION_WINDOW_MUST_BE_IN_[1,{NEWHEADS_MAX_PLANNED_NOTIFICATIONS}]")
        if queue_maxsize < max_notifications:
            raise ValueError("NEWHEADS_QUEUE_MUST_HOLD_COMPLETE_PLANNED_WINDOW")
        self.url = url
        self.deadline_epoch = float(deadline_epoch)
        self.gate_path = Path(gate_path)
        self.health_path = Path(health_path)
        self.p4_path = Path(p4_path)
        self.expected_source_sha = expected_source_sha
        self.expected_owner = expected_owner
        self.expected_helper_sha = expected_helper_sha
        self.expected_run = expected_run
        self.identity_provider = identity_provider
        self.queue_maxsize = queue_maxsize
        self.max_notifications = max_notifications
        self._queue: queue.Queue[Dict[str, Any]] = queue.Queue(maxsize=queue_maxsize)
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional[asyncio.Task] = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._failure: Optional[str] = None
        self._metadata: Dict[str, Any] = {
            "transport": "websocket", "url": url,
            "subscription_method": "eth_subscribe", "subscription_params": ["newHeads"],
            "queue_capacity": queue_maxsize, "queue_max_observed": 0,
            "planned_notifications": max_notifications,
            "notifications_received": 0, "failure": None, "queue_overflow_evidence": None,
            "planned_window_complete": False,
        }

    def _guard(self) -> Dict[str, Any]:
        return _newheads_guard_check(
            self.gate_path, self.health_path, self.p4_path,
            self.expected_source_sha, self.expected_owner,
            self.expected_helper_sha, self.expected_run,
            identity_provider=self.identity_provider,
        )

    def start(self, ready_timeout_s: float = 4.0) -> None:
        if self._thread is not None:
            raise NewHeadsStreamError("WS_STREAM_ALREADY_STARTED")
        self._thread = threading.Thread(target=self._thread_main, name="t010-newheads-local-ws", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=ready_timeout_s):
            self.close()
            raise NewHeadsStreamError("WS_SUBSCRIBE_ACK_TIMEOUT")
        if self._failure:
            raise NewHeadsStreamError(self._failure)

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except BaseException as exc:
            if not isinstance(exc, asyncio.CancelledError):
                self._set_failure(f"WS_STREAM_EXCEPTION: {type(exc).__name__}: {exc}")
        finally:
            self._ready.set()

    def _set_failure(self, reason: str) -> None:
        if self._failure is None:
            self._failure = reason
            self._metadata["failure"] = reason

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.current_task()
        try:
            self._guard()  # exact process/health/P4/root check immediately before WS connect
            import websockets  # optional runtime dependency, loaded only for --head-source nitro-ws

            open_timeout = min(2.0, max(0.1, self.deadline_epoch - time.time()))
            async with websockets.connect(
                self.url, open_timeout=open_timeout, close_timeout=1.0,
                ping_interval=None, max_size=65536, max_queue=1, proxy=None,
            ) as ws:
                self._guard()  # recheck immediately before the subscription request
                subscribe_request = {"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}
                self._metadata["subscription_request"] = subscribe_request
                await ws.send(json.dumps(subscribe_request, separators=(",", ":")))
                remaining = self.deadline_epoch - time.time()
                if remaining <= 0:
                    raise NewHeadsStreamError("WS_DEADLINE_BEFORE_SUBSCRIBE_ACK")
                ack_raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, remaining))
                try:
                    ack = json.loads(ack_raw)
                except (TypeError, json.JSONDecodeError) as exc:
                    raise NewHeadsStreamError(f"WS_SUBSCRIBE_ACK_INVALID_JSON: {exc}") from exc
                if not isinstance(ack, dict) or ack.get("id") != 1 or not isinstance(ack.get("result"), str):
                    raise NewHeadsStreamError("WS_SUBSCRIBE_ACK_INVALID")
                if ack.get("error") is not None:
                    raise NewHeadsStreamError("WS_SUBSCRIBE_ACK_ERROR")
                subscription_id = ack["result"]
                self._metadata["subscription_id"] = subscription_id
                self._metadata["subscription_ack"] = ack
                self._ready.set()

                while not self._stop.is_set():
                    self._guard()  # health/process/P4/root checked before each receive wait
                    remaining = self.deadline_epoch - time.time()
                    if remaining <= 0:
                        raise NewHeadsStreamError("WS_HEAD_STREAM_DEADLINE")
                    try:
                        raw_frame = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    except asyncio.TimeoutError as exc:
                        raise NewHeadsStreamError("WS_HEAD_STREAM_TIMEOUT") from exc
                    arrival_wall = time.time()
                    arrival_monotonic = time.monotonic()
                    self._guard()  # a received head is not consumed if its guard became stale
                    if not isinstance(raw_frame, str):
                        raise NewHeadsStreamError("WS_FRAME_NOT_TEXT")
                    parsed = parse_newheads_notification(raw_frame, subscription_id)
                    envelope = {**parsed, "subscription_id": subscription_id,
                                "arrival_wall": arrival_wall, "arrival_monotonic": arrival_monotonic}
                    try:
                        self._queue.put_nowait(envelope)
                    except queue.Full as exc:
                        self._metadata["queue_overflow_evidence"] = {
                            "block_number": parsed["number"], "block_hash": parsed["hash"],
                            "arrival_wall": arrival_wall, "arrival_monotonic": arrival_monotonic,
                            "queue_capacity": self.queue_maxsize,
                        }
                        raise NewHeadsStreamError("NEWHEADS_QUEUE_OVERFLOW_STOP") from exc
                    self._metadata["notifications_received"] += 1
                    self._metadata["queue_max_observed"] = max(
                        self._metadata["queue_max_observed"], self._queue.qsize())
                    if self._metadata["notifications_received"] >= self.max_notifications:
                        self._metadata["planned_window_complete"] = True
                        return  # first planned N notices only; close without reading later heads
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._set_failure(str(exc) if isinstance(exc, NewHeadsStreamError)
                              else f"WS_DISCONNECTED_OR_ERROR: {type(exc).__name__}: {exc}")
        finally:
            self._ready.set()

    def get(self, deadline_epoch: float) -> Dict[str, Any]:
        while True:
            if self._failure:
                raise NewHeadsStreamError(self._failure)
            remaining = float(deadline_epoch) - time.time()
            if remaining <= 0:
                raise NewHeadsStreamError("OBSERVER_DEADLINE_WAITING_FOR_NEWHEADS")
            try:
                return self._queue.get(timeout=min(remaining, 0.05))
            except queue.Empty:
                if self._thread is not None and not self._thread.is_alive():
                    if self._failure:
                        raise NewHeadsStreamError(self._failure)
                    raise NewHeadsStreamError("WS_STREAM_ENDED_WITHOUT_HEAD")

    def snapshot(self) -> Dict[str, Any]:
        return {**self._metadata, "queue_depth_at_snapshot": self._queue.qsize(),
                "failure": self._failure}

    def raise_if_failed(self) -> None:
        if self._failure:
            raise NewHeadsStreamError(self._failure)

    def close(self) -> None:
        self._stop.set()
        if self._loop is not None and self._task is not None and not self._task.done():
            self._loop.call_soon_threadsafe(self._task.cancel)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def check_disk_and_resource_guards(
    root_path: str = "/",
    data_path: Optional[str] = "/data",
    mac_disk_path: str = "/Volumes/My Passport",
    check_mac_40g: bool = True,
    strict_node_root85: bool = False,
) -> Dict[str, Any]:
    """
    检查系统资源守卫：
    1. root 使用率 > 80% 告警，在 node 或 strict 模式下 > 85% 抛出异常停止 (ROOT85_STOP)
    2. /data 使用率 > 85% 告警/停止 (DATA85_STOP)
    3. Mac 本地外置盘可用空间 < 40GB 告警 (MAC40G_WARN)
    """
    status: Dict[str, Any] = {
        "root_usage_pct": 0.0,
        "data_usage_pct": None,
        "mac_avail_gb": None,
        "alerts": [],
        "stopped": False,
        "stop_reason": None,
    }

    # Root 磁盘检查
    if os.path.exists(root_path):
        vfs = os.statvfs(root_path)
        total = vfs.f_blocks * vfs.f_frsize
        avail = vfs.f_bavail * vfs.f_frsize
        used = total - avail
        pct = (used / total) * 100.0 if total > 0 else 0.0
        status["root_usage_pct"] = round(pct, 2)
        if pct > 85.0:
            status["alerts"].append(f"ROOT85_HIGH: root usage {pct:.2f}% > 85%")
            if strict_node_root85 or sys.platform.startswith("linux"):
                status["stopped"] = True
                status["stop_reason"] = f"ROOT85_STOP: root usage {pct:.2f}% > 85%"
                raise ResourceGuardError(status["stop_reason"])
        elif pct > 80.0:
            status["alerts"].append(f"ROOT80_WARN: root usage {pct:.2f}% > 80%")

    # /data 磁盘检查 (如果存在)
    if data_path and os.path.exists(data_path):
        vfs_d = os.statvfs(data_path)
        total_d = vfs_d.f_blocks * vfs_d.f_frsize
        avail_d = vfs_d.f_bavail * vfs_d.f_frsize
        used_d = total_d - avail_d
        pct_d = (used_d / total_d) * 100.0 if total_d > 0 else 0.0
        status["data_usage_pct"] = round(pct_d, 2)
        if pct_d > 85.0:
            status["stopped"] = True
            status["stop_reason"] = f"DATA85_STOP: /data usage {pct_d:.2f}% > 85%"
            raise ResourceGuardError(status["stop_reason"])

    # Mac 磁盘空间检查
    if check_mac_40g and os.path.exists(mac_disk_path):
        usage = shutil.disk_usage(mac_disk_path)
        avail_gb = usage.free / (1024 ** 3)
        status["mac_avail_gb"] = round(avail_gb, 2)
        if avail_gb < 40.0:
            status["alerts"].append(f"MAC40G_WARN: Mac external disk available {avail_gb:.2f}GB < 40GB")

    return status


def check_gate_and_p4_guards(
    gate_path: Optional[Path] = None,
    health_path: Optional[Path] = None,
    p4_path: Optional[Path] = None,
    expected_source_sha: Optional[str] = None,
    expected_owner: Optional[str] = None,
    expected_helper_sha: Optional[str] = None,
    expected_run: Optional[str] = None,
    identity_provider=None,
    max_health_age_s: float = 1.0,
    targets_config_path: Optional[Path] = None,
    expected_targets_sha: Optional[str] = None,
) -> Dict[str, Any]:
    """
    检查已批准的只读 gate 与严格 Fail-Closed 门禁：
    1. P4_WINDOW 存在立即停止 (P4_WINDOW_STOP)
    2. 无 gate marker 绑定或 marker 缺少必要字段，严格 0 网络请求 (UNBOUND_GATE_ZERO_NETWORK)
    3. health_path 缺失或文件不存在，严格 0 网络请求 (HEALTH_FILE_MISSING_FAIL_CLOSED，禁止 fail-open)
    4. 真实 health 内容验证：healthy == True, fail_closed == False, 0 <= now - timestamp_wall <= max_health_age_s
    5. marker 精确字段验证：sourceSHA, run, gatePID, ticks, boot, argv, owner
    6. targets_config_path 及其 SHA 若指定，每请求重验文件完整性；若与预期或 marker["targetsSHA"] 不符，立即拒绝。
    """
    if not math.isfinite(float(max_health_age_s)) or float(max_health_age_s) <= 0:
        raise ResourceGuardError("HEALTH_MAX_AGE_MUST_BE_FINITE_POSITIVE")
    # 1. P4 停机窗口检查
    if p4_path and p4_path.exists():
        raise ResourceGuardError("P4_WINDOW_STOP: P4 window active, execution halted")

    # 2. Gate Marker 文件检查
    if gate_path is None or not gate_path.exists():
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": "UNBOUND_GATE_ZERO_NETWORK: No valid gate file bound, 0 network requests permitted",
        }

    try:
        with open(gate_path, "r", encoding="utf-8") as f:
            marker = json.load(f)
    except Exception as e:
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": f"UNBOUND_GATE_PARSE_ERROR: {e}",
        }
    if not isinstance(marker, dict):
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_MARKER_ROOT_NOT_OBJECT"}

    # 验证 marker 字段
    required_marker_fields = ["accepted", "sourceSHA", "helperSHA", "run", "gate", "owner"]
    missing_fields = [fld for fld in required_marker_fields if fld not in marker]
    if missing_fields:
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": f"INVALID_GATE_MARKER_MISSING_FIELDS: missing {missing_fields}",
        }

    if marker.get("accepted") is not True:
        return {"gate_bound": False, "network_allowed": False, "reason": "BINDING_NOT_ACCEPTED"}
    if not expected_source_sha or not expected_helper_sha or not expected_owner or not expected_run:
        return {"gate_bound": False, "network_allowed": False, "reason": "EXPECTED_BINDING_FIELDS_REQUIRED"}
    source_sha = str(marker.get("sourceSHA", "")).lower()
    helper_sha = str(marker.get("helperSHA", "")).lower()
    if len(source_sha) != 64 or any(ch not in "0123456789abcdef" for ch in source_sha):
        return {"gate_bound": False, "network_allowed": False, "reason": "INVALID_MARKER_SOURCE_SHA"}
    if len(helper_sha) != 64 or any(ch not in "0123456789abcdef" for ch in helper_sha):
        return {"gate_bound": False, "network_allowed": False, "reason": "INVALID_MARKER_HELPER_SHA"}
    actual_source_sha = compute_sha256(Path(__file__).resolve())
    actual_helper_sha = compute_helper_bundle_sha()
    if source_sha != expected_source_sha.lower() or actual_source_sha != expected_source_sha.lower():
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": "GATE_MARKER_OR_SELF_SOURCE_SHA_MISMATCH",
        }
    if helper_sha != expected_helper_sha.lower() or actual_helper_sha != expected_helper_sha.lower():
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": "GATE_MARKER_HELPER_SHA_MISMATCH",
        }
    if marker.get("run") != expected_run:
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_MARKER_RUN_MISMATCH"}

    # 验证 target config SHA 约束 (若存在 targets_config_path 或 expected_targets_sha)
    if targets_config_path is not None or expected_targets_sha is not None:
        if targets_config_path is None or expected_targets_sha is None:
            return {
                "gate_bound": False,
                "network_allowed": False,
                "reason": "TARGETS_CONFIG_AND_SHA_BOTH_REQUIRED",
            }
        p_cfg = Path(targets_config_path)
        if not p_cfg.exists():
            return {
                "gate_bound": False,
                "network_allowed": False,
                "reason": "TARGETS_CONFIG_FILE_NOT_FOUND",
            }
        actual_cfg_sha = compute_sha256(p_cfg)
        if actual_cfg_sha.lower() != expected_targets_sha.lower():
            return {
                "gate_bound": False,
                "network_allowed": False,
                "reason": "TARGET_CONFIG_OR_SELF_SHA_MISMATCH",
            }
        if "targetsSHA" in marker and str(marker["targetsSHA"]).lower() != expected_targets_sha.lower():
            return {
                "gate_bound": False,
                "network_allowed": False,
                "reason": "GATE_MARKER_TARGETS_SHA_MISMATCH",
            }
    elif "targetsSHA" in marker:
        return {
            "gate_bound": False,
            "network_allowed": False,
            "reason": "GATE_MARKER_HAS_TARGETS_SHA_BUT_OBSERVER_UNSPECIFIED",
        }
    gate = marker.get("gate")
    owner = marker.get("owner")
    required_identity = {"pid", "start_ticks", "boot_id", "argv", "exe", "cwd"}
    if not isinstance(gate, dict) or not isinstance(owner, dict):
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_OR_OWNER_IDENTITY_NOT_OBJECT"}
    for label, identity in (("gate", gate), ("owner", owner)):
        if (not required_identity.issubset(identity) or not isinstance(identity.get("argv"), list)
                or not identity["argv"] or not all(isinstance(arg, str) for arg in identity["argv"])):
            return {"gate_bound": False, "network_allowed": False, "reason": f"{label.upper()}_IDENTITY_FIELDS_MISSING"}
        if type(identity.get("pid")) is not int or identity["pid"] <= 0 or type(identity.get("start_ticks")) is not int or identity["start_ticks"] <= 0:
            return {"gate_bound": False, "network_allowed": False, "reason": f"{label.upper()}_IDENTITY_NUMERIC_INVALID"}
    if str(owner.get("run_dir", "")) == "" or str(owner["run_dir"]) not in " ".join(owner["argv"]):
        return {"gate_bound": False, "network_allowed": False, "reason": "OWNER_RUN_DIR_NOT_BOUND_TO_ARGV"}
    if expected_run not in str(owner["run_dir"]) or expected_run not in " ".join(gate["argv"]):
        return {"gate_bound": False, "network_allowed": False, "reason": "RUN_ID_NOT_BOUND_TO_BOTH_PROCESSES"}
    if expected_owner not in owner["argv"] and expected_owner != owner.get("name"):
        return {"gate_bound": False, "network_allowed": False, "reason": "EXPECTED_OWNER_NOT_BOUND"}
    if not _argv_pair_matches(gate["argv"], "--listen", "127.0.0.1:18600"):
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_LISTENER_NOT_LOOPBACK_18600"}
    if p4_path is not None and not any(
        _argv_pair_matches(gate["argv"], key, str(p4_path)) for key in ("--pause-file", "--p4-path")
    ):
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_P4_PATH_NOT_BOUND"}
    provider = identity_provider or linux_proc_identity
    try:
        _identity_matches(gate, provider(gate["pid"]), "gate")
        _identity_matches(owner, provider(owner["pid"]), "owner")
    except Exception as exc:
        return {"gate_bound": False, "network_allowed": False,
                "reason": f"IDENTITY_PROVIDER_FAILED_CLOSED: {type(exc).__name__}: {exc}"}

    # 3. 严格 Fail-Closed: 必须提供 health_path 且文件必须存在
    if health_path is None or not health_path.exists():
        return {
            "gate_bound": True,
            "network_allowed": False,
            "reason": "HEALTH_FILE_MISSING_FAIL_CLOSED: health file absent, 0 network requests permitted",
        }
    if not _argv_pair_matches(gate["argv"], "--health-file", str(health_path)):
        return {"gate_bound": False, "network_allowed": False, "reason": "GATE_HEALTH_PATH_NOT_BOUND"}

    # 4. 解析与验证真实 Health 状态
    try:
        with open(health_path, "r", encoding="utf-8") as f:
            h = json.load(f)
    except Exception as e:
        raise ResourceGuardError(f"HEALTH_STOP_PARSE_ERROR: {e}")

    if not isinstance(h, dict):
        raise ResourceGuardError("HEALTH_STOP_SCHEMA_MISMATCH: root must be object")
    required_health_fields = {"timestamp_wall", "timestamp_monotonic", "healthy", "fail_closed",
                              "status", "p4_pause_detected", "raw_metrics"}
    if not required_health_fields.issubset(h):
        raise ResourceGuardError(f"HEALTH_STOP_SCHEMA_MISMATCH: missing {sorted(required_health_fields - set(h))}")
    now = time.time()
    ts_wall = h.get("timestamp_wall")

    try:
        ts_wall_f = float(ts_wall)
    except (ValueError, TypeError):
        raise ResourceGuardError(f"HEALTH_STOP_INVALID_TIMESTAMP_WALL: {ts_wall}")

    if not math.isfinite(ts_wall_f):
        raise ResourceGuardError("HEALTH_STOP_INVALID_TIMESTAMP_WALL_NONFINITE")
    lag = now - ts_wall_f
    try:
        ts_mono = float(h["timestamp_monotonic"])
        now_mono = time.monotonic()
        disk_ratio = float(h["raw_metrics"]["disk_usage_ratio"])
        node_age = float(h["raw_metrics"]["node_arrival_age_s"])
    except (TypeError, ValueError, KeyError) as exc:
        raise ResourceGuardError(f"HEALTH_STOP_METRICS_SCHEMA_INVALID: {exc}") from exc
    if not all(math.isfinite(v) for v in (ts_mono, disk_ratio, node_age)):
        raise ResourceGuardError("HEALTH_STOP_METRICS_NONFINITE")
    if ts_mono < 0.0 or disk_ratio < 0.0:
        raise ResourceGuardError("HEALTH_STOP_METRICS_NEGATIVE")
    if ts_mono > now_mono or now_mono - ts_mono > max_health_age_s:
        raise ResourceGuardError("HEALTH_STOP_MONOTONIC_STALE_OR_FUTURE")
    healthy = h.get("healthy") is True and h.get("status") == "HEALTHY_NODE_ONLY"
    fail_closed = h.get("fail_closed") is not False or h.get("p4_pause_detected") is not False

    if not healthy:
        raise ResourceGuardError(f"HEALTH_STOP_UNHEALTHY: healthy={healthy}, status={h.get('status')}")
    if fail_closed:
        raise ResourceGuardError(f"HEALTH_STOP_FAIL_CLOSED: fail_closed={fail_closed}, reason={h.get('verdict_reason')}")
    if lag > max_health_age_s or lag < 0.0:
        raise ResourceGuardError(f"HEALTH_STOP_STALE_LAG: lag={lag:.3f}s not in [0.0, {max_health_age_s}s]")
    if disk_ratio > 0.85:
        raise ResourceGuardError(f"HEALTH_STOP_ROOT85: disk_usage_ratio={disk_ratio:.4f}>0.8500")
    if node_age < 0.0 or node_age > max_health_age_s:
        raise ResourceGuardError(f"HEALTH_STOP_NODE_ARRIVAL_AGE: {node_age:.4f}s outside [0,{max_health_age_s}]")

    return {
        "gate_bound": True,
        "network_allowed": True,
        "reason": "GATE_AND_HEALTH_VALID",
        "marker": marker,
        "health": h,
    }


def _argv_pair_matches(argv: List[str], key: str, value: str) -> bool:
    return any(argv[i] == key and i + 1 < len(argv) and argv[i + 1] == value for i in range(len(argv)))


# ---------------------------------------------------------------------------
# Safe Read-Only JSON-RPC Client
# ---------------------------------------------------------------------------

class _NoRedirectHTTPHandler(urllib.request.HTTPRedirectHandler):
    """Keep the existing fail-closed redirect behavior for loopback HTTP."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def _build_loopback_http_opener() -> urllib.request.OpenerDirector:
    """Build only the explicit no-proxy HTTP handler chain used by the RPC allowlist."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        _NoRedirectHTTPHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


def _thread_loopback_http_opener() -> Tuple[urllib.request.OpenerDirector, bool]:
    """Reuse an immutable HTTP-only handler chain within one worker thread."""
    opener = getattr(_RPC_HTTP_OPENER_LOCAL, "opener", None)
    if opener is not None:
        return opener, False
    opener = _build_loopback_http_opener()
    _RPC_HTTP_OPENER_LOCAL.opener = opener
    return opener, True

def make_safe_rpc_call(
    rpc_url: str,
    method: str,
    params: list,
    timeout_s: float = 2.0,
    gate_path: Optional[Path] = None,
    health_path: Optional[Path] = None,
    p4_path: Optional[Path] = None,
    expected_source_sha: Optional[str] = None,
    expected_owner: Optional[str] = None,
    allow_loopback_test_port: bool = False,
    expected_helper_sha: Optional[str] = None,
    expected_run: Optional[str] = None,
    identity_provider=None,
    own_stop_path: Optional[Path] = None,
    request_deadline_epoch: Optional[float] = None,
    additional_stop_check=None,
    targets_config_path: Optional[Path] = None,
    expected_targets_sha: Optional[str] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """
    执行安全只读 JSON-RPC 调用：
    1. 每个请求前重验守卫：P4, health, owner, root（未通过立即抛出异常，绝不发出网络包，严格 0 请求）；
    2. 目标白名单：必须为 127.0.0.1 或 localhost，生产仅 18600/8548，严禁 8547，严禁公网；
    3. 方法白名单：仅限只读方法；
    4. 记录并返回原始请求与响应。
    """
    call_started_monotonic = time.monotonic()
    phase_ms: Dict[str, float] = {}
    parsed = urllib.parse.urlparse(rpc_url)
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise PermissionError("RPC_URL_SCHEME_OR_AUTH_REFUSED")
    host = parsed.hostname or ""
    port = parsed.port

    if host != "127.0.0.1":
        raise PermissionError(f"EXTERNAL_NETWORK_PROHIBITED: only 127.0.0.1 allowed, got host={host}")

    if port == 8547:
        raise PermissionError("BARE_PORT_8547_REFUSED: strictly forbidden to access 8547")

    if not allow_loopback_test_port:
        if port != 18600:
            raise PermissionError(f"PORT_NOT_IN_ALLOWLIST: HTTP JSON-RPC only on 127.0.0.1:18600, got port={port}")

    if method not in ALLOWED_RPC_METHODS:
        raise PermissionError(f"RPC_METHOD_DENIED: {method} not in read-only allowlist")
    if not math.isfinite(float(timeout_s)) or not 0.0 < float(timeout_s) <= 2.0:
        raise ValueError("RPC_TIMEOUT_MUST_BE_FINITE_IN_(0,2]")
    t_preflight_start = time.monotonic()
    if additional_stop_check is not None:
        additional_stop_check()
    if own_stop_path is not None and Path(own_stop_path).exists():
        raise ResourceGuardError("OWN_STOP_FILE_PRESENT")
    if request_deadline_epoch is not None:
        remaining_s = float(request_deadline_epoch) - time.time()
        if not math.isfinite(remaining_s) or remaining_s <= 0:
            raise ResourceGuardError("HARD_DEADLINE_REACHED_BEFORE_REQUEST")

    # 1. 守卫重验：P4, gate marker, health, targets SHA；并单独记录守卫成本。
    guard_started_monotonic = time.monotonic()
    guard_res = check_gate_and_p4_guards(
        gate_path=gate_path,
        health_path=health_path,
        p4_path=p4_path,
        expected_source_sha=expected_source_sha,
        expected_owner=expected_owner,
        expected_helper_sha=expected_helper_sha,
        expected_run=expected_run,
        identity_provider=identity_provider,
        targets_config_path=targets_config_path,
        expected_targets_sha=expected_targets_sha,
    )
    if not guard_res["network_allowed"]:
        raise ResourceGuardError(f"NETWORK_BLOCKED_BY_GUARD: {guard_res['reason']}")

    # 2. 磁盘守卫重验
    resource_status = check_disk_and_resource_guards(strict_node_root85=True)
    guard_completed_monotonic = time.monotonic()
    guard_duration_ms = round((guard_completed_monotonic - guard_started_monotonic) * 1000.0, 3)
    if additional_stop_check is not None:
        additional_stop_check()
    if own_stop_path is not None and Path(own_stop_path).exists():
        raise ResourceGuardError("OWN_STOP_FILE_PRESENT_AFTER_GUARD")
    if request_deadline_epoch is not None and float(request_deadline_epoch) <= time.time():
        raise ResourceGuardError("HARD_DEADLINE_REACHED_AFTER_GUARD")
    request_timeout_s = float(timeout_s)
    if request_deadline_epoch is not None:
        remaining_s = float(request_deadline_epoch) - time.time()
        if not math.isfinite(remaining_s) or remaining_s <= 0:
            raise ResourceGuardError("HARD_DEADLINE_REACHED_BEFORE_REQUEST")
        request_timeout_s = min(request_timeout_s, remaining_s)

    phase_ms["guard_and_disk_ms"] = guard_duration_ms
    phase_ms["post_guard_checks_ms"] = round((time.monotonic() - guard_completed_monotonic) * 1000.0, 3)

    with _RPC_REQUEST_ID_LOCK:
        request_id = next(_RPC_REQUEST_ID_COUNTER)

    request_build_started = time.monotonic()
    req_payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": params,
    }
    req_data = json.dumps(req_payload).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=req_data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    phase_ms["request_build_ms"] = round((time.monotonic() - request_build_started) * 1000.0, 3)
    opener_lookup_started = time.monotonic()
    opener, opener_created = _thread_loopback_http_opener()
    phase_ms["opener_lookup_ms"] = round((time.monotonic() - opener_lookup_started) * 1000.0, 3)
    phase_ms["opener_created"] = opener_created
    attempt = {
        "request": req_payload,
        "attempt_id": request_id,
        "transport_outcome": "REQUEST_PENDING",
        "response_received": False,
        "response_http_status": None,
        "response_raw_b64": None,
        "response_raw_bytes": 0,
        "response_truncated": False,
        "response": None,
        "response_text": None,
        "duration_ms": None,
        "guard_duration_ms": guard_duration_ms,
        "preflight_duration_ms": round((guard_started_monotonic - t_preflight_start) * 1000.0, 3),
        "phase_ms": phase_ms,
        "request_started_wall": None,
        "request_completed_wall": None,
        "response_completed_wall": None,
        "guard_evidence": {
            "gate_reason": guard_res["reason"],
            "health_timestamp_wall": guard_res["health"]["timestamp_wall"],
            "health_age_s_at_request": time.time() - float(guard_res["health"]["timestamp_wall"]),
            "resource": resource_status,
        },
    }

    def retain_error(exc: Exception, outcome: str) -> None:
        attempt["transport_outcome"] = outcome
        attempt["error"] = {"type": type(exc).__name__, "message": str(exc)}
        attempt["phase_ms"]["full_call_ms"] = round(
            (time.monotonic() - call_started_monotonic) * 1000.0, 3)
        try:
            setattr(exc, "rpc_attempt", attempt)
        except Exception:
            # Built-in networking/JSON errors used here accept attributes. Keep a
            # typed fallback only if an alternate runtime error does not.
            wrapped = RuntimeError(f"{type(exc).__name__}: {exc}")
            setattr(wrapped, "rpc_attempt", attempt)
            raise wrapped from exc

    def read_response_body(resp) -> bytes:
        body_read_started = time.monotonic()
        chunks = []
        captured = 0
        while captured <= 2_000_000:
            chunk = resp.read(min(65_536, 2_000_001 - captured))
            if not chunk:
                break
            chunks.append(chunk)
            captured += len(chunk)
            attempt["response_received"] = True
            attempt["response_raw_bytes"] = captured
            attempt["response_raw_b64"] = base64.b64encode(b"".join(chunks)).decode("ascii")
            attempt["response_truncated"] = captured > 2_000_000
        raw = b"".join(chunks)
        try:
            attempt["response_text"] = raw.decode("utf-8")
        except UnicodeDecodeError:
            attempt["response_text"] = None
        finally:
            attempt["phase_ms"]["response_body_capture_ms"] = round(
                (time.monotonic() - body_read_started) * 1000.0, 3)
        return raw

    t_start = time.time()
    t_start_monotonic = time.monotonic()
    attempt["request_started_wall"] = t_start
    attempt["transport_outcome"] = "REQUEST_SENT_AWAITING_RESPONSE"
    try:
        with opener.open(req, timeout=request_timeout_s) as resp:
            attempt["response_http_status"] = getattr(resp, "status", None)
            attempt["response_received"] = True  # headers arrived, even if URL/body validation later fails
            if resp.geturl() != rpc_url:
                raise RuntimeError("RPC_REDIRECT_REFUSED")
            res_bytes = read_response_body(resp)
            attempt["response_completed_wall"] = time.time()
    except urllib.error.HTTPError as exc:
        attempt["response_received"] = True
        attempt["response_http_status"] = exc.code
        try:
            response_bytes = read_response_body(exc)
            if attempt["response_text"] is not None:
                try:
                    attempt["response"] = json.loads(attempt["response_text"])
                except json.JSONDecodeError:
                    pass
        except Exception as read_exc:
            attempt["response_read_error"] = {"type": type(read_exc).__name__, "message": str(read_exc)}
        attempt["response_completed_wall"] = time.time()
        attempt["request_completed_wall"] = attempt["response_completed_wall"]
        attempt["duration_ms"] = round((time.monotonic() - t_start_monotonic) * 1000.0, 3)
        attempt["phase_ms"]["transport_ms"] = attempt["duration_ms"]
        retain_error(exc, "HTTP_ERROR_RESPONSE_CAPTURED")
        raise
    except Exception as exc:
        attempt["request_completed_wall"] = time.time()
        attempt["duration_ms"] = round((time.monotonic() - t_start_monotonic) * 1000.0, 3)
        attempt["phase_ms"]["transport_ms"] = attempt["duration_ms"]
        outcome = "RESPONSE_PARTIAL_OR_READ_FAILURE" if attempt["response_received"] else "NO_RESPONSE_OR_TRANSPORT_FAILURE"
        retain_error(exc, outcome)
        raise

    t_end = time.time()
    attempt["request_completed_wall"] = t_end
    attempt["duration_ms"] = round((time.monotonic() - t_start_monotonic) * 1000.0, 3)
    attempt["phase_ms"]["transport_ms"] = attempt["duration_ms"]
    if attempt["response_truncated"]:
        exc = RuntimeError("RPC_RESPONSE_TOO_LARGE")
        retain_error(exc, "RESPONSE_CAPTURED_TRUNCATED")
        raise exc
    validation_started_monotonic = time.monotonic()
    try:
        res_json = json.loads(attempt["response_text"] or "")
        attempt["response"] = res_json
        if not isinstance(res_json, dict) or res_json.get("jsonrpc") != "2.0" or res_json.get("id") != req_payload["id"]:
            raise RuntimeError("RPC_RESPONSE_ENVELOPE_MISMATCH")
        if request_deadline_epoch is not None and time.time() > float(request_deadline_epoch):
            raise ResourceGuardError("HARD_DEADLINE_REACHED_AFTER_RPC_RESPONSE")
        if "result" not in res_json or "error" in res_json:
            raise RuntimeError(f"RPC_RESPONSE_MISSING_RESULT_OR_ERROR: {res_json.get('error')}")
        if "error" in res_json:
            raise RuntimeError(f"RPC_RESPONSE_ERROR: {res_json['error']}")
    except Exception as exc:
        attempt["phase_ms"]["response_validation_ms"] = round(
            (time.monotonic() - validation_started_monotonic) * 1000.0, 3)
        retain_error(exc, "RESPONSE_CAPTURED_VALIDATION_FAILED")
        raise

    attempt["phase_ms"]["response_validation_ms"] = round(
        (time.monotonic() - validation_started_monotonic) * 1000.0, 3)
    attempt["transport_outcome"] = "RESPONSE_VALIDATED_SUCCESS"
    attempt["phase_ms"]["full_call_ms"] = round(
        (time.monotonic() - call_started_monotonic) * 1000.0, 3)
    return res_json.get("result"), attempt


# ---------------------------------------------------------------------------
# Same-Hash and Canonical RPC Validator & Sampler
# ---------------------------------------------------------------------------

def parse_and_validate_samehash_block(
    data: Dict[str, Any],
    target_routes: Optional[List[TargetRouteSpec]] = None,
) -> Tuple[BlockState, Dict[str, Any]]:
    """
    解析并验证同 hash 状态采样包：
    必须包含：
    - chainId == 0x1237 (4663)
    - head block: hash, number, parentHash
    - 3 pools 独立采样：slot0, liquidity, fee, tickSpacing, token0, token1
      每个请求必须带 tag: {"blockHash": head_hash, "requireCanonical": True}
    - samehash_post_header: 验证 post_hash == head_hash 且 post_number == head_number
    - 拒绝 latest 或状态缺失，拒绝以两池端点代三池
    - 计算 consumer_lag = evaluation_start - head_received，>= 0 且 <= 2s
    """
    meta_info: Dict[str, Any] = {
        "errors": [],
        "pool_coverage": [],
        "is_same_hash": False,
        "head_hash": None,
        "post_hash": None,
    }

    # 1. 检查 chainId
    chain_id_raw = data.get("chain_id", data.get("chainId"))
    if chain_id_raw is None and "requests" in data and len(data["requests"]) > 0:
        r0 = data["requests"][0]
        chain_id_raw = r0.get("response", {}).get("result")

    if chain_id_raw is not None:
        if str(chain_id_raw).lower() != CHAIN_ID_HEX_EXPECTED and int(str(chain_id_raw), 0) != CHAIN_ID_EXPECTED:
            meta_info["errors"].append(f"CHAIN_ID_MISMATCH: expected {CHAIN_ID_HEX_EXPECTED}, got {chain_id_raw}")

    # 2. 检查 head block
    head = data.get("head", {})
    if not head and "requests" in data and len(data["requests"]) > 1:
        head = data["requests"][1].get("response", {}).get("result", {})

    head_hash = str(head.get("hash", "")).lower()
    head_num = head.get("number")
    parent_hash = str(head.get("parentHash", "")).lower()
    ts = int(str(head.get("timestamp", "0")), 0)

    if not head_hash or len(head_hash) != 66:
        meta_info["errors"].append(f"INVALID_HEAD_HASH: {head_hash}")
    meta_info["head_hash"] = head_hash

    # 3. 检查 post header (同 hash 验证)
    post = data.get("samehash_post_header", {})
    if not post and "requests" in data and len(data["requests"]) >= 24:
        post = data["requests"][-1].get("response", {}).get("result", {})

    post_hash = str(post.get("hash", "")).lower()
    post_num = post.get("number")
    meta_info["post_hash"] = post_hash

    if post_hash != head_hash:
        meta_info["errors"].append(f"POST_HEADER_HASH_MISMATCH: {post_hash} != {head_hash}")
    if post_num != head_num:
        meta_info["errors"].append(f"POST_HEADER_NUMBER_MISMATCH: {post_num} != {head_num}")

    meta_info["is_same_hash"] = (head_hash == post_hash and head_hash != "")

    # 4. 解析池状态
    pools_dict: Dict[str, PoolState] = {}
    pool_spec_map: Dict[str, TargetPoolSpec] = {}
    if target_routes:
        for r in target_routes:
            for ps in r.pools:
                pool_spec_map[ps.address.lower()] = ps
        target_pool_addrs = list(pool_spec_map.keys())
    else:
        target_pool_addrs = list(RAMSES_TOP1_POOLS.keys())

    if "pools" in data and isinstance(data["pools"], list) and len(data["pools"]) == 3 and isinstance(data["pools"][0], dict) and "address" in data["pools"][0]:
        for p_info in data["pools"]:
            addr = str(p_info["address"]).lower()
            raw_getters = PoolRawGetters(
                pool_address=addr,
                slot0_raw="MOCK_SLOT0_RAW",
                liquidity_raw=hex(p_info["liquidity"]),
                fee_raw=hex(p_info["fee"]),
                tick_spacing_raw=hex(p_info["tick_spacing"]),
                token0_raw="0x" + "0" * 24 + p_info["token0"].lower().replace("0x", ""),
                token1_raw="0x" + "0" * 24 + p_info["token1"].lower().replace("0x", ""),
            )
            p_state = PoolState(
                pool_address=addr,
                token0=p_info["token0"].lower(),
                token1=p_info["token1"].lower(),
                fee=p_info["fee"],
                tick_spacing=p_info["tick_spacing"],
                sqrt_price_x96=p_info["sqrt_price_x96"],
                tick=p_info["tick"],
                observation_index=0,
                observation_cardinality=1,
                observation_cardinality_next=1,
                fee_protocol=p_info.get("fee_protocol", 50000),
                liquidity=p_info["liquidity"],
                unlocked=True,
                block_hash=head_hash,
                raw_getters=raw_getters,
            )
            pools_dict[addr] = p_state
    elif "requests" in data:
        requests = data["requests"]
        pool_calls_map: Dict[str, Dict[str, str]] = {addr.lower(): {} for addr in target_pool_addrs}
        for item in requests:
            req = item.get("request", {})
            res = item.get("response", {})
            method = req.get("method")
            params = req.get("params", [])
            raw_result = res.get("result", "")
            if method == "eth_call" and len(params) >= 2:
                call_obj = params[0]
                tag = params[1]
                target_to = str(call_obj.get("to", "")).lower()
                data_hex = str(call_obj.get("data", "")).lower()
                if not isinstance(tag, dict) or str(tag.get("blockHash", "")).lower() != head_hash:
                    meta_info["errors"].append(f"TAG_HASH_MISMATCH_ON_CALL: {target_to} {data_hex}")
                if tag.get("requireCanonical") is not True:
                    meta_info["errors"].append(f"REQUIRE_CANONICAL_NOT_TRUE: {target_to} {data_hex}")

                for g_name, sel in GETTER_SELECTORS.items():
                    if data_hex == sel and target_to in pool_calls_map:
                        pool_calls_map[target_to][g_name] = raw_result

        for addr, getters in pool_calls_map.items():
            if len(getters) < 6:
                meta_info["errors"].append(f"INCOMPLETE_GETTERS_FOR_POOL_{addr}: got {len(getters)}/6")
                continue
            try:
                ps_spec = pool_spec_map.get(addr)
                if ps_spec and ps_spec.abi_type == "standard_v3":
                    sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_standard_v3_slot0(getters["slot0"])
                else:
                    sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_ramses_slot0(getters["slot0"])
                liq = decode_uint(getters["liquidity"], 128)
                fee = decode_uint(getters["fee"], 24)
                ts = decode_signed_int24(getters["tickSpacing"])
                t0 = decode_address_word(getters["token0"])
                t1 = decode_address_word(getters["token1"])

                raw_obj = PoolRawGetters(
                    pool_address=addr,
                    slot0_raw=getters["slot0"],
                    liquidity_raw=getters["liquidity"],
                    fee_raw=getters["fee"],
                    tick_spacing_raw=getters["tickSpacing"],
                    token0_raw=getters["token0"],
                    token1_raw=getters["token1"],
                )
                pools_dict[addr] = PoolState(
                    pool_address=addr,
                    token0=t0,
                    token1=t1,
                    fee=fee,
                    tick_spacing=ts,
                    sqrt_price_x96=sqrt_p,
                    tick=tick,
                    observation_index=o_idx,
                    observation_cardinality=o_card,
                    observation_cardinality_next=o_card_next,
                    fee_protocol=f_proto,
                    liquidity=liq,
                    unlocked=unl,
                    block_hash=head_hash,
                    raw_getters=raw_obj,
                )
            except Exception as e:
                meta_info["errors"].append(f"DECODE_ERROR_FOR_{addr}: {e}")

    meta_info["pool_coverage"] = list(pools_dict.keys())
    expected_pool_count = len(target_pool_addrs)
    if len(pools_dict) < expected_pool_count:
        meta_info["errors"].append(f"TRI_POOL_INCOMPLETE: expected {expected_pool_count} pools, decoded {len(pools_dict)}")

    # 5. 时间戳与因果消费滞后
    head_received = data.get("head_received_epoch", data.get("arrived_epoch", time.time()))
    finish_time = data.get("finished_epoch", time.time())
    eval_start = data.get("evaluation_start_epoch", finish_time)

    # 严格因果：consumer = evaluation_start - head_received，>= 0 且 <= 2s
    consumer_lag_s = max(0.0, eval_start - head_received)
    consumer_lag_ms = consumer_lag_s * 1000.0

    block_num_int = int(str(head_num), 0) if head_num is not None else 0

    block_state = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_num_int,
        block_hash=head_hash,
        parent_hash=parent_hash,
        timestamp=ts,
        pools=pools_dict,
        sample_finished_time_wall=finish_time,
        sample_arrived_time_wall=head_received,
        consumer_lag_ms=consumer_lag_ms,
        head_received_time_wall=head_received,
        evaluation_start_time_wall=eval_start,
        consumer_lag_s=consumer_lag_s,
    )

    return block_state, meta_info


def sample_three_pools_samehash(
    rpc_url: str,
    gate_path: Optional[Path] = None,
    health_path: Optional[Path] = None,
    p4_path: Optional[Path] = None,
    expected_source_sha: Optional[str] = None,
    expected_owner: Optional[str] = None,
    allow_loopback_test_port: bool = False,
    expected_helper_sha: Optional[str] = None,
    expected_run: Optional[str] = None,
    identity_provider=None,
    own_stop_path: Optional[Path] = None,
    test_sizes: Optional[List[int]] = None,
    observed_head: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None,
    request_deadline_epoch: Optional[float] = None,
    additional_stop_check=None,
    target_routes: Optional[List[TargetRouteSpec]] = None,
    targets_config_path: Optional[Path] = None,
    expected_targets_sha: Optional[str] = None,
) -> Tuple[BlockState, BlockQuoteResult, Dict[str, Any]]:
    """
    真实采样当前最新区块的三池同 hash 状态：
    1. 获取 head block (latest): 记录 head_received 时刻；
    2. 验证 chainId == 4663；
    3. 获取 3 个 pool 的 6 个 getters (slot0, liquidity, fee, tickSpacing, token0, token1)；
       每个 call 携带 tag: {"blockHash": head_hash, "requireCanonical": True}；
    4. 获取 post header 验证 post_hash == head_hash；
    5. 记录 sample_finished 时刻与 evaluation_start 时刻；
    6. 计算 consumer_lag = evaluation_start - head_received，>= 0 且 <= 2.0s；
    7. 组装 BlockState，执行 10 档金额双向单区间 bounded math 报价；
    8. 完整保存 raw 请求与响应。
    """
    if test_sizes is None:
        test_sizes = [
            10,
            100,
            1_000,
            10_000,
            100_000,
            1_000_000,
            10_000_000,
            100_000_000,
            1_000_000_000,
            10_000_000_000,
        ]

    raw_calls = []
    raw_calls_lock = threading.Lock()

    def safe_rpc_with_attempt_capture(*args, **kwargs):
        try:
            return make_safe_rpc_call(*args, **kwargs)
        except Exception as exc:
            attempt = getattr(exc, "rpc_attempt", None)
            if isinstance(attempt, dict):
                attempt_id = attempt.get("attempt_id")
                with raw_calls_lock:
                    if not any(call.get("attempt_id") == attempt_id for call in raw_calls):
                        raw_calls.append(attempt)
            try:
                setattr(exc, "sample_rpc_calls", raw_calls)
            except Exception:
                pass
            raise

    # 1. 获取 Head Block
    if observed_head is None:
        head_block, rec_head = safe_rpc_with_attempt_capture(
        rpc_url, "eth_getBlockByNumber", ["latest", False],
        gate_path=gate_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=expected_source_sha, expected_owner=expected_owner,
        allow_loopback_test_port=allow_loopback_test_port,
        expected_helper_sha=expected_helper_sha, expected_run=expected_run,
        identity_provider=identity_provider,
        own_stop_path=own_stop_path,
        request_deadline_epoch=request_deadline_epoch,
        additional_stop_check=additional_stop_check,
        )
    else:
        head_block, rec_head = observed_head
    is_ws_head = rec_head.get("head_source") == "WS_NEW_HEADS"
    if is_ws_head:
        # Keep fetch timing distinct from the registered evaluation_start clock.
        # This evidence remains attached to rejected-head output if the lag guard fires.
        rec_head["samehash_rpc_calls"] = raw_calls
        rec_head["state_fetch_started_wall"] = time.time()
        rec_head["state_fetch_started_monotonic"] = time.monotonic()
    if not is_ws_head:
        raw_calls.append(rec_head)
    # WS arrival uses the producer's recv-completion clocks; HTTP retains its explicit response-completion evidence.
    head_received_epoch = float(rec_head["arrival_wall"] if is_ws_head else rec_head["response_completed_wall"])
    head_received_monotonic = float(rec_head["arrival_monotonic"]) if is_ws_head else None

    if not isinstance(head_block, dict):
        raise RuntimeError("HEAD_BLOCK_RESULT_NOT_OBJECT")
    head_hash = str(head_block.get("hash", "")).lower()
    head_number_hex = head_block.get("number", "0x0")
    head_number = int(str(head_number_hex), 0)
    parent_hash = str(head_block.get("parentHash", "")).lower()
    head_timestamp = int(str(head_block.get("timestamp", "0")), 0)
    if len(head_hash) != 66 or not head_hash.startswith("0x") or any(c not in "0123456789abcdef" for c in head_hash[2:]):
        raise RuntimeError("HEAD_HASH_INVALID")
    if len(parent_hash) != 66 or not parent_hash.startswith("0x") or any(c not in "0123456789abcdef" for c in parent_hash[2:]):
        raise RuntimeError("HEAD_PARENT_HASH_INVALID")
    if head_number <= 0 or head_timestamp <= 0:
        raise RuntimeError("HEAD_NUMBER_OR_TIMESTAMP_INVALID")

    # 2. 验证 Chain ID
    chain_id_hex, rec_cid = safe_rpc_with_attempt_capture(
        rpc_url, "eth_chainId", [],
        gate_path=gate_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=expected_source_sha, expected_owner=expected_owner,
        allow_loopback_test_port=allow_loopback_test_port,
        expected_helper_sha=expected_helper_sha, expected_run=expected_run,
        identity_provider=identity_provider,
        own_stop_path=own_stop_path,
        request_deadline_epoch=request_deadline_epoch,
        additional_stop_check=additional_stop_check,
    )
    raw_calls.append(rec_cid)
    chain_id = int(str(chain_id_hex), 0)
    if chain_id != CHAIN_ID_EXPECTED:
        raise ValueError(f"CHAIN_ID_MISMATCH: expected {CHAIN_ID_EXPECTED}, got {chain_id}")

    # 3. 采样池的 6 个 getters
    if target_routes:
        pool_spec_map: Dict[str, TargetPoolSpec] = {}
        for r in target_routes:
            for ps in r.pools:
                pool_spec_map[ps.address.lower()] = ps
        target_pool_addrs = list(pool_spec_map.keys())
    else:
        pool_spec_map = None
        target_pool_addrs = list(RAMSES_TOP1_POOLS.keys())
    pool_raw_map: Dict[str, Dict[str, str]] = {addr: {} for addr in target_pool_addrs}

    getter_abort = threading.Event()
    getter_errors_lock = threading.Lock()
    if is_ws_head:
        rec_head["parallel_getter_errors"] = []

    def getter_stop_check():
        if getter_abort.is_set():
            raise ResourceGuardError("PARALLEL_GETTER_ABORT_AFTER_PEER_FAILURE")
        if additional_stop_check is not None:
            additional_stop_check()

    def fetch_one_pool(p_addr: str) -> None:
        try:
            previous_return_monotonic = None
            for g_name in ["slot0", "liquidity", "fee", "tickSpacing", "token0", "token1"]:
                if getter_abort.is_set():
                    raise ResourceGuardError("PARALLEL_GETTER_ABORT_AFTER_PEER_FAILURE")
                loop_start_monotonic = time.monotonic()
                sel = GETTER_SELECTORS[g_name]
                call_obj = {"to": p_addr, "data": sel}
                tag_obj = {"blockHash": head_hash, "requireCanonical": True}
                raw_hex, rec = safe_rpc_with_attempt_capture(
                    rpc_url, "eth_call", [call_obj, tag_obj],
                    gate_path=gate_path, health_path=health_path, p4_path=p4_path,
                    expected_source_sha=expected_source_sha, expected_owner=expected_owner,
                    allow_loopback_test_port=allow_loopback_test_port,
                    expected_helper_sha=expected_helper_sha, expected_run=expected_run,
                    identity_provider=identity_provider,
                    own_stop_path=own_stop_path,
                    request_deadline_epoch=request_deadline_epoch,
                    additional_stop_check=getter_stop_check,
                )
                rec["worker_intercall_gap_ms"] = round(
                    (loop_start_monotonic - previous_return_monotonic) * 1000.0, 3
                ) if previous_return_monotonic is not None else None
                pool_raw_map[p_addr][g_name] = raw_hex
                append_lock_started = time.monotonic()
                with raw_calls_lock:
                    raw_calls.append(rec)
                rec["evidence_append_lock_ms"] = round(
                    (time.monotonic() - append_lock_started) * 1000.0, 3)
                previous_return_monotonic = time.monotonic()
        except BaseException as exc:
            getter_abort.set()
            if is_ws_head:
                with raw_calls_lock:
                    completed_records = list(raw_calls)
                with getter_errors_lock:
                    rec_head["parallel_getter_errors"].append({
                        "pool_address": p_addr,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "recorded_wall": time.time(),
                        "successful_response_count": sum(
                            1 for call in completed_records
                            if str(next(iter(call.get("request", {}).get("params", [])), {}).get("to", "")).lower()
                            == p_addr.lower()
                            and call.get("transport_outcome") == "RESPONSE_VALIDATED_SUCCESS"
                        ),
                        "response_received_count": sum(
                            1 for call in completed_records
                            if str(next(iter(call.get("request", {}).get("params", [])), {}).get("to", "")).lower()
                            == p_addr.lower()
                            and call.get("response_received") is True
                        ),
                    })
            raise

    # At most one worker per pool: each state getter keeps its own complete
    # process/health/P4/root guard and same-hash RPC record.
    thread_pool_started = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(SAMEHASH_GETTER_MAX_WORKERS, len(target_pool_addrs))
    ) as pool:
        thread_pool_entered = time.monotonic()
        futures = [pool.submit(fetch_one_pool, p_addr) for p_addr in target_pool_addrs]
        rec_head["thread_pool_setup_ms"] = round((thread_pool_entered - thread_pool_started) * 1000.0, 3)
        futures_submitted = time.monotonic()
        try:
            for future in futures:
                future.result()
        except BaseException:
            getter_abort.set()
            for future in futures:
                future.cancel()
            raise
        finally:
            rec_head["thread_pool_wait_ms"] = round((time.monotonic() - futures_submitted) * 1000.0, 3)

    # 4. 获取 post header 验证同 hash
    post_block, rec_post = safe_rpc_with_attempt_capture(
        rpc_url, "eth_getBlockByHash", [head_hash, False],
        gate_path=gate_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=expected_source_sha, expected_owner=expected_owner,
        allow_loopback_test_port=allow_loopback_test_port,
        expected_helper_sha=expected_helper_sha, expected_run=expected_run,
        identity_provider=identity_provider,
        own_stop_path=own_stop_path,
        request_deadline_epoch=request_deadline_epoch,
        additional_stop_check=additional_stop_check,
    )
    raw_calls.append(rec_post)

    post_hash = str(post_block.get("hash", "")).lower()
    post_number = int(str(post_block.get("number", "0")), 0)

    if post_hash != head_hash:
        raise RuntimeError(f"CROSS_HASH_SPLIT: post_hash {post_hash} != head_hash {head_hash}")
    if post_number != head_number:
        raise RuntimeError(f"CROSS_HASH_SPLIT: post_number {post_number} != head_number {head_number}")

    if is_ws_head:
        rec_head["state_fetch_completed_wall"] = time.time()
        rec_head["state_fetch_completed_monotonic"] = time.monotonic()
        rec_head["state_fetch_rpc_count"] = len(raw_calls)
        rec_head["state_fetch_eth_call_count"] = sum(
            1 for call in raw_calls if call.get("request", {}).get("method") == "eth_call")
        rec_head["state_fetch_eth_call_duration_ms"] = sum(
            float(call.get("duration_ms", 0.0)) for call in raw_calls
            if call.get("request", {}).get("method") == "eth_call")
        rec_head["state_fetch_rpc_duration_ms"] = sum(float(call.get("duration_ms", 0.0)) for call in raw_calls)
        rec_head["state_fetch_guard_duration_ms"] = sum(float(call.get("guard_duration_ms", 0.0)) for call in raw_calls)
        rec_head["state_fetch_preflight_duration_ms"] = sum(
            float(call.get("preflight_duration_ms", 0.0)) for call in raw_calls)

    # 5. 记录时间与因果 Consumer Lag
    sample_finished_epoch = time.time()
    evaluation_start_epoch = time.time()
    evaluation_start_monotonic = time.monotonic()
    consumer_lag_s = (evaluation_start_monotonic - head_received_monotonic
                      if head_received_monotonic is not None
                      else evaluation_start_epoch - head_received_epoch)
    if is_ws_head:
        rec_head["evaluation_start_wall"] = evaluation_start_epoch
        rec_head["evaluation_start_monotonic"] = evaluation_start_monotonic
        rec_head["consumer_lag_s"] = consumer_lag_s
    if not math.isfinite(consumer_lag_s) or consumer_lag_s < 0.0 or consumer_lag_s > 2.0:
        raise ResourceGuardError(f"CONSUMER_LAG_STOP: {consumer_lag_s}; required finite [0,2] seconds")

    # 6. 解码三池状态
    pools_dict: Dict[str, PoolState] = {}
    for p_addr, getters in pool_raw_map.items():
        if pool_spec_map and p_addr in pool_spec_map:
            spec = pool_spec_map[p_addr]
            if spec.abi_type == "standard_v3":
                sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_standard_v3_slot0(getters["slot0"])
            else:
                sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_ramses_slot0(getters["slot0"])
            liq = decode_uint(getters["liquidity"], 128)
            fee = decode_uint(getters["fee"], 24)
            ts = decode_signed_int24(getters["tickSpacing"])
            t0 = decode_address_word(getters["token0"])
            t1 = decode_address_word(getters["token1"])
            if (t0 != spec.token0 or t1 != spec.token1
                    or fee != spec.fee or ts != spec.tick_spacing or not unl):
                raise RuntimeError(
                    f"POOL_IDENTITY_MISMATCH: pool={p_addr} token0={t0} token1={t1} fee={fee} spacing={ts} unlocked={unl}"
                )
        else:
            sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_ramses_slot0(getters["slot0"])
            liq = decode_uint(getters["liquidity"], 128)
            fee = decode_uint(getters["fee"], 24)
            ts = decode_signed_int24(getters["tickSpacing"])
            t0 = decode_address_word(getters["token0"])
            t1 = decode_address_word(getters["token1"])
            expected_pool = RAMSES_TOP1_POOLS[p_addr]
            if (t0 != expected_pool["token0"] or t1 != expected_pool["token1"]
                    or fee != expected_pool["fee"] or ts != expected_pool["tick_spacing"] or not unl):
                raise RuntimeError(
                    f"POOL_IDENTITY_MISMATCH: pool={p_addr} token0={t0} token1={t1} fee={fee} spacing={ts} unlocked={unl}"
                )

        raw_obj = PoolRawGetters(
            pool_address=p_addr,
            slot0_raw=getters["slot0"],
            liquidity_raw=getters["liquidity"],
            fee_raw=getters["fee"],
            tick_spacing_raw=getters["tickSpacing"],
            token0_raw=getters["token0"],
            token1_raw=getters["token1"],
        )
        pools_dict[p_addr] = PoolState(
            pool_address=p_addr,
            token0=t0,
            token1=t1,
            fee=fee,
            tick_spacing=ts,
            sqrt_price_x96=sqrt_p,
            tick=tick,
            observation_index=o_idx,
            observation_cardinality=o_card,
            observation_cardinality_next=o_card_next,
            fee_protocol=f_proto,
            liquidity=liq,
            unlocked=unl,
            block_hash=head_hash,
            raw_getters=raw_obj,
        )

    block_state = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=head_number,
        block_hash=head_hash,
        parent_hash=parent_hash,
        timestamp=head_timestamp,
        pools=pools_dict,
        sample_finished_time_wall=sample_finished_epoch,
        sample_arrived_time_wall=head_received_epoch,
        consumer_lag_ms=consumer_lag_s * 1000.0,
        head_received_time_wall=head_received_epoch,
        evaluation_start_time_wall=evaluation_start_epoch,
        consumer_lag_s=consumer_lag_s,
        head_received_time_monotonic=head_received_monotonic,
        evaluation_start_time_monotonic=evaluation_start_monotonic,
        queue_delay_s=(float(rec_head["queue_delay_s"]) if is_ws_head else None),
        head_source_evidence=(rec_head if is_ws_head else None),
        is_synthetic=False,
        raw_calls=raw_calls,
    )

    # 7. 执行单区间 bounded math 报价（所有 <= 3 routes 真正独立报价并持久化独立唯一 ID）
    size_quotes: List[SizeQuoteResult] = []
    routes_to_quote = target_routes if target_routes else [None]
    route_quotes: Dict[str, List[SizeQuoteResult]] = {}
    flat_route_evaluations: List[Dict[str, Any]] = []

    for r_spec in routes_to_quote:
        r_id = r_spec.route_id if r_spec else "default_ramses_top1"
        r_list: List[SizeQuoteResult] = []
        for s in test_sizes:
            fwd = quote_three_pool_cycle(pools_dict, "FORWARD", s, route_spec=r_spec)
            rev = quote_three_pool_cycle(pools_dict, "REVERSE", s, route_spec=r_spec)
            uid_fwd = f"{head_hash}:{r_id}:FORWARD:{s}"
            uid_rev = f"{head_hash}:{r_id}:REVERSE:{s}"
            sq = SizeQuoteResult(
                size_input=s,
                forward_quote=fwd,
                reverse_quote=rev,
                route_id=r_id,
                unique_id_forward=uid_fwd,
                unique_id_reverse=uid_rev,
            )
            r_list.append(sq)
            size_quotes.append(sq)
            flat_route_evaluations.append({
                "unique_id": uid_fwd,
                "route_id": r_id,
                "block_hash": head_hash,
                "block_number": head_number,
                "size": s,
                "direction": "FORWARD",
                "status": fwd.status,
                "input_amount": fwd.input_amount,
                "output_amount": fwd.output_amount,
                "gross_profit": fwd.gross_profit,
                "rejection_reason": fwd.rejection_reason,
            })
            flat_route_evaluations.append({
                "unique_id": uid_rev,
                "route_id": r_id,
                "block_hash": head_hash,
                "block_number": head_number,
                "size": s,
                "direction": "REVERSE",
                "status": rev.status,
                "input_amount": rev.input_amount,
                "output_amount": rev.output_amount,
                "gross_profit": rev.gross_profit,
                "rejection_reason": rev.rejection_reason,
            })
        route_quotes[r_id] = r_list

    quote_finished_epoch = time.time()
    block_state.sample_finished_time_wall = quote_finished_epoch
    if is_ws_head:
        rec_head["quote_completed_wall"] = quote_finished_epoch
        rec_head["quote_completed_monotonic"] = time.monotonic()

    quote_result = BlockQuoteResult(
        block_number=head_number,
        block_hash=head_hash,
        parent_hash=parent_hash,
        quotes=size_quotes,
        completed_time_wall=quote_finished_epoch,
        arrived_time_wall=head_received_epoch,
        consumer_lag_ms=consumer_lag_s * 1000.0,
        head_received_time_wall=head_received_epoch,
        evaluation_start_time_wall=evaluation_start_epoch,
        consumer_lag_s=consumer_lag_s,
        route_quotes=route_quotes,
        flat_evaluations=flat_route_evaluations,
    )

    meta_info = {
        "head_hash": head_hash,
        "post_hash": post_hash,
        "is_same_hash": True,
        "raw_calls_count": len(raw_calls),
        "consumer_lag_s": consumer_lag_s,
        "quote_completed_time_wall": quote_finished_epoch,
        "quoted_route_ids": list(route_quotes.keys()),
    }
    return block_state, quote_result, meta_info


# ---------------------------------------------------------------------------
# Observer CLI Run Loop
# ---------------------------------------------------------------------------

def run_observer_loop(
    rpc_url: str = "http://127.0.0.1:18600",
    max_blocks: Optional[int] = 3,
    max_seconds: Optional[float] = 10.0,
    deadline_utc: Optional[str] = None,
    gate_marker_file: Optional[Path] = None,
    health_file: Optional[Path] = None,
    p4_file: Optional[Path] = None,
    expected_owner: Optional[str] = None,
    expected_source_sha: Optional[str] = None,
    expected_helper_sha: Optional[str] = None,
    expected_run: Optional[str] = None,
    identity_provider=None,
    own_stop_path: Optional[Path] = None,
    poll_interval_s: float = 0.05,
    out_dir: Optional[Path] = None,
    allow_loopback_test_port: bool = False,
    head_provider: Optional[Any] = None,
    targets_file: Optional[Path | str] = None,
    expected_targets_sha: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Observer 运行循环：
    - 绑定 marker 精确 sourceSHA/run/gatePID/ticks/boot/argv + fresh 真实 health、缺任何 0 请求；
    - 每个请求前重验 P4/health/owner/root；
    - 启动 CLI 可 bound 秒/样本/截止/停 own，不触碰 gate 本身；
    - 连续采样区块，保存同 hash 完整 raw 请求参数/result/时刻；
    - 验证 canonical parent 与高度严格连续，不以合成 hash 冒真实；
    - 计算 consumer = evaluation_start - head_received，>= 0 且 <= 2；
    - 健康在循环期间失效立即退出，0 下一请求。
    """
    start_wall = time.time()
    if max_seconds is None or not math.isfinite(float(max_seconds)) or float(max_seconds) <= 0:
        raise ValueError("MAX_SECONDS_MUST_BE_FINITE_POSITIVE")
    if max_blocks is None or int(max_blocks) <= 0:
        raise ValueError("MAX_BLOCKS_MUST_BE_POSITIVE")
    deadline_epoch = start_wall + float(max_seconds)
    if deadline_utc is not None:
        dt = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError("DEADLINE_MUST_INCLUDE_UTC_OFFSET")
        utc_epoch = dt.timestamp()
        if not math.isfinite(utc_epoch) or utc_epoch <= start_wall:
            raise ValueError("DEADLINE_MUST_BE_FUTURE_FINITE")
        deadline_epoch = min(deadline_epoch, utc_epoch)

    # 加载与严格验证 target routes 配置 (若指定)
    target_routes: Optional[List[TargetRouteSpec]] = None
    target_config_sha: Optional[str] = None
    targets_path_obj: Optional[Path] = None
    if targets_file is not None:
        targets_path_obj = Path(targets_file)
        target_routes, target_config_sha = load_and_validate_target_config(
            targets_path_obj,
            expected_config_sha=expected_targets_sha,
        )

    sampled_blocks: List[BlockState] = []
    quote_results: List[BlockQuoteResult] = []
    seen_hashes = set()
    sampling_gaps: List[Dict[str, Any]] = []
    rejected_head_evidence: List[Dict[str, Any]] = []
    exit_reason = "RUNNING"
    stop_halted = False
    head_provider_started = False

    test_sizes = [
        10,
        100,
        1_000,
        10_000,
        100_000,
        1_000_000,
        10_000_000,
        100_000_000,
        1_000_000_000,
        10_000_000_000,
    ]

    while True:
        now = time.time()
        if deadline_epoch is not None and now >= deadline_epoch:
            exit_reason = f"DEADLINE_REACHED: now={now} >= deadline={deadline_epoch}"
            break
        if max_blocks is not None and len(sampled_blocks) >= max_blocks:
            exit_reason = f"MAX_BLOCKS_REACHED: {len(sampled_blocks)} >= {max_blocks}"
            break
        if own_stop_path is not None and Path(own_stop_path).exists():
            exit_reason = "OWN_STOP_FILE_PRESENT"
            stop_halted = True
            break

        # 每次循环前，重验守卫（P4/health/owner/root/targetSHA）
        # 一旦 health 缺失/失效/超时，或 P4 出现，或 targetSHA 变化，立即退出循环，0 下一请求！
        try:
            guard_check = check_gate_and_p4_guards(
                gate_path=gate_marker_file,
                health_path=health_file,
                p4_path=p4_file,
                expected_source_sha=expected_source_sha,
                expected_owner=expected_owner,
                expected_helper_sha=expected_helper_sha,
                expected_run=expected_run,
                identity_provider=identity_provider,
                targets_config_path=targets_path_obj,
                expected_targets_sha=target_config_sha,
            )
            if not guard_check["network_allowed"]:
                exit_reason = f"GUARD_FAIL_CLOSED: {guard_check['reason']}"
                stop_halted = True
                break
            loop_resource_status = check_disk_and_resource_guards(strict_node_root85=True)
        except ResourceGuardError as e:
            exit_reason = f"GUARD_EXCEPTION_HALT: {e}"
            stop_halted = True
            break

        # 读取已到达的 WS newHeads，或使用旧路径轮询 latest。
        try:
            if head_provider is not None:
                if not head_provider_started:
                    head_provider.start()
                    head_provider_started = True
                envelope = head_provider.get(deadline_epoch)
                dequeued_wall = time.time()
                dequeued_monotonic = time.monotonic()
                queue_delay_s = dequeued_monotonic - float(envelope["arrival_monotonic"])
                head_block = envelope["header"]
                head_record = {
                    "head_source": "WS_NEW_HEADS",
                    "header": head_block,
                    "raw_frame": envelope["raw_frame"],
                    "subscription_id": envelope.get("subscription_id"),
                    "arrival_wall": float(envelope["arrival_wall"]),
                    "arrival_monotonic": float(envelope["arrival_monotonic"]),
                    "dequeued_wall": dequeued_wall,
                    "dequeued_monotonic": dequeued_monotonic,
                    "queue_delay_s": queue_delay_s,
                    "queue_depth_after_dequeue": head_provider.snapshot().get("queue_depth_at_snapshot"),
                }
                if not math.isfinite(queue_delay_s) or queue_delay_s < 0.0 or queue_delay_s > 2.0:
                    rejected_head_evidence.append({**head_record, "status": "QUEUE_DELAY_OVER_2S_STOP"})
                    exit_reason = f"NEWHEADS_QUEUE_DELAY_STOP: {queue_delay_s:.6f}s outside [0,2]"
                    stop_halted = True
                    break
            else:
                try:
                    head_block, head_record = make_safe_rpc_call(
                        rpc_url, "eth_getBlockByNumber", ["latest", False],
                        gate_path=gate_marker_file,
                        health_path=health_file,
                        p4_path=p4_file,
                        expected_source_sha=expected_source_sha,
                        expected_owner=expected_owner,
                        expected_helper_sha=expected_helper_sha,
                        expected_run=expected_run,
                        identity_provider=identity_provider,
                        own_stop_path=own_stop_path,
                        request_deadline_epoch=deadline_epoch,
                        allow_loopback_test_port=allow_loopback_test_port,
                    )
                except Exception as exc:
                    request_failure = {
                        "head_source": "HTTP_LATEST_REQUEST",
                        "status": "HEAD_REQUEST_FAILED",
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    }
                    attempt = getattr(exc, "rpc_attempt", None)
                    if isinstance(attempt, dict):
                        request_failure["rpc_attempt"] = attempt
                    rejected_head_evidence.append(request_failure)
                    raise
            h_hash = str(head_block.get("hash", "")).lower()
            if h_hash in seen_hashes:
                if head_provider is not None:
                    rejected_head_evidence.append({**head_record, "status": "DUPLICATE_HEAD_STOP"})
                    exit_reason = "NEWHEADS_DUPLICATE_HEAD_STOP"
                    stop_halted = True
                    break
                time.sleep(poll_interval_s)
                continue
            if sampled_blocks:
                previous = sampled_blocks[-1]
                try:
                    observed_number = int(str(head_block.get("number", "")), 0)
                except (TypeError, ValueError):
                    observed_number = -1
                observed_parent = str(head_block.get("parentHash", "")).lower()
                if observed_number != previous.block_number + 1 or observed_parent != previous.block_hash:
                    gap_record = {
                        "previous_block_number": previous.block_number,
                        "previous_block_hash": previous.block_hash,
                        "observed_block_number": observed_number,
                        "observed_block_hash": h_hash,
                        "observed_parent_hash": observed_parent,
                        "status": "GAP_RECORDED_NO_INTERPOLATION",
                    }
                    if head_provider is None:
                        gap_record["raw_head_request"] = head_record
                    else:
                        gap_record["head_notification"] = head_record
                    sampling_gaps.append(gap_record)
                    exit_reason = (
                        f"CHAIN_GAP_STOP: expected={previous.block_number + 1}/{previous.block_hash}; "
                        f"observed={observed_number}/{observed_parent}"
                    )
                    stop_halted = True
                    break

            # 发现新块！执行完整采样
            try:
                b_state, q_res, meta = sample_three_pools_samehash(
                    rpc_url=rpc_url,
                    gate_path=gate_marker_file,
                    health_path=health_file,
                    p4_path=p4_file,
                    expected_source_sha=expected_source_sha,
                    expected_owner=expected_owner,
                    expected_helper_sha=expected_helper_sha,
                    expected_run=expected_run,
                    identity_provider=identity_provider,
                    own_stop_path=own_stop_path,
                    request_deadline_epoch=deadline_epoch,
                    allow_loopback_test_port=allow_loopback_test_port,
                    test_sizes=test_sizes,
                    observed_head=(head_block, head_record),
                    additional_stop_check=(head_provider.raise_if_failed if head_provider is not None else None),
                    target_routes=target_routes,
                    targets_config_path=targets_path_obj,
                    expected_targets_sha=target_config_sha,
                )
            except Exception as exc:
                if head_provider is not None:
                    rejected_head_evidence.append({**head_record, "status": "SAMPLE_STOPPED_BEFORE_COMPLETE",
                                                   "reason": f"{type(exc).__name__}: {exc}"})
                raise
            seen_hashes.add(h_hash)
            sampled_blocks.append(b_state)
            quote_results.append(q_res)

        except NewHeadsStreamError as e:
            exit_reason = f"HEAD_SOURCE_STOP: {e}"
            stop_halted = True
            break
        except ResourceGuardError as e:
            exit_reason = f"GUARD_HALT_DURING_SAMPLE: {e}"
            stop_halted = True
            break
        except Exception as e:
            exit_reason = f"SAMPLE_ERROR: {e}"
            break

        if head_provider is None:
            time.sleep(poll_interval_s)

    if head_provider is not None:
        head_provider.close()

    finished_wall = time.time()
    elapsed_s = finished_wall - start_wall

    # 连续性评估
    consecutive_eval = evaluate_consecutive_block_plan(sampled_blocks, test_sizes, target_routes=target_routes)

    # 动态拼装判据
    n_blocks = len(sampled_blocks)
    profitable_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if (any(p is not None and p > 0 for p in r["forward_profits"]) or
            any(p is not None and p > 0 for p in r["reverse_profits"]))
    )
    negative_retained_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_retained_negative"] or r["reverse_retained_negative"]
    )
    unknown_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_has_unknown"] or r["reverse_has_unknown"]
    )
    aggregate_included = not consecutive_eval["is_degenerate"] and not sampling_gaps

    continuity_verdict = "GAP_STOPPED" if sampling_gaps else consecutive_eval["chain_audit"]["verdict"]
    verdict_summary = (
        f"OBSERVER_RUN_LOOP: STATUS={'STOPPED' if stop_halted else 'COMPLETED'}; "
        f"DATA_ORIGIN={'TEST_ONLY_LOOPBACK' if allow_loopback_test_port else 'BOUND_LOOPBACK_GATE'}; "
        f"EXIT_REASON={exit_reason}; "
        f"ELAPSED_S={elapsed_s:.3f}; "
        f"BLOCKS_SAMPLED={n_blocks}; "
        f"CONTINUITY={continuity_verdict}; "
        f"DIAGNOSTIC_PROFITABLE_SIZES={profitable_count}; "
        f"DIAGNOSTIC_NEGATIVE_RETAINED_SIZES={negative_retained_count}; "
        f"DIAGNOSTIC_UNKNOWN_BOUNDARY_SIZES={unknown_count}; "
        f"TOTAL_JUDGMENT={'INCLUDED' if aggregate_included else 'EXCLUDED_DEGENERATE_OR_GAP'}; "
        f"DEGENERACY={consecutive_eval['degeneracy_status']}; "
        f"CAPTURE_100_250MS={consecutive_eval['capture_100_250ms_verdict']}"
    )

    result = {
        "author": "Codex gpt-6-luna",
        "task": "T010_FORWARD_OBSERVER_RUN_LOOP",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": CHAIN_ID_EXPECTED,
        "node_start": False,
        "test_only": bool(allow_loopback_test_port),
        "data_origin": "TEST_ONLY_LOOPBACK" if allow_loopback_test_port else "BOUND_LOOPBACK_GATE",
        "real_chain_blocks_n": 0 if allow_loopback_test_port else n_blocks,
        "test_loopback_blocks_n": n_blocks if allow_loopback_test_port else 0,
        "loop_metrics": {
            "elapsed_seconds": round(elapsed_s, 3),
            "exit_reason": exit_reason,
            "blocks_sampled_count": n_blocks,
            "is_stopped_by_guard": stop_halted,
            "sampling_gaps_count": len(sampling_gaps),
        },
        "sampling_gaps": sampling_gaps,
        "head_source": (head_provider.snapshot() if head_provider is not None
                        else {"transport": "http_latest_poll"}),
        "rejected_head_evidence": rejected_head_evidence,
        "chain_evaluation": consecutive_eval,
        "quote_results": [
            {
                "block_number": qr.block_number,
                "block_hash": qr.block_hash,
                "parent_hash": qr.parent_hash,
                "consumer_lag_ms": qr.consumer_lag_ms,
                "consumer_lag_s": qr.consumer_lag_s,
                "quoted_routes": list(qr.route_quotes.keys()) if qr.route_quotes else ["default_ramses_top1"],
                "flat_evaluations": qr.flat_evaluations,
            }
            for qr in quote_results
        ],
        "diagnostic_counts": {"profitable_sizes": profitable_count,
                              "negative_retained_sizes": negative_retained_count,
                              "unknown_boundary_sizes": unknown_count},
        "total_judgment_counts": {"included": aggregate_included,
                                   "values": {"profitable_sizes": profitable_count,
                                              "negative_retained_sizes": negative_retained_count,
                                              "unknown_boundary_sizes": unknown_count} if aggregate_included else None},
        "consumer_lags": [
            {
                "block_number": b.block_number,
                "test_only": bool(allow_loopback_test_port),
                "data_origin": "TEST_ONLY_LOOPBACK" if allow_loopback_test_port else "BOUND_LOOPBACK_GATE",
                "block_hash": b.block_hash,
                "consumer_lag_s": round(b.consumer_lag_s, 4),
                "consumer_lag_ms": round(b.consumer_lag_ms, 2),
                "queue_delay_s": b.queue_delay_s,
                "is_valid_lag_0_to_2s": (0.0 <= b.consumer_lag_s <= 2.0),
            }
            for b in sampled_blocks
        ],
        "samples": [
            {
                "block_number": b.block_number,
                "test_only": bool(allow_loopback_test_port),
                "data_origin": "TEST_ONLY_LOOPBACK" if allow_loopback_test_port else "BOUND_LOOPBACK_GATE",
                "block_hash": b.block_hash,
                "parent_hash": b.parent_hash,
                "head_evidence": ("WS_NEW_HEADS_NOTIFICATION_RECEIVED" if b.head_source_evidence
                                  else "HTTP_LATEST_RESPONSE_COMPLETED"),
                "head_received_time_wall": b.head_received_time_wall,
                "head_received_time_monotonic": b.head_received_time_monotonic,
                "evaluation_start_time_wall": b.evaluation_start_time_wall,
                "evaluation_start_time_monotonic": b.evaluation_start_time_monotonic,
                "queue_delay_s": b.queue_delay_s,
                "head_source_evidence": b.head_source_evidence,
                "sample_finished_time_wall": b.sample_finished_time_wall,
                "consumer_lag_s": b.consumer_lag_s,
                "raw_calls": b.raw_calls,
                "pool_raw_getters": {addr: asdict(pool.raw_getters) for addr, pool in b.pools.items()},
            }
            for b in sampled_blocks
        ],
        "target_config": {
            "targets_file": str(targets_file) if targets_file else None,
            "target_config_sha": target_config_sha,
            "routes_count": len(target_routes) if target_routes else 1,
            "routes": [asdict(r) for r in target_routes] if target_routes else "DEFAULT_RAMSES_TOP1",
        },
        "resource_guard_last": locals().get("loop_resource_status"),
        "verdict": verdict_summary,
    }

    if out_dir is not None:
        out_p = Path(out_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        (out_p / "RESULT.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    return result


# ---------------------------------------------------------------------------
# Self-Audit and Baseline Verification
# ---------------------------------------------------------------------------

def run_self_audit(
    artifact_base: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts",
) -> Dict[str, Any]:
    """
    执行 T010 自身状态与反例审计：
    1. 验证 Ramses uint24 feeProtocol 与 V3 uint8 截断反例
    2. 加载真实三池实际状态切片 (T010_primary_current_tri_state_actual.json)
    3. 构建 mock 连续区块序列 (qb, qb+1, qb+2) 验证单区间 bounded math 报价与连续性因果
       明确标注：qb+1/qb+2 为 TEST_ONLY 合成块，真实链上状态仅 n=1，绝不在真实频次汇总中计入！
    4. 检查资源守卫
    5. 生成动态无偏判据
    """
    b_path = Path(artifact_base)
    actual_state_path = b_path / "ops/t2/census/T010_ramsestriclosure/raw_inputs/T010_primary_current_tri_state_actual.json"

    # 1. 反例验证：feeProtocol uint24 截断
    c_fee = counterexample_standard_v3_uint8_truncation(50000)

    # 2. 检查真实三池状态
    assert actual_state_path.exists(), f"ACTUAL_STATE_NOT_FOUND: {actual_state_path}"
    with open(actual_state_path, "r", encoding="utf-8") as f:
        actual_raw = json.load(f)

    # 解析实际状态 (qb) - 真实链上切片
    block_qb, meta_qb = parse_and_validate_samehash_block(actual_raw)
    block_qb.is_synthetic = False

    # 3. 构造微调的连续区块 (qb+1, qb+2) 仅用于离线连续性算法测试桩 (TEST_ONLY)
    # 严格声明：绝不以合成 hash 冒充真实链上数据
    hash_qb = block_qb.block_hash
    hash_qb_plus_1 = "0x" + hashlib.sha256((hash_qb + "_plus_1").encode()).hexdigest()
    hash_qb_plus_2 = "0x" + hashlib.sha256((hash_qb_plus_1 + "_plus_2").encode()).hexdigest()

    pools_qb1 = {}
    for addr, p in block_qb.pools.items():
        pools_qb1[addr] = PoolState(
            pool_address=p.pool_address,
            token0=p.token0,
            token1=p.token1,
            fee=p.fee,
            tick_spacing=p.tick_spacing,
            sqrt_price_x96=p.sqrt_price_x96,
            tick=p.tick,
            observation_index=p.observation_index + 1,
            observation_cardinality=p.observation_cardinality,
            observation_cardinality_next=p.observation_cardinality_next,
            fee_protocol=p.fee_protocol,
            liquidity=p.liquidity,
            unlocked=True,
            block_hash=hash_qb_plus_1,
            raw_getters=p.raw_getters,
        )
    block_qb1 = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_qb.block_number + 1,
        block_hash=hash_qb_plus_1,
        parent_hash=hash_qb,
        timestamp=block_qb.timestamp + 1,
        pools=pools_qb1,
        sample_finished_time_wall=block_qb.sample_finished_time_wall + 1.0,
        sample_arrived_time_wall=block_qb.sample_arrived_time_wall + 1.0,
        consumer_lag_ms=block_qb.consumer_lag_ms,
        head_received_time_wall=block_qb.head_received_time_wall + 1.0,
        evaluation_start_time_wall=block_qb.evaluation_start_time_wall + 1.0,
        consumer_lag_s=block_qb.consumer_lag_s,
        is_synthetic=True,
        synthetic_marker="TEST_ONLY",
    )

    pools_qb2 = {}
    for addr, p in block_qb.pools.items():
        pools_qb2[addr] = PoolState(
            pool_address=p.pool_address,
            token0=p.token0,
            token1=p.token1,
            fee=p.fee,
            tick_spacing=p.tick_spacing,
            sqrt_price_x96=p.sqrt_price_x96,
            tick=p.tick,
            observation_index=p.observation_index + 2,
            observation_cardinality=p.observation_cardinality,
            observation_cardinality_next=p.observation_cardinality_next,
            fee_protocol=p.fee_protocol,
            liquidity=p.liquidity,
            unlocked=True,
            block_hash=hash_qb_plus_2,
            raw_getters=p.raw_getters,
        )
    block_qb2 = BlockState(
        chain_id=CHAIN_ID_EXPECTED,
        block_number=block_qb.block_number + 2,
        block_hash=hash_qb_plus_2,
        parent_hash=hash_qb_plus_1,
        timestamp=block_qb.timestamp + 2,
        pools=pools_qb2,
        sample_finished_time_wall=block_qb.sample_finished_time_wall + 2.0,
        sample_arrived_time_wall=block_qb.sample_arrived_time_wall + 2.0,
        consumer_lag_ms=block_qb.consumer_lag_ms,
        head_received_time_wall=block_qb.head_received_time_wall + 2.0,
        evaluation_start_time_wall=block_qb.evaluation_start_time_wall + 2.0,
        consumer_lag_s=block_qb.consumer_lag_s,
        is_synthetic=True,
        synthetic_marker="TEST_ONLY",
    )

    consecutive_blocks = [block_qb, block_qb1, block_qb2]

    test_sizes = [
        10,
        100,
        1_000,
        10_000,
        100_000,
        1_000_000,
        10_000_000,
        100_000_000,
        1_000_000_000,
        10_000_000_000,
    ]

    consecutive_eval = evaluate_consecutive_block_plan(consecutive_blocks, test_sizes)

    # 4. 单区间越界反例
    huge_input = 10 ** 18
    huge_fwd = quote_three_pool_cycle(block_qb.pools, "FORWARD", huge_input)
    interval_counterexample = {
        "huge_input": huge_input,
        "is_strictly_unknown": huge_fwd.status == "TYPED_UNKNOWN",
        "output_is_none": huge_fwd.output_amount is None,
        "rejection_reason": huge_fwd.rejection_reason,
        "counterexample_passed": (huge_fwd.status == "TYPED_UNKNOWN" and huge_fwd.output_amount is None),
    }

    # 5. 检查本地资源守卫
    resource_status = check_disk_and_resource_guards(check_mac_40g=True)

    # 6. 动态拼装结论
    profitable_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if (any(p is not None and p > 0 for p in r["forward_profits"]) or
            any(p is not None and p > 0 for p in r["reverse_profits"]))
    )
    negative_retained_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_retained_negative"] or r["reverse_retained_negative"]
    )
    unknown_count = sum(
        1 for r in consecutive_eval["retained_analysis"]
        if r["forward_has_unknown"] or r["reverse_has_unknown"]
    )
    actual_chain_blocks_n = sum(1 for block in consecutive_blocks if not block.is_synthetic)
    synthetic_test_blocks_n = sum(1 for block in consecutive_blocks if block.is_synthetic)
    preparation_checks = {
        "three_pool_count_is_3": len(block_qb.pools) == 3,
        "same_hash_valid": meta_qb["is_same_hash"],
        "fee_uint8_counterexample_passed": c_fee["counterexample_passed"],
        "boundary_unknown_counterexample_passed": interval_counterexample["counterexample_passed"],
        "resource_guard_not_stopped": not resource_status["stopped"],
    }
    preparation_ready = all(preparation_checks.values())
    aggregate_included = not consecutive_eval["is_degenerate"]

    verdict_summary = (
        f"THREE_POOL_SAMEHASH_OBSERVER_PREPARATION: STATUS={'READY' if preparation_ready else 'BLOCKED'}; "
        f"CHAINS={consecutive_eval['chain_audit']['verdict']}; "
        f"ACTUAL_CHAIN_BLOCKS_N={actual_chain_blocks_n}; "
        f"SYNTHETIC_TEST_BLOCKS_N={synthetic_test_blocks_n} (TEST_ONLY); "
        f"TEST_SIZES={len(test_sizes)}; "
        f"DIAGNOSTIC_PROFITABLE_SIZES={profitable_count}; "
        f"DIAGNOSTIC_NEGATIVE_RETAINED_SIZES={negative_retained_count}; "
        f"DIAGNOSTIC_UNKNOWN_BOUNDARY_SIZES={unknown_count}; "
        f"TOTAL_JUDGMENT={'INCLUDED' if aggregate_included else 'EXCLUDED_DEGENERATE'}; "
        f"DEGENERACY={consecutive_eval['degeneracy_status']}; "
        f"CAPTURE_100_250MS={consecutive_eval['capture_100_250ms_verdict']} "
        f"(REASON: {consecutive_eval['capture_100_250ms_reason']})"
    )

    result = {
        "author": "Codex gpt-6-luna",
        "task": "T010_FORWARD_OBSERVER_PREPARATION",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": CHAIN_ID_EXPECTED,
        "node_start": False,
        "sample_frequency_audit": {
            "actual_chain_blocks_n": 1,
            "synthetic_test_blocks_n": 2,
            "synthetic_marker": "TEST_ONLY",
            "frequency_accounting_note": "qb+1 and qb+2 are synthetic blocks strictly marked TEST_ONLY and excluded from real chain frequency statistics.",
        },
        "three_pool_topology": {
            "pools_count": len(RAMSES_TOP1_POOLS),
            "token_loop": [TOKEN_A, TOKEN_B, TOKEN_C, TOKEN_A],
            "pools": [
                {
                    "address": addr,
                    "token0": m["token0"],
                    "token1": m["token1"],
                    "fee": m["fee"],
                    "tick_spacing": m["tick_spacing"],
                    "abi_type": m["abi_type"],
                }
                for addr, m in RAMSES_TOP1_POOLS.items()
            ],
        },
        "same_hash_verification": {
            "head_hash": block_qb.block_hash,
            "post_hash": meta_qb["post_hash"],
            "hash_diff": 0 if block_qb.block_hash == meta_qb["post_hash"] else 1,
            "is_same_hash": meta_qb["is_same_hash"],
        },
        "counterexamples": {
            "fee_abi_overflow": c_fee,
            "interval_boundary_exceeded": interval_counterexample,
        },
        "consecutive_blocks_evaluation": consecutive_eval,
        "preparation_checks": preparation_checks,
        "total_judgment_counts": {"included": aggregate_included,
                                   "values": {"profitable_sizes": profitable_count,
                                              "negative_retained_sizes": negative_retained_count,
                                              "unknown_boundary_sizes": unknown_count} if aggregate_included else None},
        "resource_guards": resource_status,
        "verdict": verdict_summary,
    }
    return result


# ---------------------------------------------------------------------------
# Startup Contract and Execution Manifest
# ---------------------------------------------------------------------------

def generate_startup_contract(
    output_dir: Path,
    gate_file: str = "SOURCE_ACCEPTANCE.json",
    p4_file: str = "P4_WINDOW",
    health_file: str = "health.json",
) -> Dict[str, Any]:
    """
    生成独立只读 owner 对接已批准 node-only gate/health 的启动合同：
    - node_start: false (当前 Mac 不启动节点)
    - 绑定缺失保持 0 网络
    - 守卫规则：root85 停止，data85 停止，Mac < 40G 告警
    - 有界超时 <= 25s
    - 无自动 restart，不额外启动 gate，不写 health，不 kill 共享 owner
    """
    contract = {
        "specification_name": "T010_FORWARD_OBSERVER_STARTUP_CONTRACT_v2",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "node_start": False,
        "author": "Codex gpt-6-luna",
        "target_chain_id": CHAIN_ID_EXPECTED,
        "target_chain_hex": CHAIN_ID_HEX_EXPECTED,
        "process_policy": {
            "nice_level": 19,
            "single_process_only": True,
            "auto_restart": False,
            "kill_shared_owner": False,
            "write_health_file": False,
            "extra_gate_spawn": False,
            "max_wall_clock_timeout_s": 25,
            "deadline_utc_boundary": "PARENT_SIGNED_ABSOLUTE_UTC; runtime=min(deadline, now+25s)",
        },
        "target_pools": [
            {
                "pool_address": addr,
                "leg": meta["leg"],
                "token0": meta["token0"],
                "token1": meta["token1"],
                "fee": meta["fee"],
                "tick_spacing": meta["tick_spacing"],
                "abi_type": meta["abi_type"],
            }
            for addr, meta in RAMSES_TOP1_POOLS.items()
        ],
        "resource_guards": {
            "root_disk_stop_threshold_pct": 85.0,
            "root_disk_warn_threshold_pct": 80.0,
            "data_disk_stop_threshold_pct": 85.0,
            "mac_disk_warn_min_gb": 40.0,
            "action_on_root85": "HALT_OWN_EXECUTION",
        },
        "safety_rules": {
            "no_tx_send": True,
            "no_wallet": True,
            "no_private_key": True,
            "no_signature_generation": True,
            "no_deploy": True,
            "strictly_read_only": True,
            "unbound_gate_zero_network": True,
            "fail_closed_on_missing_health": True,
        },
        "bound_nodeonly_services": {
            "gate_file": gate_file,
            "p4_window_file": p4_file,
            "health_file": health_file,
            "fresh_requirement": "fresh1",
            "consumer_requirement": "consumer2",
            "p4_stop_behavior": "HALT_IMMEDIATELY",
            "health_lag_max_s": 1.0,
            "consumer_lag_max_s": 2.0,
        },
    }
    return contract


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def run_t010_owner_standby(args, parser, *, identity_provider=None,
                           allow_loopback_test_port: bool = False) -> Dict[str, Any]:
    """Wait without network for a fresh parent binding, then run as T010's own research owner."""
    if not args.run_dir or not Path(args.run_dir).is_absolute():
        parser.error("--mode owner-run requires an absolute --run-dir")
    if (not math.isfinite(args.arm_wait_seconds)
            or not 0.0 < args.arm_wait_seconds <= OWNER_ARM_WAIT_MAX_S):
        parser.error(f"--arm-wait-seconds must be finite and within (0, {OWNER_ARM_WAIT_MAX_S:g}]")
    try:
        args.max_blocks, args.max_seconds = validate_owner_capture_budget(args.max_blocks, args.max_seconds)
    except ValueError as exc:
        parser.error(str(exc))
    if args.head_source != "nitro-ws" or args.newheads_url != NITRO_NEWHEADS_WS_URL:
        parser.error("--mode owner-run requires the approved local nitro-ws head source")
    if args.rpc_url != "http://127.0.0.1:18600":
        parser.error("--mode owner-run requires the approved read-only RPC gate at 127.0.0.1:18600")
    if not args.deadline_utc:
        parser.error("--mode owner-run requires the parent-signed --deadline-utc")
    if not Path(args.p4_file).is_absolute():
        parser.error("--p4-file must be absolute")

    run_dir = str(Path(args.run_dir))
    expected_owner = T010_READONLY_OWNER_NAME
    marker_path = Path(args.gate_marker_file)
    health_path = Path(args.health_file)
    p4_path = Path(args.p4_file)
    stop_path = Path(args.own_stop_file) if args.own_stop_file else None
    arm_deadline = time.monotonic() + args.arm_wait_seconds

    def stop(status: str, reason: str) -> Dict[str, Any]:
        return {"task": "T010_READONLY_OWNER_RUN", "node_start": False,
                "real_chain_blocks_n": 0, "owner_standby": {"status": status, "reason": reason,
                "network_requests_before_binding": 0, "run_id": args.expected_run}}

    marker = None
    while time.monotonic() < arm_deadline:
        if stop_path is not None and stop_path.exists():
            return stop("STOP_FILE_PRESENT", "OWN_STOP_FILE_PRESENT_DURING_ARM_WAIT")
        if marker_path.exists():
            try:
                marker = json.loads(marker_path.read_text(encoding="utf-8"))
            except Exception as exc:
                return stop("STOP_INVALID_BINDING", f"PARENT_BINDING_PARSE_ERROR: {type(exc).__name__}: {exc}")
            break
        time.sleep(min(0.05, max(0.0, arm_deadline - time.monotonic())))
    if marker is None:
        return stop("ARM_WAIT_TIMEOUT", "PARENT_SIGNED_LIVE_BINDING_NOT_PRESENT")

    try:
        if not isinstance(marker, dict) or marker.get("accepted") is not True:
            raise ResourceGuardError("PARENT_BINDING_NOT_ACCEPTED")
        if marker.get("sourceSHA") != args.expected_source_sha:
            raise ResourceGuardError("PARENT_BINDING_SOURCE_SHA_MISMATCH")
        if marker.get("helperSHA") != args.expected_helper_sha:
            raise ResourceGuardError("PARENT_BINDING_HELPER_SHA_MISMATCH")
        if marker.get("run") != args.expected_run:
            raise ResourceGuardError("PARENT_BINDING_RUN_ID_MISMATCH")
        try:
            marker_budget = validate_owner_capture_budget(marker.get("max_blocks"), marker.get("max_seconds"))
        except ValueError as exc:
            raise ResourceGuardError(f"PARENT_BINDING_CAPTURE_BUDGET_INVALID: {exc}") from exc
        if marker_budget != (args.max_blocks, args.max_seconds):
            raise ResourceGuardError("PARENT_BINDING_CAPTURE_BUDGET_MISMATCH")
        marker_arm_wait = marker.get("arm_wait_seconds")
        if (isinstance(marker_arm_wait, bool) or not isinstance(marker_arm_wait, (int, float))
                or not math.isfinite(float(marker_arm_wait)) or float(marker_arm_wait) != args.arm_wait_seconds):
            raise ResourceGuardError("PARENT_BINDING_ARM_WAIT_MISMATCH")
        if marker.get("head_source") != "nitro-ws":
            raise ResourceGuardError("PARENT_BINDING_HEAD_SOURCE_MISMATCH")
        if (marker.get("feed_regime") != FEED_REGIME
                or marker.get("feed_regime_event_utc") != FEED_REGIME_EVENT_UTC
                or marker.get("feed_lag_ms_user_reported") != FEED_LAG_MS_USER_REPORTED
                or marker.get("feed_regime_evidence") != FEED_REGIME_EVIDENCE):
            raise ResourceGuardError("PARENT_BINDING_FEED_REGIME_MISMATCH")
        if marker.get("hard_deadline_utc") != args.deadline_utc:
            raise ResourceGuardError("PARENT_BINDING_DEADLINE_MISMATCH")
        deadline_dt = datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00"))
        if deadline_dt.tzinfo is None or not math.isfinite(deadline_dt.timestamp()):
            raise ResourceGuardError("PARENT_BINDING_DEADLINE_INVALID")
        accepted_at_raw = marker.get("accepted_at_utc")
        if not isinstance(accepted_at_raw, str):
            raise ResourceGuardError("PARENT_BINDING_ACCEPTED_AT_MISSING")
        accepted_at_dt = datetime.fromisoformat(accepted_at_raw.replace("Z", "+00:00"))
        if accepted_at_dt.tzinfo is None or not math.isfinite(accepted_at_dt.timestamp()):
            raise ResourceGuardError("PARENT_BINDING_ACCEPTED_AT_INVALID")
        remaining = deadline_dt.timestamp() - time.time()
        if remaining <= 0.0:
            raise ResourceGuardError("PARENT_BINDING_DEADLINE_NOT_FUTURE")
        binding_budget_deadline = accepted_at_dt.timestamp() + args.max_seconds
        if binding_budget_deadline <= time.time():
            raise ResourceGuardError("PARENT_BINDING_CAPTURE_BUDGET_EXHAUSTED")
        owner = marker.get("owner")
        if not isinstance(owner, dict) or owner.get("name") != expected_owner:
            raise ResourceGuardError("PARENT_BINDING_OWNER_ROLE_MISMATCH")
        if owner.get("run_dir") != run_dir:
            raise ResourceGuardError("PARENT_BINDING_OWNER_RUN_DIR_MISMATCH")
        if args.expected_run not in run_dir:
            raise ResourceGuardError("OWNER_RUN_ID_NOT_BOUND_TO_RUN_DIR")
        actual_owner = (identity_provider or linux_proc_identity)(os.getpid())
        _identity_matches(owner, actual_owner, "t010_readonly_owner")
        if run_dir not in " ".join(actual_owner.get("argv", [])):
            raise ResourceGuardError("OWNER_RUN_DIR_NOT_BOUND_TO_LIVE_ARGV")
        gate = marker.get("gate")
        if not isinstance(gate, dict) or args.expected_run not in " ".join(gate.get("argv", [])):
            raise ResourceGuardError("GATE_RUN_ID_NOT_BOUND_TO_LIVE_ARGV")
        guard = check_gate_and_p4_guards(
            gate_path=marker_path, health_path=health_path, p4_path=p4_path,
            expected_source_sha=args.expected_source_sha, expected_owner=expected_owner,
            expected_helper_sha=args.expected_helper_sha, expected_run=args.expected_run,
            identity_provider=identity_provider,
        )
        if not guard.get("network_allowed"):
            raise ResourceGuardError(f"PARENT_BINDING_GUARD_STOP: {guard.get('reason')}")
        if args.targets_file:
            if not args.expected_targets_sha:
                raise ResourceGuardError("PARENT_BINDING_MISSING_EXPECTED_TARGETS_SHA")
            marker_targets_file = marker.get("targets_file")
            marker_targets_sha = marker.get("targetsSHA")
            if not marker_targets_file or not marker_targets_sha:
                raise ResourceGuardError("PARENT_BINDING_MISSING_TARGETS_CONFIG")
            if str(Path(args.targets_file).resolve()) != str(Path(marker_targets_file).resolve()):
                raise ResourceGuardError(f"PARENT_BINDING_TARGETS_FILE_MISMATCH: expected {marker_targets_file}, got {args.targets_file}")
            if marker_targets_sha.lower() != args.expected_targets_sha.lower():
                raise ResourceGuardError(f"PARENT_BINDING_TARGETS_SHA_MISMATCH: expected {marker_targets_sha}, got {args.expected_targets_sha}")
            p_targets = Path(args.targets_file)
            if not p_targets.is_file():
                raise ResourceGuardError(f"TARGETS_FILE_NOT_FOUND: {args.targets_file}")
            actual_targets_sha = compute_sha256(p_targets)
            if actual_targets_sha.lower() != args.expected_targets_sha.lower():
                raise ResourceGuardError(f"TARGETS_CONFIG_SHA_MUTATED_ON_DISK: expected {args.expected_targets_sha}, got {actual_targets_sha}")
        else:
            if marker.get("targets_file") or marker.get("targetsSHA"):
                raise ResourceGuardError("PARENT_BINDING_UNEXPECTED_TARGETS_IN_OLD_MODE")

        resource = check_disk_and_resource_guards(strict_node_root85=True)
        deadline_epoch = min(deadline_dt.timestamp(), binding_budget_deadline)
    except Exception as exc:
        return stop("STOP_INVALID_BINDING", f"{type(exc).__name__}: {exc}")

    out_dir = Path(args.out_dir) if args.out_dir else Path(run_dir) / "out"
    if not out_dir.is_absolute():
        return stop("STOP_INVALID_BINDING", "OUTPUT_DIR_MUST_BE_NEW_RUN_SUBDIR")
    try:
        output_relative = out_dir.resolve().relative_to(Path(run_dir).resolve())
    except ValueError:
        return stop("STOP_INVALID_BINDING", "OUTPUT_DIR_MUST_BE_NEW_RUN_SUBDIR")
    if not output_relative.parts:
        return stop("STOP_INVALID_BINDING", "OUTPUT_DIR_MUST_BE_NEW_RUN_SUBDIR")
    head_provider = NitroNewHeadsStream(
        url=args.newheads_url, deadline_epoch=deadline_epoch,
        gate_path=marker_path, health_path=health_path, p4_path=p4_path,
        expected_source_sha=args.expected_source_sha, expected_owner=expected_owner,
        expected_helper_sha=args.expected_helper_sha, expected_run=args.expected_run,
        identity_provider=identity_provider, queue_maxsize=args.max_blocks,
        max_notifications=args.max_blocks,
    )
    result = run_observer_loop(
        rpc_url=args.rpc_url, max_blocks=args.max_blocks,
        max_seconds=min(args.max_seconds, deadline_epoch - time.time()),
        deadline_utc=args.deadline_utc, gate_marker_file=marker_path, health_file=health_path,
        p4_file=p4_path, expected_owner=expected_owner,
        expected_source_sha=args.expected_source_sha, expected_helper_sha=args.expected_helper_sha,
        expected_run=args.expected_run, identity_provider=identity_provider,
        own_stop_path=stop_path, out_dir=out_dir, head_provider=head_provider,
        targets_file=Path(args.targets_file) if args.targets_file else None,
        expected_targets_sha=args.expected_targets_sha,
    )
    result["owner_standby"] = {
        "status": "RUNTIME_FINISHED", "owner_role": expected_owner,
        "owner_pid": os.getpid(), "run_dir": run_dir,
        "binding_source_sha": marker.get("sourceSHA"),
        "targets_file": str(args.targets_file) if args.targets_file else None,
        "targets_sha": args.expected_targets_sha,
        "feed_regime": FEED_REGIME,
        "feed_regime_event_utc": FEED_REGIME_EVENT_UTC,
        "feed_lag_ms_user_reported": FEED_LAG_MS_USER_REPORTED,
        "feed_regime_evidence": FEED_REGIME_EVIDENCE,
        "nitro_local_newheads_is_primary_feed_latency": False,
        "compare_with_pre_event_runs": False,
        "resource_preflight": resource,
        "network_requests_before_binding": 0,
    }
    return result

def main(argv: Optional[List[str]] = None, *, identity_provider=None, allow_loopback_test_port: bool = False):
    parser = argparse.ArgumentParser(description="T010 Three-Pool Read-Only Observer")
    parser.add_argument("--mode", choices=["run", "owner-run", "audit"], default="run",
                        help="Execution mode: bound run, self-bound standby owner, or offline audit")
    parser.add_argument("--audit", action="store_true", help="Shortcut for --mode audit")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:18600", help="RPC URL (default: http://127.0.0.1:18600)")
    parser.add_argument("--head-source", choices=["http-poll", "nitro-ws"], default="http-poll",
                        help="Head source: latest HTTP polling or local Nitro WS newHeads")
    parser.add_argument("--feed-regime", choices=[FEED_REGIME], default=FEED_REGIME)
    parser.add_argument("--newheads-url", default=NITRO_NEWHEADS_WS_URL,
                        help="nitro-ws only; restricted to ws://127.0.0.1:8548")
    parser.add_argument("--max-blocks", type=int, default=None, help="Max blocks (owner-run default 6; hard cap 1200)")
    parser.add_argument("--max-seconds", type=float, default=None, help="Max seconds (owner-run default 25; hard cap 120)")
    parser.add_argument("--deadline-utc", default=None, help="Parent-signed absolute STOP deadline in ISO UTC")
    parser.add_argument("--gate-marker-file", required=True, help="Path to reviewed gate identity marker")
    parser.add_argument("--health-file", required=True, help="Path to fresh approved node-only health JSON")
    parser.add_argument("--p4-file", required=True, help="Absolute path to P4_WINDOW marker")
    parser.add_argument("--expected-owner", default=None,
                        help="Expected owner argv token or identity name (run mode)")
    parser.add_argument("--expected-run", required=True, help="Expected unique research run ID")
    parser.add_argument("--run-dir", default=None,
                        help="Absolute unique run directory; required for owner-run identity binding")
    parser.add_argument("--arm-wait-seconds", type=float, default=300.0,
                        help="owner-run no-network wait for parent binding, bounded to 1..300 seconds")
    parser.add_argument("--expected-source-sha", required=True, help="Expected SHA256 of this exact source file")
    parser.add_argument("--expected-helper-sha", required=True, help="Expected SHA256 of reviewed helper")
    parser.add_argument("--targets-file", default=None,
                        help="Path to offline audited target routes configuration file")
    parser.add_argument("--expected-targets-sha", default=None,
                        help="Expected SHA256 of the target configuration file")
    parser.add_argument("--own-stop-file", default=None, help="Optional file whose presence stops this process before any next RPC")
    parser.add_argument("--out-dir", default=None, help="Output directory for results")
    parser.add_argument("--artifact-base", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    args = parser.parse_args(argv)

    if args.targets_file and not args.expected_targets_sha:
        parser.error("--expected-targets-sha is required when --targets-file is specified")
    if not args.targets_file and args.expected_targets_sha:
        parser.error("--expected-targets-sha requires --targets-file")
    if args.targets_file:
        targets_p = Path(args.targets_file)
        if not targets_p.is_file():
            parser.error(f"--targets-file does not exist or is not a regular file: {args.targets_file}")
        actual_t_sha = compute_sha256(targets_p)
        if actual_t_sha.lower() != args.expected_targets_sha.lower():
            parser.error(f"--expected-targets-sha mismatch: expected {args.expected_targets_sha}, got {actual_t_sha}")

    mode = "audit" if args.audit else args.mode

    if mode == "owner-run":
        if args.max_blocks is None:
            args.max_blocks = 6
        if args.max_seconds is None:
            args.max_seconds = 25.0
    else:
        if args.max_blocks is None:
            args.max_blocks = 3
        if args.max_seconds is None:
            args.max_seconds = 10.0

    if mode == "owner-run":
        res = run_t010_owner_standby(args, parser, identity_provider=identity_provider,
                                     allow_loopback_test_port=allow_loopback_test_port)
        print(json.dumps(res, indent=2))
        if res.get("owner_standby", {}).get("status") == "RUNTIME_FINISHED":
            out_p = Path(args.out_dir) if args.out_dir else Path(args.run_dir) / "out"
            out_p.mkdir(parents=True, exist_ok=True)
            (out_p / "RESULT.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        return 0 if (res.get("owner_standby", {}).get("status") == "RUNTIME_FINISHED"
                     and not res.get("loop_metrics", {}).get("is_stopped_by_guard")) else 2

    if mode == "audit":
        res = run_self_audit(args.artifact_base)
    else:
        if not args.expected_owner:
            parser.error("--expected-owner is required in --mode run")
        if not math.isfinite(args.max_seconds) or not 0 < args.max_seconds <= OWNER_MAX_SECONDS:
            parser.error(f"--max-seconds must be finite and within (0, {OWNER_MAX_SECONDS:g}]")
        if args.max_blocks <= 0:
            parser.error("--max-blocks must be positive")
        if not Path(args.p4_file).is_absolute():
            parser.error("--p4-file must be absolute")
        if args.deadline_utc:
            try:
                parsed_deadline = datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00"))
                if parsed_deadline.tzinfo is None or parsed_deadline.timestamp() <= time.time():
                    raise ValueError("deadline must be future and timezone-aware")
            except (ValueError, OverflowError) as exc:
                parser.error(f"invalid --deadline-utc: {exc}")
        elif args.head_source == "nitro-ws":
            parser.error("--deadline-utc is required when --head-source nitro-ws")
        gate_marker = Path(args.gate_marker_file) if args.gate_marker_file else None
        health = Path(args.health_file) if args.health_file else None
        p4 = Path(args.p4_file) if args.p4_file else None
        out_dir = Path(args.out_dir) if args.out_dir else None

        head_provider = None
        if args.head_source == "nitro-ws":
            if args.newheads_url != NITRO_NEWHEADS_WS_URL:
                parser.error(f"--newheads-url must equal {NITRO_NEWHEADS_WS_URL}; external hosts are forbidden")
            provider_deadline = min(time.time() + args.max_seconds,
                                    datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00")).timestamp())
            head_provider = NitroNewHeadsStream(
                url=args.newheads_url,
                deadline_epoch=provider_deadline,
                gate_path=gate_marker,
                health_path=health,
                p4_path=p4,
                expected_source_sha=args.expected_source_sha,
                expected_owner=args.expected_owner,
                expected_helper_sha=args.expected_helper_sha,
                expected_run=args.expected_run,
                identity_provider=identity_provider,
                queue_maxsize=min(args.max_blocks, NEWHEADS_MAX_PLANNED_NOTIFICATIONS),
                max_notifications=min(args.max_blocks, NEWHEADS_MAX_PLANNED_NOTIFICATIONS),
            )

        res = run_observer_loop(
            rpc_url=args.rpc_url,
            max_blocks=args.max_blocks,
            max_seconds=args.max_seconds,
            deadline_utc=args.deadline_utc,
            gate_marker_file=gate_marker,
            health_file=health,
            p4_file=p4,
            expected_owner=args.expected_owner,
            expected_source_sha=args.expected_source_sha,
            expected_helper_sha=args.expected_helper_sha,
            expected_run=args.expected_run,
            own_stop_path=Path(args.own_stop_file) if args.own_stop_file else None,
            identity_provider=identity_provider,
            allow_loopback_test_port=allow_loopback_test_port,
            out_dir=out_dir,
            head_provider=head_provider,
            targets_file=args.targets_file,
            expected_targets_sha=args.expected_targets_sha,
        )

    out_json = json.dumps(res, indent=2)
    print(out_json)
    if args.out_dir:
        out_p = Path(args.out_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        (out_p / "RESULT.json").write_text(out_json, encoding="utf-8")
    if mode == "run":
        exit_reason = res["loop_metrics"]["exit_reason"]
        if res["loop_metrics"]["is_stopped_by_guard"] or exit_reason.startswith("SAMPLE_ERROR"):
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
