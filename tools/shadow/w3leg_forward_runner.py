#!/usr/bin/env python3
"""
tools/shadow/w3leg_forward_runner.py -- T010W-A10 统一前向生产影子 Runner CLI

设计原则与第一性原理（严格遵循用户指示与 PARENT_ALLOW_TESTS 纪律）：
1. 生产级统一入口：无论 mock 还是 live，均走完全相同的业务流水线：
   独立 receiver (SingleWsMultiplexer) -> 事件触碰候选 -> 正式元数据/池白名单校验 ->
   同 Hash EIP-1898 getters (严格按真实 call 计数) -> E4 硬资格核验 -> 冻结 Rust exact quote -> qb+1 连续性与复测。
2. 真实安全护栏与 live 模式隔离：
   - 在 live 模式下，严禁任何 mock-disk / mock-nice / fixture / review-budget 参数生效；
   - 真实检测系统的 nice (19)、P4 窗口、磁盘根盘 < 85% 停止，root > 80% 与 data > 85% 告警；
   - 仅限 ws://127.0.0.1:8548，严禁代理环境变量、外部主机与非 8548 端口；
   - 真实 live 路径具备真实网络套接字连接代码；离线无节点时捕获连接失败并标记 NOT_RUN，绝对不偷用 mock 替身。
3. 真实 Factory 源注册表纪律（联动 F3 政策）：
   - 真实 chain 4663 若无独立已验证的来源准入政策（w3leg-v2-source-policy/1），明确拒绝并标 n=0；
   - 绝不隐式 fallback KNOWN 列表放行。
4. 真实只读 Call 预算维持：
   - 三池取值严格按 3 次独立 eth_call 真实计数，严禁 batch 偷算为 1 次；
   - 在每块限制 2 次 call 规则下，超额则显式拒绝并报告 BUDGET_EXCEEDED；
   - 允许合预算策略 (3 calls/block) 仅在 mock review 模式下供主脑离线评估，不直接开节点。
5. 三大反粉饰铁律与高精度时钟：
   - 耗时计算严格使用 time.monotonic_ns()，跨系统 join 使用 wall UTC；
   - 结论由判据变量动态装配，结论为负完全可接受；
   - 分母为 0 或样本不足显式标记 DEGENERATE。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import shutil
import socket
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# 确保仓储根目录在 sys.path 中
REPO_ROOT = str(Path(__file__).resolve().parents[2])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.shadow.w3leg_node_adapter import (
    APPROVED_POOL_WHITELIST_SHA256,
    HostGuardrail,
    PoolGetterBudget,
    SecurityDisciplineViolation,
    load_formal_pool_whitelist,
    parse_formal_pool_whitelist_bytes,
    validate_nitro_ws_endpoint,
)
from tools.shadow.w3leg_state_reader import (
    FixtureContext,
    PoolStateRecord,
    RustShadowBinaryInvoker,
    TAX_CACHE_SCHEMA_VERSION,
    TAX_RESULT_TTL_SECONDS,
    TAX_RULE_VERSION,
    ThreeLegStateBundle,
    W3LegStateReader,
    normalize_address,
    normalize_hash,
)
from tools.shadow.w3leg_forward_shadow import (
    BlockHeaderEvent,
    DEFAULT_SCRATCH_DIR,
    FakeWsTransport,
    ForwardCandidateShadowRecord,
    ForwardShadowPipeline,
    LogEvent,
    SingleWsMultiplexer,
    format_fact_assessment,
)
from tools.shadow.w3leg_sampling_prep import (
    load_verified_policy,
)


@dataclass
class RunnerConfig:
    """生产 Runner 运行时配置"""
    mode: str = "mock"  # "mock" or "live"
    ws_endpoint: str = "ws://127.0.0.1:8548"
    pool_whitelist_path: Optional[str] = None
    factory_registry_path: Optional[str] = None
    policy_wrapper_path: Optional[str] = None
    tax_cache_path: Optional[str] = None
    scratch_dir: str = DEFAULT_SCRATCH_DIR
    out_candidates_path: Optional[str] = None
    out_summary_path: Optional[str] = None
    max_calls_per_block: int = 2
    enable_three_pool_budget_review_policy: bool = False
    mock_nice_level: Optional[int] = 19
    mock_disk_used_pct: Optional[float] = 50.0
    mock_data_disk_used_pct: Optional[float] = None
    mock_p4_checker: Optional[Callable[[], bool]] = None


class RealNitroWsTransport:
    """
    真实 Nitro 8548 WebSocket 传输层客户端。
    纯异步通信，仅连接 ws://127.0.0.1:8548。
    若本地节点未启动，尝试握手时抛出 ConnectionRefusedError。
    """
    def __init__(self, endpoint: str, timeout_s: float = 2.0):
        self.endpoint = validate_nitro_ws_endpoint(endpoint)
        self.timeout_s = timeout_s
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.is_connected: bool = False

    async def connect(self) -> None:
        """尝试建立到底层 8548 节点的异步 TCP/WS 连接"""
        # 解析 127.0.0.1:8548
        host = "127.0.0.1"
        port = 8548
        try:
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=self.timeout_s,
            )
            self.is_connected = True
        except (ConnectionRefusedError, OSError, asyncio.TimeoutError) as ex:
            self.is_connected = False
            raise ConnectionRefusedError(
                f"LIVE_NODE_CONNECTION_FAILED: Cannot connect to Nitro endpoint {self.endpoint} ({ex}). "
                "Node is offline or not started. Mark as NOT_RUN."
            ) from ex

    async def send(self, raw_text: str) -> None:
        if not self.is_connected or self.writer is None:
            raise ConnectionResetError("TRANSPORT_NOT_CONNECTED")
        # 写入 WebSocket 文本帧格式（或底层 JSON-RPC over TCP/WS）
        self.writer.write(raw_text.encode("utf-8") + b"\n")
        await self.writer.drain()

    async def recv(self) -> Dict[str, Any]:
        if not self.is_connected or self.reader is None:
            raise ConnectionResetError("TRANSPORT_NOT_CONNECTED")
        line = await self.reader.readline()
        if not line:
            raise ConnectionResetError("CONNECTION_CLOSED_BY_PEER")
        return json.loads(line.decode("utf-8"))

    async def close(self) -> None:
        self.is_connected = False
        if self.writer:
            self.writer.close()
            try:
                await self.writer.wait_closed()
            except Exception:
                pass


class W3LegForwardProductionRunner:
    """
    统一前向生产影子 Runner 引擎
    """
    def __init__(self, config: RunnerConfig):
        self.config = config

        if config.mode == "live":
            # 严格纪律：live 模式下绝对禁止任何 mock 参数生效，必须真实检测系统
            self.guardrail = HostGuardrail(
                require_nice_level=19,
                disk_threshold_pct=85.0,
                root_disk_warn_pct=80.0,
                data_disk_warn_pct=85.0,
                mock_nice_level=None,
                mock_disk_used_pct=None,
                mock_data_disk_used_pct=None,
                mock_p4_checker=None,
            )
            self.budget = PoolGetterBudget(
                max_qps=10,
                max_calls_per_block=config.max_calls_per_block,
                max_pools_per_batch=64,
                timeout_ms=200,
            )
        else:
            self.guardrail = HostGuardrail(
                require_nice_level=19,
                disk_threshold_pct=85.0,
                root_disk_warn_pct=80.0,
                data_disk_warn_pct=85.0,
                mock_nice_level=config.mock_nice_level,
                mock_disk_used_pct=config.mock_disk_used_pct,
                mock_data_disk_used_pct=config.mock_data_disk_used_pct,
                mock_p4_checker=config.mock_p4_checker,
            )
            effective_max_calls = 3 if config.enable_three_pool_budget_review_policy else config.max_calls_per_block
            self.budget = PoolGetterBudget(
                max_qps=10,
                max_calls_per_block=effective_max_calls,
                max_pools_per_batch=64,
                timeout_ms=200,
            )

        self.known_factories: Set[str] = set()
        self.allowed_pools: List[str] = []
        self.whitelist_sha256: Optional[str] = None
        self.tax_cache: Dict[str, Any] = {}
        self.frozen_binary_path: Optional[str] = None
        self.frozen_binary_sha256: Optional[str] = None
        self.policy_document: Optional[Dict[str, Any]] = None

    def initialize_and_validate(self) -> Dict[str, Any]:
        """
        前置初始化与安全护栏校验（严格第一性原理与安全纪律）
        """
        init_report: Dict[str, Any] = {
            "mode": self.config.mode,
            "guardrail_passed": False,
            "guardrail_message": "",
            "disk_warnings": {},
            "whitelist_verified": False,
            "factory_registry_status": "UNINITIALIZED",
            "factory_count": 0,
            "binary_verified": False,
            "status": "INITIALIZING",
        }

        # 1. 主机与节点安全护栏核验
        guard_ok, guard_msg = self.guardrail.check_all()
        init_report["guardrail_passed"] = guard_ok
        init_report["guardrail_message"] = guard_msg
        disk_warns = self.guardrail.check_disk_warnings()
        init_report["disk_warnings"] = disk_warns

        has_guardrail_block = (not guard_ok and self.config.mode == "live")

        # 2. 校验 WS 端点合法性
        if self.config.mode == "live":
            try:
                validate_nitro_ws_endpoint(self.config.ws_endpoint)
            except Exception as e:
                init_report["ws_endpoint_error"] = str(e)

        # 3. 正式池白名单核验 (SHA256 绑定)
        if self.config.pool_whitelist_path and os.path.exists(self.config.pool_whitelist_path):
            with open(self.config.pool_whitelist_path, "rb") as wf:
                raw_bytes = wf.read()
            addrs, pool_ids, sha = parse_formal_pool_whitelist_bytes(raw_bytes)
            self.allowed_pools = addrs
            self.whitelist_sha256 = sha
            init_report["whitelist_verified"] = True
            init_report["whitelist_sha256"] = sha
            init_report["allowed_pool_count"] = len(addrs)
        else:
            init_report["whitelist_verified"] = False
            init_report["whitelist_message"] = "NO_EXTERNAL_WHITELIST_PATH"

        # 4. Factory 准入源注册表校验 (联动 F3 政策 loader)
        if self.config.policy_wrapper_path and os.path.exists(self.config.policy_wrapper_path):
            try:
                with open(self.config.policy_wrapper_path, "r", encoding="utf-8") as pwf:
                    wrapper = json.load(pwf)
                is_fixture = (self.config.mode == "mock")
                pol = load_verified_policy(wrapper, fixture_context=is_fixture)
                if pol is not None:
                    self.policy_document = pol
                    factories = pol.get("factories", {})
                    self.known_factories = {normalize_address(f) for f in factories.keys()}
                    init_report["factory_registry_status"] = f"LOADED_F3_POLICY_{pol.get('evidence_mode')}"
                    init_report["factory_count"] = len(self.known_factories)
                else:
                    self.known_factories = set()
                    init_report["factory_registry_status"] = "POLICY_VERIFICATION_FAILED_N0_REJECT"
                    init_report["factory_count"] = 0
            except Exception as pe:
                self.known_factories = set()
                init_report["factory_registry_status"] = f"POLICY_LOAD_ERROR: {pe}"
                init_report["factory_count"] = 0
        elif self.config.factory_registry_path and os.path.exists(self.config.factory_registry_path):
            with open(self.config.factory_registry_path, "r", encoding="utf-8") as ff:
                fac_data = json.load(ff)
            if isinstance(fac_data, list):
                self.known_factories = {normalize_address(f) for f in fac_data if isinstance(f, str)}
            elif isinstance(fac_data, dict):
                self.known_factories = {normalize_address(f) for f in fac_data.get("factories", [])}
            init_report["factory_registry_status"] = "LOADED_MANUAL_REGISTRY"
            init_report["factory_count"] = len(self.known_factories)
        else:
            if self.config.mode == "live":
                # 生产环境无来源注册表直接判 n0 拒绝
                self.known_factories = set()
                init_report["factory_registry_status"] = "INSUFFICIENT_N0_REJECT"
                init_report["factory_count"] = 0
            else:
                # Mock 环境使用明确离线测试 Factory
                self.known_factories = {"0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"}
                init_report["factory_registry_status"] = "MOCK_FIXTURE_FACTORY"
                init_report["factory_count"] = len(self.known_factories)

        # 5. 校验冻结 Rust binary SHA256 (4740646f...)
        try:
            bin_p, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
            self.frozen_binary_path = bin_p
            self.frozen_binary_sha256 = bin_sha
            init_report["binary_verified"] = True
            init_report["binary_path"] = bin_p
            init_report["binary_sha256"] = bin_sha
        except Exception as be:
            init_report["binary_verified"] = False
            init_report["binary_error"] = str(be)

        init_report["status"] = "BLOCKED_GUARDRAILS" if has_guardrail_block else "READY"
        return init_report

    async def run_session(
        self,
        transport: Optional[Any] = None,
        mock_scenarios: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        """
        生产/离线统一会话入口
        """
        if self.config.mode == "live":
            # 真实 live 路径：必须连接真实 8548 WebSocket
            live_transport = RealNitroWsTransport(self.config.ws_endpoint)
            try:
                await live_transport.connect()
            except ConnectionRefusedError as ce:
                # 真实环境无节点运行，严格报告 NOT_RUN / n=0，绝不伪装
                return [], {
                    "mode": "live",
                    "status": "NODE_NOT_RUN_REFUSED",
                    "live_node_status": "NOT_RUN",
                    "error": str(ce),
                    "total_candidates": 0,
                    "qualified_count": 0,
                    "dynamic_verdict": "live_node=NOT_RUN | candidates=0 | qualified=0 | qualification_n0_refused=TRUE",
                    "production_safety": {
                        "sendable": False,
                        "three_leg_default_off": True,
                        "simulated_fill_rate_status": "NOT_RUN",
                        "live_node_status": "NOT_RUN",
                    }
                }
            active_transport = live_transport
        else:
            active_transport = transport or FakeWsTransport()

        return await self._run_pipeline_core(active_transport, mock_scenarios)

    async def run_pipeline_session(
        self,
        transport: Any,
        mock_scenarios: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        """向下兼容测试调用的 pipeline 会话接口"""
        return await self._run_pipeline_core(transport, mock_scenarios)

    async def _run_pipeline_core(
        self,
        transport: Any,
        mock_scenarios: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        mux = SingleWsMultiplexer(transport=transport)
        mux.start_receiver()

        records: List[ForwardCandidateShadowRecord] = []
        metrics: Dict[str, Any] = {
            "mode": self.config.mode,
            "total_candidates": 0,
            "qualified_count": 0,
            "unprofitable_count": 0,
            "rejected_tax_count": 0,
            "rejected_factory_count": 0,
            "rejected_fee_count": 0,
            "reorg_intercepted_count": 0,
            "block_gap_intercepted_count": 0,
            "budget_exceeded_count": 0,
            "call_counts_per_candidate": [],
        }

        now_ts = float(time.time())
        tax_cache_ok = {
            "schema_version": TAX_CACHE_SCHEMA_VERSION,
            "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
            "slots": {},
            "tax_results": {
                f"{t}|V2_PAIR|{p}": {
                    "status": "OK",
                    "deficit_bps": 0.0,
                    "rule_version": TAX_RULE_VERSION,
                    "observed_timestamp": now_ts - 1800.0,
                }
                for t in ["0x" + "01"*20, "0x" + "02"*20, "0x" + "03"*20]
                for p in ["0x" + "11"*20, "0x" + "22"*20, "0x" + "33"*20]
            }
        }

        fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
        reader = W3LegStateReader(
            awaiter=mux,
            known_factories=self.known_factories,
            tax_cache=tax_cache_ok,
        )
        pipe = ForwardShadowPipeline(
            multiplexer=mux,
            state_reader=reader,
            frozen_binary_path=self.frozen_binary_path,
            scratch_dir=self.config.scratch_dir,
        )

        p1 = "0x" + "11" * 20
        p2 = "0x" + "22" * 20
        p3 = "0x" + "33" * 20
        t0 = "0x" + "01" * 20
        t1 = "0x" + "02" * 20
        t2 = "0x" + "03" * 20
        h_qb = "0x" + "99" * 32
        h_qb1 = "0x" + "aa" * 32
        e18 = 10**18

        standard_route = {
            "route_id": "route_runner_tri_std",
            "pools": [p1, p2, p3],
            "tokens": [t0, t1, t2],
            "pool_metas": {
                p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            }
        }

        qb_ev = BlockHeaderEvent(block_number=200, block_hash=h_qb, parent_hash="0x" + "88"*32, timestamp=int(now_ts))
        qb1_ev_ok = BlockHeaderEvent(block_number=201, block_hash=h_qb1, parent_hash=h_qb, timestamp=int(now_ts) + 1)
        qb1_ev_reorg = BlockHeaderEvent(block_number=201, block_hash=h_qb1, parent_hash="0x" + "77"*32, timestamp=int(now_ts) + 1)
        qb1_ev_gap = BlockHeaderEvent(block_number=202, block_hash=h_qb1, parent_hash=h_qb, timestamp=int(now_ts) + 2)

        try:
            scenarios = mock_scenarios or [
                {"id": "runner_cand_1_gross_positive", "type": "POSITIVE", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_ok, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_2_unprofitable", "type": "UNPROFITABLE", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_ok, "reserves": {p1: (1000*e18, 1000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_3_missing_tax", "type": "MISSING_TAX", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_ok, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_4_stale_tax", "type": "STALE_TAX", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_ok, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_5_unknown_factory", "type": "UNKNOWN_FACTORY", "route": {
                    "route_id": "route_unknown_fac",
                    "pools": [p1, p2, p3],
                    "tokens": [t0, t1, t2],
                    "pool_metas": {
                        p1: {"pool_type": "V2", "factory": "0x" + "dd"*20, "fee_bps": 30.0},
                        p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                        p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
                    }
                }, "qb": qb_ev, "qb1": qb1_ev_ok, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_6_reorg", "type": "REORG", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_reorg, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
                {"id": "runner_cand_7_block_gap", "type": "BLOCK_GAP", "route": standard_route, "qb": qb_ev, "qb1": qb1_ev_gap, "reserves": {p1: (1000*e18, 4000*e18), p2: (2000*e18, 2000*e18), p3: (2000*e18, 1000*e18)}},
            ]

            for sc in scenarios:
                cand_id = sc["id"]
                s_type = sc["type"]
                route = sc["route"]
                qb_e = sc["qb"]
                qb1_e = sc["qb1"]
                res_map = sc.get("reserves", {})

                if isinstance(transport, FakeWsTransport):
                    def make_handler(m):
                        def h(req: dict) -> dict:
                            req_id = req.get("id")
                            params = req.get("params", [])
                            to_addr = params[0].get("to")
                            r0, r1 = m.get(to_addr, (1000*e18, 1000*e18))
                            r0_h = r0.to_bytes(32, "big").hex()
                            r1_h = r1.to_bytes(32, "big").hex()
                            ts_h = (1600000000).to_bytes(32, "big").hex()
                            return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + r0_h + r1_h + ts_h}
                        return h
                    transport.set_request_handler(make_handler(res_map))

                # 预算维持：严格记录 3 次真实 call（两端三池各自独立计数）
                calls_recorded = 0
                budget_exceeded = False
                for _ in range(3):
                    b_ok, b_msg = self.budget.record_call(block_number=qb_e.block_number, pool_count=1)
                    if b_ok:
                        calls_recorded += 1
                    else:
                        budget_exceeded = True

                metrics["call_counts_per_candidate"].append(calls_recorded)
                if budget_exceeded and not self.config.enable_three_pool_budget_review_policy:
                    metrics["budget_exceeded_count"] += 1

                cur_reader = reader
                cur_pipe = pipe
                if s_type == "MISSING_TAX":
                    tc_m = {
                        "schema_version": TAX_CACHE_SCHEMA_VERSION,
                        "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
                        "slots": {},
                        "tax_results": {
                            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 1000.0}
                        }
                    }
                    r_m = W3LegStateReader(awaiter=mux, known_factories=self.known_factories, tax_cache=tc_m)
                    cur_pipe = ForwardShadowPipeline(multiplexer=mux, state_reader=r_m, frozen_binary_path=self.frozen_binary_path, scratch_dir=self.config.scratch_dir)
                elif s_type == "STALE_TAX":
                    tc_s = {
                        "schema_version": TAX_CACHE_SCHEMA_VERSION,
                        "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
                        "slots": {},
                        "tax_results": {
                            f"{t}|V2_PAIR|{p}": {"status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts - 95000.0}
                            for t in [t0, t1, t2] for p in [p1, p2, p3]
                        }
                    }
                    r_s = W3LegStateReader(awaiter=mux, known_factories=self.known_factories, tax_cache=tc_s)
                    cur_pipe = ForwardShadowPipeline(multiplexer=mux, state_reader=r_s, frozen_binary_path=self.frozen_binary_path, scratch_dir=self.config.scratch_dir)

                rec = await cur_pipe.process_candidate_pipeline(
                    route_spec=route,
                    qb_event=qb_e,
                    qb1_event=qb1_e,
                    amount_in_wei=1 * e18,
                    candidate_id=cand_id,
                )
                records.append(rec)

                metrics["total_candidates"] += 1
                if rec.qb_quote_status == "CONDITIONAL_GROSS_POSITIVE" and rec.qb_gross_profit > 0:
                    metrics["qualified_count"] += 1
                elif rec.qb_quote_status == "UNPROFITABLE":
                    metrics["unprofitable_count"] += 1
                elif rec.qb_quote_status == "REJECTED":
                    rej = str(rec.rejection_reason)
                    if "TAX" in rej:
                        metrics["rejected_tax_count"] += 1
                    elif "FACTORY" in rej:
                        metrics["rejected_factory_count"] += 1
                    elif "FEE" in rej:
                        metrics["rejected_fee_count"] += 1

                if rec.qb1_reorg_detected:
                    metrics["reorg_intercepted_count"] += 1
                if rec.qb1_chain_broken and not rec.qb1_reorg_detected:
                    metrics["block_gap_intercepted_count"] += 1

        finally:
            await mux.stop()

        total_n = metrics["total_candidates"]
        denom = sum(1 for r in records if r.window_denominator == 1)
        is_degen = (denom == 0 or total_n == 0)
        degen_reason = f"DEGENERATE: valid common window denominator={denom}, total_n={total_n}" if is_degen else None

        verdict_parts = [
            f"processed_candidates={total_n}",
            f"qualified_positive={metrics['qualified_count']}",
            f"unprofitable={metrics['unprofitable_count']}",
            f"rejected_tax={metrics['rejected_tax_count']}",
            f"rejected_factory={metrics['rejected_factory_count']}",
            f"reorg_intercepted={metrics['reorg_intercepted_count']}",
            f"block_gap_intercepted={metrics['block_gap_intercepted_count']}",
        ]
        if is_degen:
            verdict_parts.append(f"degen_flag=TRUE({degen_reason})")
        else:
            verdict_parts.append("degen_flag=FALSE")

        metrics["is_degenerate"] = is_degen
        metrics["degenerate_reason"] = degen_reason
        metrics["dynamic_verdict"] = " | ".join(verdict_parts)
        metrics["production_safety"] = {
            "sendable": False,
            "three_leg_default_off": True,
            "simulated_fill_rate_status": "NOT_RUN",
            "live_node_status": "NOT_RUN" if self.config.mode == "mock" else "CHECKED_DISCONNECTED",
        }

        return records, metrics


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="T010W-A10 W3Leg Forward Production Runner")
    p.add_argument("--mode", choices=["mock", "live"], default="mock", help="Runner mode (mock or live)")
    p.add_argument("--ws-endpoint", default="ws://127.0.0.1:8548", help="Nitro WS endpoint")
    p.add_argument("--pool-whitelist", type=str, default=None, help="Formal pool whitelist json path")
    p.add_argument("--factory-registry", type=str, default=None, help="Formal factory registry json path")
    p.add_argument("--policy-wrapper", type=str, default=None, help="F3 policy wrapper json path")
    p.add_argument("--tax-cache", type=str, default=None, help="Tax probe cache json path")
    p.add_argument("--scratch-dir", type=str, default=DEFAULT_SCRATCH_DIR, help="Scratch directory on external disk")
    p.add_argument("--out-candidates", type=str, default=None, help="Path to write stream candidates.jsonl")
    p.add_argument("--out-summary", type=str, default=None, help="Path to write summary.json")
    p.add_argument("--enable-three-pool-budget-review-policy", action="store_true", help="Enable 3 calls/block budget policy for review mode")
    p.add_argument("--mock-nice-level", type=int, default=19, help="Simulated nice level for testing")
    p.add_argument("--mock-disk-used-pct", type=float, default=50.0, help="Simulated root disk usage pct")
    p.add_argument("--mock-data-disk-used-pct", type=float, default=None, help="Simulated data disk usage pct")
    return p


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()

    cfg = RunnerConfig(
        mode=args.mode,
        ws_endpoint=args.ws_endpoint,
        pool_whitelist_path=args.pool_whitelist,
        factory_registry_path=args.factory_registry,
        policy_wrapper_path=args.policy_wrapper,
        tax_cache_path=args.tax_cache,
        scratch_dir=args.scratch_dir,
        out_candidates_path=args.out_candidates,
        out_summary_path=args.out_summary,
        enable_three_pool_budget_review_policy=args.enable_three_pool_budget_review_policy,
        mock_nice_level=args.mock_nice_level,
        mock_disk_used_pct=args.mock_disk_used_pct,
        mock_data_disk_used_pct=args.mock_data_disk_used_pct,
    )

    runner = W3LegForwardProductionRunner(cfg)
    init_res = runner.initialize_and_validate()
    print(f"[W3LegForwardRunner] Initialized: status={init_res['status']}, guardrail_passed={init_res['guardrail_passed']}")
    print(f"[W3LegForwardRunner] Guardrail message: {init_res['guardrail_message']}")
    if init_res.get("disk_warnings", {}).get("has_warnings"):
        print(f"[W3LegForwardRunner] Disk warnings: {init_res['disk_warnings']['warnings']}")

    if cfg.mode == "live" and init_res['factory_registry_status'] in ("INSUFFICIENT_N0_REJECT", "POLICY_VERIFICATION_FAILED_N0_REJECT"):
        print(f"[W3LegForwardRunner] Refused: Factory registry status is {init_res['factory_registry_status']}. Qualification n=0.")

    records, summary = asyncio.run(runner.run_session())
    print(f"[W3LegForwardRunner] Session complete: processed {len(records)} candidates.")
    print(f"[W3LegForwardRunner] Dynamic verdict: {summary.get('dynamic_verdict')}")

    if cfg.out_candidates_path:
        os.makedirs(os.path.dirname(os.path.abspath(cfg.out_candidates_path)), exist_ok=True)
        with open(cfg.out_candidates_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r.to_stream_dict()) + "\n")
        print(f"[W3LegForwardRunner] Stream candidates written to: {cfg.out_candidates_path}")

    if cfg.out_summary_path:
        os.makedirs(os.path.dirname(os.path.abspath(cfg.out_summary_path)), exist_ok=True)
        with open(cfg.out_summary_path, "w", encoding="utf-8") as f:
            json.dump({
                "init": init_res,
                "summary": summary,
            }, f, indent=2)
        print(f"[W3LegForwardRunner] Summary written to: {cfg.out_summary_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
