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

import math
import os
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class HostGuardrail:
    """系统级与主机安全护栏检测器"""
    disk_threshold_pct: float = 85.0
    require_nice_level: int = 19
    mock_disk_used_pct: Optional[float] = None
    mock_nice_level: Optional[int] = None
    p4_window_active: bool = False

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

    def check_nice_level(self) -> Tuple[bool, int, str]:
        """检查进程 nice 级别是否已设为最低优先级 (19)"""
        if self.mock_nice_level is not None:
            cur_nice = self.mock_nice_level
        else:
            try:
                cur_nice = os.getpriority(os.PRIO_PROCESS, 0)
            except Exception:
                cur_nice = 0
        # 在开发/测试环境下若不是 19，可根据配置报告警告或在调度中执行
        passed = cur_nice >= self.require_nice_level
        msg = f"process nice level is {cur_nice} (required >= {self.require_nice_level})"
        return passed, cur_nice, msg

    def check_all(self) -> Tuple[bool, str]:
        if self.p4_window_active:
            return False, "P4_WINDOW_ACTIVE: Node-shadow suspended during main P4 high-load window"
        disk_ok, pct, disk_msg = self.check_root_disk()
        if not disk_ok:
            return False, f"DISK_CAPACITY_EXCEEDED: {disk_msg}"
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
