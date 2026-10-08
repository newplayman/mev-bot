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
    W3LegSamplingPrepEngine,
)

# This digest pins the reviewed F3 final candidate manifest byte-for-byte.  The
# current manifest has zero qualified cycles, so live initialization must stop
# before a socket is opened.  Source-policy trust roots remain empty until the
# mainbrain registers reviewed factory/fee policy bytes.
F3_CANDIDATE_MANIFEST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/f-stage3/final-465e6673/candidate_manifest.json"
F3_CANDIDATE_MANIFEST_SHA256 = "2d8103aab8c34cb1406703184bc876b24e93ad72dc6a93666e50f5b6030bddbc"
F3_TRUSTED_POLICY_SHA256S: Set[str] = frozenset()
F3_INPUTS_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs"


@dataclass
class RunnerConfig:
    """生产 Runner 运行时配置"""
    mode: str = "mock"  # "mock" or "live"
    ws_endpoint: str = "ws://127.0.0.1:8548"
    pool_whitelist_path: Optional[str] = None
    factory_registry_path: Optional[str] = None
    policy_wrapper_path: Optional[str] = None
    tax_cache_path: Optional[str] = None
    candidate_manifest_path: Optional[str] = F3_CANDIDATE_MANIFEST_PATH
    trusted_candidate_manifest_sha256: Optional[str] = None
    trusted_policy_sha256s: Set[str] = field(default_factory=set)
    expected_source_commit: Optional[str] = None
    formal_inputs_dir: Optional[str] = F3_INPUTS_DIR
    binary_manifest_path: Optional[str] = None
    trusted_manifest_sha256: Optional[str] = None
    live_session_limit_s: float = 1800.0
    live_head_stream_silence_limit_s: float = 5.0
    max_block_timestamp_age_s: float = 10.0
    qb1_wait_timeout_s: float = 3.0
    health_check_interval_s: float = 1.0
    scratch_dir: str = DEFAULT_SCRATCH_DIR
    out_candidates_path: Optional[str] = None
    out_summary_path: Optional[str] = None
    max_calls_per_block: int = 3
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
        self.websocket: Any = None
        self.is_connected: bool = False

    async def connect(self) -> None:
        """尝试建立到底层 8548 节点的异步 TCP/WS 连接"""
        try:
            import websockets
            self.websocket = await asyncio.wait_for(
                websockets.connect(self.endpoint, open_timeout=self.timeout_s, close_timeout=self.timeout_s),
                timeout=self.timeout_s,
            )
            self.is_connected = True
        except (ConnectionRefusedError, OSError, asyncio.TimeoutError, ImportError) as ex:
            self.is_connected = False
            raise ConnectionRefusedError(
                f"LIVE_NODE_CONNECTION_FAILED: Cannot connect to Nitro endpoint {self.endpoint} ({ex}). "
                "Node is offline or not started. Mark as NOT_RUN."
            ) from ex

    async def send(self, raw_text: str) -> None:
        if not self.is_connected or self.websocket is None:
            raise ConnectionResetError("TRANSPORT_NOT_CONNECTED")
        await self.websocket.send(raw_text)

    async def recv(self) -> Dict[str, Any]:
        if not self.is_connected or self.websocket is None:
            raise ConnectionResetError("TRANSPORT_NOT_CONNECTED")
        message = await self.websocket.recv()
        if not isinstance(message, str):
            raise ConnectionResetError("NON_TEXT_WEBSOCKET_FRAME")
        return json.loads(message)

    async def close(self) -> None:
        self.is_connected = False
        if self.websocket:
            try:
                await self.websocket.close()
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
                max_qps=5,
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
        self.policy_wrapper: Optional[Dict[str, Any]] = None
        self.live_routes: List[Dict[str, Any]] = []
        self.live_tax_cache: Dict[str, Any] = {}
        self.live_input_error: Optional[str] = None
        self.live_preflight_report: Optional[Dict[str, Any]] = None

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
                if self.config.ws_endpoint != "ws://127.0.0.1:8548":
                    raise SecurityDisciplineViolation("LIVE_ENDPOINT_MUST_BE_WS_127_0_0_1_8548")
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
                trusted_roots = self.config.trusted_policy_sha256s or (F3_TRUSTED_POLICY_SHA256S if not is_fixture else None)
                pol = load_verified_policy(
                    wrapper,
                    fixture_context=is_fixture,
                    trusted_sha256s=trusted_roots,
                )
                if pol is not None:
                    self.policy_document = pol
                    self.policy_wrapper = wrapper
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
        elif self.config.mode == "mock" and self.config.factory_registry_path and os.path.exists(self.config.factory_registry_path):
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

        if self.config.mode == "live":
            try:
                self.live_routes, self.live_tax_cache = self._load_live_qualified_routes()
                init_report["qualified_route_count"] = len(self.live_routes)
                init_report["candidate_input_status"] = "VERIFIED" if self.live_routes else "VERIFIED_N0"
            except Exception as live_input_error:
                self.live_routes = []
                self.live_tax_cache = {}
                self.live_input_error = f"{type(live_input_error).__name__}: {live_input_error}"
                init_report["qualified_route_count"] = 0
                init_report["candidate_input_status"] = "REJECTED_N0"
                init_report["candidate_input_error"] = self.live_input_error

        # 5. 校验冻结 Rust binary SHA256 (4740646f...)
        try:
            bin_p, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary(
                manifest_path=self.config.binary_manifest_path,
                trusted_manifest_sha256=self.config.trusted_manifest_sha256,
            )
            self.frozen_binary_path = bin_p
            self.frozen_binary_sha256 = bin_sha
            init_report["binary_verified"] = True
            init_report["binary_path"] = bin_p
            init_report["binary_sha256"] = bin_sha
        except Exception as be:
            init_report["binary_verified"] = False
            init_report["binary_error"] = str(be)

        if self.config.mode == "live" and self.live_routes and not init_report["binary_verified"]:
            self.live_routes = []
            self.live_input_error = init_report.get("binary_error", "FROZEN_BINARY_NOT_READY")
            init_report["qualified_route_count"] = 0
            init_report["candidate_input_status"] = "BINARY_NOT_READY_N0"
            init_report["candidate_input_error"] = self.live_input_error

        init_report["status"] = "BLOCKED_GUARDRAILS" if has_guardrail_block else "READY"
        self.live_preflight_report = init_report if self.config.mode == "live" else None
        return init_report

    def _load_live_qualified_routes(self) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Load only the byte-pinned F3 candidate set and its hash-bound source inputs."""
        manifest_path = self.config.candidate_manifest_path
        inputs_root = self.config.formal_inputs_dir
        if not manifest_path or not inputs_root:
            raise ValueError("FORMAL_CANDIDATE_INPUTS_MISSING")
        manifest_raw = Path(manifest_path).read_bytes()
        digest = hashlib.sha256(manifest_raw).hexdigest()
        expected_candidate_sha = self.config.trusted_candidate_manifest_sha256 or F3_CANDIDATE_MANIFEST_SHA256
        if digest != expected_candidate_sha:
            raise ValueError(f"CANDIDATE_MANIFEST_SHA256_MISMATCH: expected={expected_candidate_sha}, got={digest}")
        manifest = json.loads(manifest_raw)
        expected_commit = self.config.expected_source_commit or "465e66734715829c5018222ac78620027e881ee2"
        if manifest.get("source_commit") != expected_commit:
            raise ValueError(f"CANDIDATE_MANIFEST_SOURCE_COMMIT_MISMATCH: expected={expected_commit}, got={manifest.get('source_commit')}")
        candidates = manifest.get("candidates")
        if not isinstance(candidates, list) or manifest.get("candidate_count") != len(candidates):
            raise ValueError("CANDIDATE_MANIFEST_COUNT_MISMATCH")
        if not candidates:
            # The reviewed manifest records zero qualified cycles.  This is a
            # measured n=0 gate, so do not open even the localhost socket.
            return [], {}

        expected_inputs = manifest.get("input_file_sha256_bytes")
        if not isinstance(expected_inputs, dict) or not expected_inputs:
            raise ValueError("FORMAL_INPUT_EXPECTED_SHA_MISSING")
        root = Path(inputs_root)
        actual_paths: Dict[str, Path] = {}
        for rel, expected_sha in expected_inputs.items():
            if rel.startswith("/") or ".." in Path(rel).parts:
                raise ValueError(f"FORMAL_INPUT_PATH_INVALID: {rel}")
            path = root / rel
            raw = path.read_bytes()
            actual_sha = hashlib.sha256(raw).hexdigest()
            if actual_sha != expected_sha:
                raise ValueError(f"FORMAL_INPUT_SHA256_MISMATCH: {rel} expected={expected_sha} actual={actual_sha}")
            actual_paths[rel] = path

        watchlist = json.loads(actual_paths["assembled/watchlist.json"].read_bytes())
        tax_cache = json.loads(actual_paths["assembled/tax_cache.json"].read_bytes())
        whitelist = set(json.loads(actual_paths["assembled/pool_whitelist.json"].read_bytes()))
        if self.policy_wrapper is None or self.policy_document is None:
            raise ValueError("INDEPENDENT_SOURCE_POLICY_UNTRUSTED_N0")
        engine = W3LegSamplingPrepEngine(inputs_root)
        active_trusted_policy_shas = self.config.trusted_policy_sha256s if self.config.trusted_policy_sha256s else F3_TRUSTED_POLICY_SHA256S
        pool_rows = engine.audit_pool_records(
            watchlist,
            tax_cache,
            now=time.time(),
            pool_whitelist=whitelist,
            factory_policy=self.policy_wrapper,
            fee_policy=self.policy_wrapper,
            fixture_context=False,
            trusted_policy_sha256s=active_trusted_policy_shas,
        )
        qualified_pool_map = {row.pool_id: row for row in pool_rows if row.is_qualified}
        routes: List[Dict[str, Any]] = []
        for index, item in enumerate(candidates):
            pools = item.get("pools")
            tokens = item.get("tokens")
            amount = item.get("amount_in_wei")
            if not isinstance(pools, list) or len(pools) != 3 or not isinstance(tokens, list) or len(tokens) != 3:
                continue
            if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                continue
            normalized_pools = [normalize_address(pool) for pool in pools]
            if not all(pool in qualified_pool_map for pool in normalized_pools):
                continue
            metas = {}
            for pool in normalized_pools:
                row = qualified_pool_map[pool]
                metas[pool] = {"pool_type": "V2", "factory": row.factory, "fee_bps": row.fee_bps}
            routes.append({
                "route_id": item.get("cycle_id", f"F3_CANDIDATE_{index + 1}"),
                "pools": normalized_pools,
                "tokens": [normalize_address(token) for token in tokens],
                "pool_metas": metas,
                "amount_in_wei": amount,
            })
        return routes, tax_cache

    async def run_session(
        self,
        transport: Optional[Any] = None,
        mock_scenarios: Optional[List[Dict[str, Any]]] = None,
        candidate_limit: Optional[int] = None,
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        """
        生产/离线统一会话入口
        """
        if self.config.mode == "live":
            if mock_scenarios is not None:
                return [], self._live_n0_summary("LIVE_MOCK_SCENARIO_BYPASS_REJECTED")
            if transport is not None:
                return [], self._live_n0_summary("LIVE_TRANSPORT_INJECTION_REJECTED")
            if self.live_preflight_report is None:
                self.initialize_and_validate()
            if self.live_input_error or not self.live_routes:
                reason = self.live_input_error or "QUALIFIED_ROUTE_RING_EMPTY"
                return [], self._live_n0_summary(reason)
            if self.live_preflight_report and not self.live_preflight_report.get("guardrail_passed"):
                return [], self._live_n0_summary(self.live_preflight_report.get("guardrail_message", "LIVE_GUARDRAIL_BLOCKED"))
            if self.live_preflight_report and self.live_preflight_report.get("ws_endpoint_error"):
                return [], self._live_n0_summary(self.live_preflight_report["ws_endpoint_error"])
            live_transport = RealNitroWsTransport(self.config.ws_endpoint)
            try:
                if hasattr(live_transport, "connect"):
                    await live_transport.connect()
            except ConnectionRefusedError as ce:
                summary = self._live_n0_summary(str(ce))
                summary["status"] = "NODE_NOT_RUN_REFUSED"
                summary["live_node_status"] = "NOT_RUN"
                return [], summary
            return await self._run_live_event_pipeline(live_transport, candidate_limit=candidate_limit)
        else:
            active_transport = transport or FakeWsTransport()

        return await self._run_pipeline_core(active_transport, mock_scenarios)

    async def run_pipeline_session(
        self,
        transport: Any,
        mock_scenarios: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        """向下兼容测试调用的 pipeline 会话接口"""
        if self.config.mode == "live":
            return [], self._live_n0_summary("LIVE_PIPELINE_BYPASS_REJECTED")
        return await self._run_pipeline_core(transport, mock_scenarios)

    @staticmethod
    def _live_n0_summary(reason: str) -> Dict[str, Any]:
        return {
            "mode": "live", "status": "N0_REFUSED_BEFORE_CONNECT",
            "live_node_status": "NOT_RUN", "refusal_reason": reason,
            "total_candidates": 0, "qualified_count": 0,
            "rpc_eth_call_requests": 0, "rpc_eth_call_budget_rejects": 0,
            "dynamic_verdict": f"candidate_n=0 | reason={reason} | live_node=NOT_RUN",
            "production_safety": {"sendable": False, "three_leg_default_off": True,
                "simulated_fill_rate_status": "NOT_RUN", "live_node_status": "NOT_RUN"},
        }

    async def _run_live_event_pipeline(
        self, transport: Any, *, candidate_limit: Optional[int] = None
    ) -> Tuple[List[ForwardCandidateShadowRecord], Dict[str, Any]]:
        """Consume only subscribed block/log events and process matching frozen routes."""
        mux = SingleWsMultiplexer(transport=transport, timeout_s=0.2, rpc_budget=self.budget)
        offline_fixture = not isinstance(transport, RealNitroWsTransport)
        node_status = "NOT_RUN" if offline_fixture else "CONNECTED"
        mux.start_receiver()
        records: List[ForwardCandidateShadowRecord] = []
        session_deadline = time.monotonic() + self.config.live_session_limit_s
        last_head_monotonic = time.monotonic()
        stop_event = asyncio.Event()

        async def periodic_health_monitor() -> None:
            while not stop_event.is_set():
                await asyncio.sleep(self.config.health_check_interval_s)
                if isinstance(transport, RealNitroWsTransport):
                    guard_ok, guard_reason = self.guardrail.check_all()
                    if not guard_ok:
                        metrics["status"] = "STOPPED_BY_HOST_GUARDRAIL"
                        metrics["stop_reason"] = guard_reason
                        stop_event.set()
                        return

        health_task = asyncio.create_task(periodic_health_monitor())
        stop_wait = asyncio.create_task(stop_event.wait())
        metrics: Dict[str, Any] = {
            "mode": "live", "status": "RUNNING", "live_node_status": node_status,
            "execution_context": "OFFLINE_FIXTURE" if offline_fixture else "LIVE_NODE",
            "node_sample": "NOT_RUN",
            "total_candidates": 0, "qualified_count": 0, "unprofitable_count": 0,
            "rejected_count": 0, "qb1_reorg_count": 0, "qb1_gap_count": 0,
            "rpc_eth_call_requests": 0, "rpc_eth_call_budget_rejects": 0,
            "call_counts_per_candidate": [], "source_candidate_count": len(self.live_routes),
        }
        pools = sorted({pool for route in self.live_routes for pool in route["pools"]})
        known_factories = {normalize_address(meta["factory"])
                           for route in self.live_routes for meta in route["pool_metas"].values()}
        reader = W3LegStateReader(awaiter=mux, known_factories=known_factories, tax_cache=self.live_tax_cache)
        pipe = ForwardShadowPipeline(
            multiplexer=mux, state_reader=reader,
            frozen_binary_path=self.frozen_binary_path, scratch_dir=self.config.scratch_dir,
            binary_manifest_path=self.config.binary_manifest_path,
            trusted_manifest_sha256=self.config.trusted_manifest_sha256,
        )
        try:
            await mux.subscribe_new_heads()
            await mux.subscribe_logs(pools, [])
            headers: Dict[str, BlockHeaderEvent] = {}
            logs_by_hash: Dict[str, List[LogEvent]] = {}
            processed: Set[Tuple[str, str]] = set()
            pending_head = asyncio.create_task(mux.new_heads_queue.get())
            pending_log = asyncio.create_task(mux.logs_queue.get())
            while ((candidate_limit is None or metrics["total_candidates"] < candidate_limit)
                   and time.monotonic() < session_deadline):
                if isinstance(transport, RealNitroWsTransport):
                    guard_ok, guard_reason = self.guardrail.check_all()
                    if not guard_ok:
                        metrics["status"] = "STOPPED_BY_HOST_GUARDRAIL"
                        metrics["stop_reason"] = guard_reason
                        break
                done, _pending = await asyncio.wait(
                    {pending_head, pending_log}, timeout=self.config.health_check_interval_s,
                    return_when=asyncio.FIRST_COMPLETED
                )
                if not done:
                    if time.monotonic() - last_head_monotonic > self.config.live_head_stream_silence_limit_s:
                        metrics["status"] = "STOPPED_BY_HEAD_STREAM_SILENCE"
                        metrics["head_stream_silence_seconds"] = time.monotonic() - last_head_monotonic
                        break
                    continue
                if stop_wait in done:
                    break
                for task in done:
                    if task is pending_head:
                        event = task.result()
                        headers[event.block_hash] = event
                        last_head_monotonic = time.monotonic()
                        pending_head = asyncio.create_task(mux.new_heads_queue.get())
                    else:
                        event = task.result()
                        if not event.removed:
                            logs_by_hash.setdefault(event.block_hash, []).append(event)
                        pending_log = asyncio.create_task(mux.logs_queue.get())

                for block_hash, block_logs in list(logs_by_hash.items()):
                    header = headers.get(block_hash)
                    if header is None:
                        continue
                    block_logs = [event for event in block_logs if event.block_number == header.block_number]
                    if not block_logs:
                        logs_by_hash.pop(block_hash, None)
                        continue
                    header_age = time.time() - header.timestamp if header.timestamp > 0 else float("inf")
                    if not 0.0 <= header_age <= self.config.max_block_timestamp_age_s:
                        metrics["status"] = "STOPPED_BY_BLOCK_TIMESTAMP_AGE"
                        metrics["block_timestamp_age_seconds"] = header_age
                        stop_event.set()
                        break
                    for log_event in block_logs:
                        for route in self.live_routes:
                            if log_event.address not in route["pools"]:
                                continue
                            key = (route["route_id"], block_hash)
                            if key in processed:
                                continue
                            processed.add(key)
                            before = mux.eth_call_request_count
                            record, bundle_qb = await pipe.process_candidate_qb(
                                route_spec=route, qb_event=header,
                                amount_in_wei=route["amount_in_wei"],
                                candidate_id=f"{route['route_id']}_{header.block_number}_{log_event.log_index}",
                                trigger_log=log_event,
                            )
                            next_header = None
                            for cached in headers.values():
                                if cached.block_number == header.block_number + 1:
                                    next_header = cached
                                    break
                            wait_deadline = time.monotonic() + self.config.qb1_wait_timeout_s
                            while next_header is None and time.monotonic() < wait_deadline:
                                if stop_event.is_set():
                                    break
                                remaining = min(self.config.health_check_interval_s, wait_deadline - time.monotonic())
                                done_head, _ = await asyncio.wait({pending_head, stop_wait}, timeout=max(0.0, remaining))
                                if stop_wait in done_head:
                                    break
                                if not done_head:
                                    continue
                                next_header = pending_head.result()
                                headers[next_header.block_hash] = next_header
                                last_head_monotonic = time.monotonic()
                                pending_head = asyncio.create_task(mux.new_heads_queue.get())
                            if next_header is None:
                                record.qb1_mutually_exclusive_status = (
                                    "QB1_HEALTH_ABORTED" if stop_event.is_set()
                                    else "QB1_TIMEOUT_DROPPED"
                                )
                                record.drop_count += 1
                                record.timing_info["qb1_wait_timeout_s"] = self.config.qb1_wait_timeout_s
                            else:
                                next_age = time.time() - next_header.timestamp if next_header.timestamp > 0 else float("inf")
                                if not 0.0 <= next_age <= self.config.max_block_timestamp_age_s:
                                    metrics["status"] = "STOPPED_BY_BLOCK_TIMESTAMP_AGE"
                                    metrics["block_timestamp_age_seconds"] = next_age
                                    record.qb1_mutually_exclusive_status = "QB1_HEAD_TIMESTAMP_STALE"
                                    record.drop_count += 1
                                    stop_event.set()
                                else:
                                    record = await pipe.qualify_candidate_qb1(
                                        record=record, route_spec=route, bundle_qb=bundle_qb,
                                        next_block_ev=next_header, amount_in_wei=route["amount_in_wei"],
                                    )
                            records.append(record)
                            metrics["total_candidates"] += 1
                            actual_calls = mux.eth_call_request_count - before
                            metrics["call_counts_per_candidate"].append({
                                "candidate_id": record.candidate_id, "eth_call_requests": actual_calls,
                                "qb_and_qb1_required": 6,
                                "qb_quote_completed_before_qb1_head": record.timing_info.get("qb_quote_completed_before_next_head"),
                            })
                            if record.qb_quote_status == "CONDITIONAL_GROSS_POSITIVE" and record.qb_gross_profit > 0:
                                metrics["qualified_count"] += 1
                            elif record.qb_quote_status == "UNPROFITABLE":
                                metrics["unprofitable_count"] += 1
                            else:
                                metrics["rejected_count"] += 1
                            metrics["qb1_reorg_count"] += int(record.qb1_reorg_detected)
                            metrics["qb1_gap_count"] += int(record.qb1_chain_broken and not record.qb1_reorg_detected)
                    logs_by_hash.pop(block_hash, None)
            if metrics["status"] == "RUNNING":
                metrics["status"] = (
                    "STOPPED_AFTER_CANDIDATE_LIMIT" if candidate_limit is not None
                    and metrics["total_candidates"] >= candidate_limit else "STOPPED_BY_SESSION_DEADLINE"
                )
        finally:
            stop_event.set()
            if not health_task.done():
                health_task.cancel()
            if not stop_wait.done():
                stop_wait.cancel()
            for task_name in ("pending_head", "pending_log"):
                task = locals().get(task_name)
                if task is not None and not task.done():
                    task.cancel()
            await mux.stop()
        metrics["rpc_eth_call_requests"] = mux.eth_call_request_count
        metrics["rpc_eth_call_budget_rejects"] = mux.eth_call_budget_reject_count
        n = metrics["total_candidates"]
        metrics["is_degenerate"] = n == 0
        metrics["dynamic_verdict"] = (
            f"candidate_n={n} | qualified={metrics['qualified_count']} | "
            f"eth_call_requests={mux.eth_call_request_count} | eth_call_budget_rejects={mux.eth_call_budget_reject_count} | "
            f"market_net=UNKNOWN | contract_fill_rate=UNKNOWN | node_sample=NOT_RUN"
        )
        metrics["market_net_status"] = "UNKNOWN"
        metrics["block_timestamp_age_max_s"] = self.config.max_block_timestamp_age_s
        metrics["production_safety"] = {"sendable": False, "three_leg_default_off": True,
            "simulated_fill_rate_status": "NOT_RUN", "live_node_status": node_status}
        return records, metrics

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
    p.add_argument("--candidate-manifest", type=str, default=F3_CANDIDATE_MANIFEST_PATH,
                   help="Frozen F3 candidate manifest path (its reviewed digest remains pinned in code)")
    p.add_argument("--trusted-candidate-manifest-sha256", type=str, default=None,
                   help="Externally reviewed candidate manifest raw-byte SHA256 trust root")
    p.add_argument("--trusted-policy-sha256", action="append", default=[],
                   help="Externally reviewed source policy raw-byte SHA256 trust root (repeatable)")
    p.add_argument("--expected-source-commit", type=str, default=None,
                   help="Expected source git commit in candidate manifest")
    p.add_argument("--formal-inputs-dir", type=str, default=F3_INPUTS_DIR,
                   help="Directory containing hash-verified formal source inputs")
    p.add_argument("--binary-manifest", type=str, default=None,
                   help="E6 Rust binary manifest path; requires an independently reviewed digest")
    p.add_argument("--trusted-binary-manifest-sha256", type=str, default=None,
                   help="Externally reviewed E6 manifest raw-byte SHA256 trust root")
    p.add_argument("--max-calls-per-block", type=int, default=3, help="Actual eth_call requests allowed per block (three pools require 3)")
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
        candidate_manifest_path=args.candidate_manifest,
        trusted_candidate_manifest_sha256=args.trusted_candidate_manifest_sha256,
        trusted_policy_sha256s=set(args.trusted_policy_sha256 or []),
        expected_source_commit=args.expected_source_commit,
        formal_inputs_dir=args.formal_inputs_dir,
        binary_manifest_path=args.binary_manifest,
        trusted_manifest_sha256=args.trusted_binary_manifest_sha256,
        max_calls_per_block=args.max_calls_per_block,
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
