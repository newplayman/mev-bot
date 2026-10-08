#!/usr/bin/env python3
"""
tools/shadow/w3leg_node_adapter.py -- T010W-A4 只读前向 Node-Shadow 数据闸门与采集/离线适配器

实现第一性原理规范：
1. 仅限 Nitro 8548 单 WebSocket (logs/newHeads)；
2. 绝不虚构 8548 WS 自动推送 Storage Diff，通过受控只读 PoolGetter 批量拉取；
3. 严格执行只读预算与健康护栏（QPS <= 10, 每块调用 <= 2, 单批 <= 64 池, 单次超时 200ms, root 盘 <= 85%）；
4. 三池同 canonical hash 一致性校验与 Reorg 探测；
5. 动态必要 tick 范围模型（根据输入规模计算必要覆盖区间，替代机械死板 >=120 ticks）；
6. 完整父状态继承（记录继承深度与保鲜上限 500 块）与 q_b -> q_{b+1} 因果时间戳证据链。
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import signal
import shutil
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from w3leg_g2_candidate_builder import POOL_RUNTIME_SHA256, build_request
from w3leg_g2_diagnostic import TouchWindowTracker, build_window_cases


class SecurityDisciplineViolation(RuntimeError):
    """安全纪律违反异常（如非法端点、代理、非只读RPC等）"""
    pass


class ReadonlyRpcResponseError(RuntimeError):
    """An RPC error response with its structured, non-secret payload retained."""

    def __init__(self, error_payload: Any):
        self.error_payload = error_payload
        super().__init__(json.dumps(error_payload, sort_keys=True, separators=(",", ":")))


# 严格只读 RPC 方法允许列表
ALLOWLIST_READONLY_RPC_METHODS = frozenset({
    "eth_subscribe",
    "eth_unsubscribe",
    "eth_getLogs",
    "eth_getBlockByHash",
    "eth_getBlockByNumber",
    "eth_getCode",
    "eth_blockNumber",
    "eth_call",
})

# 允许的订阅主题（仅限 logs 和 newHeads）
ALLOWLIST_SUBSCRIBE_TOPICS = frozenset({"logs", "newHeads"})

# 严禁的代理环境变量
FORBIDDEN_PROXY_ENV_VARS = (
    "http_proxy", "HTTP_PROXY",
    "https_proxy", "HTTPS_PROXY",
    "all_proxy", "ALL_PROXY",
)


def validate_nitro_ws_endpoint(url_str: str) -> str:
    """
    地址验证用真实 URI parser 精确 host 127.0.0.1/localhost、port 8548，
    禁 userinfo/重定向外部/代理环境/自动换IP。
    """
    for ev in FORBIDDEN_PROXY_ENV_VARS:
        val = os.environ.get(ev)
        if val and val.strip():
            raise SecurityDisciplineViolation(
                f"PROXY_ENVIRONMENT_FORBIDDEN: Environment variable {ev}={val!r} is set. "
                f"Proxy environments are strictly prohibited."
            )

    parsed = urllib.parse.urlsplit(url_str)
    if parsed.scheme not in ("ws", "wss"):
        raise SecurityDisciplineViolation(
            f"INVALID_SCHEME: Only ws/wss schemes allowed, got {parsed.scheme!r}"
        )
    if parsed.username or parsed.password:
        raise SecurityDisciplineViolation(
            "USERINFO_FORBIDDEN: URI contains userinfo, which is strictly prohibited."
        )
    if parsed.path or parsed.query or parsed.fragment:
        raise SecurityDisciplineViolation("ENDPOINT_PATH_QUERY_FRAGMENT_FORBIDDEN: only the local Nitro endpoint root is permitted")

    hostname = (parsed.hostname or "").lower()
    if hostname not in ("127.0.0.1", "localhost"):
        raise SecurityDisciplineViolation(
            f"HOST_NOT_ALLOWED: Host {hostname!r} is forbidden. Only 127.0.0.1 and localhost permitted."
        )

    try:
        port = parsed.port
    except ValueError as ve:
        raise SecurityDisciplineViolation(f"PORT_NOT_ALLOWED: Invalid port value: {ve}")

    if port != 8548:
        raise SecurityDisciplineViolation(
            f"PORT_NOT_ALLOWED: Port {port!r} is forbidden. Only port 8548 permitted."
        )

    return url_str


def guard_shadow_rpc_method(method: str, params: Optional[list] = None) -> None:
    """方法 allowlist 严格过滤"""
    if method not in ALLOWLIST_READONLY_RPC_METHODS:
        raise SecurityDisciplineViolation(
            f"METHOD_NOT_ALLOWED: Method {method!r} is not in readonly allowlist. Refused."
        )
    if method == "eth_subscribe":
        topic = params[0] if (params and len(params) > 0) else None
        if topic not in ALLOWLIST_SUBSCRIBE_TOPICS:
            raise SecurityDisciplineViolation(
                f"SUBSCRIBE_TOPIC_NOT_ALLOWED: Subscription topic {topic!r} forbidden. Only logs/newHeads permitted."
            )


def decode_g2_exact_ring_result(raw_result: str, expected_initial_weth: int) -> Dict[str, int]:
    """Decode the 15-word G1 ABI and cross-check signed gross against balances."""
    if not isinstance(raw_result, str) or not raw_result.startswith("0x"):
        raise ValueError("UNSIGNED_ETH_CALL_RESPONSE_INVALID")
    try:
        payload = bytes.fromhex(raw_result[2:])
    except ValueError as exc:
        raise ValueError("UNSIGNED_ETH_CALL_RESPONSE_INVALID_HEX") from exc
    if len(payload) != 15 * 32:
        raise ValueError(f"UNEXPECTED_HELPER_RETURN_BYTES:{len(payload)}")
    words = [int.from_bytes(payload[i:i + 32], "big") for i in range(0, len(payload), 32)]
    initial_weth, final_weth, gross_word = words[-3:]
    signed_gross = gross_word - (1 << 256) if gross_word >= (1 << 255) else gross_word
    if initial_weth != expected_initial_weth:
        raise ValueError(f"INITIAL_WETH_MISMATCH:{initial_weth}:{expected_initial_weth}")
    if signed_gross != final_weth - initial_weth:
        raise ValueError(f"ABI_GROSS_DELTA_MISMATCH:{signed_gross}:{final_weth - initial_weth}")
    return {"initial_weth": initial_weth, "final_weth": final_weth, "gross_delta_wei": signed_gross}



APPROVED_POOL_WHITELIST_SHA256 = "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308"


def load_formal_pool_whitelist(path: Path) -> Tuple[List[str], List[str], str]:
    """Load the pinned T002 input, separating 20-byte addresses from 32-byte pool IDs."""
    return parse_formal_pool_whitelist_bytes(path.read_bytes())


def parse_formal_pool_whitelist_bytes(raw: bytes) -> Tuple[List[str], List[str], str]:
    digest = hashlib.sha256(raw).hexdigest()
    if digest != APPROVED_POOL_WHITELIST_SHA256:
        raise SecurityDisciplineViolation(
            f"POOL_WHITELIST_SHA256_MISMATCH: got {digest}; expected {APPROVED_POOL_WHITELIST_SHA256}"
        )
    try:
        values = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecurityDisciplineViolation(f"POOL_WHITELIST_INVALID_JSON: {exc}") from exc
    if not isinstance(values, list) or not values:
        raise SecurityDisciplineViolation("POOL_WHITELIST_MUST_BE_NONEMPTY_JSON_ARRAY")
    addresses: List[str] = []
    pool_ids: List[str] = []
    unsupported: List[str] = []
    for value in values:
        if not isinstance(value, str) or not value.startswith("0x"):
            unsupported.append(str(value))
        elif len(value) == 42:
            try:
                int(value[2:], 16)
            except ValueError:
                unsupported.append(value)
            else:
                addresses.append(value.lower())
        elif len(value) == 66:
            try:
                int(value[2:], 16)
            except ValueError:
                unsupported.append(value)
            else:
                pool_ids.append(value.lower())
        else:
            unsupported.append(value)
    if not addresses:
        raise SecurityDisciplineViolation("POOL_WHITELIST_HAS_NO_SUPPORTED_20_BYTE_ADDRESSES")
    if unsupported:
        raise SecurityDisciplineViolation(f"POOL_WHITELIST_HAS_MALFORMED_ENTRIES: count={len(unsupported)}")
    return addresses, pool_ids, digest


@dataclass
class HostGuardrail:
    """系统级与主机安全护栏检测器"""
    disk_threshold_pct: float = 85.0
    root_disk_warn_pct: float = 80.0
    data_disk_warn_pct: float = 85.0
    require_nice_level: int = 19
    mock_disk_used_pct: Optional[float] = None
    mock_data_disk_used_pct: Optional[float] = None
    mock_nice_level: Optional[int] = None
    p4_window_file: Path = field(default_factory=lambda: Path("/data/census_work/P4_WINDOW"))
    data_mount_path: Path = field(default_factory=lambda: Path("/data"))
    mock_p4_checker: Optional[Callable[[], bool]] = None
    p4_window_active: Optional[bool] = None

    def check_p4_window(self) -> Tuple[bool, str]:
        """检查节点 P4 窗口文件是否存在。若处于 P4 窗口则立即拦截挂起"""
        if self.mock_p4_checker is not None:
            active = bool(self.mock_p4_checker())
        elif self.p4_window_active is not None:
            active = bool(self.p4_window_active)
        else:
            try:
                active = self.p4_window_file.exists()
            except Exception as e:
                return False, f"P4_CHECK_FAILED: {e}"
        if active:
            return False, f"P4_WINDOW_ACTIVE: Node-shadow suspended during main P4 high-load window (marker: {self.p4_window_file})"
        return True, "P4_WINDOW_INACTIVE"

    def check_root_disk(self) -> Tuple[bool, float, str]:
        """检查根盘空间使用率。若 >= 85% 立即拦截"""
        if self.mock_disk_used_pct is not None:
            pct = self.mock_disk_used_pct
        else:
            try:
                usage = shutil.disk_usage("/")
                pct = (usage.used / usage.total) * 100.0
            except Exception as e:
                return False, 100.0, f"DISK_CHECK_FAILED: {e}"
        passed = pct < self.disk_threshold_pct
        msg = f"root disk usage {pct:.2f}% (threshold {self.disk_threshold_pct:.2f}%)"
        return passed, pct, msg

    def check_disk_warnings(self) -> Dict[str, Any]:
        """检查根盘 >80% 与数据盘 >85% 告警（PROTOCOL 纪律：告警不替代停止条件）"""
        warnings = []
        root_pct = self.mock_disk_used_pct
        if root_pct is None:
            try:
                u = shutil.disk_usage("/")
                root_pct = (u.used / u.total) * 100.0
            except Exception:
                root_pct = 0.0
        if root_pct >= self.root_disk_warn_pct:
            warnings.append(f"ROOT_DISK_WARNING: usage {root_pct:.2f}% >= {self.root_disk_warn_pct:.2f}%")

        data_pct = self.mock_data_disk_used_pct
        if data_pct is None:
            try:
                if self.data_mount_path.exists():
                    du = shutil.disk_usage(str(self.data_mount_path))
                    data_pct = (du.used / du.total) * 100.0
                else:
                    data_pct = None
            except Exception:
                data_pct = None
        if data_pct is not None and data_pct >= self.data_disk_warn_pct:
            warnings.append(f"DATA_DISK_WARNING: usage {data_pct:.2f}% >= {self.data_disk_warn_pct:.2f}%")

        return {
            "root_disk_usage_pct": root_pct,
            "root_warn": root_pct >= self.root_disk_warn_pct,
            "data_disk_usage_pct": data_pct,
            "data_warn": (data_pct is not None and data_pct >= self.data_disk_warn_pct),
            "warnings": warnings,
            "has_warnings": len(warnings) > 0,
        }

    def check_nice_level(self) -> Tuple[bool, int, str]:
        """检查进程 nice 级别是否已设为最低优先级 (19)"""
        if self.mock_nice_level is not None:
            cur_nice = self.mock_nice_level
        else:
            try:
                cur_nice = os.getpriority(os.PRIO_PROCESS, 0)
            except Exception:
                cur_nice = 0
        passed = cur_nice >= self.require_nice_level
        msg = f"process nice level is {cur_nice} (required >= {self.require_nice_level})"
        return passed, cur_nice, msg

    def check_all(self) -> Tuple[bool, str]:
        # 1. P4 高负荷窗口检测
        p4_ok, p4_msg = self.check_p4_window()
        if not p4_ok:
            return False, p4_msg
        # 2. 根盘空间检测 (< 85%)
        disk_ok, pct, disk_msg = self.check_root_disk()
        if not disk_ok:
            return False, f"DISK_CAPACITY_EXCEEDED: {disk_msg}"
        # 3. 进程 nice 优先级检测 (>= 19)
        nice_ok, cur_nice, nice_msg = self.check_nice_level()
        if not nice_ok:
            return False, f"NICE_LEVEL_INSUFFICIENT: {nice_msg}"
        return True, "GUARDRAILS_PASSED"


@dataclass
class PoolGetterBudget:
    """PoolGetter 只读请求限额与健康监控"""
    max_qps: int = 10
    max_calls_per_block: int = 2
    max_pools_per_batch: int = 64
    timeout_ms: int = 200

    current_block: int = 0
    calls_in_current_block: int = 0
    request_timestamps: List[float] = field(default_factory=list)

    def record_call(self, block_number: int, pool_count: int, now_s: Optional[float] = None) -> Tuple[bool, str]:
        """记录一次 PoolGetter 请求并检查预算"""
        cur_t = time.time() if now_s is None else now_s

        # 换块重置
        if block_number != self.current_block:
            self.current_block = block_number
            self.calls_in_current_block = 0

        # 1. 检查单区块调用次数
        if self.calls_in_current_block >= self.max_calls_per_block:
            return False, f"EXCEEDED_BLOCK_CALL_BUDGET: {self.calls_in_current_block} >= {self.max_calls_per_block} for block {block_number}"

        # 2. 检查单批池数量
        if pool_count > self.max_pools_per_batch:
            return False, f"EXCEEDED_BATCH_SIZE: pool count {pool_count} > max {self.max_pools_per_batch}"

        # 3. 检查滑动窗口 QPS (1秒窗口)
        self.request_timestamps = [t for t in self.request_timestamps if cur_t - t < 1.0]
        if len(self.request_timestamps) >= self.max_qps:
            return False, f"EXCEEDED_QPS_BUDGET: {len(self.request_timestamps)} requests in last 1.0s >= max {self.max_qps}"

        # 准许调用
        self.calls_in_current_block += 1
        self.request_timestamps.append(cur_t)
        return True, "BUDGET_OK"


@dataclass
class PoolStateSnapshot:
    """单个池在特定区块上的只读状态快照"""
    pool_id: str
    block_number: int
    block_hash: str
    pool_type: str  # "V2" or "V3"
    token0: str
    token1: str
    reserve0: int = 0
    reserve1: int = 0
    sqrt_price_x96: int = 0
    tick: int = 0
    liquidity: int = 0
    initialized_ticks: Set[int] = field(default_factory=set)
    inherited_from_parent: bool = False
    inheritance_depth: int = 0
    last_event_block: int = 0
    fee_pips: int = 3000


class DynamicTickRangeCalculator:
    """根据输入规模动态计算所需覆盖的必要 Tick 范围，替代固定 >= 120 规则"""

    @staticmethod
    def calculate_required_tick_span(
        amount_in: int,
        liquidity: int,
        sqrt_price_x96: int,
        current_tick: int,
        safety_multiplier: float = 1.5,
    ) -> Tuple[int, int, int]:
        """
        根据第一性原理近似:
        delta_sqrt_p = (amount_in * 2^96) / liquidity
        delta_tick = ceil( (2 * delta_sqrt_p) / (sqrt_p * ln(1.0001)) ) * safety_multiplier
        返回: (required_min_tick, required_max_tick, delta_tick)
        """
        if liquidity <= 0 or sqrt_price_x96 <= 0:
            # 流动性为空，返回安全退化范围
            return current_tick - 1, current_tick + 1, 1

        delta_sqrt_p = (amount_in * (1 << 96)) / liquidity
        # ln(1.0001) ~ 0.000099995000333
        ln_1_0001 = 0.000099995000333
        factor = (2.0 * delta_sqrt_p) / (sqrt_price_x96 * ln_1_0001)
        raw_delta_tick = math.ceil(factor * safety_multiplier)
        delta_tick = max(2, min(raw_delta_tick, 887272))

        req_min = current_tick - delta_tick
        req_max = current_tick + delta_tick
        return req_min, req_max, delta_tick

    @classmethod
    def verify_tick_coverage(
        cls,
        state: PoolStateSnapshot,
        amount_in: int,
    ) -> Tuple[bool, int, int, str]:
        """
        校验缓存的离散 tick 是否完整覆盖输入规模所需的区间
        返回: (passed, req_min, req_max, reason)
        """
        if state.pool_type != "V3":
            return True, 0, 0, "NOT_V3_POOL"

        req_min, req_max, delta_tick = cls.calculate_required_tick_span(
            amount_in=amount_in,
            liquidity=state.liquidity,
            sqrt_price_x96=state.sqrt_price_x96,
            current_tick=state.tick,
        )

        if not state.initialized_ticks:
            return False, req_min, req_max, f"ZERO_INITIALIZED_TICKS_CACHED: required [{req_min}, {req_max}]"

        min_cached = min(state.initialized_ticks)
        max_cached = max(state.initialized_ticks)

        # 检查边界覆盖：只要缓存的最外侧 initialized tick 覆盖了必要区间
        if min_cached <= req_min and max_cached >= req_max:
            return True, req_min, req_max, f"TICK_COVERAGE_SUFFICIENT: span={delta_tick}, req=[{req_min}, {req_max}], cached=[{min_cached}, {max_cached}]"

        # 若未完全覆盖
        delta_below = req_min - min_cached if min_cached > req_min else 0
        delta_above = max_cached - req_max if max_cached < req_max else 0
        return False, req_min, req_max, (
            f"INSUFFICIENT_TICKS: required [{req_min}, {req_max}] (span={delta_tick}), "
            f"but cached boundary is [{min_cached}, {max_cached}], missing {abs(delta_below) + abs(delta_above)} ticks coverage"
        )


@dataclass
class CanonicalBlock:
    block_number: int
    block_hash: str
    parent_hash: str
    timestamp_ns: int


class ThreePoolConsistencyGate:
    """3-Leg 环路数据准入闸门与状态同步器"""

    def __init__(self, guardrail: Optional[HostGuardrail] = None, budget: Optional[PoolGetterBudget] = None):
        self.guardrail = guardrail or HostGuardrail()
        self.budget = budget or PoolGetterBudget()
        self.canonical_chain: Dict[int, CanonicalBlock] = {}
        self.pool_states: Dict[str, PoolStateSnapshot] = {}
        self.latest_block_number: int = 0
        self.latest_block_hash: str = ""

    def process_new_head(self, block_number: int, block_hash: str, parent_hash: str, timestamp_ns: int) -> Tuple[bool, str]:
        """处理 newHeads 事件，检测 Canonical 链及短分叉 (Reorg)"""
        # 1. 检查主机护栏
        ok, reason = self.guardrail.check_all()
        if not ok:
            return False, f"HOST_GUARDRAIL_FAILED: {reason}"

        # 2. 检测连续性与 Reorg
        if self.latest_block_number > 0 and block_number == self.latest_block_number + 1:
            if parent_hash != self.latest_block_hash:
                # 触发 Reorg
                reorg_msg = f"REORG_DETECTED: block {block_number} parent_hash {parent_hash} != expected {self.latest_block_hash}"
                # 记录但不盲目接收，标记异常
                return False, reorg_msg

        new_block = CanonicalBlock(
            block_number=block_number,
            block_hash=block_hash,
            parent_hash=parent_hash,
            timestamp_ns=timestamp_ns,
        )
        self.canonical_chain[block_number] = new_block
        self.latest_block_number = block_number
        self.latest_block_hash = block_hash

        # 3. 父状态继承：对所有已存在但未在新区块发生事件的池，推进其状态版本
        for pool_id, old_state in list(self.pool_states.items()):
            if old_state.block_number < block_number:
                inherited = PoolStateSnapshot(
                    pool_id=old_state.pool_id,
                    block_number=block_number,
                    block_hash=block_hash,
                    pool_type=old_state.pool_type,
                    token0=old_state.token0,
                    token1=old_state.token1,
                    reserve0=old_state.reserve0,
                    reserve1=old_state.reserve1,
                    sqrt_price_x96=old_state.sqrt_price_x96,
                    tick=old_state.tick,
                    liquidity=old_state.liquidity,
                    initialized_ticks=set(old_state.initialized_ticks),
                    inherited_from_parent=True,
                    inheritance_depth=old_state.inheritance_depth + (block_number - old_state.block_number),
                    last_event_block=old_state.last_event_block,
                    fee_pips=old_state.fee_pips,
                )
                self.pool_states[pool_id] = inherited

        return True, "BLOCK_ACCEPTED"

    def update_pool_from_event(
        self,
        pool_id: str,
        block_number: int,
        block_hash: str,
        pool_type: str,
        token0: str,
        token1: str,
        reserve0: int = 0,
        reserve1: int = 0,
        sqrt_price_x96: int = 0,
        tick: int = 0,
        liquidity: int = 0,
        ticks_initialized: Optional[Set[int]] = None,
        fee_pips: int = 3000,
    ) -> Tuple[bool, str]:
        """由受控 PoolGetter 根据链上真实日志更新池最新状态"""
        # 验证 block_hash 必须与当前 canonical 头部对齐
        if block_hash != self.latest_block_hash:
            return False, f"INCONSISTENT_BLOCK_HASH: pool update block_hash {block_hash} != canonical {self.latest_block_hash}"

        self.pool_states[pool_id] = PoolStateSnapshot(
            pool_id=pool_id,
            block_number=block_number,
            block_hash=block_hash,
            pool_type=pool_type,
            token0=token0,
            token1=token1,
            reserve0=reserve0,
            reserve1=reserve1,
            sqrt_price_x96=sqrt_price_x96,
            tick=tick,
            liquidity=liquidity,
            initialized_ticks=set(ticks_initialized or []),
            inherited_from_parent=False,
            inheritance_depth=0,
            last_event_block=block_number,
            fee_pips=fee_pips,
        )
        return True, "POOL_UPDATED"

    def evaluate_three_leg_gate(
        self,
        pools: List[str],
        amount_in: int,
        target_block_hash: Optional[str] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        三池同 Hash 刚性校验与动态必要 Tick 范围核查准入闸门
        """
        meta: Dict[str, Any] = {
            "pools": pools,
            "target_hash": target_block_hash or self.latest_block_hash,
            "block_number": self.latest_block_number,
            "failure_reason": None,
        }

        # 1. 数量必须为 3
        if len(pools) != 3:
            meta["failure_reason"] = f"INVALID_POOL_COUNT: expected 3, got {len(pools)}"
            return False, "INVALID_POOL_COUNT", meta

        # 2. 检查主机护栏
        h_ok, h_reason = self.guardrail.check_all()
        if not h_ok:
            meta["failure_reason"] = f"HOST_GUARDRAIL_FAILED: {h_reason}"
            return False, "HOST_GUARDRAIL_FAILED", meta

        expected_hash = target_block_hash or self.latest_block_hash
        states: List[PoolStateSnapshot] = []

        # 3. 检查三池是否存在以及是否同 Hash
        for p_id in pools:
            if p_id not in self.pool_states:
                meta["failure_reason"] = f"POOL_STATE_MISSING: pool {p_id} not found in state store"
                return False, "POOL_STATE_MISSING", meta

            st = self.pool_states[p_id]
            # 严格同 hash 校验
            if st.block_hash != expected_hash:
                meta["failure_reason"] = f"INCONSISTENT_BLOCK_HASH: pool {p_id} hash {st.block_hash} != expected {expected_hash}"
                return False, "INCONSISTENT_BLOCK_HASH", meta

            # 继承深度保鲜护栏检查 (上限 500 块)
            if st.inherited_from_parent and st.inheritance_depth > 500:
                meta["failure_reason"] = f"STALE_INHERITANCE: pool {p_id} depth {st.inheritance_depth} > max 500"
                return False, "STALE_INHERITANCE", meta

            states.append(st)

        # 4. 检查各池动态必要 Tick 范围
        for st in states:
            if st.pool_type == "V3":
                t_ok, r_min, r_max, t_reason = DynamicTickRangeCalculator.verify_tick_coverage(st, amount_in)
                if not t_ok:
                    meta["failure_reason"] = f"INSUFFICIENT_TICKS: pool {st.pool_id} {t_reason}"
                    return False, "INSUFFICIENT_TICKS", meta

        meta["gate_status"] = "PASSED"
        meta["all_hashes_matched"] = True
        return True, "ELIGIBLE", meta


