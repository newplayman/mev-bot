#!/usr/bin/env python3
"""
tools/shadow/w3leg_forward_shadow.py -- T010W-A8 状态模块集成与真实前向影子调用链

完整调用链路实现（纯 Mac / 离线 Fake Transport，拒绝实际网络）：
1. 单 WS 双 subscribe:
   - 单只读 WebSocket 连接发起 `eth_subscribe("newHeads")` 与 `eth_subscribe("logs", ...)`
2. 单 receiver ID future:
   - 单后台接收协程持续监听入站消息，根据 request ID 匹配并兑现 Future，支持乱序应答（Out-of-order Reply）
   - 请求（Awaiter）与接收循环（Receiver）必须完全并行，彻底杜绝串行死锁
3. 异步 E1 同 hash V2 状态读取:
   - 收到事件/块更新后，基于 EIP-1898 发起异步只读 eth_call (getReserves)
   - 校验同 hash（三池属于同一 canonical_block_hash）
   - 正式元数据/factory/taxcache/fee 来源闭合校验，未知 fee 或未在白名单标记 UNKNOWN 并剔除，绝不 hardcode 零税/零 fee
   - V3/V4 显式标记 UNSUPPORTED 并拒绝
4. 真实 Rust 候选 / 报价:
   - 调用已验证 SHA256 冻结的 C5 release 二进制 (rh-w3leg-shadow)
   - 真实输出 Watchlist, Tax Cache, Corpus
   - 毛利（gross profit）完全由 Rust 输出，Python 端绝不捏造
5. qb+1 同 hash 末态资格 / quote 复测:
   - 连续块 parent_hash 校验，检测并拦截 Reorg 与跳块断裂
   - 在新块上复测同 hash 状态与 Rust quote
   - 真实成交率明确标注为 NOT_RUN（主脑排程批准，离线 mock 严禁虚构成交）
6. stream / Mac report 数据契约:
   - 所有候选强制 sendable=False，三腿策略 default_off=True
   - 路径与环境隔离：无节点落盘，Mac/Linux 路径区分，不将 /Volumes 注入远程环境
   - 未就绪项明确标示 DEPENDS_D3
7. 三大反粉饰铁律：
   - 结论句全由变量动态组装；无形容词替代计算；退化显式报告 DEGENERATE
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# 确保仓储根目录在 sys.path 中
REPO_ROOT = str(Path(__file__).resolve().parents[2])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.shadow.w3leg_state_reader import (
    ALLOWLIST_READONLY_METHODS,
    FORBIDDEN_WRITE_METHODS,
    SecurityDisciplineViolation,
    AbiDecodeError,
    AsyncRpcAwaiter,
    DecodedV2Reserves,
    FixtureContext,
    PoolStateRecord,
    ThreeLegStateBundle,
    StateQualifierQB1,
    RustShadowBinaryInvoker,
    TAX_CACHE_SCHEMA_VERSION,
    TAX_RESULT_TTL_SECONDS,
    TAX_RULE_VERSION,
    W3LegStateReader,
    decode_v2_reserves_abi,
    normalize_address,
    normalize_hash,
    validate_eip1898_block_param,
)

# 允许的 WebSocket 只读方法集 (包含 RPC 只读与只读订阅)
ALLOWLIST_WS_METHODS = ALLOWLIST_READONLY_METHODS | frozenset({"eth_subscribe", "eth_unsubscribe"})

# 默认外置 scratch 目录，绝不使用系统 /tmp
DEFAULT_SCRATCH_DIR = os.environ.get("TMPDIR", os.path.join(REPO_ROOT, "jobs2", "w3leg_scratch"))


@dataclass
class BlockHeaderEvent:
    """newHeads 订阅推送的区块头事件"""
    block_number: int
    block_hash: str
    parent_hash: str
    timestamp: int
    raw_event: Dict[str, Any] = field(default_factory=dict)
    received_at_ns: int = field(default_factory=time.monotonic_ns)
    received_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class LogEvent:
    """logs 订阅推送的日志事件"""
    address: str
    topics: List[str]
    data: str
    block_number: int
    block_hash: str
    log_index: int
    transaction_hash: str
    removed: bool
    raw_event: Dict[str, Any] = field(default_factory=dict)
    received_at_ns: int = field(default_factory=time.monotonic_ns)
    received_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class FakeWsTransport:
    """
    离线内存式 Fake WebSocket 传输层，严格杜绝真实网络连接。
    提供请求发送与模拟推送注入接口。
    """
    def __init__(self):
        self.inbound_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self.outbound_messages: List[Dict[str, Any]] = []
        self.is_closed: bool = False
        self._request_handler: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None

    def set_request_handler(self, handler: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]) -> None:
        self._request_handler = handler

    async def send(self, raw_text: str) -> None:
        if self.is_closed:
            raise ConnectionResetError("TRANSPORT_CLOSED")
        msg = json.loads(raw_text)
        self.outbound_messages.append(msg)
        if self._request_handler is not None:
            reply = self._request_handler(msg)
            if reply is not None:
                await self.inbound_queue.put(reply)

    async def recv(self) -> Dict[str, Any]:
        if self.is_closed and self.inbound_queue.empty():
            raise ConnectionResetError("TRANSPORT_CLOSED")
        msg = await self.inbound_queue.get()
        return msg

    async def inject_inbound(self, msg: Dict[str, Any]) -> None:
        """从测试端注入入站消息（推送或异步应答）"""
        await self.inbound_queue.put(msg)

    def close(self) -> None:
        self.is_closed = True


class SingleWsMultiplexer:
    """
    单 WS 双 subscribe + 单 receiver ID future 复用调度器。
    
    关键架构：
    - 单一 WebSocket 承载请求应答与双路推送；
    - 请求与 receiver 并行运行在独立任务中，无串行死锁；
    - 针对请求 ID 进行 Future 匹配，原生支持乱序返回（Out-of-order Reply）。
    """
    def __init__(self, transport: Any, timeout_s: float = 2.0, rpc_budget: Any = None):
        self.transport = transport
        self.timeout_s = timeout_s
        self.rpc_budget = rpc_budget
        self.current_block_number: Optional[int] = None
        self.eth_call_request_count = 0
        self.eth_call_budget_reject_count = 0
        self.eth_call_attempt_count = 0
        self.seq_id: int = 1
        self.pending_futures: Dict[int, asyncio.Future] = {}
        self.sub_new_heads_id: Optional[str] = None
        self.sub_logs_id: Optional[str] = None
        self.new_heads_queue: asyncio.Queue[BlockHeaderEvent] = asyncio.Queue()
        self.logs_queue: asyncio.Queue[LogEvent] = asyncio.Queue()
        self._receiver_task: Optional[asyncio.Task] = None
        self._is_running: bool = False

    def _next_id(self) -> int:
        cur = self.seq_id
        self.seq_id += 1
        return cur

    def start_receiver(self) -> None:
        """启动单 receiver 后台协程"""
        if self._receiver_task is None or self._receiver_task.done():
            self._is_running = True
            self._receiver_task = asyncio.create_task(self._receiver_loop())

    async def stop(self) -> None:
        """优雅关闭 receiver"""
        self._is_running = False
        if self._receiver_task and not self._receiver_task.done():
            self._receiver_task.cancel()
            try:
                await self._receiver_task
            except asyncio.CancelledError:
                pass
        # 清理所有待决 future
        for fut in self.pending_futures.values():
            if not fut.done():
                fut.set_exception(ConnectionResetError("MULTIPLEXER_STOPPED"))
        self.pending_futures.clear()

    async def _receiver_loop(self) -> None:
        """单 receiver 核心循环：负责分发响应与推送"""
        while self._is_running:
            try:
                msg = await self.transport.recv()
            except (asyncio.CancelledError, ConnectionResetError):
                break
            except Exception as ex:
                print(f"[SingleWsMultiplexer] recv error: {ex}", file=sys.stderr)
                break

            # 1. 响应处理（通过 ID 匹配 Future，天然支持乱序）
            if "id" in msg and msg["id"] is not None:
                req_id = msg["id"]
                fut = self.pending_futures.pop(req_id, None)
                if fut and not fut.done():
                    if "error" in msg and msg["error"] is not None:
                        err = msg["error"]
                        fut.set_exception(RuntimeError(f"RPC_ERROR_{err.get('code')}: {err.get('message')}"))
                    else:
                        fut.set_result(msg.get("result"))
                continue

            # 2. 订阅推送处理 (eth_subscription)
            if msg.get("method") == "eth_subscription":
                params = msg.get("params", {})
                sub_id = params.get("subscription")
                result_data = params.get("result", {})

                if sub_id == self.sub_new_heads_id:
                    # newHeads 事件
                    try:
                        blk_num = int(result_data["number"], 16) if isinstance(result_data.get("number"), str) else int(result_data.get("number", 0))
                        blk_hash = normalize_hash(result_data.get("hash", "0x" + "00"*32))
                        parent_hash = normalize_hash(result_data.get("parentHash", "0x" + "00"*32))
                        ts = int(result_data.get("timestamp", "0"), 16) if isinstance(result_data.get("timestamp"), str) else int(result_data.get("timestamp", 0))
                        ev = BlockHeaderEvent(
                            block_number=blk_num,
                            block_hash=blk_hash,
                            parent_hash=parent_hash,
                            timestamp=ts,
                            raw_event=result_data,
                        )
                        await self.new_heads_queue.put(ev)
                    except Exception as pe:
                        print(f"[SingleWsMultiplexer] Failed to parse newHeads: {pe}", file=sys.stderr)

                elif sub_id == self.sub_logs_id:
                    # logs 事件
                    try:
                        addr = normalize_address(result_data.get("address", "0x" + "00"*20))
                        topics = [normalize_hash(t) for t in result_data.get("topics", [])]
                        data_hex = result_data.get("data", "0x")
                        blk_num = int(result_data["blockNumber"], 16) if isinstance(result_data.get("blockNumber"), str) else int(result_data.get("blockNumber", 0))
                        blk_hash = normalize_hash(result_data.get("blockHash", "0x" + "00"*32))
                        log_idx = int(result_data.get("logIndex", "0"), 16) if isinstance(result_data.get("logIndex"), str) else int(result_data.get("logIndex", 0))
                        tx_h = normalize_hash(result_data.get("transactionHash", "0x" + "00"*32))
                        rm = bool(result_data.get("removed", False))
                        log_ev = LogEvent(
                            address=addr,
                            topics=topics,
                            data=data_hex,
                            block_number=blk_num,
                            block_hash=blk_hash,
                            log_index=log_idx,
                            transaction_hash=tx_h,
                            removed=rm,
                            raw_event=result_data,
                        )
                        await self.logs_queue.put(log_ev)
                    except Exception as le:
                        print(f"[SingleWsMultiplexer] Failed to parse log: {le}", file=sys.stderr)

    async def call_readonly(self, method: str, params: list) -> Any:
        """发起只读 RPC 请求，等待专属于该请求 ID 的 Future"""
        if method in FORBIDDEN_WRITE_METHODS or method not in ALLOWLIST_WS_METHODS:
            raise SecurityDisciplineViolation(
                f"SECURITY_VIOLATION: Method {method!r} forbidden. Only readonly methods permitted."
            )

        req_id = self._next_id()
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.pending_futures[req_id] = fut

        raw_json = json.dumps(payload)
        if method == "eth_call":
            self.eth_call_attempt_count += 1
            if self.rpc_budget is not None:
                if self.current_block_number is None:
                    self.eth_call_budget_reject_count += 1
                    self.pending_futures.pop(req_id, None)
                    fut.cancel()
                    raise SecurityDisciplineViolation("RPC_BUDGET_BLOCK_CONTEXT_MISSING")
                while True:
                    allowed, reason = self.rpc_budget.record_call(
                        block_number=self.current_block_number, pool_count=1, now_s=time.monotonic()
                    )
                    if allowed:
                        break
                    if reason.startswith("EXCEEDED_QPS_BUDGET:") and self.rpc_budget.request_timestamps:
                        wait_s = max(0.0, 1.0 - (time.monotonic() - self.rpc_budget.request_timestamps[0]))
                        await asyncio.sleep(wait_s)
                        continue
                    self.eth_call_budget_reject_count += 1
                    self.pending_futures.pop(req_id, None)
                    fut.cancel()
                    raise SecurityDisciplineViolation(f"RPC_BUDGET_REJECTED: {reason}")
        await self.transport.send(raw_json)
        if method == "eth_call":
            self.eth_call_request_count += 1

        try:
            result = await asyncio.wait_for(fut, timeout=self.timeout_s)
            return result
        except asyncio.TimeoutError:
            self.pending_futures.pop(req_id, None)
            raise TimeoutError(f"RPC_CALL_TIMEOUT: Request {req_id} ({method}) exceeded {self.timeout_s}s")

    async def subscribe_new_heads(self) -> str:
        """订阅 newHeads"""
        res = await self.call_readonly("eth_subscribe", ["newHeads"])
        if not isinstance(res, str):
            raise RuntimeError(f"INVALID_SUBSCRIPTION_ID: expected string, got {type(res).__name__}")
        self.sub_new_heads_id = res
        return res

    async def subscribe_logs(self, addresses: List[str], topics: List[str]) -> str:
        """订阅 logs (强制要求白名单地址与 topics)"""
        if not addresses:
            raise ValueError("EMPTY_ADDRESS_WHITELIST_FORBIDDEN: logs subscription requires non-empty address list")
        norm_addrs = [normalize_address(a) for a in addresses]
        filter_spec = {
            "address": norm_addrs,
            "topics": topics,
        }
        res = await self.call_readonly("eth_subscribe", ["logs", filter_spec])
        if not isinstance(res, str):
            raise RuntimeError(f"INVALID_SUBSCRIPTION_ID: expected string, got {type(res).__name__}")
        self.sub_logs_id = res
        return res

    async def eth_call_eip1898(self, to_address: str, calldata: str, block_hash: str) -> str:
        """严格 EIP-1898 规范只读 eth_call"""
        to_norm = normalize_address(to_address)
        hash_norm = normalize_hash(block_hash)
        block_param = {
            "blockHash": hash_norm,
            "requireCanonical": True,
        }
        params = [{"to": to_norm, "data": calldata}, block_param]
        res = await self.call_readonly("eth_call", params)
        if not isinstance(res, str):
            raise AbiDecodeError(f"RPC_RESPONSE_INVALID_TYPE: expected hex string, got {type(res).__name__}")
        return res


@dataclass
class ForwardCandidateShadowRecord:
    """前向影子候选数据契约实体"""
    candidate_id: str
    route_id: str
    pools: List[str]
    tokens: List[str]
    canonical_block_hash: str
    block_number: int
    qb_quote_status: str              # CONDITIONAL_GROSS_POSITIVE, UNPROFITABLE, REJECTED, STATE_UNAVAILABLE
    qb_gross_profit: int
    qb_total_out: int
    qb_is_eligible: bool
    qb1_continuity_passed: bool
    qb1_reorg_detected: bool
    qb1_chain_broken: bool
    qb1_quote_status: Optional[str] = None
    qb1_gross_profit: Optional[int] = None
    simulated_fill_rate_status: str = "NOT_RUN"
    sendable: bool = False            # 绝对安全纪律：永远为 False
    three_leg_default_off: bool = True # 绝对安全纪律：永远为 True
    dependencies: List[str] = field(default_factory=lambda: ["DEPENDS_E3_METADATA", "DEPENDS_D3_IDENTITY"])
    timing_info: Dict[str, Any] = field(default_factory=dict)
    rejection_reason: Optional[str] = None
    event_receipt_timestamp_ns: Optional[int] = None
    quote_completed_timestamp_ns: Optional[int] = None
    canonical_fail_count: int = 0
    drop_count: int = 0
    unsupported_count: int = 0
    window_denominator: int = 0
    qb1_mutually_exclusive_status: Optional[str] = None
    is_degenerate: bool = False
    degenerate_reason: Optional[str] = None

    def to_stream_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "route_id": self.route_id,
            "pools": self.pools,
            "tokens": self.tokens,
            "canonical_block_hash": self.canonical_block_hash,
            "block_number": self.block_number,
            "qb_quote_status": self.qb_quote_status,
            "qb_gross_profit": str(self.qb_gross_profit),
            "qb_total_out": str(self.qb_total_out),
            "qb_is_eligible": self.qb_is_eligible,
            "qb1_continuity_passed": self.qb1_continuity_passed,
            "qb1_reorg_detected": self.qb1_reorg_detected,
            "qb1_chain_broken": self.qb1_chain_broken,
            "qb1_quote_status": self.qb1_quote_status,
            "qb1_gross_profit": str(self.qb1_gross_profit) if self.qb1_gross_profit is not None else None,
            "simulated_fill_rate_status": self.simulated_fill_rate_status,
            "sendable": self.sendable,
            "three_leg_default_off": self.three_leg_default_off,
            "dependencies": self.dependencies,
            "timing_info": self.timing_info,
            "rejection_reason": self.rejection_reason,
            "event_receipt_timestamp_ns": self.event_receipt_timestamp_ns,
            "quote_completed_timestamp_ns": self.quote_completed_timestamp_ns,
            "canonical_fail_count": self.canonical_fail_count,
            "drop_count": self.drop_count,
            "unsupported_count": self.unsupported_count,
            "window_denominator": self.window_denominator,
            "qb1_mutually_exclusive_status": self.qb1_mutually_exclusive_status,
            "is_degenerate": self.is_degenerate,
            "degenerate_reason": self.degenerate_reason,
        }


class ForwardShadowPipeline:
    """
    可复审前向 Shadow 实际调用链编排器
    """
    def __init__(
        self,
        multiplexer: SingleWsMultiplexer,
        state_reader: W3LegStateReader,
        frozen_binary_path: Optional[str] = None,
        scratch_dir: str = DEFAULT_SCRATCH_DIR,
        binary_manifest_path: Optional[str] = None,
        trusted_manifest_sha256: Optional[str] = None,
    ):
        self.multiplexer = multiplexer
        self.state_reader = state_reader
        self.frozen_binary_path = frozen_binary_path
        self.scratch_dir = scratch_dir
        self.binary_manifest_path = binary_manifest_path
        self.trusted_manifest_sha256 = trusted_manifest_sha256
        os.makedirs(self.scratch_dir, exist_ok=True)

    async def execute_qb_evaluation(
        self,
        route_spec: Dict[str, Any],
        block_ev: BlockHeaderEvent,
        amount_in_wei: int,
        run_id: str,
    ) -> Tuple[ThreeLegStateBundle, Optional[Dict[str, Any]], Optional[str]]:
        """执行 q_b 状态拉取与真实 Rust exact quote（异步解耦）"""
        t0 = time.monotonic_ns()
        bundle = await self.state_reader.fetch_three_leg_bundle(
            route_spec=route_spec,
            target_block_hash=block_ev.block_hash,
            target_block_number=block_ev.block_number,
        )
        t_state = time.monotonic_ns()

        if not bundle.is_eligible_for_quote:
            return bundle, None, bundle.disqualification_reason

        work_dir = os.path.join(self.scratch_dir, f"{run_id}_qb_{block_ev.block_number}")
        quote_res = await asyncio.to_thread(
            RustShadowBinaryInvoker.run_rust_quote,
            bundle=bundle,
            amount_in_wei=amount_in_wei,
            work_dir=work_dir,
            binary_path=self.frozen_binary_path,
            binary_manifest_path=self.binary_manifest_path,
            trusted_manifest_sha256=self.trusted_manifest_sha256,
        )
        t_quote = time.monotonic_ns()
        quote_res["timing"] = {
            "t_state_monotonic_ns": t_state - t0,
            "t_quote_monotonic_ns": t_quote - t_state,
            "wall_utc": datetime.now(timezone.utc).isoformat(),
        }
        return bundle, quote_res, None

    async def execute_qb1_qualification(
        self,
        route_spec: Dict[str, Any],
        bundle_qb: ThreeLegStateBundle,
        next_block_ev: BlockHeaderEvent,
        amount_in_wei: int,
        run_id: str,
    ) -> Tuple[Dict[str, Any], Optional[ThreeLegStateBundle], Optional[Dict[str, Any]]]:
        """
        执行 q_b -> q_{b+1} 资格鉴定与新块 quote 复测
        """
        # 1. 检查 Reorg 与块高度连续性
        reorg_detected = next_block_ev.parent_hash != bundle_qb.canonical_block_hash
        block_gap = next_block_ev.block_number - bundle_qb.block_number
        chain_broken = block_gap != 1 or reorg_detected

        continuity_info = {
            "block_gap": block_gap,
            "continuity_passed": not chain_broken,
            "reorg_detected": reorg_detected,
            "chain_broken": chain_broken,
        }

        if chain_broken:
            return continuity_info, None, None

        # 2. 在连续合规的新块上拉取三池状态与复测 quote
        if hasattr(self.multiplexer, "current_block_number"):
            self.multiplexer.current_block_number = next_block_ev.block_number
        bundle_qb1 = await self.state_reader.fetch_three_leg_bundle(
            route_spec=route_spec,
            target_block_hash=next_block_ev.block_hash,
            target_block_number=next_block_ev.block_number,
        )

        qb1_quote_res = None
        if bundle_qb1.is_eligible_for_quote:
            work_dir = os.path.join(self.scratch_dir, f"{run_id}_qb1_{next_block_ev.block_number}")
            qb1_quote_res = await asyncio.to_thread(
                RustShadowBinaryInvoker.run_rust_quote,
                bundle=bundle_qb1,
                amount_in_wei=amount_in_wei,
                work_dir=work_dir,
                binary_path=self.frozen_binary_path,
                binary_manifest_path=self.binary_manifest_path,
                trusted_manifest_sha256=self.trusted_manifest_sha256,
            )

        return continuity_info, bundle_qb1, qb1_quote_res

    async def process_candidate_pipeline(
        self,
        route_spec: Dict[str, Any],
        qb_event: BlockHeaderEvent,
        qb1_event: Optional[BlockHeaderEvent],
        amount_in_wei: int,
        candidate_id: str,
        trigger_log: Optional[LogEvent] = None,
    ) -> ForwardCandidateShadowRecord:
        """
        端到端驱动前向影子调用链，输出符合契约的记录
        """
        t_start = time.monotonic_ns()
        wall_start_utc = datetime.now(timezone.utc).isoformat()
        if hasattr(self.multiplexer, "current_block_number"):
            self.multiplexer.current_block_number = qb_event.block_number
        route_id = route_spec.get("route_id", "_".join(route_spec.get("pools", [])))

        # 1. q_b 评测
        bundle_qb, qb_quote, disq_reason = await self.execute_qb_evaluation(
            route_spec=route_spec,
            block_ev=qb_event,
            amount_in_wei=amount_in_wei,
            run_id=candidate_id,
        )

        if disq_reason:
            qb_quote_status = "REJECTED"
            qb_gross_profit = 0
            qb_total_out = 0
            rejection_reason = disq_reason
        elif qb_quote and qb_quote.get("records"):
            # 获取正向记录 (is_reverse=False)
            fwd_rec = next((r for r in qb_quote["records"] if r.get("is_reverse") is False), qb_quote["records"][0])
            qb_quote_status = fwd_rec.get("qualification_status", "UNKNOWN")
            qb_gross_profit = int(fwd_rec.get("gross_profit", 0))
            qb_total_out = int(fwd_rec.get("total_out", 0))
            rejection_reason = fwd_rec.get("reject_reason") or disq_reason
        else:
            qb_quote_status = "STATE_UNAVAILABLE"
            qb_gross_profit = 0
            qb_total_out = 0
            rejection_reason = disq_reason

        # 2. q_{b+1} 评测
        qb1_continuity_passed = False
        qb1_reorg = False
        qb1_broken = False
        qb1_quote_status = None
        qb1_gross = None

        if qb1_event is not None and bundle_qb is not None:
            cont_info, bundle_qb1, qb1_quote = await self.execute_qb1_qualification(
                route_spec=route_spec,
                bundle_qb=bundle_qb,
                next_block_ev=qb1_event,
                amount_in_wei=amount_in_wei,
                run_id=candidate_id,
            )
            qb1_continuity_passed = cont_info["continuity_passed"]
            qb1_reorg = cont_info["reorg_detected"]
            qb1_broken = cont_info["chain_broken"]

            if qb1_quote and qb1_quote.get("records"):
                fwd_qb1 = next((r for r in qb1_quote["records"] if r.get("is_reverse") is False), qb1_quote["records"][0])
                qb1_quote_status = fwd_qb1.get("qualification_status")
                qb1_gross = int(fwd_qb1.get("gross_profit", 0))

        t_end = time.monotonic_ns()
        wall_end_utc = datetime.now(timezone.utc).isoformat()

        # 终态计数与指标计算
        canonical_fail_cnt = 1 if (bundle_qb is None or not bundle_qb.is_eligible_for_quote and "HASH" in str(disq_reason)) else 0
        drop_cnt = 1 if (qb1_reorg or qb1_broken) else 0
        unsupported_cnt = 1 if ("UNSUPPORTED" in str(disq_reason) or "TAX" in str(rejection_reason) or qb_quote_status == "REJECTED") else 0
        window_denom = 1 if (bundle_qb is not None and bundle_qb.is_eligible_for_quote and qb_quote_status in ("CONDITIONAL_GROSS_POSITIVE", "UNPROFITABLE")) else 0

        # 互斥 qb+1 盈利口径判定
        if qb_quote_status == "REJECTED":
            qb1_status = "QB_DISQUALIFIED_TAX_OR_FEE"
        elif qb_quote_status == "STATE_UNAVAILABLE":
            qb1_status = "QB_STATE_UNAVAILABLE"
        elif qb1_reorg:
            qb1_status = "QB1_REORG_DROPPED"
        elif qb1_broken:
            qb1_status = "QB1_BLOCK_GAP_DROPPED"
        elif qb1_quote_status == "CONDITIONAL_GROSS_POSITIVE" and (qb1_gross or 0) > 0:
            qb1_status = "QB1_PROFITABLE"
        elif qb1_quote_status == "UNPROFITABLE" or (qb1_quote_status is not None and (qb1_gross or 0) <= 0):
            qb1_status = "QB1_UNPROFITABLE"
        elif qb1_quote_status == "REJECTED":
            qb1_status = "QB1_DISQUALIFIED_TAX"
        elif qb_quote_status == "UNPROFITABLE":
            qb1_status = "QB_UNPROFITABLE"
        else:
            qb1_status = "QB1_STATE_UNAVAILABLE"

        is_degen = window_denom == 0
        degen_reason = "DEGENERATE: outside valid common window or window_denominator=0" if is_degen else None

        rec = ForwardCandidateShadowRecord(
            candidate_id=candidate_id,
            route_id=route_id,
            pools=route_spec.get("pools", []),
            tokens=route_spec.get("tokens", []),
            canonical_block_hash=qb_event.block_hash,
            block_number=qb_event.block_number,
            qb_quote_status=qb_quote_status,
            qb_gross_profit=qb_gross_profit,
            qb_total_out=qb_total_out,
            qb_is_eligible=bundle_qb.is_eligible_for_quote if bundle_qb else False,
            qb1_continuity_passed=qb1_continuity_passed,
            qb1_reorg_detected=qb1_reorg,
            qb1_chain_broken=qb1_broken,
            qb1_quote_status=qb1_quote_status,
            qb1_gross_profit=qb1_gross,
            simulated_fill_rate_status="NOT_RUN",
            sendable=False,
            three_leg_default_off=True,
            dependencies=["DEPENDS_E3_METADATA", "DEPENDS_D3_IDENTITY"],
            timing_info={
                "duration_us": (t_end - t_start) // 1000,
                "duration_monotonic_ns": t_end - t_start,
                "wall_utc": wall_end_utc,
                "wall_start_utc": wall_start_utc,
                "event_receipt_monotonic_ns": trigger_log.received_at_ns if trigger_log else qb_event.received_at_ns,
                "event_receipt_utc": trigger_log.received_at_utc if trigger_log else qb_event.received_at_utc,
                "trigger_log_block_hash": trigger_log.block_hash if trigger_log else None,
                "trigger_log_parent_hash": qb_event.parent_hash if trigger_log else None,
                "trigger_log_address": trigger_log.address if trigger_log else None,
                "quote_completed_timestamp_ns": t_end,
            },
            rejection_reason=rejection_reason,
            event_receipt_timestamp_ns=trigger_log.received_at_ns if trigger_log else qb_event.received_at_ns,
            quote_completed_timestamp_ns=t_end,
            canonical_fail_count=canonical_fail_cnt,
            drop_count=drop_cnt,
            unsupported_count=unsupported_cnt,
            window_denominator=window_denom,
            qb1_mutually_exclusive_status=qb1_status,
            is_degenerate=is_degen,
            degenerate_reason=degen_reason,
        )
        return rec

    async def process_candidate_qb(
        self,
        route_spec: Dict[str, Any],
        qb_event: BlockHeaderEvent,
        amount_in_wei: int,
        candidate_id: str,
        trigger_log: LogEvent,
    ) -> Tuple[ForwardCandidateShadowRecord, ThreeLegStateBundle]:
        """Complete q_b state read and Rust quote before the next head is observed."""
        started = time.monotonic_ns()
        wall_started = datetime.now(timezone.utc).isoformat()
        if hasattr(self.multiplexer, "current_block_number"):
            self.multiplexer.current_block_number = qb_event.block_number
        bundle, quote, disq_reason = await self.execute_qb_evaluation(
            route_spec=route_spec, block_ev=qb_event,
            amount_in_wei=amount_in_wei, run_id=candidate_id,
        )
        completed = time.monotonic_ns()
        if disq_reason:
            qb_status, gross, total_out = "REJECTED", 0, 0
            rejection = disq_reason
        elif quote and quote.get("records"):
            forward = next((row for row in quote["records"] if row.get("is_reverse") is False), quote["records"][0])
            qb_status = forward.get("qualification_status", "UNKNOWN")
            gross = int(forward.get("gross_profit", 0))
            total_out = int(forward.get("total_out", 0))
            rejection = forward.get("reject_reason")
        else:
            qb_status, gross, total_out = "STATE_UNAVAILABLE", 0, 0
            rejection = disq_reason
        eligible = bool(bundle and bundle.is_eligible_for_quote)
        denominator = int(eligible and qb_status in ("CONDITIONAL_GROSS_POSITIVE", "UNPROFITABLE"))
        route_id = route_spec.get("route_id", "_".join(route_spec.get("pools", [])))
        rec = ForwardCandidateShadowRecord(
            candidate_id=candidate_id, route_id=route_id,
            pools=route_spec.get("pools", []), tokens=route_spec.get("tokens", []),
            canonical_block_hash=qb_event.block_hash, block_number=qb_event.block_number,
            qb_quote_status=qb_status, qb_gross_profit=gross, qb_total_out=total_out,
            qb_is_eligible=eligible, qb1_continuity_passed=False,
            qb1_reorg_detected=False, qb1_chain_broken=False,
            qb1_mutually_exclusive_status="QB1_PENDING_CANONICAL_HEAD",
            sendable=False, three_leg_default_off=True,
            timing_info={
                "wall_start_utc": wall_started,
                "event_receipt_monotonic_ns": trigger_log.received_at_ns,
                "event_receipt_utc": trigger_log.received_at_utc,
                "trigger_log_block_hash": trigger_log.block_hash,
                "trigger_log_parent_hash": qb_event.parent_hash,
                "trigger_log_address": trigger_log.address,
                "candidate_processing_completed_monotonic_ns": completed,
                "qb_quote_completed_monotonic_ns": completed if quote else None,
                "qb_duration_monotonic_ns": completed - started if quote else None,
                "wall_utc": datetime.now(timezone.utc).isoformat(),
            },
            rejection_reason=rejection,
            event_receipt_timestamp_ns=trigger_log.received_at_ns,
            quote_completed_timestamp_ns=completed if quote else None,
            canonical_fail_count=int(bundle is None or (not eligible and "HASH" in str(disq_reason))),
            unsupported_count=int("UNSUPPORTED" in str(disq_reason) or "TAX" in str(rejection) or qb_status == "REJECTED"),
            window_denominator=denominator,
            is_degenerate=denominator == 0,
            degenerate_reason="DEGENERATE: window_denominator=0" if denominator == 0 else None,
        )
        return rec, bundle

    async def qualify_candidate_qb1(
        self,
        record: ForwardCandidateShadowRecord,
        route_spec: Dict[str, Any],
        bundle_qb: ThreeLegStateBundle,
        next_block_ev: BlockHeaderEvent,
        amount_in_wei: int,
    ) -> ForwardCandidateShadowRecord:
        """Apply the actual next-head continuity gate and re-quote after q_b completion."""
        if not bundle_qb.is_eligible_for_quote:
            record.qb1_mutually_exclusive_status = "QB_DISQUALIFIED_TAX_OR_FEE"
            return record
        reorg = next_block_ev.parent_hash != bundle_qb.canonical_block_hash
        gap = next_block_ev.block_number - bundle_qb.block_number
        broken = gap != 1 or reorg
        record.qb1_reorg_detected = reorg
        record.qb1_chain_broken = broken
        record.qb1_continuity_passed = not broken
        record.timing_info["next_head_received_monotonic_ns"] = next_block_ev.received_at_ns
        record.timing_info["next_head_received_utc"] = next_block_ev.received_at_utc
        record.timing_info["qb_quote_to_next_head_monotonic_ns"] = (
            next_block_ev.received_at_ns - record.quote_completed_timestamp_ns
            if record.quote_completed_timestamp_ns is not None else None
        )
        record.timing_info["qb_quote_completed_before_next_head"] = (
            record.quote_completed_timestamp_ns <= next_block_ev.received_at_ns
            if record.quote_completed_timestamp_ns is not None else None
        )
        record.timing_info["next_head_block_hash"] = next_block_ev.block_hash
        record.timing_info["next_head_parent_hash"] = next_block_ev.parent_hash
        if broken:
            record.qb1_mutually_exclusive_status = "QB1_REORG_DROPPED" if reorg else "QB1_BLOCK_GAP_DROPPED"
            record.drop_count += 1
            return record
        if hasattr(self.multiplexer, "current_block_number"):
            self.multiplexer.current_block_number = next_block_ev.block_number
        bundle_qb1 = await self.state_reader.fetch_three_leg_bundle(
            route_spec=route_spec,
            target_block_hash=next_block_ev.block_hash,
            target_block_number=next_block_ev.block_number,
        )
        if not bundle_qb1.is_eligible_for_quote:
            record.qb1_mutually_exclusive_status = "QB1_STATE_UNAVAILABLE"
            record.qb1_quote_status = "REJECTED"
            record.rejection_reason = record.rejection_reason or bundle_qb1.disqualification_reason
            return record
        work_dir = os.path.join(self.scratch_dir, f"{record.candidate_id}_qb1_{next_block_ev.block_number}")
        result = await asyncio.to_thread(
            RustShadowBinaryInvoker.run_rust_quote,
            bundle=bundle_qb1, amount_in_wei=amount_in_wei, work_dir=work_dir,
            binary_path=self.frozen_binary_path,
            binary_manifest_path=self.binary_manifest_path,
            trusted_manifest_sha256=self.trusted_manifest_sha256,
        )
        completed = time.monotonic_ns()
        forward = next((row for row in result.get("records", []) if row.get("is_reverse") is False),
                       result.get("records", [{}])[0])
        record.qb1_quote_status = forward.get("qualification_status", "UNKNOWN")
        record.qb1_gross_profit = int(forward.get("gross_profit", 0))
        record.qb1_mutually_exclusive_status = (
            "QB1_PROFITABLE" if record.qb1_quote_status == "CONDITIONAL_GROSS_POSITIVE" and record.qb1_gross_profit > 0
            else "QB1_UNPROFITABLE"
        )
        record.timing_info["qb1_quote_completed_monotonic_ns"] = completed
        record.timing_info["qb1_quote_duration_after_next_head_monotonic_ns"] = completed - next_block_ev.received_at_ns
        return record


def format_fact_assessment(key: str, val: Any, expected: Any, delta: Optional[float] = None) -> str:
    """严守铁律：禁止形容词，必须带数值与差值"""
    if delta is not None:
        return f"{key}: actual={val}, expected={expected}, delta={delta:.6f}"
    return f"{key}: actual={val}, expected={expected}"


async def run_sample_session(
    out_stream_path: str,
    scratch_dir: str = DEFAULT_SCRATCH_DIR,
) -> List[ForwardCandidateShadowRecord]:
    """
    运行离线 Fake 传输层驱动的标准前向影子会话，生成真实流式样本证据
    覆盖：正毛利、负毛利、缺税拒绝、三池不同 Hash、未知 Factory、未知 Fee、Reorg、跳块断裂等
    """
    bin_p, _ = RustShadowBinaryInvoker.resolve_and_verify_binary()
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    h_qb = "0x" + "99" * 32
    h_qb1 = "0x" + "aa" * 32
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    e18 = 10**18

    # 预设储备量响应
    active_reserves: Dict[str, Tuple[int, int]] = {
        p1: (1000 * e18, 4000 * e18),
        p2: (2000 * e18, 2000 * e18),
        p3: (2000 * e18, 1000 * e18),
    }

    def reserves_handler(req: dict) -> dict:
        req_id = req.get("id")
        params = req.get("params", [])
        to_addr = params[0].get("to")
        r0, r1 = active_reserves.get(to_addr, (1000 * e18, 1000 * e18))
        r0_h = r0.to_bytes(32, "big").hex()
        r1_h = r1.to_bytes(32, "big").hex()
        ts_h = (1600000000).to_bytes(32, "big").hex()
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": "0x" + r0_h + r1_h + ts_h,
        }

    transport.set_request_handler(reserves_handler)

    now_ts = float(time.time())
    tax_cache_ok = {
        "schema_version": TAX_CACHE_SCHEMA_VERSION,
        "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
        "slots": {},
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
        }
    }

    reader_ok = W3LegStateReader(awaiter=mux, known_factories={fac}, tax_cache=tax_cache_ok)
    pipeline_ok = ForwardShadowPipeline(
        multiplexer=mux,
        state_reader=reader_ok,
        frozen_binary_path=bin_p,
        scratch_dir=scratch_dir,
    )

    route_spec = {
        "route_id": "route_sample_w3leg",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    qb_ev = BlockHeaderEvent(block_number=100, block_hash=h_qb, parent_hash="0x" + "88"*32, timestamp=int(now_ts))
    qb1_ev_ok = BlockHeaderEvent(block_number=101, block_hash=h_qb1, parent_hash=h_qb, timestamp=int(now_ts) + 1)
    qb1_ev_reorg = BlockHeaderEvent(block_number=101, block_hash=h_qb1, parent_hash="0x" + "77"*32, timestamp=int(now_ts) + 1)
    qb1_ev_gap = BlockHeaderEvent(block_number=102, block_hash=h_qb1, parent_hash=h_qb, timestamp=int(now_ts) + 2)

    records: List[ForwardCandidateShadowRecord] = []

    try:
        # 1. 真实正毛利候选 (CONDITIONAL_GROSS_POSITIVE)
        rec1 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_1_gross_positive",
        )
        records.append(rec1)

        # 2. 真实负毛利候选 (UNPROFITABLE)
        active_reserves[p1] = (1000 * e18, 1000 * e18)
        active_reserves[p2] = (1000 * e18, 1000 * e18)
        active_reserves[p3] = (1000 * e18, 1000 * e18)
        rec2 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_2_unprofitable",
        )
        records.append(rec2)

        # 3. 缺税拒绝候选 (REJECTED by missing tax in Rust / E4 hard gate)
        tax_cache_missing = {
            "schema_version": TAX_CACHE_SCHEMA_VERSION,
            "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
            "slots": {},
            "tax_results": {
                f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 3600.0},
                # 缺失 t1 的 tax 证明
            }
        }
        reader_missing = W3LegStateReader(awaiter=mux, known_factories={fac}, tax_cache=tax_cache_missing)
        pipeline_missing = ForwardShadowPipeline(
            multiplexer=mux,
            state_reader=reader_missing,
            frozen_binary_path=bin_p,
            scratch_dir=scratch_dir,
        )
        rec3 = await pipeline_missing.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_3_missing_tax_rejected",
        )
        records.append(rec3)

        # 4. 过期税拒绝候选 (REJECTED by stale tax TTL > 86400s)
        tax_cache_stale = {
            "schema_version": TAX_CACHE_SCHEMA_VERSION,
            "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
            "slots": {},
            "tax_results": {
                f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
                f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
                f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
                f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
                f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
                f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 90000.0},
            }
        }
        reader_stale = W3LegStateReader(awaiter=mux, known_factories={fac}, tax_cache=tax_cache_stale)
        pipeline_stale = ForwardShadowPipeline(
            multiplexer=mux,
            state_reader=reader_stale,
            frozen_binary_path=bin_p,
            scratch_dir=scratch_dir,
        )
        rec4 = await pipeline_stale.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_4_stale_tax_rejected",
        )
        records.append(rec4)

        # 5. 未知 Factory 拒绝候选 (REJECTED by unknown factory gate)
        route_spec_unknown_fac = {
            "route_id": "route_unknown_factory",
            "pools": [p1, p2, p3],
            "tokens": [t0, t1, t2],
            "pool_metas": {
                p1: {"pool_type": "V2", "factory": "0x" + "fe"*20, "fee_bps": 30.0},
                p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            }
        }
        rec5 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec_unknown_fac,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_5_unknown_factory_rejected",
        )
        records.append(rec5)

        # 6. 未知 Fee 拒绝候选 (REJECTED by missing/unknown fee gate)
        route_spec_unknown_fee = {
            "route_id": "route_unknown_fee",
            "pools": [p1, p2, p3],
            "tokens": [t0, t1, t2],
            "pool_metas": {
                p1: {"pool_type": "V2", "factory": fac},  # 缺 fee_bps
                p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            }
        }
        rec6 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec_unknown_fee,
            qb_event=qb_ev,
            qb1_event=qb1_ev_ok,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_6_unknown_fee_rejected",
        )
        records.append(rec6)

        # 7. Reorg 检测拦截候选
        rec7 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_reorg,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_7_reorg_intercepted",
        )
        records.append(rec7)

        # 8. 跳块断裂拦截候选
        rec8 = await pipeline_ok.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_ev_gap,
            amount_in_wei=1 * e18,
            candidate_id="sample_cand_8_block_gap_broken",
        )
        records.append(rec8)

    finally:
        await mux.stop()

    os.makedirs(os.path.dirname(os.path.abspath(out_stream_path)), exist_ok=True)
    with open(out_stream_path, "w") as f:
        for r in records:
            f.write(json.dumps(r.to_stream_dict()) + "\n")

    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="T010W-A8/A9 Forward Shadow Calling Chain")
    parser.add_argument("--check-binary", action="store_true", help="Check and verify frozen binary sha256")
    parser.add_argument("--generate-stream-sample", type=str, help="Generate stream sample jsonl")
    parser.add_argument("--scratch-dir", type=str, default=DEFAULT_SCRATCH_DIR, help="Scratch directory")
    args = parser.parse_args()

    print("[W3LegForwardShadow] Initializing forward shadow calling chain...")
    if args.check_binary:
        bin_p, sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
        print(f"[W3LegForwardShadow] Frozen binary verified: {bin_p} (sha256: {sha})")

    if args.generate_stream_sample:
        recs = asyncio.run(run_sample_session(args.generate_stream_sample, args.scratch_dir))
        print(f"[W3LegForwardShadow] Generated {len(recs)} sample stream records at {args.generate_stream_sample}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
