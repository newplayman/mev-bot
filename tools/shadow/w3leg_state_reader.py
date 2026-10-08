#!/usr/bin/env python3
"""
tools/shadow/w3leg_state_reader.py -- T010W-E2 保留真实 fee/tax 来源，拒绝合成资格

核心原则与第一性设计：
1. 纯只读 RPC Dispatcher Awaiter：
   - 仅限只读方法（eth_call），严禁 eth_sendTransaction, eth_sendRawTransaction, debug_*, 钱包相关等方法；
   - 纯异步 awaiter 模式，请求携带唯一 ID，仅等待对应 Future，不与外部接收循环形成串行死锁；
   - 注入式 Transport（支持离线 FakeWsTransport / FakeRpcTransport），严格防网络连接。
2. 严格 EIP-1898 规范：
   - 所有 eth_call 必须指定 {"blockHash": "0x...", "requireCanonical": True}；
   - 严禁 "latest", "pending", 纯 blockNumber，严禁父子块或多块 hash 混合，hash 不匹配直接拒绝。
3. 真实 ABI 与元数据核验（E2 重点修复）：
   - Uniswap V2 getReserves() (0x0902f1ac) 严格解码 uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast；
   - 溢出 [0, 2^112 - 1] 或数据截断即标记 ERROR/UNKNOWN，绝不捏造；
   - 严格 Factory 白名单与 Fee 闭合校验：缺少 factory、未知 factory、缺少有效 fee 均标记 UNKNOWN 拒绝；
     绝对不从数值 fee > 0 自动承认任意 factory 为标准 V2；
     有限无税标准 V2 白名单子集覆盖，fork/V3/V4 明确标记为 UNSUPPORTED；
   - 严格 Token Tax 核验与凭证保留：
     原 tax_cache 的 schema_version, rule_version, observed_timestamp, deficit_bps, status 完整传递与绑定；
     严禁把未知或失败 tax 改造成 OK/0 税；
     Tax TTL 校验（超期即 STALE 拒绝）与未来时间戳校验（大于当前即拒绝）；
     不能凭空捏造 observed_timestamp 或 age 0，无时间戳证据即标明 UNKNOWN；
4. Invoker 硬性资格门禁与真实入口 Fail-Closed：
   - 真实入口强制核验三池同 Hash、同块、连续 Context、全部为合规标准 V2、Fee 闭合、零税且未过期；
   - 任一条件未知或不合格时，直接在入口处拒绝并返回 REJECTED，绝不生成伪已验证输入，绝不调用 Rust CLI；
   - 显式区分真实入口与 Fixture 测试夹具（标明 FIXTURE），绝不允许调用者通过常规标签令 live 绕过资格；
   - 绝不改动 C5 冻结二进制 (rh-w3leg-shadow) 及其预期 SHA256 (4740646f...)。
5. 完整 Source / Proof / Context 字段契约：
   - 记录 source_tax_cache_sha256, binary_sha256, watchlist_sha256, tax_cache_sha256, corpus_sha256；
   - 严格遵守铁律：成交率与市场利润标记为 NOT_RUN，结论由变量动态组装，样本退化标记 DEGENERATE。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


class SecurityDisciplineViolation(RuntimeError):
    """安全纪律违反异常（如调用非法RPC方法、代理泄露、非同Hash混用等）"""
    pass


class AbiDecodeError(ValueError):
    """ABI 解码或数值边界溢出异常"""
    pass


# 严格只读 RPC 方法白名单
ALLOWLIST_READONLY_METHODS = frozenset({
    "eth_call",
    "eth_getBlockByHash",
    "eth_blockNumber",
})

# 严禁的写/高危 RPC 方法黑名单（防守式拦截）
FORBIDDEN_WRITE_METHODS = frozenset({
    "eth_sendTransaction",
    "eth_sendRawTransaction",
    "eth_sign",
    "eth_signTransaction",
    "personal_sign",
    "personal_unlockAccount",
    "debug_traceTransaction",
    "debug_traceBlockByNumber",
    "debug_traceBlockByHash",
})

# Qualification policy is bound to the repository's tax-cache contract. The schema and
# TTL are imported from the production cache implementation; rule version 1 is the
# currently supported strategy rule and is checked against every source entry.
try:
    from tools import rh_tax_probe_cache as _tax_cache_policy
except ImportError:  # pragma: no cover - direct script execution fallback
    import rh_tax_probe_cache as _tax_cache_policy

TAX_CACHE_SCHEMA_VERSION = _tax_cache_policy.CACHE_SCHEMA_VERSION
TAX_RULE_VERSION = 1
TAX_RESULT_TTL_SECONDS = _tax_cache_policy.DEFAULT_TAX_RESULT_TTL_SECONDS

UINT112_MAX = (1 << 112) - 1
V2_GET_RESERVES_SELECTOR = "0x0902f1ac"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def normalize_address(addr: str) -> str:
    """标准化 20 字节以太坊地址为小写 0x 格式"""
    clean = addr.strip().lower()
    if not clean.startswith("0x"):
        clean = "0x" + clean
    if len(clean) != 42:
        raise ValueError(f"INVALID_ADDRESS_LENGTH: expected 42 chars, got {len(clean)} ({addr})")
    return clean


def normalize_hash(h: str) -> str:
    """标准化 32 字节哈希为小写 0x 格式"""
    clean = h.strip().lower()
    if not clean.startswith("0x"):
        clean = "0x" + clean
    if len(clean) != 66:
        raise ValueError(f"INVALID_HASH_LENGTH: expected 66 chars, got {len(clean)} ({h})")
    return clean


def validate_eip1898_block_param(param: Any) -> str:
    """
    严格 EIP-1898 规范核验：
    必须为对象，形式如 {"blockHash": "0x...", "requireCanonical": True}
    拒绝 "latest", "pending", 纯十六进制块号，缺少 requireCanonical 或 requireCanonical!=True
    返回标准化的 blockHash 字符串。
    """
    if not isinstance(param, dict):
        raise SecurityDisciplineViolation(
            f"EIP1898_VIOLATION: block parameter must be an object, got {type(param).__name__}: {param!r}"
        )

    if "blockHash" not in param:
        raise SecurityDisciplineViolation(
            f"EIP1898_VIOLATION: missing 'blockHash' key in block param: {param!r}"
        )

    block_hash_raw = param["blockHash"]
    if not isinstance(block_hash_raw, str):
        raise SecurityDisciplineViolation(
            f"EIP1898_VIOLATION: blockHash must be string, got {type(block_hash_raw).__name__}"
        )

    block_hash = normalize_hash(block_hash_raw)
    if block_hash == "0x" + "00" * 32:
        raise SecurityDisciplineViolation("EIP1898_VIOLATION: blockHash cannot be all-zeros zero hash")

    require_canonical = param.get("requireCanonical")
    if require_canonical is not True:
        raise SecurityDisciplineViolation(
            f"EIP1898_VIOLATION: requireCanonical must be True, got {require_canonical!r}"
        )

    return block_hash


@dataclass
class DecodedV2Reserves:
    """标准 Uniswap V2 getReserves 解码结果"""
    reserve0: int
    reserve1: int
    block_timestamp_last: int
    raw_hex: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reserve0": str(self.reserve0),
            "reserve1": str(self.reserve1),
            "block_timestamp_last": self.block_timestamp_last,
            "raw_hex": self.raw_hex,
        }


def decode_v2_reserves_abi(hex_data: str) -> DecodedV2Reserves:
    """
    解码 Uniswap V2 getReserves() 返回值
    ABI: (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast)
    编码格式为 3 个 32 字节的 ABI word (共 96 字节 = 192 hex 字符，不含 0x)
    """
    clean = hex_data.strip()
    if clean.startswith("0x") or clean.startswith("0X"):
        clean = clean[2:]

    if len(clean) < 192:
        raise AbiDecodeError(
            f"ABI_DATA_TOO_SHORT: expected >= 192 hex chars (96 bytes), got {len(clean)}"
        )

    try:
        r0 = int(clean[0:64], 16)
        r1 = int(clean[64:128], 16)
        ts = int(clean[128:192], 16)
    except ValueError as e:
        raise AbiDecodeError(f"HEX_CONVERSION_ERROR: {e}")

    # uint112 边界硬性核验
    if r0 < 0 or r0 > UINT112_MAX:
        raise AbiDecodeError(f"UINT112_OVERFLOW_RESERVE0: reserve0={r0} exceeds uint112 range [0, {UINT112_MAX}]")
    if r1 < 0 or r1 > UINT112_MAX:
        raise AbiDecodeError(f"UINT112_OVERFLOW_RESERVE1: reserve1={r1} exceeds uint112 range [0, {UINT112_MAX}]")

    return DecodedV2Reserves(
        reserve0=r0,
        reserve1=r1,
        block_timestamp_last=ts,
        raw_hex="0x" + clean[:192],
    )


@dataclass
class FixtureContext:
    """显式受控的测试 Fixture 上下文，仅供离线测试受控场景使用"""
    fixture_id: str
    is_fixture: bool = True
    description: str = ""


@dataclass
class PoolStateRecord:
    """同 Hash 池状态完整实体"""
    pool_id: str
    pool_type: str  # "V2", "V3", "V4"
    token0: str
    token1: str
    block_number: int
    block_hash: str
    reserve0: Optional[int] = None
    reserve1: Optional[int] = None
    fee_bps: Optional[float] = None
    factory: Optional[str] = None
    fee_status: str = "UNKNOWN"       # "CLOSED", "UNKNOWN"
    tax_status: str = "UNKNOWN"       # "ZERO_TAX_VERIFIED", "UNKNOWN", "NON_ZERO", "EXPIRED", "FUTURE_INVALID"
    state_valid: bool = False
    validation_reason: str = ""
    is_supported: bool = True
    usd_volume: Optional[float] = None
    tax_entries: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_id": self.pool_id,
            "pool_type": self.pool_type,
            "token0": self.token0,
            "token1": self.token1,
            "block_number": self.block_number,
            "block_hash": self.block_hash,
            "reserve0": str(self.reserve0) if self.reserve0 is not None else None,
            "reserve1": str(self.reserve1) if self.reserve1 is not None else None,
            "fee_bps": self.fee_bps,
            "factory": self.factory,
            "fee_status": self.fee_status,
            "tax_status": self.tax_status,
            "state_valid": self.state_valid,
            "validation_reason": self.validation_reason,
            "is_supported": self.is_supported,
            "usd_volume": self.usd_volume,
            "tax_entries": self.tax_entries,
        }


@dataclass
class ThreeLegStateBundle:
    """3-Leg 闭合三池状态同 Hash 绑束"""
    route_id: str
    pools: List[str]
    tokens: List[str]
    canonical_block_hash: str
    block_number: int
    states: List[PoolStateRecord]
    all_same_hash: bool
    all_supported: bool
    all_fees_closed: bool
    all_taxes_closed: bool
    is_eligible_for_quote: bool
    disqualification_reason: Optional[str] = None
    source_tax_cache: Optional[Dict[str, Any]] = None
    source_tax_cache_sha256: Optional[str] = None
    tax_verifications: Dict[str, Any] = field(default_factory=dict)
    allowed_factories: Optional[Set[str]] = None


def _utc_now_timestamp() -> float:
    return datetime.datetime.now(datetime.timezone.utc).timestamp()


def _parse_tax_timestamp(value: Any) -> float:
    """Parse only finite numeric epochs or timezone-aware ISO-8601 timestamps."""
    if isinstance(value, bool):
        raise ValueError("boolean timestamp is invalid")
    if isinstance(value, (int, float)):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("timestamp must be finite")
        return result
    if not isinstance(value, str):
        raise ValueError("timestamp must be numeric epoch or timezone-aware ISO-8601")
    dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timestamp must include timezone")
    result = dt.timestamp()
    if not math.isfinite(result):
        raise ValueError("timestamp must be finite")
    return result


def _tax_entry_timestamp(entry: Dict[str, Any]) -> float:
    value = entry.get("observed_timestamp")
    if value is not None:
        return _parse_tax_timestamp(value)
    value = entry.get("probed_at_utc")
    if value is None:
        raise ValueError("timestamp evidence missing")
    return _parse_tax_timestamp(value)


def _validate_tax_evidence(
    cache: Any,
    key: str,
    now: float,
    ttl_seconds: float = TAX_RESULT_TTL_SECONDS,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Single reader/invoker/builder qualification rule for one source tax record."""
    if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(float(now)):
        return False, "QUALIFICATION_NOW_INVALID", {}
    if not isinstance(cache, dict):
        return False, "TAX_CACHE_INVALID_TYPE", {}
    if cache.get("schema_version") != TAX_CACHE_SCHEMA_VERSION:
        return False, f"TAX_SCHEMA_VERSION_MISMATCH: expected={TAX_CACHE_SCHEMA_VERSION}, got={cache.get('schema_version')}", {}
    records = cache.get("tax_results")
    if not isinstance(records, dict) or key not in records:
        return False, f"TAX_CACHE_MISSING_EVIDENCE: {key}", {}
    raw_entry = records[key]
    if not isinstance(raw_entry, dict):
        return False, f"TAX_ENTRY_INVALID_TYPE: {key}", {}
    entry = dict(raw_entry)
    if entry.get("rule_version") != TAX_RULE_VERSION or isinstance(entry.get("rule_version"), bool):
        return False, f"TAX_RULE_VERSION_MISMATCH: {key} expected={TAX_RULE_VERSION}, got={entry.get('rule_version')}", entry
    if entry.get("status") != "OK":
        return False, f"TAX_STATUS_NOT_OK: {key} status={entry.get('status')}", entry
    deficit = entry.get("deficit_bps")
    if isinstance(deficit, bool) or not isinstance(deficit, (int, float)) or not math.isfinite(float(deficit)) or float(deficit) != 0.0:
        return False, f"TAX_DEFICIT_INVALID_OR_NONZERO: {key} deficit={deficit}", entry
    try:
        observed = _tax_entry_timestamp(entry)
    except (TypeError, ValueError, OverflowError) as exc:
        return False, f"TAX_TIMESTAMP_INVALID: {key}: {exc}", entry
    if observed > now:
        return False, f"TAX_FUTURE_TIMESTAMP_INVALID: {key} observed={observed} now={now}", entry
    age = now - observed
    if age > ttl_seconds:
        return False, f"TAX_STALE_EXPIRED: {key} age={age:.6f}s ttl={ttl_seconds:.6f}s", entry
    entry["observed_timestamp"] = observed
    entry["age_seconds"] = age
    return True, f"TAX_ZERO_VERIFIED: {key}", entry