@dataclass
class CandidatePhaseTimingRecord:
    """符合 Schema 的候选记录实体"""
    candidate_id: str
    block_number: int
    block_hash: str
    route_id: str
    pools: List[str]
    tokens: List[str]
    amount_in: str
    gross_profit_qb: str
    timing_ns: Dict[str, int]
    eligibility_status: str
    rejection_detail: str = ""
    qb_state_hash: str = ""
    qb1_state_hash: Optional[str] = None
    qb1_eval_gross_profit: Optional[str] = None
    simulated_fill_result: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "block_number": self.block_number,
            "block_hash": self.block_hash,
            "route_id": self.route_id,
            "pools": self.pools,
            "tokens": self.tokens,
            "amount_in": self.amount_in,
            "gross_profit_qb": self.gross_profit_qb,
            "timing_ns": self.timing_ns,
            "eligibility": {
                "is_eligible": self.eligibility_status == "ELIGIBLE",
                "status_code": self.eligibility_status,
                "rejection_detail": self.rejection_detail,
            },
            "states": {
                "qb_state_hash": self.qb_state_hash,
                "qb1_state_hash": self.qb1_state_hash,
                "pools": self.pools,
            },
            "qb1_outcome": {
                "gross_profit": self.qb1_eval_gross_profit,
                "simulated_fill_result": self.simulated_fill_result,
            } if self.simulated_fill_result is not None else None,
        }


class PoolGetterDecoder:
    """
    链上只读 Getter 真实解码器
    覆盖 Uniswap V2 getReserves, Uniswap V3 slot0/liquidity/fee
    若 ABI 不匹配或数据畸形，显式报错并标记 UNKNOWN，绝不捏造数据。
    """
    SEL_GET_RESERVES = "0x0902f1ac"
    SEL_SLOT0 = "0x3850c7bd"
    SEL_LIQUIDITY = "0x1a6842f4"
    SEL_FEE = "0xddca3f43"

    @staticmethod
    def decode_v2_reserves(hex_data: str) -> Tuple[int, int, int]:
        clean = hex_data[2:] if hex_data.startswith("0x") else hex_data
        if len(clean) < 192:
            raise ValueError(f"HEX_TOO_SHORT: Expected at least 192 hex chars for reserves, got {len(clean)}")
        r0 = int(clean[0:64], 16)
        r1 = int(clean[64:128], 16)
        ts = int(clean[128:192], 16)
        return r0, r1, ts

    @staticmethod
    def decode_v3_slot0(hex_data: str) -> Dict[str, Any]:
        clean = hex_data[2:] if hex_data.startswith("0x") else hex_data
        if len(clean) < 64:
            raise ValueError(f"HEX_TOO_SHORT: Expected at least 64 hex chars for slot0, got {len(clean)}")
        if len(clean) >= 128:
            sqrt_price_x96 = int(clean[0:64], 16)
            raw_tick = int(clean[64:128], 16)
            if raw_tick >= (1 << 255):
                tick = raw_tick - (1 << 256)
            elif raw_tick >= (1 << 23):
                tick = raw_tick - (1 << 24)
            else:
                tick = raw_tick
        else:
            val = int(clean[0:64], 16)
            sqrt_price_x96 = val & ((1 << 160) - 1)
            raw_tick = (val >> 160) & 0xFFFFFF
            if raw_tick >= (1 << 23):
                tick = raw_tick - (1 << 24)
            else:
                tick = raw_tick
        return {"sqrt_price_x96": sqrt_price_x96, "tick": tick}

    @staticmethod
    def decode_v3_liquidity(hex_data: str) -> int:
        clean = hex_data[2:] if hex_data.startswith("0x") else hex_data
        if len(clean) < 64:
            raise ValueError(f"HEX_TOO_SHORT: Expected at least 64 hex chars for liquidity, got {len(clean)}")
        return int(clean[0:64], 16)

    @staticmethod
    def decode_v3_fee(hex_data: str) -> int:
        clean = hex_data[2:] if hex_data.startswith("0x") else hex_data
        if len(clean) < 64:
            raise ValueError(f"HEX_TOO_SHORT: Expected at least 64 hex chars for fee, got {len(clean)}")
        return int(clean[0:64], 16)


@dataclass
class HeadLagGuardrail:
    """头部延迟时钟护栏与连续性监控"""
    max_head_lag_s: float = 2.0
    continuous_mismatch_threshold_s: float = 30.0
    mock_now_s: Optional[float] = None
    continuous_mismatch_start_s: Optional[float] = None

    def check_head_lag(
        self,
        block_timestamp_s: float,
        current_time_s: Optional[float] = None,
    ) -> Tuple[bool, float, bool, str]:
        """
        检查单块头部延迟与连续失配护栏
        返回: (block_lag_ok, lag_s, terminate_session, msg)
        - block_lag_ok: 单块 lag 是否在容忍范围内 (<= max_head_lag_s)。若超限则应丢弃该块
        - lag_s: 当前区块延迟秒数
        - terminate_session: 连续失配持续时长是否达到或超过阈值 (>= 30.0s)，若达到必须退出整个会话
        - msg: 护栏判定描述信息
        """
        now_s = current_time_s if current_time_s is not None else (self.mock_now_s if self.mock_now_s is not None else time.time())
        lag = now_s - block_timestamp_s
        block_lag_ok = lag <= self.max_head_lag_s

        if not block_lag_ok:
            if self.continuous_mismatch_start_s is None:
                self.continuous_mismatch_start_s = now_s
            mismatch_duration = now_s - self.continuous_mismatch_start_s
            terminate_session = mismatch_duration >= self.continuous_mismatch_threshold_s
            msg = (
                f"head lag is {lag:.2f}s (threshold {self.max_head_lag_s:.2f}s); "
                f"continuous mismatch duration {mismatch_duration:.2f}s (threshold {self.continuous_mismatch_threshold_s:.2f}s)"
            )
            return False, lag, terminate_session, msg
        else:
            self.continuous_mismatch_start_s = None
            msg = f"head lag is {lag:.2f}s (threshold {self.max_head_lag_s:.2f}s)"
            return True, lag, False, msg


@dataclass
class CloseoutSummary:
    """退场关闭审计证据总结"""
    reason: str
    exit_code: int
    total_frames_received: int
    newheads_received: int
    logs_received: int
    eth_calls_sent: int
    eth_calls_succeeded: int
    eth_calls_failed: int
    disconnect_count: int
    budget_exceeded_blocks: int
    head_lag_violations: int
    blocks_processed: int
    start_time_ns: int
    end_time_ns: int
    duration_s: float
    data_sha256: str
    is_mock_fixture: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reason": self.reason,
            "exit_code": self.exit_code,
            "total_frames_received": self.total_frames_received,
            "newheads_received": self.newheads_received,
            "logs_received": self.logs_received,
            "eth_calls_sent": self.eth_calls_sent,
            "eth_calls_succeeded": self.eth_calls_succeeded,
            "eth_calls_failed": self.eth_calls_failed,
            "disconnect_count": self.disconnect_count,
            "budget_exceeded_blocks": self.budget_exceeded_blocks,
            "head_lag_violations": self.head_lag_violations,
            "blocks_processed": self.blocks_processed,
            "timing": {
                "start_time_ns": self.start_time_ns,
                "end_time_ns": self.end_time_ns,
                "duration_s": self.duration_s,
            },
            "evidence": {
                "data_sha256": self.data_sha256,
                "source_attribute": "FIXTURE" if self.is_mock_fixture else "LIVE_WS_8548",
            },
        }


class FakeWsTransport:
    """离线测试专用的 Fake WebSocket 传输通道，严禁变真实"""
    def __init__(self, scripted_messages: Optional[List[Dict[str, Any]]] = None):
        self.scripted_messages = scripted_messages or []
        self.sent_messages: List[Dict[str, Any]] = []
        self.closed = False
        self._msg_index = 0

    async def send(self, msg_str: str) -> None:
        payload = json.loads(msg_str)
        self.sent_messages.append(payload)

    async def recv(self) -> str:
        if self._msg_index >= len(self.scripted_messages):
            self.closed = True
            raise EOFError("Fake WS script finished")
        item = self.scripted_messages[self._msg_index]
        self._msg_index += 1
        await asyncio.sleep(0.001)
        return json.dumps(item)

    async def close(self) -> None:
        self.closed = True