class AsyncRpcAwaiter:
    """
    单请求-响应 Awaiter 调度器
    本模块仅作为 Awaiter 发起请求并 await 其 Future。
    不负责循环接收，由外部 Dispatcher / Transport 分发并 set_result，彻底杜绝串行死锁。
    """
    def __init__(self, transport: Any, timeout_s: float = 0.5):
        self.transport = transport
        self.timeout_s = timeout_s
        self.seq_id = 1
        self.pending_futures: Dict[int, asyncio.Future] = {}

    def _next_id(self) -> int:
        cur = self.seq_id
        self.seq_id += 1
        return cur

    async def call_readonly(self, method: str, params: list) -> Any:
        if method in FORBIDDEN_WRITE_METHODS or method not in ALLOWLIST_READONLY_METHODS:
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

        task = None
        # 若 transport 带有 handle_request 接口（如离线 FakeTransport），则触发响应分发
        if hasattr(self.transport, "handle_request"):
            task = asyncio.create_task(self.transport.handle_request(payload, fut))
        elif hasattr(self.transport, "send"):
            await self.transport.send(json.dumps(payload))
        else:
            raise RuntimeError("TRANSPORT_NOT_CALLABLE: transport has no handle_request or send method")

        try:
            result = await asyncio.wait_for(fut, timeout=self.timeout_s)
            return result
        except asyncio.TimeoutError:
            if task is not None and not task.done():
                task.cancel()
            raise TimeoutError(f"RPC_CALL_TIMEOUT: Request {req_id} ({method}) exceeded {self.timeout_s}s")
        finally:
            self.pending_futures.pop(req_id, None)

    async def eth_call_eip1898(self, to_address: str, calldata: str, block_hash: str) -> str:
        """执行符合 EIP-1898 的 eth_call"""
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