class NitroWSShadowCollector:
    """
    Nitro 8548 单 WebSocket 多路复用实时采集器与门禁引擎
    功能：
    - 单连接同时订阅 newHeads 和 logs
    - 在相同连接上按需执行只读 RPC（如 slot0 / reserves 批量读取）
    - 顺序请求 ID / 订阅 ID 跟踪、断线统计与最终 Closeout 凭据
    - 节点 0 磁盘写：仅向 stdout 输出 JSONL，stderr 打印脱敏计数
    """
    def __init__(
        self,
        ws_url: str = "ws://127.0.0.1:8548",
        guardrail: Optional[HostGuardrail] = None,
        lag_guard: Optional[HeadLagGuardrail] = None,
        budget: Optional[PoolGetterBudget] = None,
        gate: Optional[ThreePoolConsistencyGate] = None,
        is_mock_fixture: bool = False,
        stream_to_stdout: bool = True,
        transport: Optional[Any] = None,
        pool_address_whitelist: Optional[List[str]] = None,
        pool_ids: Optional[List[str]] = None,
        whitelist_sha256: Optional[str] = None,
        segment_id: Optional[str] = None,
        clock_epoch_id: Optional[str] = None,
        clock_host_id: Optional[str] = None,
        g2_diagnostic_compare: bool = False,
    ):
        self.ws_url = validate_nitro_ws_endpoint(ws_url) if not is_mock_fixture else ws_url
        self.guardrail = guardrail or HostGuardrail()
        self.lag_guard = lag_guard or HeadLagGuardrail()
        self.budget = budget or PoolGetterBudget()
        self.gate = gate or ThreePoolConsistencyGate(guardrail=self.guardrail, budget=self.budget)
        self.is_mock_fixture = is_mock_fixture
        self.stream_to_stdout = stream_to_stdout
        self.transport = transport

        # 统一时钟身份与段绑定 (与 G3 规范对齐)
        self.segment_id = segment_id or f"seg_{int(time.time())}_{time.time_ns() % 1000000}"
        self.clock_epoch_id = clock_epoch_id or f"epoch_{time.time_ns()}_{os.getpid()}"
        self.clock_host_id = clock_host_id or ("ubuntu@18.191.158.48" if not is_mock_fixture else "fixture_node")
        self.g2_diagnostic_compare = bool(g2_diagnostic_compare)
        self.health_healthy = True
        self.health_epoch = 0
        self.health_unhealthy_since_mono_ns: Optional[int] = None
        self.g2_tracker = TouchWindowTracker()
        self.g2_canonical_heads: Dict[int, str] = {}
        self.g2_canonical_heads_info: Dict[int, Dict[str, Any]] = {}
        self.g2_terminal_event: Optional[asyncio.Event] = None
        self.g2_job_task: Optional[asyncio.Task] = None
        self.g2_last_rpc_mono = 0.0
        self.g2_rpc_count = 0
        self.g2_min_rpc_interval_s = 0.0
        self.g2_rpc_timeout_s = 2.0
        self.g2_terminal_timeout_s = 5.0
        self.clock_identity = {
            "source": "node_monotonic",
            "host_id": self.clock_host_id,
            "epoch_id": self.clock_epoch_id,
        }
        self.ready_emitted = False
        self.last_heartbeat_mono_s = 0.0

        # 订阅地址白名单 (绝不全链订阅)
        raw_wl = list(pool_address_whitelist or [])
        if not raw_wl and is_mock_fixture:
            raw_wl = ["0x" + "1" * 40, "0x" + "2" * 40, "0x" + "3" * 40]
        if not raw_wl:
            raise SecurityDisciplineViolation("FORMAL_POOL_WHITELIST_REQUIRED: no default pool addresses are permitted")
        for addr in raw_wl:
            if not (isinstance(addr, str) and addr.startswith("0x") and len(addr) == 42):
                raise SecurityDisciplineViolation(f"INVALID_WHITELIST_ADDRESS: {addr!r}")
        self.pool_address_whitelist = raw_wl
        self.pool_ids = list(pool_ids or [])
        self.whitelist_sha256 = whitelist_sha256

        # 序列与状态计数
        self.request_id_seq: int = 1
        self.frames_received_total: int = 0
        self.newheads_received: int = 0
        self.logs_received: int = 0
        self.eth_calls_sent: int = 0
        self.eth_calls_succeeded: int = 0
        self.eth_calls_failed: int = 0
        self.disconnect_count: int = 0
        self.budget_exceeded_blocks: int = 0
        self.head_lag_violations: int = 0
        self.blocks_processed: int = 0

        # 订阅映射与乱序 ID 追踪
        self.sub_id_to_topic: Dict[str, str] = {}
        self.topic_to_sub_id: Dict[str, str] = {}
        self.pending_subscriptions: Dict[int, str] = {}
        self.pending_rpc: Dict[int, asyncio.Future] = {}

        # 数据流哈希累加器（保证证据链完整）
        self.hasher = hashlib.sha256()
        self.start_time_ns: int = 0
        self.end_time_ns: int = 0
        self.closeout_summary: Optional[CloseoutSummary] = None

    def emit_jsonl(self, record: Dict[str, Any]) -> None:
        """输出单行 JSONL 到 stdout 并累加 SHA256，绝不写节点磁盘"""
        if "stream_id" not in record:
            record["stream_id"] = self.segment_id
        if "segment_id" not in record:
            record["segment_id"] = self.segment_id
        if "clock_identity" not in record:
            record["clock_identity"] = self.clock_identity
        line = json.dumps(record, sort_keys=True)
        self.hasher.update(line.encode("utf-8"))
        if self.stream_to_stdout:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def _record_health_observation(self, *, healthy: bool, source: str,
                                   lag_s: float, mono_ns: int,
                                   block_number: Optional[int] = None,
                                   block_hash: Optional[str] = None) -> None:
        if healthy == self.health_healthy:
            return
        self.health_healthy = healthy
        self.health_epoch += 1
        if not healthy:
            self.health_unhealthy_since_mono_ns = mono_ns
            if self.g2_tracker.active is not None:
                active = self.g2_tracker.active
                active["health_invalidated"] = True
                active["health_invalidated_reason"] = "HEAD_LAG_THRESHOLD_EXCEEDED"
                active["health_boundary_mono_ns"] = mono_ns
                self.emit_jsonl({
                    "type": "G2_DIAGNOSTIC_HEALTH_INVALIDATE",
                    "mode": "DIAGNOSTIC_COMPARE_ONLY",
                    "segment_id": self.segment_id,
                    "block_number": active["block_number"],
                    "block_hash": active["block_hash"],
                    "reason": "HEAD_LAG_THRESHOLD_EXCEEDED",
                    "source": source,
                    "observed_lag_s": lag_s,
                    "max_head_lag_s": self.lag_guard.max_head_lag_s,
                    "continuous_mismatch_threshold_s": self.lag_guard.continuous_mismatch_threshold_s,
                    "invalidated_case_ids": list(active.get("expected_case_ids", [])),
                    "mono_ns": mono_ns,
                    "formal_candidate_qualified": False,
                    "qualification": "UNKNOWN",
                })
        else:
            self.health_unhealthy_since_mono_ns = None
        self.emit_jsonl({
            "type": "HEALTH_GUARDRAIL_TRANSITION",
            "segment_id": self.segment_id,
            "status": "HEALTHY" if healthy else "UNHEALTHY",
            "source": source,
            "observed_lag_s": lag_s,
            "max_head_lag_s": self.lag_guard.max_head_lag_s,
            "continuous_mismatch_threshold_s": self.lag_guard.continuous_mismatch_threshold_s,
            "health_epoch": self.health_epoch,
            "block_number": block_number,
            "block_hash": block_hash,
            "mono_ns": mono_ns,
        })

    def log_stderr(self, msg: str) -> None:
        """脱敏状态与计数输出到 stderr"""
        sys.stderr.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ')}] {msg}\n")
        sys.stderr.flush()

    async def _send_rpc(self, ws: Any, method: str, params: list) -> int:
        guard_shadow_rpc_method(method, params)
        req_id = self.request_id_seq
        self.request_id_seq += 1
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }
        fut = asyncio.get_running_loop().create_future()
        self.pending_rpc[req_id] = fut
        await ws.send(json.dumps(payload))
        return req_id

    async def subscribe_new_heads(self, ws: Any) -> int:
        req_id = await self._send_rpc(ws, "eth_subscribe", ["newHeads"])
        self.pending_subscriptions[req_id] = "newHeads"
        return req_id

    async def subscribe_logs(self, ws: Any, addresses: Optional[List[str]] = None) -> int:
        target_addrs = addresses if addresses is not None else self.pool_address_whitelist
        if not target_addrs:
            raise SecurityDisciplineViolation(
                "SUBSCRIBE_LOGS_REQUIRES_WHITELIST_ADDRESSES: Empty addresses forbidden. Full-chain logs subscription is strictly disallowed."
            )
        for addr in target_addrs:
            if not (isinstance(addr, str) and addr.startswith("0x") and len(addr) == 42):
                raise SecurityDisciplineViolation(f"INVALID_WHITELIST_ADDRESS: {addr!r}")
        req_id = await self._send_rpc(ws, "eth_subscribe", ["logs", {"address": target_addrs}])
        self.pending_subscriptions[req_id] = "logs"
        return req_id

    async def call_readonly_eth_call(self, ws: Any, to_addr: str, calldata: str, block_ref: str = "latest") -> str:
        """在相同 WS 连接上发起只读 eth_call"""
        self.eth_calls_sent += 1
        req_id = await self._send_rpc(ws, "eth_call", [{"to": to_addr, "data": calldata}, block_ref])
        try:
            res = await asyncio.wait_for(self.pending_rpc[req_id], timeout=0.2)
            self.eth_calls_succeeded += 1
            return str(res)
        except Exception as e:
            self.eth_calls_failed += 1
            raise e
        finally:
            self.pending_rpc.pop(req_id, None)

    async def _g2_rpc(self, ws: Any, method: str, params: list,
                      case_id: str, phase: str,
                      phase_block_number: int, phase_block_hash: str) -> Any:
        """One read-only diagnostic request over this collector's existing WS."""
        guard_shadow_rpc_method(method, params)
        delay = self.g2_min_rpc_interval_s - (time.monotonic() - self.g2_last_rpc_mono)
        if delay > 0:
            await asyncio.sleep(delay)
        request_mono_ns = time.monotonic_ns()
        req_id = await self._send_rpc(ws, method, params)
        self.g2_last_rpc_mono = time.monotonic()
        self.g2_rpc_count += 1
        try:
            result = await asyncio.wait_for(self.pending_rpc[req_id], timeout=self.g2_rpc_timeout_s)
            response_mono_ns = time.monotonic_ns()
            response_text = json.dumps(result, sort_keys=True, separators=(",", ":"))
            response_digest = hashlib.sha256(response_text.encode("utf-8")).hexdigest()
            response_record: Dict[str, Any] = {
                "type": "G2_DIAGNOSTIC_RPC", "mode": "DIAGNOSTIC_COMPARE_ONLY",
                "segment_id": self.segment_id, "request_id": req_id, "case_id": case_id,
                "clock_identity": self.clock_identity,
                "phase": phase, "method": method, "params": params,
                "phase_block_number": phase_block_number,
                "phase_block_hash": phase_block_hash.lower(),
                "request_mono_ns": request_mono_ns, "response_mono_ns": response_mono_ns,
                "elapsed_ms": (response_mono_ns - request_mono_ns) / 1_000_000,
                "response_sha256": response_digest,
                "response_bytes": len(response_text.encode("utf-8")),
                "formal_candidate_qualified": False, "qualification": "UNKNOWN",
            }
            if method in ("eth_call", "eth_getBlockByNumber", "eth_getCode"):
                response_record["response_raw"] = result
            self.emit_jsonl(response_record)
            return result
        except Exception as exc:
            error_mono_ns = time.monotonic_ns()
            rpc_error = getattr(exc, "error_payload", None)
            error_record: Dict[str, Any] = {
                "type": "G2_DIAGNOSTIC_RPC", "mode": "DIAGNOSTIC_COMPARE_ONLY",
                "segment_id": self.segment_id, "request_id": req_id, "case_id": case_id,
                "clock_identity": self.clock_identity,
                "phase": phase, "method": method, "params": params,
                "phase_block_number": phase_block_number,
                "phase_block_hash": phase_block_hash.lower(),
                "request_mono_ns": request_mono_ns, "error_mono_ns": error_mono_ns,
                "elapsed_ms": (error_mono_ns - request_mono_ns) / 1_000_000,
                "error": f"{type(exc).__name__}:{exc}", "response_raw": rpc_error,
                "formal_candidate_qualified": False, "qualification": "UNKNOWN",
            }
            if rpc_error is not None:
                error_bytes = json.dumps(rpc_error, sort_keys=True, separators=(",", ":")).encode("utf-8")
                error_record["response_sha256"] = hashlib.sha256(error_bytes).hexdigest()
                error_record["response_bytes"] = len(error_bytes)
            self.emit_jsonl({
                **error_record,
            })
            raise
        finally:
            self.pending_rpc.pop(req_id, None)

    async def _execute_g2_case(self, ws: Any, candidate: Dict[str, Any], phase: str,
                              head_number: int, head_hash: str) -> Dict[str, Any]:
        candidate = dict(candidate)
        candidate.setdefault("schema", "g2-exact-ring-candidate/1")
        candidate.setdefault("chain_id", "0x1237")
        candidate.setdefault(
            "candidate_id",
            f"{self.segment_id}:{head_number}:{candidate.get('route_id')}:{candidate.get('amount_in_weth')}",
        )
        stable_case_id = candidate["candidate_id"]
        candidate["head"] = {"number": hex(head_number), "hash": head_hash.lower()}
        plan = build_request(candidate)
        rpc_start = self.g2_rpc_count
        started_mono_ns = time.monotonic_ns()
        started_health_epoch = self.health_epoch
        started_healthy = self.health_healthy
        call_result: Optional[str] = None
        status = "RPC_ERROR"
        error = None
        gross_delta: Optional[str] = None
        initial_weth: Optional[str] = None
        final_weth: Optional[str] = None
        try:
            if not started_healthy:
                raise RuntimeError("HEALTH_GUARDRAIL_UNHEALTHY")
            for request in plan["rpc_methods"]:
                if not self.health_healthy:
                    raise RuntimeError("HEALTH_GUARDRAIL_UNHEALTHY")
                result = await self._g2_rpc(
                    ws, request["method"], request["params"], stable_case_id, phase,
                    head_number, head_hash,
                )
                if "must_match_hash" in request:
                    if not isinstance(result, dict) or str(result.get("hash", "")).lower() != request["must_match_hash"].lower():
                        raise ValueError("PINNED_BLOCK_HASH_MISMATCH")
                if "must_match_sha256" in request:
                    if not isinstance(result, str) or not result.startswith("0x"):
                        raise ValueError("POOL_CODE_RESPONSE_INVALID")
                    try:
                        code_hash = hashlib.sha256(bytes.fromhex(result[2:])).hexdigest()
                    except ValueError as exc:
                        raise ValueError("POOL_CODE_RESPONSE_INVALID_HEX") from exc
                    if code_hash != request["must_match_sha256"] or code_hash != POOL_RUNTIME_SHA256:
                        raise ValueError("POOL_RUNTIME_SHA256_MISMATCH")
                if request["method"] == "eth_call":
                    if not isinstance(result, str) or not result.startswith("0x"):
                        raise ValueError("UNSIGNED_ETH_CALL_RESPONSE_INVALID")
                    call_result = result
            if call_result is None:
                raise ValueError("UNSIGNED_ETH_CALL_RESULT_MISSING")
            decoded = decode_g2_exact_ring_result(call_result, int(candidate["amount_in_weth"]))
            initial_weth = str(decoded["initial_weth"])
            final_weth = str(decoded["final_weth"])
            gross_delta = str(decoded["gross_delta_wei"])
            status = "UNSIGNED_ETH_CALL_OK"
        except Exception as exc:
            error = f"{type(exc).__name__}:{exc}"
        if started_health_epoch != self.health_epoch or not self.health_healthy:
            status = "INVALIDATED_HEALTH_BOUNDARY"
            error = error or "HEALTH_GUARDRAIL_BOUNDARY_CROSSED_DURING_PHASE"
        active = self.g2_tracker.active
        completed_mono_ns = time.monotonic_ns()
        row = {
            "type": "G2_DIAGNOSTIC_CASE", "mode": "DIAGNOSTIC_COMPARE_ONLY",
            "segment_id": self.segment_id, "block_number": head_number,
            "case_id": stable_case_id,
            "clock_identity": self.clock_identity,
            "block_hash": head_hash.lower(), "route_id": candidate["route_id"],
            "phase_block_number": head_number,
            "phase_block_hash": head_hash.lower(),
            "amount_in_weth": candidate["amount_in_weth"], "phase": phase,
            "initial_weth": initial_weth, "final_weth": final_weth,
            "status": status, "gross_delta_wei": gross_delta,
            "started_mono_ns": started_mono_ns, "completed_mono_ns": completed_mono_ns,
            "log_receive_mono_ns": active.get("log_receive_mono_ns") if active else None,
            "laterhead_mono_ns": active.get("laterhead_mono_ns") if active else None,
            "rpc_count": self.g2_rpc_count - rpc_start, "error": error,
            "health_epoch_start": started_health_epoch,
            "health_epoch_end": self.health_epoch,
            "health_valid": status != "INVALIDATED_HEALTH_BOUNDARY",
            "formal_candidate_qualified": False, "qualification": "UNKNOWN",
        }
        self.g2_tracker.record_case(
            case_id=stable_case_id, phase=phase, status=status,
            gross_delta_wei=gross_delta, completed_mono_ns=completed_mono_ns,
            rpc_count=self.g2_rpc_count - rpc_start, error=error,
            phase_block_number=head_number, phase_block_hash=head_hash.lower(),
        )
        self.emit_jsonl(row)
        return row

    async def _run_g2_window(self, ws: Any, plan: Dict[str, Any]) -> None:
        """Run four pinned qb calls, wait for same-WS qb+1, then four terminal calls."""
        assert self.g2_tracker.active is not None
        active = self.g2_tracker.active
        block_number, block_hash = active["block_number"], active["block_hash"]
        for case in plan["cases"]:
            candidate = dict(case["candidate"])
            candidate["candidate_id"] = case["candidate_id"]
            await self._execute_g2_case(ws, candidate, "qb", block_number, block_hash)

        terminal = None
        if self.g2_terminal_event is not None:
            try:
                await asyncio.wait_for(self.g2_terminal_event.wait(), timeout=self.g2_terminal_timeout_s)
                if self.g2_tracker.active is not None:
                    terminal = self.g2_tracker.active["next_head_terminal"]
            except asyncio.TimeoutError:
                terminal = None
        if terminal is None:
            for case in plan["cases"]:
                candidate = case["candidate"]
                now_ns = time.monotonic_ns()
                active = self.g2_tracker.active
                row = {
                    "type": "G2_DIAGNOSTIC_CASE", "mode": "DIAGNOSTIC_COMPARE_ONLY",
                    "segment_id": self.segment_id, "block_number": block_number + 1,
                    "case_id": candidate["candidate_id"],
                    "phase_block_number": block_number + 1,
                    "phase_block_hash": None,
                    "block_hash": None, "route_id": candidate["route_id"],
                    "amount_in_weth": candidate["amount_in_weth"], "phase": "qb_plus_1",
                    "status": "DROPPED_TERMINAL_NOT_OBSERVED", "gross_delta_wei": None,
                    "started_mono_ns": now_ns, "completed_mono_ns": now_ns, "rpc_count": 0,
                    "log_receive_mono_ns": active.get("log_receive_mono_ns") if active else None,
                    "laterhead_mono_ns": active.get("laterhead_mono_ns") if active else None,
                    "error": "SAME_WS_NEXT_HEAD_TERMINAL_TIMEOUT", "formal_candidate_qualified": False,
                    "qualification": "UNKNOWN", "health_valid": False,
                }
                self.g2_tracker.record_case(
                    case_id=candidate["candidate_id"], phase="qb_plus_1", status=row["status"],
                    gross_delta_wei=None, completed_mono_ns=now_ns, rpc_count=0, error=row["error"],
                    phase_block_number=block_number + 1, phase_block_hash=None,
                )
                self.emit_jsonl(row)
        else:
            for case in plan["cases"]:
                candidate = dict(case["candidate"])
                candidate["candidate_id"] = case["candidate_id"]
                await self._execute_g2_case(
                    ws, candidate, "qb_plus_1", terminal["number"], terminal["hash"]
                )
        closed = self.g2_tracker.close_window(time.monotonic_ns())
        closed["terminal_observed"] = terminal is not None
        closed["health_valid"] = not bool(closed.get("health_invalidated"))
        self.emit_jsonl({"type": "G2_DIAGNOSTIC_CLOSEOUT", **closed})
        self.g2_terminal_event = None
        self.g2_job_task = None

    async def run_collector_loop(
        self,
        max_duration_s: float = 1800.0,
        max_blocks: Optional[int] = None,
    ) -> CloseoutSummary:
        self.start_time_ns = time.time_ns()
        closeout_reason = "NORMAL_COMPLETION"
        exit_code = 0

        self.log_stderr(
            f"Collector startup: endpoint={self.ws_url}, mode={'FIXTURE' if self.is_mock_fixture else 'LIVE'}, "
            f"duration_limit={max_duration_s}s, block_limit={max_blocks}, "
            f"whitelist_sha256={self.whitelist_sha256 or 'FIXTURE_ONLY'}, "
            f"address_count={len(self.pool_address_whitelist)}, pool_id_count={len(self.pool_ids)}, pool_id_support=UNSUPPORTED"
        )

        # 0. 启动前护栏检测
        guard_ok, guard_msg = self.guardrail.check_all()
        if not guard_ok:
            closeout_reason = f"STARTUP_GUARDRAIL_FAILED: {guard_msg}"
            exit_code = 85
            self.end_time_ns = time.time_ns()
            self._finalize_closeout(closeout_reason, exit_code)
            return self.closeout_summary  # type: ignore

        deadline = time.monotonic() + max_duration_s

        try:
            if self.is_mock_fixture:
                if self.transport is None:
                    raise SecurityDisciplineViolation(
                        "FIXTURE_MODE_REQUIRES_EXPLICIT_TRANSPORT: is_mock_fixture=True requires explicit mock transport. "
                        "Implicit fallback to real socket connection is strictly prohibited."
                    )
                ws = self.transport
                await self._drive_ws_session(ws, deadline, max_blocks)
            else:
                validate_nitro_ws_endpoint(self.ws_url)
                import websockets  # 惰性载入
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as ws:
                    await self._drive_ws_session(ws, deadline, max_blocks)
        except EOFError:
            self.disconnect_count += 1
            closeout_reason = "TRANSPORT_EOF_REACHED"
            self.emit_jsonl({
                "type": "GAP",
                "stream_id": self.segment_id,
                "segment_id": self.segment_id,
                "clock_identity": self.clock_identity,
                "mono_ns": time.monotonic_ns(),
                "wall_ns": time.time_ns(),
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
                "gap_reason": "TRANSPORT_EOF_REACHED",
            })
        except asyncio.CancelledError:
            closeout_reason = "CANCELLED"
            exit_code = 130
            self.emit_jsonl({
                "type": "GAP",
                "stream_id": self.segment_id,
                "segment_id": self.segment_id,
                "clock_identity": self.clock_identity,
                "mono_ns": time.monotonic_ns(),
                "wall_ns": time.time_ns(),
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
                "gap_reason": "TASK_CANCELLED",
            })
            raise
        except asyncio.TimeoutError:
            closeout_reason = "SESSION_DURATION_BUDGET_EXPIRED"
        except SecurityDisciplineViolation as sdv:
            closeout_reason = f"SECURITY_VIOLATION: {sdv}"
            exit_code = 86
            self.emit_jsonl({
                "type": "GAP",
                "stream_id": self.segment_id,
                "segment_id": self.segment_id,
                "clock_identity": self.clock_identity,
                "mono_ns": time.monotonic_ns(),
                "wall_ns": time.time_ns(),
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
                "gap_reason": f"SECURITY_VIOLATION: {sdv}",
            })
        except Exception as ex:
            closeout_reason = f"ABNORMAL_EXIT: {type(ex).__name__}: {ex}"
            exit_code = 1
            self.emit_jsonl({
                "type": "GAP",
                "stream_id": self.segment_id,
                "segment_id": self.segment_id,
                "clock_identity": self.clock_identity,
                "mono_ns": time.monotonic_ns(),
                "wall_ns": time.time_ns(),
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
                "gap_reason": f"ABNORMAL_EXIT: {ex}",
            })
        finally:
            if self.g2_job_task is not None and not self.g2_job_task.done():
                self.g2_job_task.cancel()
                await asyncio.gather(self.g2_job_task, return_exceptions=True)
                if self.g2_tracker.active is not None:
                    completed = {
                        (case.get("case_id"), case.get("phase"))
                        for case in self.g2_tracker.active.get("cases", [])
                    }
                    missing = [
                        {"case_id": candidate_id, "phase": phase, "gross_delta_wei": None,
                         "status": "NULL_ABORTED", "reason": "COLLECTOR_CLOSED_DURING_DIAGNOSTIC"}
                        for candidate_id in self.g2_tracker.active.get("expected_case_ids", [])
                        for phase in ("qb", "qb_plus_1")
                        if (candidate_id, phase) not in completed
                    ]
                    self.emit_jsonl({
                        "type": "G2_DIAGNOSTIC_ABORT",
                        "mode": "DIAGNOSTIC_COMPARE_ONLY",
                        "segment_id": self.segment_id,
                        "reason": "COLLECTOR_CLOSED_DURING_DIAGNOSTIC",
                        "mono_ns": time.monotonic_ns(),
                        "active_window": self.g2_tracker.active,
                        "missing_cases": missing,
                        "formal_candidate_qualified": False,
                        "qualification": "UNKNOWN",
                    })
                    self.g2_tracker.active = None
                self.g2_job_task = None
            self.end_time_ns = time.time_ns()
            self._finalize_closeout(closeout_reason, exit_code)

        return self.closeout_summary  # type: ignore

    async def _drive_ws_session(self, ws: Any, deadline: float, max_blocks: Optional[int]) -> None:
        # 发起双订阅 (严格白名单)
        sub_nh_id = await self.subscribe_new_heads(ws)
        sub_logs_id = await self.subscribe_logs(ws, addresses=self.pool_address_whitelist)
        self.log_stderr(f"Multiplex subscriptions dispatched: req_newHeads={sub_nh_id}, req_logs={sub_logs_id}")

        last_head_wall_s = time.time()
        while time.monotonic() < deadline and (max_blocks is None or self.blocks_processed < max_blocks):
            # 持续主机护栏检测 (含 P4 标记文件与系统负荷)
            g_ok, g_msg = self.guardrail.check_all()
            if not g_ok:
                raise SecurityDisciplineViolation(f"GUARDRAIL_TRIPPED: {g_msg}")

            # 轮询切片: 最长 1.0s 超时唤醒以保证即便无数据推送也能周期性检查 P4 窗口与发射 HEARTBEAT
            wait_slice = max(0.01, min(1.0, deadline - time.monotonic()))
            try:
                raw_frame = await asyncio.wait_for(ws.recv(), timeout=wait_slice)
            except asyncio.TimeoutError:
                lag_ok, lag_val, should_terminate, lag_msg = self.lag_guard.check_head_lag(
                    block_timestamp_s=last_head_wall_s, current_time_s=time.time()
                )
                health_mono_ns = time.monotonic_ns()
                self._record_health_observation(
                    healthy=lag_ok, source="SOCKET_SILENCE", lag_s=lag_val,
                    mono_ns=health_mono_ns,
                )
                if should_terminate:
                    self.head_lag_violations += 1
                    raise SecurityDisciplineViolation(
                        f"HEAD_LAG_CONTINUOUS_MISMATCH_TERMINATION: no message for {lag_val:.3f}s; {lag_msg}"
                    )
                if not lag_ok:
                    self.head_lag_violations += 1

                # 无新 frame 时检查并输出心跳 (每秒)
                now_m = time.monotonic()
                if self.ready_emitted and (now_m - self.last_heartbeat_mono_s >= 1.0):
                    self.last_heartbeat_mono_s = now_m
                    now_mono_ns = time.monotonic_ns()
                    now_wall_ns = time.time_ns()
                    self.emit_jsonl({
                        "type": "HEARTBEAT",
                        "stream_id": self.segment_id,
                        "segment_id": self.segment_id,
                        "clock_identity": self.clock_identity,
                        "mono_ns": now_mono_ns,
                        "wall_ns": now_wall_ns,
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall_ns / 1e9)),
                        "seq": self.frames_received_total,
                        "head_count": self.newheads_received,
                        "log_count": self.logs_received,
                    })
                continue
            except EOFError:
                raise

            self.frames_received_total += 1
            frame = json.loads(raw_frame)
            now_wall_ns = time.time_ns()
            now_mono_ns = time.monotonic_ns()

            # Keep the head-freshness guard active even if logs or RPC replies
            # continue arriving while newHeads itself has gone quiet.
            params = frame.get("params", {})
            topic = self.sub_id_to_topic.get(str(params.get("subscription", "")), "unknown")
            is_new_head = frame.get("method") == "eth_subscription" and topic == "newHeads"
            if not is_new_head:
                head_silence_s = time.time() - last_head_wall_s
                if head_silence_s > self.lag_guard.max_head_lag_s:
                    lag_ok, lag_val, should_terminate, lag_msg = self.lag_guard.check_head_lag(
                        block_timestamp_s=last_head_wall_s, current_time_s=time.time()
                    )
                    self._record_health_observation(
                        healthy=lag_ok, source="SOCKET_SILENCE", lag_s=lag_val,
                        mono_ns=now_mono_ns,
                    )
                    if should_terminate:
                        self.head_lag_violations += 1
                        raise SecurityDisciplineViolation(
                            f"HEAD_LAG_CONTINUOUS_MISMATCH_TERMINATION: no newHeads for {lag_val:.3f}s; {lag_msg}"
                        )
                    if not lag_ok:
                        self.head_lag_violations += 1

            # 1. 处理 RPC 响应 (支持任意乱序 ID 匹配)
            if "id" in frame and frame["id"] in self.pending_rpc:
                req_id = frame["id"]
                fut = self.pending_rpc.get(req_id)
                if fut and not fut.done():
                    if "error" in frame:
                        fut.set_exception(ReadonlyRpcResponseError(frame["error"]))
                    else:
                        res = frame.get("result")
                        fut.set_result(res)
                        if req_id in self.pending_subscriptions:
                            topic_name = self.pending_subscriptions.pop(req_id)
                            self.sub_id_to_topic[str(res)] = topic_name
                            self.topic_to_sub_id[topic_name] = str(res)
                            # 真实 subscription ACK 后发射 READY (禁止启动时刻假冒)
                            if (
                                not self.ready_emitted
                                and "newHeads" in self.topic_to_sub_id
                                and "logs" in self.topic_to_sub_id
                            ):
                                self.ready_emitted = True
                                self.last_heartbeat_mono_s = time.monotonic()
                                self.emit_jsonl({
                                    "type": "READY",
                                    "stream_id": self.segment_id,
                                    "segment_id": self.segment_id,
                                    "clock_identity": self.clock_identity,
                                    "mono_ns": now_mono_ns,
                                    "wall_ns": now_wall_ns,
                                    "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall_ns / 1e9)),
                                    "chain_id": 4663,
                                    "nice_level": 19,
                                    "ws_url": self.ws_url,
                                    "new_heads_sub_id": self.topic_to_sub_id.get("newHeads"),
                                    "logs_sub_id": self.topic_to_sub_id.get("logs"),
                                    "subscribed_pool_count": len(self.pool_address_whitelist),
                                    "subscribed_pools_sha256": hashlib.sha256("\n".join(sorted(self.pool_address_whitelist)).encode()).hexdigest(),
                                    "max_head_lag_s": self.lag_guard.max_head_lag_s,
                                    "continuous_mismatch_threshold_s": self.lag_guard.continuous_mismatch_threshold_s,
                                })
                continue

            # 2. 处理订阅推送
            if frame.get("method") == "eth_subscription":
                params = frame.get("params", {})
                sub_id = str(params.get("subscription", ""))
                result = params.get("result", {})
                topic = self.sub_id_to_topic.get(sub_id, "unknown")

                if topic == "newHeads" or (not self.sub_id_to_topic and "number" in result):
                    self.newheads_received += 1
                    b_num = int(result.get("number", "0x0"), 16) if isinstance(result.get("number"), str) else int(result.get("number", 0))
                    b_hash = str(result.get("hash", ""))
                    p_hash = str(result.get("parentHash", ""))
                    ts = int(result.get("timestamp", "0x0"), 16) if isinstance(result.get("timestamp"), str) else int(result.get("timestamp", 0))

                    # 头部延迟护栏检查 (丢弃单块超限，连续失配 >= 30s 终止退出)
                    if ts > 0:
                        lag_ok, lag_val, should_terminate, lag_msg = self.lag_guard.check_head_lag(float(ts))
                        self._record_health_observation(
                            healthy=lag_ok, source="NEW_HEAD", lag_s=lag_val,
                            mono_ns=now_mono_ns, block_number=b_num, block_hash=b_hash,
                        )
                        if should_terminate:
                            self.head_lag_violations += 1
                            self.log_stderr(f"CRITICAL_TERMINATION: [HEAD_LAG_CONTINUOUS_MISMATCH] Block {b_num} {lag_msg}")
                            raise SecurityDisciplineViolation(f"HEAD_LAG_CONTINUOUS_MISMATCH_TERMINATION: {lag_msg}")
                        if not lag_ok:
                            self.head_lag_violations += 1
                            self.log_stderr(f"DROPPED_BLOCK: [HEAD_LAG_VIOLATION] Block {b_num} {lag_msg}. Dropping block from canonical ingestion.")
                            continue
                    last_head_wall_s = time.time()

                    self.blocks_processed += 1
                    self.gate.process_new_head(b_num, b_hash, p_hash, ts * 1_000_000_000)
                    self.g2_canonical_heads[b_num] = b_hash.lower()
                    self.g2_canonical_heads_info[b_num] = {
                        "number": b_num,
                        "hash": b_hash.lower(),
                        "parent_hash": p_hash.lower(),
                        "mono_ns": now_mono_ns,
                    }
                    if len(self.g2_canonical_heads) > 16:
                        old_k = min(self.g2_canonical_heads)
                        self.g2_canonical_heads.pop(old_k, None)
                        self.g2_canonical_heads_info.pop(old_k, None)
                    if self.g2_diagnostic_compare:
                        if self.g2_tracker.on_head(
                            b_num, b_hash, p_hash, now_mono_ns
                        ) and self.g2_terminal_event is not None:
                            self.g2_terminal_event.set()
                        previous_drop_count = len(self.g2_tracker.drop_events)
                        pending_plan = self.g2_tracker.match_pending_head(
                            b_num, b_hash, now_mono_ns, self.segment_id,
                            health_healthy=self.health_healthy, health_epoch=self.health_epoch,
                        )
                        if len(self.g2_tracker.drop_events) > previous_drop_count:
                            for drop in self.g2_tracker.drop_events[previous_drop_count:]:
                                self.emit_jsonl({
                                    "type": "G2_DIAGNOSTIC_DROP",
                                    "mode": "DIAGNOSTIC_COMPARE_ONLY",
                                    "segment_id": self.segment_id,
                                    **drop,
                                    "formal_candidate_qualified": False,
                                    "qualification": "UNKNOWN",
                                })
                        if pending_plan is not None:
                            if self.g2_tracker.active is not None:
                                self.g2_tracker.active["expected_case_ids"] = [
                                    case["candidate_id"] for case in pending_plan["cases"]
                                ]
                            self.g2_terminal_event = asyncio.Event()
                            next_info = self.g2_canonical_heads_info.get(b_num + 1)
                            if next_info and next_info.get("parent_hash") == b_hash.lower():
                                self.g2_tracker.active["next_head_terminal"] = {
                                    "number": b_num + 1,
                                    "hash": next_info["hash"],
                                    "parent_hash": next_info["parent_hash"],
                                    "mono_ns": next_info["mono_ns"],
                                }
                                self.g2_terminal_event.set()
                            self.g2_job_task = asyncio.create_task(self._run_g2_window(ws, pending_plan))
                    cur_now_s = self.lag_guard.mock_now_s if self.lag_guard.mock_now_s is not None else time.time()
                    self.emit_jsonl({
                        "type": "CANONICAL_HEAD",
                        "block_number": b_num,
                        "block_hash": b_hash,
                        "parent_hash": p_hash,
                        "timestamp_s": ts,
                        "head_lag_s": float(f"{(cur_now_s - ts):.3f}"),
                        "wall_ns": now_wall_ns,
                        "mono_ns": now_mono_ns,
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall_ns / 1e9)),
                        "seq": self.frames_received_total,
                    })
                elif topic == "logs" or (not self.sub_id_to_topic and "address" in result):
                    self.logs_received += 1
                    l_idx = int(result.get("logIndex", "0x0"), 16) if isinstance(result.get("logIndex"), str) else int(result.get("logIndex", 0))
                    b_hash = str(result.get("blockHash", ""))
                    tx_hash = str(result.get("transactionHash", ""))
                    removed = bool(result.get("removed", False))
                    self.emit_jsonl({
                        "type": "FILTERED_LOG",
                        "address": result.get("address"),
                        "topics": result.get("topics", []),
                        "data": result.get("data"),
                        "block_number": result.get("blockNumber"),
                        "block_hash": b_hash,
                        "tx_hash": tx_hash,
                        "log_index": l_idx,
                        "removed": removed,
                        "wall_ns": now_wall_ns,
                        "mono_ns": now_mono_ns,
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall_ns / 1e9)),
                        "seq": self.frames_received_total,
                    })
                    if self.g2_diagnostic_compare:
                        previous_drop_count = len(self.g2_tracker.drop_events)
                        g2_plan = self.g2_tracker.on_touch({
                            "address": result.get("address"),
                            "block_number": result.get("blockNumber"),
                            "block_hash": b_hash,
                            "transactionHash": tx_hash,
                            "logIndex": l_idx,
                            "removed": removed,
                            "mono_ns": now_mono_ns,
                        }, self.g2_canonical_heads, self.segment_id,
                            health_healthy=self.health_healthy, health_epoch=self.health_epoch)
                        if len(self.g2_tracker.drop_events) > previous_drop_count:
                            for drop in self.g2_tracker.drop_events[previous_drop_count:]:
                                self.emit_jsonl({
                                    "type": "G2_DIAGNOSTIC_DROP",
                                    "mode": "DIAGNOSTIC_COMPARE_ONLY",
                                    "segment_id": self.segment_id,
                                    **drop,
                                    "formal_candidate_qualified": False,
                                    "qualification": "UNKNOWN",
                                })
                        if g2_plan is not None:
                            if self.g2_tracker.active is not None:
                                self.g2_tracker.active["expected_case_ids"] = [
                                    case["candidate_id"] for case in g2_plan["cases"]
                                ]
                            self.g2_terminal_event = asyncio.Event()
                            raw_b = result.get("blockNumber")
                            b_val = int(raw_b, 16) if isinstance(raw_b, str) and raw_b.startswith("0x") else int(raw_b)
                            next_info = self.g2_canonical_heads_info.get(b_val + 1)
                            if next_info and next_info.get("parent_hash") == b_hash.lower():
                                self.g2_tracker.active["next_head_terminal"] = {
                                    "number": b_val + 1,
                                    "hash": next_info["hash"],
                                    "parent_hash": next_info["parent_hash"],
                                    "mono_ns": next_info["mono_ns"],
                                }
                                self.g2_terminal_event.set()
                            self.g2_job_task = asyncio.create_task(self._run_g2_window(ws, g2_plan))

            # 处理数据 frame 之后检查并输出心跳 (每秒)
            now_m = time.monotonic()
            if self.ready_emitted and (now_m - self.last_heartbeat_mono_s >= 1.0):
                self.last_heartbeat_mono_s = now_m
                self.emit_jsonl({
                    "type": "HEARTBEAT",
                    "stream_id": self.segment_id,
                    "segment_id": self.segment_id,
                    "clock_identity": self.clock_identity,
                    "mono_ns": now_mono_ns,
                    "wall_ns": now_wall_ns,
                    "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_wall_ns / 1e9)),
                    "seq": self.frames_received_total,
                    "head_count": self.newheads_received,
                    "log_count": self.logs_received,
                })

    def _finalize_closeout(self, reason: str, exit_code: int) -> None:
        duration_s = (self.end_time_ns - self.start_time_ns) / 1_000_000_000.0 if self.start_time_ns > 0 else 0.0
        final_sha = self.hasher.hexdigest()
        # 输出同一时钟 epoch 下的 STREAM_END
        self.emit_jsonl({
            "type": "STREAM_END",
            "stream_id": self.segment_id,
            "segment_id": self.segment_id,
            "clock_identity": self.clock_identity,
            "mono_ns": time.monotonic_ns(),
            "wall_ns": time.time_ns(),
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
            "reason": reason,
            "exit_code": exit_code,
            "total_frames": self.frames_received_total,
        })
        self.closeout_summary = CloseoutSummary(
            reason=reason,
            exit_code=exit_code,
            total_frames_received=self.frames_received_total,
            newheads_received=self.newheads_received,
            logs_received=self.logs_received,
            eth_calls_sent=self.eth_calls_sent,
            eth_calls_succeeded=self.eth_calls_succeeded,
            eth_calls_failed=self.eth_calls_failed,
            disconnect_count=self.disconnect_count,
            budget_exceeded_blocks=self.budget_exceeded_blocks,
            head_lag_violations=self.head_lag_violations,
            blocks_processed=self.blocks_processed,
            start_time_ns=self.start_time_ns,
            end_time_ns=self.end_time_ns,
            duration_s=duration_s,
            data_sha256=final_sha,
            is_mock_fixture=self.is_mock_fixture,
        )
        # 向 stdout 输出最终 EOF 凭据
        self.emit_jsonl({
            "type": "CLOSEOUT_EOF",
            "stream_id": self.segment_id,
            "segment_id": self.segment_id,
            "clock_identity": self.clock_identity,
            "summary": self.closeout_summary.to_dict(),
            "clock_ns": self.end_time_ns,
            "mono_ns": time.monotonic_ns(),
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.end_time_ns / 1e9 if self.end_time_ns > 0 else time.time())),
        })
        self.log_stderr(f"Closeout finalized: reason={reason}, frames={self.frames_received_total}, sha={final_sha[:16]}...")


def build_rust_batch_touched_record(
    block_number: int,
    block_hash: str,
    touched_pools: List[str],
    amount_in: str = "1000000000000000000",
    batch_idx: int = 0,
) -> Dict[str, Any]:
    """生成符合 rh-w3leg-shadow --batch-touched-jsonl 契约的批次项"""
    return {
        "id": f"{block_hash}_{batch_idx}",
        "block": block_number,
        "block_hash": block_hash,
        "touched": touched_pools,
        "amount_in": amount_in,
    }


def get_default_fake_fixture_messages() -> List[Dict[str, Any]]:
    """生成离线确定性 mock 测试脚本流"""
    msgs: List[Dict[str, Any]] = [
        {"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_fixture"},
        {"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_fixture"},
    ]
    cur_t = 1700000000
    for b in range(1000, 1005):
        cur_t += 12
        msgs.append({
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads_fixture",
                "result": {
                    "number": hex(b),
                    "hash": f"0x{b}00000000000000000000000000000000000000000000000000000000000001",
                    "parentHash": f"0x{b-1}00000000000000000000000000000000000000000000000000000000000001",
                    "timestamp": hex(cur_t),
                },
            },
        })
        msgs.append({
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_logs_fixture",
                "result": {
                    "address": f"0xpool_{b}",
                    "topics": ["0xd78ad952246c06fe56d51a700447183fc3f3002904f21d8a0db4133474c1482f"],
                    "data": "0x00",
                    "blockNumber": hex(b),
                },
            },
        })
    return msgs


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="T010W-D2 只读 8548 WS 采集入口与真实 CLI (纯 Mac 开发 / Mock 验收)"
    )
    parser.add_argument(
        "--mode",
        choices=["live_ws", "fixture", "pipe_helper"],
        default="live_ws",
        help="运行模式: live_ws (实际WS循环), fixture (本地模拟), pipe_helper (管道过滤助手)",
    )
    parser.add_argument(
        "--ws-url",
        default="ws://127.0.0.1:8548",
        help="Nitro 8548 WS URL (仅限 127.0.0.1/localhost:8548)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Mac 端输出外置盘目录 (可选)",
    )
    parser.add_argument(
        "--max-duration-s",
        type=float,
        default=1800.0,
        help="单次运行最大秒数 (默认 1800s)",
    )
    parser.add_argument(
        "--max-blocks",
        type=int,
        default=None,
        help="可选处理区块上限；live 默认不限，fixture 另设小上限",
    )
    parser.add_argument(
        "--max-head-lag-s", type=float, default=2.0,
        help="单块最大允许头部延迟；超限丢弃该块，默认 2.0s",
    )
    parser.add_argument(
        "--continuous-mismatch-s", type=float, default=30.0,
        help="连续头部延迟失配达到此秒数后终止会话，默认 30.0s",
    )
    parser.add_argument(
        "--fake-transport",
        action="store_true",
        help="使用内部 fixture transport 进行离线确定性验收",
    )
    parser.add_argument(
        "--mock-disk-pct",
        type=float,
        default=None,
        help="用于离线验证的模拟磁盘使用率百分比 (开发验收专用)",
    )
    parser.add_argument(
        "--mock-nice",
        type=int,
        default=None,
        help="用于离线验证的模拟 nice 级别 (开发验收专用)",
    )
    parser.add_argument(
        "--mock-p4-window",
        action="store_true",
        help="用于离线验证的模拟 P4 窗口高负荷标志 (开发验收专用)",
    )
    parser.add_argument(
        "--pool-whitelist",
        type=str,
        default=None,
        help="仅供 fixture 的逗号分隔地址白名单",
    )
    parser.add_argument("--pool-whitelist-file", type=Path, default=None,
                        help="live 必填：T002 assembled pool_whitelist.json，SHA256 必须匹配批准值")
    parser.add_argument("--pool-subset-file", type=Path, default=None,
                        help="可选：在验证完完整白名单SHA后，将订阅地址严格投影为该子集JSON文件")
    parser.add_argument("--pool-whitelist-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--session-id", default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--g2-diagnostic-compare", action="store_true",
        help="opt-in bounded unsigned G2 diagnostic cases on the existing WS; never formal qualification",
    )
    parser.add_argument("--segment-id", type=str, default=None, help="分段运行唯一标识 (与 G3 绑定的 stream_id)")
    parser.add_argument("--clock-epoch-id", type=str, default=None, help="节点单调时钟纪元唯一标识")
    parser.add_argument(
        "--stream-stdout",
        action="store_true",
        default=True,
        help="是否向 stdout 输出 JSONL 流",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if (not math.isfinite(args.max_head_lag_s) or args.max_head_lag_s <= 0
            or not math.isfinite(args.continuous_mismatch_s) or args.continuous_mismatch_s <= 0):
        sys.stderr.write("SECURITY_VIOLATION: HEALTH_GUARDRAIL_THRESHOLDS_MUST_BE_POSITIVE_FINITE\n")
        return 86

    is_fixture = args.mode == "fixture"
    mock_values = (args.mock_disk_pct is not None or args.mock_nice is not None or args.mock_p4_window or args.fake_transport)
    if not is_fixture and mock_values:
        sys.stderr.write("SECURITY_VIOLATION: MOCK_GUARDS_FORBIDDEN_IN_LIVE_MODE\n")
        return 86
    if not is_fixture and args.pool_whitelist is not None:
        sys.stderr.write("SECURITY_VIOLATION: INLINE_MOCK_WHITELIST_FORBIDDEN_IN_LIVE_MODE\n")
        return 86
    if is_fixture and args.max_blocks is None:
        args.max_blocks = 5
    if not is_fixture and args.max_duration_s < 1800:
        sys.stderr.write("SECURITY_VIOLATION: LIVE_DURATION_MUST_BE_AT_LEAST_1800_SECONDS\n")
        return 86
    if not is_fixture and args.max_blocks is not None:
        sys.stderr.write("SECURITY_VIOLATION: LIVE_BLOCK_CAP_FORBIDDEN_USE_DURATION_LIMIT\n")
        return 86
    if args.g2_diagnostic_compare and args.mode != "live_ws":
        sys.stderr.write("SECURITY_VIOLATION: G2_DIAGNOSTIC_REQUIRES_LIVE_WS_MODE\n")
        return 86

    # 1. 严格安全检查
    if not args.fake_transport and args.mode == "live_ws":
        try:
            validate_nitro_ws_endpoint(args.ws_url)
        except SecurityDisciplineViolation as e:
            sys.stderr.write(f"SECURITY_VIOLATION: {e}\n")
            return 86

    # 2. Bind live collection to the exact formal T002 input; only 20-byte addresses enter eth_subscribe.
    whitelist: Optional[List[str]] = None
    pool_ids: List[str] = []
    whitelist_sha256: Optional[str] = None
    if not is_fixture:
        if args.pool_whitelist_stdin:
            try:
                raw_input = os.environ.pop("W3LEG_POOL_WHITELIST_JSON", "").encode("utf-8")
                if not raw_input:
                    raise SecurityDisciplineViolation("FORMAL_POOL_WHITELIST_STDIN_EMPTY")
                whitelist, pool_ids, whitelist_sha256 = parse_formal_pool_whitelist_bytes(raw_input)
            except SecurityDisciplineViolation as exc:
                sys.stderr.write(f"SECURITY_VIOLATION: {exc}\n")
                return 86
        elif args.pool_whitelist_file is None:
            sys.stderr.write("SECURITY_VIOLATION: FORMAL_POOL_WHITELIST_FILE_REQUIRED\n")
            return 86
        else:
            try:
                whitelist, pool_ids, whitelist_sha256 = load_formal_pool_whitelist(args.pool_whitelist_file)
            except (OSError, SecurityDisciplineViolation) as exc:
                sys.stderr.write(f"SECURITY_VIOLATION: {exc}\n")
                return 86
        if args.pool_subset_file is not None and whitelist is not None:
            try:
                subset_raw = json.loads(args.pool_subset_file.read_text())
                subset_set = {a.lower() for a in subset_raw}
                if not all(a in set(whitelist) for a in subset_set):
                    sys.stderr.write("SECURITY_VIOLATION: POOL_SUBSET_NOT_IN_APPROVED_WHITELIST\n")
                    return 86
                whitelist = [a for a in whitelist if a in subset_set]
            except Exception as e:
                sys.stderr.write(f"SECURITY_VIOLATION: POOL_SUBSET_FILE_ERROR: {e}\n")
                return 86
        if globals().get("PROJECTED_V2_38_POOLS") and whitelist is not None:
            proj = globals()["PROJECTED_V2_38_POOLS"]
            subset_set = {a.lower() for a in proj}
            whitelist = [a for a in whitelist if a in subset_set]
    elif args.pool_whitelist:
        whitelist = [a.strip() for a in args.pool_whitelist.split(",") if a.strip()]

    # 3. 初始化收集器
    guard = HostGuardrail(
        mock_disk_used_pct=args.mock_disk_pct,
        mock_nice_level=args.mock_nice,
        p4_window_active=True if args.mock_p4_window else None,
    )
    lag_guard = HeadLagGuardrail(
        max_head_lag_s=args.max_head_lag_s,
        continuous_mismatch_threshold_s=args.continuous_mismatch_s,
    )
    if args.fake_transport or args.mode == "fixture":
        lag_guard.mock_now_s = 1700000000 + 12 * 6  # 保证 mock 时钟匹配

    budget = PoolGetterBudget()

    transport = None
    if args.fake_transport or args.mode == "fixture":
        transport = FakeWsTransport(scripted_messages=get_default_fake_fixture_messages())

    collector = NitroWSShadowCollector(
        ws_url=args.ws_url,
        guardrail=guard,
        lag_guard=lag_guard,
        budget=budget,
        is_mock_fixture=is_fixture,
        stream_to_stdout=args.stream_stdout,
        transport=transport if is_fixture else None,
        pool_address_whitelist=whitelist,
        pool_ids=pool_ids,
        whitelist_sha256=whitelist_sha256,
        segment_id=args.segment_id,
        clock_epoch_id=args.clock_epoch_id,
        g2_diagnostic_compare=args.g2_diagnostic_compare,
    )

    collector.emit_jsonl({
        "type": "HEALTH_GUARDRAIL_CONFIG",
        "max_head_lag_s": collector.lag_guard.max_head_lag_s,
        "continuous_mismatch_threshold_s": collector.lag_guard.continuous_mismatch_threshold_s,
        "single_block_action": "DROP_BLOCK_AND_RECORD",
        "continuous_mismatch_action": "TERMINATE_SESSION",
        "socket_silence_checked": True,
    })
    collector.emit_jsonl({
        "type": "INPUT_BINDING",
        "stream_id": collector.segment_id,
        "segment_id": collector.segment_id,
        "clock_identity": collector.clock_identity,
        "whitelist_sha256": whitelist_sha256 or "FIXTURE_ONLY",
        "address_count": len(collector.pool_address_whitelist),
        "transport_address_subset": collector.pool_address_whitelist,
        "state_quote_supported_count": 0,
        "state_quote_support": "NONE_TRANSPORT_ONLY",
        "pool_id_count": len(pool_ids),
        "unsupported_pool_ids_sha256": hashlib.sha256("\n".join(pool_ids).encode("ascii")).hexdigest(),
        "pool_id_support": "UNSUPPORTED",
        "unresolved_manager_or_type": "SKIPPED_UNSUPPORTED",
    })
    if args.g2_diagnostic_compare:
        collector.emit_jsonl({
            "type": "G2_DIAGNOSTIC_CONFIG",
            "mode": "DIAGNOSTIC_COMPARE_ONLY",
            "segment_id": collector.segment_id,
            "max_inflight_jobs": 1,
            "queue_capacity": 0,
            "overflow_action": "DROP_AND_RECORD_EACH_TOUCH",
            "pending_log_capacity": collector.g2_tracker.pending_capacity,
            "pending_log_max_age_ms": collector.g2_tracker.max_pending_age_ms,
            "log_head_ordering_policy": "BUFFER_TARGET_LOG_UNTIL_SAME_WS_MATCHING_CANONICAL_HEAD",
            "min_rpc_interval_s": collector.g2_min_rpc_interval_s,
            "rpc_timeout_s": collector.g2_rpc_timeout_s,
            "next_head_terminal_timeout_s": collector.g2_terminal_timeout_s,
            "max_head_lag_s": collector.lag_guard.max_head_lag_s,
            "continuous_mismatch_threshold_s": collector.lag_guard.continuous_mismatch_threshold_s,
            "formal_candidate_qualified": False,
            "qualification": "UNKNOWN",
        })

    # 4. 运行异步采集主循环
    async def run_with_sigterm_closeout():
        loop = asyncio.get_running_loop()
        current = asyncio.current_task()
        if current is not None:
            try:
                loop.add_signal_handler(signal.SIGTERM, current.cancel)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            return await collector.run_collector_loop(
                max_duration_s=args.max_duration_s,
                max_blocks=args.max_blocks,
            )
        except asyncio.CancelledError:
            # SIGTERM is translated to task cancellation so the collector can
            # emit GAP + STREAM_END before the process exits with 130.
            return collector.closeout_summary

    summary = asyncio.run(run_with_sigterm_closeout())

    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        summary_file = args.out_dir / "CLOSEOUT_SUMMARY.json"
        summary_file.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")

    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