class FakeRpcTransport:
    """离线测试注入 Fake 传输层，严格不发起真实网络连接"""
    def __init__(self, handler_fn: Optional[Callable[[Dict[str, Any]], Any]] = None):
        self.handler_fn = handler_fn
        self.recorded_requests: List[Dict[str, Any]] = []

    async def handle_request(self, payload: Dict[str, Any], fut: asyncio.Future) -> None:
        self.recorded_requests.append(payload)
        await asyncio.sleep(0.001)  # 模拟异步事件循环微延迟
        if self.handler_fn is not None:
            try:
                res = self.handler_fn(payload)
                if isinstance(res, Exception):
                    fut.set_exception(res)
                else:
                    fut.set_result(res)
            except Exception as ex:
                fut.set_exception(ex)
        else:
            fut.set_exception(RuntimeError("NO_HANDLER_DEFINED_IN_FAKE_TRANSPORT"))


class W3LegStateReader:
    """
    同 Hash 3-Leg 状态读取与真实门禁核验器 (T010W-E2 规范)
    """
    def __init__(
        self,
        awaiter: AsyncRpcAwaiter,
        known_factories: Optional[Set[str]] = None,
        tax_cache: Optional[Dict[str, Any]] = None,
        max_tax_ttl_s: Optional[float] = None,
        current_time_fn: Optional[Callable[[], float]] = None,
    ):
        self.awaiter = awaiter
        self.known_factories = {normalize_address(x) for x in (known_factories or set())}
        self.tax_cache = tax_cache or {}
        if max_tax_ttl_s is not None and max_tax_ttl_s != TAX_RESULT_TTL_SECONDS:
            raise ValueError(f"TAX_TTL_POLICY_MISMATCH: configured={max_tax_ttl_s}, policy={TAX_RESULT_TTL_SECONDS}")
        self.max_tax_ttl_s = TAX_RESULT_TTL_SECONDS
        self.current_time_fn = current_time_fn or _utc_now_timestamp
        self.source_tax_cache_sha256 = self.compute_cache_sha256(self.tax_cache) if self.tax_cache else None

    @staticmethod
    def compute_cache_sha256(cache_data: Dict[str, Any]) -> str:
        """计算字典的标准 JSON SHA256"""
        s = json.dumps(cache_data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(s.encode("utf-8")).hexdigest()

    def verify_fee_closure(
        self,
        pool_type: str,
        factory: Optional[str],
        fee_bps: Optional[float],
    ) -> Tuple[bool, str]:
        """
        核验手续费闭合性：
        1. 仅限支持的 V2 标准池；fork/V3/V4 明确 UNSUPPORTED；
        2. 必须具备合规的白名单 factory；缺少 factory 或 factory 未在已知白名单立即判定 UNKNOWN 拒绝；
        3. 严禁从数值 fee_bps > 0 自动承认任意 factory 为标准 V2！
        4. fee_bps 必须来自正式元数据且为有限合法数值 (0 < fee_bps < 10000)；不依据 factory 推导默认费率。
        """
        if pool_type != "V2":
            return False, f"UNSUPPORTED_POOL_TYPE_FOR_FEE: {pool_type}"

        if not factory:
            return False, "UNKNOWN_FACTORY_MISSING: pool metadata missing factory address"

        try:
            norm_fac = normalize_address(factory)
        except Exception as ex:
            return False, f"INVALID_FACTORY_ADDRESS: {factory!r}: {ex}"

        if not self.known_factories or norm_fac not in self.known_factories:
            return False, f"UNKNOWN_FACTORY_UNSUPPORTED: factory={norm_fac} not in whitelist"

        # 白名单 Factory 必须匹配显式合规 fee_bps，严禁默认 30bps！未知 fee 必须拒绝！
        if fee_bps is None:
            return False, f"UNKNOWN_FEE_MISSING: pool missing explicit fee_bps for factory={norm_fac}"

        if isinstance(fee_bps, bool) or not isinstance(fee_bps, (int, float)) or not math.isfinite(float(fee_bps)) or not (0 < fee_bps < 10000):
            return False, f"INVALID_FEE_BPS_RANGE: fee_bps={fee_bps}"

        return True, f"FEE_CLOSED_FACTORY_WHITELIST: factory={norm_fac}, fee_bps={fee_bps}"

    def verify_token_tax(
        self,
        token_addr: str,
        pool_addr: str,
        now: Optional[float] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        核验代币税是否已知且为 0，并执行 TTL 与时效性验证：
        读取 tax_cache，若缺失或 deficit_bps > 0 或 status!=OK 则拒绝，绝不臆造零税。
        验证 observed_timestamp / probed_at_utc：不能凭空造 observed_timestamp 或 age 0。
        若有时间戳则核验 TTL 与未来时间戳；若无则标明时间戳缺失并拒绝。
        返回 (is_valid, reason, entry_context)
        """
        t_norm = normalize_address(token_addr)
        p_norm = normalize_address(pool_addr)
        cache_key = f"{t_norm}|V2_PAIR|{p_norm}"

        current_ts = now if now is not None else self.current_time_fn()
        return _validate_tax_evidence(self.tax_cache, cache_key, current_ts)

    async def fetch_v2_pool_state(
        self,
        pool_id: str,
        token0: str,
        token1: str,
        block_hash: str,
        block_number: int,
        factory: Optional[str] = None,
        fee_bps: Optional[float] = None,
        usd_volume: Optional[float] = None,
    ) -> PoolStateRecord:
        """
        使用 EIP-1898 读取单一 V2 池 getReserves 状态并核验元数据
        """
        p_norm = normalize_address(pool_id)
        t0_norm = normalize_address(token0)
        t1_norm = normalize_address(token1)
        h_norm = normalize_hash(block_hash)

        # 1. 发起 EIP-1898 eth_call
        try:
            raw_hex = await self.awaiter.eth_call_eip1898(
                to_address=p_norm,
                calldata=V2_GET_RESERVES_SELECTOR,
                block_hash=h_norm,
            )
            decoded = decode_v2_reserves_abi(raw_hex)
        except Exception as ex:
            return PoolStateRecord(
                pool_id=p_norm,
                pool_type="V2",
                token0=t0_norm,
                token1=t1_norm,
                block_number=block_number,
                block_hash=h_norm,
                state_valid=False,
                validation_reason=f"CALL_OR_DECODE_FAILED: {type(ex).__name__}: {ex}",
            )

        # 2. 核验手续费闭合性（严禁因 fee_bps>0 自动承认未知 factory）
        fee_ok, fee_reason = self.verify_fee_closure("V2", factory, fee_bps)

        # 3. 核验代币税闭合性 (token0 与 token1 两侧均须为已验证 0 税)
        tax0_ok, tax0_reason, entry0 = self.verify_token_tax(t0_norm, p_norm)
        tax1_ok, tax1_reason, entry1 = self.verify_token_tax(t1_norm, p_norm)
        tax_closed = tax0_ok and tax1_ok
        tax_status = "ZERO_TAX_VERIFIED" if tax_closed else "UNKNOWN_OR_NON_ZERO"

        tax_entries = {}
        if entry0:
            tax_entries[f"{t0_norm}|V2_PAIR|{p_norm}"] = entry0
        if entry1:
            tax_entries[f"{t1_norm}|V2_PAIR|{p_norm}"] = entry1

        state_valid = fee_ok and tax_closed and (decoded.reserve0 > 0) and (decoded.reserve1 > 0)
        val_reasons = []
        if not fee_ok:
            val_reasons.append(fee_reason)
        if not tax0_ok:
            val_reasons.append(tax0_reason)
        if not tax1_ok:
            val_reasons.append(tax1_reason)
        if decoded.reserve0 <= 0 or decoded.reserve1 <= 0:
            val_reasons.append("ZERO_LIQUIDITY_RESERVES")

        val_msg = "; ".join(val_reasons) if val_reasons else "ALL_VERIFIED"

        return PoolStateRecord(
            pool_id=p_norm,
            pool_type="V2",
            token0=t0_norm,
            token1=t1_norm,
            block_number=block_number,
            block_hash=h_norm,
            reserve0=decoded.reserve0,
            reserve1=decoded.reserve1,
            fee_bps=fee_bps,
            factory=normalize_address(factory) if factory else None,
            fee_status="CLOSED" if fee_ok else "UNKNOWN",
            tax_status=tax_status,
            state_valid=state_valid,
            validation_reason=val_msg,
            is_supported=True,
            usd_volume=usd_volume,
            tax_entries=tax_entries,
        )

    async def fetch_three_leg_bundle(
        self,
        route_spec: Dict[str, Any],
        target_block_hash: str,
        target_block_number: int,
    ) -> ThreeLegStateBundle:
        """
        拉取 3-Leg 环路全部三池状态并执行同 Hash 一致性门禁
        route_spec 包含:
          "route_id": str,
          "pools": [pool_0, pool_1, pool_2],
          "tokens": [tok_0, tok_1, tok_2],
          "pool_metas": { pool_addr: {"pool_type": "V2", "factory": ..., "fee_bps": ..., "usd_volume": ...} }
        """
        h_norm = normalize_hash(target_block_hash)
        pools = route_spec["pools"]
        tokens = route_spec["tokens"]
        route_id = route_spec.get("route_id", "_".join(pools))
        pool_metas = route_spec.get("pool_metas", {})

        if len(pools) != 3:
            return ThreeLegStateBundle(
                route_id=route_id,
                pools=pools,
                tokens=tokens,
                canonical_block_hash=h_norm,
                block_number=target_block_number,
                states=[],
                all_same_hash=False,
                all_supported=False,
                all_fees_closed=False,
                all_taxes_closed=False,
                is_eligible_for_quote=False,
                disqualification_reason=f"INVALID_POOL_COUNT: expected 3, got {len(pools)}",
                source_tax_cache=self.tax_cache,
                source_tax_cache_sha256=self.source_tax_cache_sha256,
                allowed_factories=set(self.known_factories),
            )

        states: List[PoolStateRecord] = []
        all_tax_verifications: Dict[str, Any] = {}

        for idx in range(3):
            p = pools[idx]
            meta = pool_metas.get(p, {})
            p_type = meta.get("pool_type", "V2")

            # V3/V4/Fork 显式 unsupported 检查
            if p_type in ("V3", "V4") or meta.get("is_fork", False):
                st = PoolStateRecord(
                    pool_id=normalize_address(p),
                    pool_type=p_type,
                    token0=normalize_address(meta.get("token0", "0x0000000000000000000000000000000000000000")),
                    token1=normalize_address(meta.get("token1", "0x0000000000000000000000000000000000000000")),
                    block_number=target_block_number,
                    block_hash=h_norm,
                    state_valid=False,
                    validation_reason=f"UNSUPPORTED_{p_type}_TICK_STATE: Fork/Hooks unknown in E2 stage",
                    is_supported=False,
                )
                states.append(st)
                continue

            t0 = meta.get("token0", tokens[idx])
            t1 = meta.get("token1", tokens[(idx + 1) % 3])
            st = await self.fetch_v2_pool_state(
                pool_id=p,
                token0=t0,
                token1=t1,
                block_hash=h_norm,
                block_number=target_block_number,
                factory=meta.get("factory"),
                fee_bps=meta.get("fee_bps"),
                usd_volume=meta.get("usd_volume"),
            )
            states.append(st)
            all_tax_verifications.update(st.tax_entries)

        # 门禁判据装配
        all_same_hash = all(s.block_hash == h_norm for s in states)
        all_supported = all(s.is_supported for s in states)
        all_fees_closed = all(s.fee_status == "CLOSED" for s in states)
        all_taxes_closed = all(s.tax_status == "ZERO_TAX_VERIFIED" for s in states)
        all_valid = all(s.state_valid for s in states)

        disq_reasons = []
        if not all_same_hash:
            disq_reasons.append("CANONICAL_BLOCK_HASH_MISMATCH")
        if not all_supported:
            disq_reasons.append("UNSUPPORTED_POOL_ARCHITECTURE")
        if not all_fees_closed:
            disq_reasons.append("FEE_UNCERTAIN_OR_NOT_CLOSED")
        if not all_taxes_closed:
            disq_reasons.append("TOKEN_TAX_UNCERTAIN_OR_NON_ZERO")
        if not all_valid:
            disq_reasons.append("POOL_STATE_INVALID_OR_ZERO_RESERVE")

        is_eligible = len(disq_reasons) == 0
        disq_msg = "; ".join(disq_reasons) if disq_reasons else None

        return ThreeLegStateBundle(
            route_id=route_id,
            pools=[s.pool_id for s in states],
            tokens=[normalize_address(t) for t in tokens],
            canonical_block_hash=h_norm,
            block_number=target_block_number,
            states=states,
            all_same_hash=all_same_hash,
            all_supported=all_supported,
            all_fees_closed=all_fees_closed,
            all_taxes_closed=all_taxes_closed,
            is_eligible_for_quote=is_eligible,
            disqualification_reason=disq_msg,
            source_tax_cache=self.tax_cache,
            source_tax_cache_sha256=self.source_tax_cache_sha256,
            tax_verifications=all_tax_verifications,
            allowed_factories=set(self.known_factories),
        )


class StateQualifierQB1:
    """
    q_b -> q_{b+1} 状态资格鉴定器
    功能：
    - 鉴定连续两块的父子 Hash 连续性
    - 计算状态指纹变化
    - 明确模拟成交率必须依赖真实节点 live 数据，当前标记为 NOT_RUN
    """
    @staticmethod
    def qualify_transition(
        bundle_qb: ThreeLegStateBundle,
        bundle_qb1: ThreeLegStateBundle,
        qb1_parent_hash: str,
    ) -> Dict[str, Any]:
        h_parent_norm = normalize_hash(qb1_parent_hash)
        continuity_passed = h_parent_norm == bundle_qb.canonical_block_hash
        block_gap = bundle_qb1.block_number - bundle_qb.block_number
        is_consecutive = block_gap == 1

        reorg_detected = not continuity_passed

        # 计算状态指纹
        fp_qb = hashlib.sha256(
            json.dumps([s.to_dict() for s in bundle_qb.states], sort_keys=True).encode()
        ).hexdigest()
        fp_qb1 = hashlib.sha256(
            json.dumps([s.to_dict() for s in bundle_qb1.states], sort_keys=True).encode()
        ).hexdigest()

        both_eligible = bundle_qb.is_eligible_for_quote and bundle_qb1.is_eligible_for_quote
        overall_qualified = continuity_passed and is_consecutive and both_eligible

        return {
            "qb_block": bundle_qb.block_number,
            "qb_hash": bundle_qb.canonical_block_hash,
            "qb1_block": bundle_qb1.block_number,
            "qb1_hash": bundle_qb1.canonical_block_hash,
            "qb1_parent_hash": h_parent_norm,
            "block_gap": block_gap,
            "continuity_passed": continuity_passed,
            "reorg_detected": reorg_detected,
            "state_changed": fp_qb != fp_qb1,
            "qb_state_fingerprint": fp_qb,
            "qb1_state_fingerprint": fp_qb1,
            "both_bundles_eligible": both_eligible,
            "transition_qualification": "QUALIFIED" if overall_qualified else "DISQUALIFIED",
            # 第一性原则铁律：真实成交率只能来自真实 live 数据，离线一律 NOT_RUN
            "simulated_fill_rate_status": "NOT_RUN",
            "simulated_fill_rate_reason": "Live node execution scheduled by brain; offline mock cannot fabricate live fill rate",
        }


class RustShadowBinaryInvoker:
    """
    调用已存在的 C5 int release 冻结二进制 (rh-w3leg-shadow)，执行真实 3-leg exact quote
    E2 规范升级：
    - 绝不静态合成 0 税，真实保留源 Tax Cache 证据与条目指纹；
    - 绝不捏造 Watchlist 中的 factory、fee_ok 与 volume；
    - 真实调用入口具备硬性资格前置门禁，未闭合时 Fail-Closed 直接拒绝，绝不生成伪文件；
    - 显式区分测试 Fixture 模式与常规模式，提供完整 Source/Proof/Context 证据契约。
    """
    DEFAULT_FINAL_READY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/a-stage6/FINAL_READY.json"
    FROZEN_BINARY_MANIFEST = MappingProxyType({
        "manifest_path": DEFAULT_FINAL_READY_PATH,
        "manifest_sha256": "90bd99106387de6573bc49b7b0cf64ac0178ab7dc9a33832fdc2f1d597e37b22",
        "binary_path": "/Volumes/My Passport/Local-Migrations/jobs2/target-w3leg-int/release/rh-w3leg-shadow",
        "binary_sha256": "4740646f019722176bb35bc94d5fbbd5875e2c2dea4b0cbd3ac02898af67dea9",
        "source_identity": MappingProxyType({
            "stage": "T010W-A6",
            "branch": "r20/feed-w3leg-int",
            "commit": "1b418b51f5349d5b414e2c0f261aafd89dcd331c",
        }),
        "platform": "Darwin-arm64",
    })
    EXPECTED_SHA256 = FROZEN_BINARY_MANIFEST["binary_sha256"]

    @classmethod
    def validate_trusted_binary_manifest(
        cls,
        manifest_path: str,
        trusted_manifest_sha256: str,
    ) -> Dict[str, Any]:
        """Verify an externally pinned manifest and its binary bytes without executing it."""
        if not re.fullmatch(r"[0-9a-fA-F]{64}", trusted_manifest_sha256 or ""):
            raise SecurityDisciplineViolation("TRUSTED_MANIFEST_SHA256_REQUIRED: expected an externally registered 64-hex SHA256")
        with open(manifest_path, "rb") as f:
            raw = f.read()
        actual_manifest_sha = hashlib.sha256(raw).hexdigest()
        if actual_manifest_sha.lower() != trusted_manifest_sha256.lower():
            raise SecurityDisciplineViolation(
                f"TRUSTED_MANIFEST_SHA256_MISMATCH: expected={trusted_manifest_sha256}, got={actual_manifest_sha}"
            )
        try:
            doc = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SecurityDisciplineViolation(f"BINARY_MANIFEST_JSON_INVALID: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != "rh-w3leg-shadow-binary/v1":
            raise SecurityDisciplineViolation("BINARY_MANIFEST_SCHEMA_UNSUPPORTED")
        source = doc.get("source")
        target = doc.get("target")
        binary = doc.get("binary")
        if not isinstance(source, dict) or not isinstance(target, dict) or not isinstance(binary, dict):
            raise SecurityDisciplineViolation("BINARY_MANIFEST_REQUIRED_OBJECT_MISSING")
        required_source = ("stage", "repo", "branch", "commit", "source_sha256", "toolchain")
        if any(not isinstance(source.get(field), str) or not source[field].strip() for field in required_source):
            raise SecurityDisciplineViolation("BINARY_MANIFEST_SOURCE_IDENTITY_INCOMPLETE")
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", source["commit"]):
            raise SecurityDisciplineViolation("BINARY_MANIFEST_SOURCE_COMMIT_INVALID")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", source["source_sha256"]):
            raise SecurityDisciplineViolation("BINARY_MANIFEST_SOURCE_SHA256_INVALID")
        os_name, arch, fmt = (target.get(k) for k in ("os", "arch", "format"))
        supported = {("Linux", "x86_64", "ELF"), ("Linux", "aarch64", "ELF"), ("Darwin", "arm64", "Mach-O")}
        if (os_name, arch, fmt) not in supported:
            raise SecurityDisciplineViolation(f"BINARY_MANIFEST_TARGET_UNSUPPORTED: os={os_name}, arch={arch}, format={fmt}")
        bin_ref = binary.get("path")
        expected_binary_sha = binary.get("sha256")
        if not isinstance(bin_ref, str) or not bin_ref.strip() or not re.fullmatch(r"[0-9a-fA-F]{64}", str(expected_binary_sha or "")):
            raise SecurityDisciplineViolation("BINARY_MANIFEST_BINARY_IDENTITY_INCOMPLETE")
        binary_path = Path(bin_ref)
        if not binary_path.is_absolute():
            binary_path = Path(manifest_path).resolve().parent / binary_path
        binary_path = binary_path.resolve()
        if not binary_path.is_file():
            raise FileNotFoundError(f"BINARY_MANIFEST_BINARY_MISSING: {binary_path}")
        with binary_path.open("rb") as f:
            binary_bytes = f.read()
        actual_binary_sha = hashlib.sha256(binary_bytes).hexdigest()
        if actual_binary_sha.lower() != expected_binary_sha.lower():
            raise SecurityDisciplineViolation(
                f"MANIFEST_BINARY_SHA256_MISMATCH: expected={expected_binary_sha}, got={actual_binary_sha}"
            )
        if fmt == "ELF":
            machine_code = {"x86_64": 62, "aarch64": 183}[arch]
            if len(binary_bytes) < 24 or binary_bytes[:4] != b"\x7fELF" or binary_bytes[4] != 2 or binary_bytes[5] != 1 or binary_bytes[6] != 1 or int.from_bytes(binary_bytes[18:20], "little") != machine_code or int.from_bytes(binary_bytes[20:24], "little") != 1:
                raise SecurityDisciplineViolation(f"MANIFEST_BINARY_FORMAT_MISMATCH: expected={fmt}/{arch}")
        elif len(binary_bytes) < 8 or binary_bytes[:4] != b"\xcf\xfa\xed\xfe" or int.from_bytes(binary_bytes[4:8], "little") != 0x0100000C:
            raise SecurityDisciplineViolation(f"MANIFEST_BINARY_FORMAT_MISMATCH: expected={fmt}/{arch}")
        return {
            "manifest_sha256": actual_manifest_sha,
            "source": dict(source),
            "target": dict(target),
            "binary_path": str(binary_path),
            "binary_sha256": actual_binary_sha,
            "verification_status": "MANIFEST_AND_BINARY_HASH_FORMAT_VERIFIED_NOT_EXECUTED",
        }

    @classmethod
    def resolve_and_verify_binary(
        cls,
        override_path: Optional[str] = None,
        manifest_path: Optional[str] = None,
        trusted_manifest_sha256: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Resolve the pinned Mac default or a binary bound to an externally pre-registered trust-root SHA.

        The external trusted_manifest_sha256 must come from the mainbrain-approved trust root;
        never derive it from the manifest bytes being validated.
        """
        frozen = cls.FROZEN_BINARY_MANIFEST
        if manifest_path is not None or trusted_manifest_sha256 is not None:
            if not manifest_path or not trusted_manifest_sha256:
                raise SecurityDisciplineViolation("TRUSTED_MANIFEST_REFERENCE_AND_SHA_REQUIRED")
            verified = cls.validate_trusted_binary_manifest(manifest_path, trusted_manifest_sha256)
            target = verified["target"]
            host_os = platform.system()
            host_arch = platform.machine().lower()
            host_arch = {"amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(host_arch, host_arch)
            expected_host_arch = {"aarch64": "arm64"}.get(target["arch"], target["arch"])
            if host_os != target["os"] or host_arch != expected_host_arch:
                raise SecurityDisciplineViolation(
                    f"FROZEN_BINARY_PLATFORM_UNSUPPORTED: manifest={target['os']}-{target['arch']}, host={host_os}-{host_arch}; NOT_READY"
                )
            bin_path = override_path or verified["binary_path"]
            if Path(bin_path).resolve() != Path(verified["binary_path"]).resolve():
                with open(bin_path, "rb") as f:
                    override_sha = hashlib.sha256(f.read()).hexdigest()
                if override_sha != verified["binary_sha256"]:
                    raise SecurityDisciplineViolation("BINARY_OVERRIDE_NOT_BOUND_TO_TRUSTED_MANIFEST")
            return bin_path, verified["binary_sha256"]

        actual_platform = f"{platform.system()}-{platform.machine().lower()}"
        if actual_platform.lower() != frozen["platform"].lower():
            raise SecurityDisciplineViolation(
                f"FROZEN_BINARY_PLATFORM_UNSUPPORTED: expected={frozen['platform']}, got={actual_platform}; node/Linux manifest is NOT_READY"
            )
        bin_path = override_path
        if not bin_path:
            manifest_path = frozen["manifest_path"]
            if os.path.exists(manifest_path):
                with open(manifest_path, "rb") as f:
                    manifest_bytes = f.read()
                actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
                if actual_manifest_sha != frozen["manifest_sha256"]:
                    raise SecurityDisciplineViolation(
                        f"FROZEN_MANIFEST_SHA256_MISMATCH: expected={frozen['manifest_sha256']}, got={actual_manifest_sha}"
                    )
                data = json.loads(manifest_bytes)
                source = frozen["source_identity"]
                expected_fields = {
                    "status": "FINAL_READY",
                    "stage": source["stage"],
                    "source_branch": source["branch"],
                    "source_git_commit_sha": source["commit"],
                    "release_binary_path": frozen["binary_path"],
                    "release_binary_sha256": frozen["binary_sha256"],
                }
                mismatches = [key for key, expected in expected_fields.items() if data.get(key) != expected]
                if mismatches:
                    raise SecurityDisciplineViolation(
                        f"FROZEN_MANIFEST_FIELDS_MISMATCH: fields={','.join(mismatches)}"
                    )
                bin_path = data["release_binary_path"]
            else:
                bin_path = frozen["binary_path"]

        if not bin_path or not os.path.exists(bin_path):
            raise FileNotFoundError("FROZEN_BINARY_NOT_FOUND: could not locate rh-w3leg-shadow binary")
        with open(bin_path, "rb") as f:
            actual_sha = hashlib.sha256(f.read()).hexdigest()
        if actual_sha != frozen["binary_sha256"]:
            raise SecurityDisciplineViolation(
                f"BINARY_SHA256_MISMATCH: expected {frozen['binary_sha256']}, got {actual_sha} at {bin_path}"
            )
        return bin_path, actual_sha

    @staticmethod
    def compute_file_sha256(file_path: str) -> Optional[str]:
        if not os.path.exists(file_path):
            return None
        with open(file_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    @staticmethod
    def compute_dict_sha256(d: Dict[str, Any]) -> str:
        s = json.dumps(d, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(s.encode("utf-8")).hexdigest()

    @classmethod
    def check_hard_eligibility(
        cls,
        bundle: ThreeLegStateBundle,
        now: Optional[float] = None,
        max_tax_ttl_s: Optional[float] = None,
        source_tax_cache: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, List[str]]:
        """
        硬性资格门禁核验：
        三池同 Hash、同块、连续 Context、全部为标准合规 V2、全部 Fee 闭合、全部 Tax 真实零税。
        若任一未知或不合规，返回 (False, [reasons])。
        """
        reasons = []
        if max_tax_ttl_s is not None and max_tax_ttl_s != TAX_RESULT_TTL_SECONDS:
            reasons.append(f"TAX_TTL_POLICY_MISMATCH: configured={max_tax_ttl_s}, policy={TAX_RESULT_TTL_SECONDS}")
        if len(bundle.pools) != 3 or len(bundle.states) != 3:
            reasons.append(f"INVALID_POOL_COUNT: expected 3, got {len(bundle.states)}")
            return False, reasons

        # 1. 三池同 Hash 核验
        target_hash = bundle.canonical_block_hash
        if not all(s.block_hash == target_hash for s in bundle.states):
            reasons.append("CANONICAL_BLOCK_HASH_MISMATCH_ACROSS_POOLS")

        # 2. 三池同块高核验
        target_block = bundle.block_number
        if not all(s.block_number == target_block for s in bundle.states):
            reasons.append("BLOCK_NUMBER_MISMATCH_ACROSS_POOLS")

        # 3. 架构合规核验 (仅限标准合规 V2，拒绝 V3/V4/Fork)
        if not all(s.is_supported and s.pool_type == "V2" for s in bundle.states):
            reasons.append("UNSUPPORTED_POOL_ARCHITECTURE_V3_OR_V4_OR_FORK")

        # 4. 手续费闭合与 Factory 白名单核验（禁止凭正 fee 任意接受未知 factory）
        allowed_factories = {normalize_address(x) for x in (bundle.allowed_factories or set())}
        if not allowed_factories:
            reasons.append("FACTORY_ALLOWLIST_MISSING_OR_EMPTY")
        for s in bundle.states:
            if not s.factory or normalize_address(s.factory) not in allowed_factories:
                reasons.append(f"ILLEGAL_OR_MISSING_FACTORY: pool={s.pool_id}, factory={s.factory}")
            fee = s.fee_bps
            if s.fee_status != "CLOSED" or isinstance(fee, bool) or not isinstance(fee, (int, float)) or not math.isfinite(float(fee)) or not (0 < fee < 10000):
                reasons.append(f"FEE_NOT_CLOSED: pool={s.pool_id}, fee_bps={s.fee_bps}")
            if not s.state_valid:
                reasons.append(f"POOL_STATE_NOT_VALIDATED: pool={s.pool_id}")

        # 5. 储备量有效性核验
        for s in bundle.states:
            if s.reserve0 is None or s.reserve1 is None or s.reserve0 <= 0 or s.reserve1 <= 0:
                reasons.append(f"INVALID_RESERVES: pool={s.pool_id}")

        # 6. 代币税闭合与真实证据核验
        current_ts = now if now is not None else _utc_now_timestamp()
        if isinstance(current_ts, bool) or not isinstance(current_ts, (int, float)) or not math.isfinite(float(current_ts)):
            reasons.append("QUALIFICATION_NOW_INVALID")
            current_ts = _utc_now_timestamp()
        src_cache = source_tax_cache if source_tax_cache is not None else bundle.source_tax_cache
        if isinstance(src_cache, dict) and src_cache:
            expected_sha = cls.compute_dict_sha256(src_cache)
            if not bundle.source_tax_cache_sha256:
                reasons.append("SOURCE_TAX_CACHE_CANONICAL_SHA256_MISSING")
            elif bundle.source_tax_cache_sha256 != expected_sha:
                reasons.append(f"SOURCE_TAX_CACHE_CANONICAL_SHA256_MISMATCH: expected={expected_sha}, got={bundle.source_tax_cache_sha256}")
            for s in bundle.states:
                for tok in (s.token0, s.token1):
                    k = f"{normalize_address(tok)}|V2_PAIR|{normalize_address(s.pool_id)}"
                    valid, tax_reason, _entry = _validate_tax_evidence(src_cache, k, float(current_ts))
                    if not valid:
                        reasons.append(tax_reason)
        else:
            reasons.append("SOURCE_TAX_CACHE_MISSING_OR_EMPTY")

        # 7. bundle 自身资格标记
        if not bundle.is_eligible_for_quote:
            reasons.append(bundle.disqualification_reason or "BUNDLE_MARKED_NOT_ELIGIBLE")

        # 去重
        seen = set()
        uniq_reasons = []
        for r in reasons:
            if r not in seen:
                seen.add(r)
                uniq_reasons.append(r)

        return (len(uniq_reasons) == 0), uniq_reasons

    @staticmethod
    def encode_v2_sync_log_data(reserve0: int, reserve1: int) -> str:
        """编码 V2 Sync 事件的 64 字节 data 字段 (两个 32 字节大端整数)"""
        r0_bytes = reserve0.to_bytes(32, byteorder="big")
        r1_bytes = reserve1.to_bytes(32, byteorder="big")
        return "0x" + r0_bytes.hex() + r1_bytes.hex()

    @classmethod
    def create_corpus_from_bundle(
        cls,
        bundle: ThreeLegStateBundle,
        out_corpus_path: str,
    ) -> None:
        """将解析出的同 Hash 状态绑束序列化为 rh-w3leg-shadow 消费的标准 corpus.jsonl"""
        lines = []
        meta_line = {
            "_corpus_meta": {
                "rpc_host": "127.0.0.1:8547",
                "from_block": bundle.block_number,
                "to_block": bundle.block_number,
                "log_count": len(bundle.states),
            }
        }
        lines.append(json.dumps(meta_line))

        for idx, st in enumerate(bundle.states):
            if st.reserve0 is not None and st.reserve1 is not None and st.reserve0 > 0 and st.reserve1 > 0:
                data_hex = cls.encode_v2_sync_log_data(st.reserve0, st.reserve1)
                log_entry = {
                    "address": st.pool_id,
                    "topics": [V2_SYNC_TOPIC],
                    "data": data_hex,
                    "blockNumber": bundle.block_number,
                    "blockHash": bundle.canonical_block_hash,
                    "logIndex": idx + 1,
                    "transactionIndex": idx,
                    "transactionHash": "0x" + f"{idx+1:02x}" * 32,
                    "removed": False,
                }
                lines.append(json.dumps(log_entry))

        with open(out_corpus_path, "w") as f:
            f.write("\n".join(lines) + "\n")

    @classmethod
    def create_watchlist_from_bundle(
        cls,
        bundle: ThreeLegStateBundle,
        out_watchlist_path: str,
    ) -> Dict[str, Any]:
        """
        为 3-Leg 构造包含真实 Factory 与 Fee 元数据的 Watchlist。
        严禁捏造交易量 (如 100000.0)，严禁缺少 factory 时填固定地址，严禁未知 fee 时填 fee_ok=True。
        若发现未知 factory 或未知 fee，直接拒绝！
        """
        pools_dict = {}
        for st in bundle.states:
            allowed_factories = {normalize_address(x) for x in (bundle.allowed_factories or set())}
            if not st.factory:
                raise ValueError(f"UNKNOWN_FACTORY_MISSING: pool={st.pool_id} factory is missing")
            norm_fac = normalize_address(st.factory)
            if not allowed_factories or norm_fac not in allowed_factories:
                raise ValueError(f"UNKNOWN_FACTORY_UNSUPPORTED: pool={st.pool_id} factory={norm_fac} not in whitelist")
            fee = st.fee_bps
            if st.fee_status != "CLOSED" or isinstance(fee, bool) or not isinstance(fee, (int, float)) or not math.isfinite(float(fee)) or not (0 < fee < 10000):
                raise ValueError(f"UNKNOWN_OR_UNCLOSED_FEE: pool={st.pool_id} fee_status={st.fee_status}, fee_bps={st.fee_bps}")

            pool_entry = {
                "pool": st.pool_id,
                "token0": st.token0,
                "token1": st.token1,
                "fee": int(st.fee_bps),
                "is_v3": False,
                "is_v4": False,
                "tick_spacing": None,
                "hooks": None,
                "factory": norm_fac,
                "fee_bps": float(st.fee_bps),
                "fee_ok": True,
                "venue": "uniswap_v2",
            }
            if st.usd_volume is not None:
                pool_entry["usd_volume"] = st.usd_volume
            pools_dict[st.pool_id] = pool_entry

        watchlist = {
            "_meta": {
                "total_pools": len(bundle.states),
                "total_pairs": len(bundle.states),
            },
            "v3_onchain_fee_venues": [],
            "pools": pools_dict,
            "pair_index": [
                {"pair": [bundle.tokens[0], bundle.tokens[1]], "pools": [bundle.pools[0]]},
                {"pair": [bundle.tokens[1], bundle.tokens[2]], "pools": [bundle.pools[1]]},
                {"pair": [bundle.tokens[0], bundle.tokens[2]], "pools": [bundle.pools[2]]},
            ],
        }
        with open(out_watchlist_path, "w") as f:
            json.dump(watchlist, f, indent=2)
        return watchlist

    @classmethod
    def create_tax_cache_from_bundle(
        cls,
        bundle: ThreeLegStateBundle,
        out_tax_cache_path: str,
        source_tax_cache: Optional[Dict[str, Any]] = None,
        omit_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        基于真实的源 Tax Cache 证据映射生成 Rust 消费的 tax_cache.json。
        绝不凭空造零税，绝不重写 FAIL 为 OK！
        保留真正输入记录来源 hash、状态/年龄证据和有效期策略，缺失就拒绝。
        """
        src = source_tax_cache if source_tax_cache is not None else bundle.source_tax_cache
        if not isinstance(src, dict) or not src:
            raise ValueError("SOURCE_TAX_CACHE_MISSING_OR_EMPTY")
        if not bundle.source_tax_cache_sha256:
            raise ValueError("SOURCE_TAX_CACHE_CANONICAL_SHA256_MISSING")
        source_sha = cls.compute_dict_sha256(src)
        if source_sha != bundle.source_tax_cache_sha256:
            raise ValueError(f"SOURCE_TAX_CACHE_CANONICAL_SHA256_MISMATCH: expected={bundle.source_tax_cache_sha256}, got={source_sha}")
        src_results = src.get("tax_results", {})
        now_ts = _utc_now_timestamp()

        results = {}
        for st in bundle.states:
            for tok in (st.token0, st.token1):
                tok_norm = normalize_address(tok)
                if omit_token and tok_norm == normalize_address(omit_token):
                    continue
                k = f"{tok_norm}|V2_PAIR|{normalize_address(st.pool_id)}"
                if k not in src_results:
                    raise ValueError(f"TAX_EVIDENCE_MISSING: pool={st.pool_id}, token={tok_norm} missing in source tax cache")
                entry = dict(src_results[k])
                # 严格保留真实状态与赤字，不可重写
                valid, reason, checked_entry = _validate_tax_evidence(src, k, now_ts)
                if not valid:
                    raise ValueError(f"TAX_EVIDENCE_INVALID: {reason}")
                results[k] = entry

        schema_ver = src.get("schema_version")
        if schema_ver != TAX_CACHE_SCHEMA_VERSION:
            raise ValueError(f"TAX_SCHEMA_VERSION_MISMATCH: expected={TAX_CACHE_SCHEMA_VERSION}, got={schema_ver}")
        if not isinstance(src.get("meta"), dict) or not isinstance(src.get("slots"), dict):
            raise ValueError("TAX_SOURCE_METADATA_MISSING: source meta and slots objects are required")
        tax_doc = {
            "meta": src["meta"],
            "schema_version": schema_ver,
            "slots": src["slots"],
            "tax_results": results,
        }
        with open(out_tax_cache_path, "w") as f:
            json.dump(tax_doc, f, indent=2)
        return tax_doc

    @classmethod
    def _invoke_exact_quote(
        cls,
        bundle: ThreeLegStateBundle,
        amount_in_wei: int,
        work_dir: str,
        binary_path: Optional[str] = None,
        source_tax_cache: Optional[Dict[str, Any]] = None,
        fixture_context: Optional[FixtureContext] = None,
        binary_manifest_path: Optional[str] = None,
        trusted_manifest_sha256: Optional[str] = None,
        omit_tax_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Rust Exact Quote 核心入口。
        真实入口 (fixture_context is None)：
          强制执行 check_hard_eligibility。任一 fee/tax/state/factory 未知或不匹配时，
          立即返回 REJECTED，绝不生成伪造文件，绝不调用 Rust CLI！
        Fixture 标签只标明离线执行模式，不改变资格判定；缺税 Rust 诊断只在已合格输入上删去一条输出记录。
        """
        is_fixture = bool(fixture_context and fixture_context.is_fixture)
        src_cache = source_tax_cache if source_tax_cache is not None else (bundle.source_tax_cache or {})
        src_tax_sha = bundle.source_tax_cache_sha256 or (
            cls.compute_dict_sha256(src_cache) if src_cache else None
        )

        # 硬性门禁核验：任何入口在生成 CLI 文件前都必须通过完整资格验证。
        is_eligible, disq_reasons = cls.check_hard_eligibility(bundle, source_tax_cache=src_cache)
        if not is_eligible:
            disq_msg = "; ".join(disq_reasons)
            mode_tag = "FIXTURE_REJECTED" if is_fixture else "LIVE_FAIL_CLOSED"
            return {
                "qualification_status": "REJECTED",
                "is_eligible": False,
                "disqualification_reason": disq_msg,
                "execution_mode": mode_tag,
                    "binary_path": None,
                    "binary_sha256": None,
                    "exit_code": None,
                    "elapsed_s": 0.0,
                    "stdout": "",
                    "stderr": "",
                    "records_count": 0,
                    "is_degenerate": False,
                    "verdict": f"INVOKER_REJECTED_{disq_reasons[0]}",
                    "records": [],
                    "summary": {},
                    "proof": {
                        "source_tax_cache_sha256": src_tax_sha,
                        "source_tax_cache_sha256_kind": "canonical-json",
                        "binary_sha256": None,
                        "corpus_sha256": None,
                        "watchlist_sha256": None,
                        "tax_cache_sha256": None,
                    },
                    "context": {
                        "canonical_block_hash": bundle.canonical_block_hash,
                        "block_number": bundle.block_number,
                        "route_id": bundle.route_id,
                        "pools": bundle.pools,
                        "tokens": bundle.tokens,
                    },
                    "tax_source_context": bundle.tax_verifications,
                    "simulated_fill_rate_status": "NOT_RUN",
                    "simulated_fill_rate_reason": "Live node execution scheduled by brain; offline mock cannot fabricate live fill rate",
                    "market_profit_status": "NOT_RUN",
                    "market_profit_reason": "Offline replay environment does not simulate market profit",
                }

        # 资格通过或受控 Fixture 模式：准备输入并调用真实 Rust CLI
        bin_p, bin_sha = cls.resolve_and_verify_binary(
            override_path=binary_path,
            manifest_path=binary_manifest_path,
            trusted_manifest_sha256=trusted_manifest_sha256,
        )
        os.makedirs(work_dir, exist_ok=True)

        wl_path = os.path.join(work_dir, "watchlist.json")
        tax_path = os.path.join(work_dir, "tax_cache.json")
        corpus_path = os.path.join(work_dir, "corpus.jsonl")
        out_dir = os.path.join(work_dir, "out")
        os.makedirs(out_dir, exist_ok=True)

        cls.create_watchlist_from_bundle(bundle, wl_path)
        cls.create_tax_cache_from_bundle(bundle, tax_path, source_tax_cache=src_cache, omit_token=omit_tax_token)
        cls.create_corpus_from_bundle(bundle, corpus_path)

        wl_sha = cls.compute_file_sha256(wl_path)
        tax_sha = cls.compute_file_sha256(tax_path)
        corpus_sha = cls.compute_file_sha256(corpus_path)

        argv = [
            bin_p,
            "--watchlist", wl_path,
            "--tax-cache", tax_path,
            "--corpus", corpus_path,
            "--amount-in", str(amount_in_wei),
            "--out", out_dir,
        ]

        t0 = time.time()
        proc = subprocess.run(argv, capture_output=True, text=True)
        elapsed_s = time.time() - t0

        records_file = os.path.join(out_dir, "three_leg_records.jsonl")
        summary_file = os.path.join(out_dir, "summary.json")

        records: List[Dict[str, Any]] = []
        if os.path.exists(records_file):
            with open(records_file) as f:
                for line in f:
                    if line.strip():
                        records.append(json.loads(line.strip()))

        summary: Dict[str, Any] = {}
        if os.path.exists(summary_file):
            with open(summary_file) as f:
                summary = json.load(f)

        n_samples = len(records)
        is_degenerate = n_samples == 0

        # 装配结论判据（无写死，由变量装配）
        if is_degenerate:
            verdict = "DEGENERATE_ZERO_SAMPLES"
        elif proc.returncode != 0:
            verdict = f"RUST_PROCESS_FAILED_EXIT_{proc.returncode}"
        else:
            gross_pos_count = sum(1 for r in records if r.get("qualification_status") == "CONDITIONAL_GROSS_POSITIVE")
            unprofit_count = sum(1 for r in records if r.get("qualification_status") == "UNPROFITABLE")
            rejected_count = sum(1 for r in records if r.get("qualification_status") == "REJECTED")
            state_unavail_count = sum(1 for r in records if r.get("qualification_status") == "STATE_UNAVAILABLE")
            mode_tag = "FIXTURE" if is_fixture else "LIVE"
            verdict = (
                f"RUST_QUOTE_COMPLETED_{mode_tag}_n={n_samples}_"
                f"gross_pos={gross_pos_count}_unprofit={unprofit_count}_"
                f"rej={rejected_count}_state_unavail={state_unavail_count}"
            )

        return {
            "binary_path": bin_p,
            "binary_sha256": bin_sha,
            "binary_manifest_path": binary_manifest_path or cls.FROZEN_BINARY_MANIFEST["manifest_path"],
            "binary_manifest_sha256": trusted_manifest_sha256 or cls.FROZEN_BINARY_MANIFEST["manifest_sha256"],
            "argv": argv,
            "exit_code": proc.returncode,
            "elapsed_s": elapsed_s,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "records_count": n_samples,
            "is_degenerate": is_degenerate,
            "verdict": verdict,
            "execution_mode": "FIXTURE" if is_fixture else "LIVE",
            "records": records,
            "summary": summary,
            "proof": {
                "source_tax_cache_sha256": src_tax_sha,
                "source_tax_cache_sha256_kind": "canonical-json",
                "binary_sha256": bin_sha,
                "binary_manifest_sha256": trusted_manifest_sha256 or cls.FROZEN_BINARY_MANIFEST["manifest_sha256"],
                "corpus_sha256": corpus_sha,
                "watchlist_sha256": wl_sha,
                "tax_cache_sha256": tax_sha,
            },
            "context": {
                "canonical_block_hash": bundle.canonical_block_hash,
                "block_number": bundle.block_number,
                "route_id": bundle.route_id,
                "pools": bundle.pools,
                "tokens": bundle.tokens,
            },
            "tax_source_context": bundle.tax_verifications,
            "simulated_fill_rate_status": "NOT_RUN",
            "simulated_fill_rate_reason": "Live node execution scheduled by brain; offline mock cannot fabricate live fill rate",
            "market_profit_status": "NOT_RUN",
            "market_profit_reason": "Offline replay environment does not simulate market profit",
        }

    @classmethod
    def invoke_exact_quote(
        cls,
        bundle: ThreeLegStateBundle,
        amount_in_wei: int,
        work_dir: str,
        binary_path: Optional[str] = None,
        source_tax_cache: Optional[Dict[str, Any]] = None,
        fixture_context: Optional[FixtureContext] = None,
        binary_manifest_path: Optional[str] = None,
        trusted_manifest_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Qualification-enforced quote API; fixture labels never skip qualification."""
        return cls._invoke_exact_quote(
            bundle=bundle,
            amount_in_wei=amount_in_wei,
            work_dir=work_dir,
            binary_path=binary_path,
            binary_manifest_path=binary_manifest_path,
            trusted_manifest_sha256=trusted_manifest_sha256,
            source_tax_cache=source_tax_cache,
            fixture_context=fixture_context,
        )

    @classmethod
    def run_rust_quote(
        cls,
        bundle: ThreeLegStateBundle,
        amount_in_wei: int,
        work_dir: str,
        binary_path: Optional[str] = None,
        source_tax_cache: Optional[Dict[str, Any]] = None,
        fixture_context: Optional[FixtureContext] = None,
        binary_manifest_path: Optional[str] = None,
        trusted_manifest_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """向前兼容 A8 的调用签名"""
        return cls.invoke_exact_quote(
            bundle=bundle,
            amount_in_wei=amount_in_wei,
            work_dir=work_dir,
            binary_path=binary_path,
            binary_manifest_path=binary_manifest_path,
            trusted_manifest_sha256=trusted_manifest_sha256,
            source_tax_cache=source_tax_cache,
            fixture_context=fixture_context,
        )

    @classmethod
    def run_rust_fixture_missing_tax_diagnostic(
        cls,
        bundle: ThreeLegStateBundle,
        amount_in_wei: int,
        work_dir: str,
        omit_tax_token: str,
        fixture_context: FixtureContext,
        binary_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Offline-only Rust diagnostic for checking how the binary reports a missing tax record."""
        if not fixture_context.is_fixture:
            raise ValueError("FIXTURE_CONTEXT_REQUIRED")
        return cls._invoke_exact_quote(
            bundle=bundle,
            amount_in_wei=amount_in_wei,
            work_dir=work_dir,
            binary_path=binary_path,
            fixture_context=fixture_context,
            omit_tax_token=omit_tax_token,
        )


def format_fact_assessment(key: str, val: Any, expected: Any, delta: Optional[float] = None) -> str:
    """严守铁律：禁止形容词，必须带数值与差值"""
    if delta is not None:
        return f"{key}: actual={val}, expected={expected}, delta={delta:.6f}"
    return f"{key}: actual={val}, expected={expected}"


def main() -> int:
    parser = argparse.ArgumentParser(description="T010W-E2 W3Leg State Reader & Rust Quote Bridge")
    parser.add_argument("--check-binary", action="store_true", help="Check and verify frozen Rust binary sha256")
    parser.add_argument("--out-artifact", type=str, default="ops/t2/feed/T010W-logs/e-stage2", help="Output artifact directory")
    args = parser.parse_args()

    print("[W3LegStateReader] Initializing offline shadow reader (E2 strict mode)...")
    if args.check_binary:
        bin_p, sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
        print(f"[W3LegStateReader] Frozen binary verified: {bin_p} (sha256: {sha})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
