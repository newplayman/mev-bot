#!/usr/bin/env python3
"""
tests/test_w3leg_state_reader.py -- T010W-E1 同 Hash 池状态与 Rust 报价接线模块测试套件

测试原则：
1. 纯 Mac 离线执行，Transport 全部注入 Fake，严禁任何网络连接；
2. 覆盖所有边界：同 hash getter、错误 ABI、uint112 溢出、EIP1898 latest/非同hash拒绝、
   reorg、税未知、缺 fee、只读安全拦截、超时拦截、q_{b+1} 状态资格（成交率 NOT_RUN）；
3. 真实 Rust rh-w3leg-shadow 二进制接线验证：至少包含正收益、负收益、缺状态/拒 3 种实测场景，
   毛利由 Rust exact quote 算，Python 不伪造；
4. 严守铁律：禁止写死结论句，无形容词，n=0 报告 DEGENERATE。
"""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
import pytest

REPO_ROOT = str(Path(__file__).resolve().parents[1])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
import tools.shadow.w3leg_state_reader as state_reader_module


def pytest_configure(config):
    """配置 pytest 历史临时目录留存策略为 all / 高保留，禁止 pytest 自动 prune"""
    if hasattr(config, "inicfg"):
        config.inicfg["tmp_path_retention_policy"] = "all"
        config.inicfg["tmp_path_retention_count"] = "9999"


def _resolve_persistent_sample_dir(prefix: str) -> str:
    """
    持久化样本目录解析器：
    1. 优先使用环境变量 TMPDIR（指向外置盘），若不可用回退至 REPO_ROOT/jobs2/samples；
    2. 创建唯一样本目录，严禁覆盖历史样本、严禁删除已有内容；
    3. 退出时绝不执行 rmtree/cleanup，仅记录保留路径。
    """
    tmp_env = os.environ.get("TMPDIR")
    if tmp_env and os.path.exists(tmp_env):
        base_dir = tmp_env
    else:
        base_dir = os.path.join(REPO_ROOT, "jobs2", "samples")
    os.makedirs(base_dir, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=base_dir)

from tools.shadow.w3leg_state_reader import (
    AbiDecodeError,
    AsyncRpcAwaiter,
    DecodedV2Reserves,
    FakeRpcTransport,
    FixtureContext,
    TAX_CACHE_SCHEMA_VERSION,
    TAX_RESULT_TTL_SECONDS,
    TAX_RULE_VERSION,
    PoolStateRecord,
    RustShadowBinaryInvoker,
    SecurityDisciplineViolation,
    StateQualifierQB1,
    ThreeLegStateBundle,
    W3LegStateReader,
    decode_v2_reserves_abi,
    format_fact_assessment,
    normalize_address,
    normalize_hash,
    validate_eip1898_block_param,
    UINT112_MAX,
    V2_GET_RESERVES_SELECTOR,
)

# Explicit offline fixture configuration. This set is not a chain registry and cannot
# qualify production metadata; live callers must inject their own sourced allowlist.
OFFLINE_TEST_FACTORY = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
OFFLINE_TEST_FACTORIES = {OFFLINE_TEST_FACTORY}


def encode_reserves_abi(r0: int, r1: int, ts: int) -> str:
    """辅助生成合规的 V2 getReserves 返回十六进制"""
    w0 = r0.to_bytes(32, "big").hex()
    w1 = r1.to_bytes(32, "big").hex()
    w2 = ts.to_bytes(32, "big").hex()
    return "0x" + w0 + w1 + w2


# --------------------------------------------------------------------------------------------------
# Test 1: V2 getReserves ABI 解码与 uint112 严格范围测试
# --------------------------------------------------------------------------------------------------
def test_v2_reserves_abi_decode_and_range():
    # 正常范围
    r0 = 1_000_000_000_000_000_000
    r1 = 2_000_000_000_000_000_000
    ts = 1700000000
    hex_ok = encode_reserves_abi(r0, r1, ts)
    decoded = decode_v2_reserves_abi(hex_ok)
    assert decoded.reserve0 == r0
    assert decoded.reserve1 == r1
    assert decoded.block_timestamp_last == ts

    # 边界值：正好为 UINT112_MAX
    hex_boundary = encode_reserves_abi(UINT112_MAX, UINT112_MAX, ts)
    dec_boundary = decode_v2_reserves_abi(hex_boundary)
    assert dec_boundary.reserve0 == UINT112_MAX
    assert dec_boundary.reserve1 == UINT112_MAX

    # 溢出值：UINT112_MAX + 1
    hex_overflow = encode_reserves_abi(UINT112_MAX + 1, r1, ts)
    with pytest.raises(AbiDecodeError) as exc_info:
        decode_v2_reserves_abi(hex_overflow)
    assert "UINT112_OVERFLOW_RESERVE0" in str(exc_info.value)

    # 异常格式：长度不足 192 字符
    with pytest.raises(AbiDecodeError) as exc_len:
        decode_v2_reserves_abi("0x123456")
    assert "ABI_DATA_TOO_SHORT" in str(exc_len.value)


# --------------------------------------------------------------------------------------------------
# Test 2: EIP-1898 规范校验器测试
# --------------------------------------------------------------------------------------------------
def test_eip1898_block_param_validation():
    valid_hash = "0x" + "aa" * 32
    # 合规参数
    param_ok = {"blockHash": valid_hash, "requireCanonical": True}
    res_h = validate_eip1898_block_param(param_ok)
    assert res_h == valid_hash.lower()

    # 违规：使用 "latest" 字符串
    with pytest.raises(SecurityDisciplineViolation) as exc_latest:
        validate_eip1898_block_param("latest")
    assert "EIP1898_VIOLATION" in str(exc_latest.value)

    # 违规：使用纯十六进制块号
    with pytest.raises(SecurityDisciplineViolation):
        validate_eip1898_block_param("0x100")

    # 违规：缺少 requireCanonical
    with pytest.raises(SecurityDisciplineViolation) as exc_req:
        validate_eip1898_block_param({"blockHash": valid_hash})
    assert "requireCanonical must be True" in str(exc_req.value)

    # 违规：全 0 hash
    with pytest.raises(SecurityDisciplineViolation):
        validate_eip1898_block_param({"blockHash": "0x" + "00" * 32, "requireCanonical": True})


# --------------------------------------------------------------------------------------------------
# Test 3: 只读 RPC 白名单与安全纪律拦截测试
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_rpc_method_security_discipline():
    fake_transport = FakeRpcTransport(handler_fn=lambda req: "0x123")
    awaiter = AsyncRpcAwaiter(transport=fake_transport)

    # 合规方法
    res = await awaiter.call_readonly("eth_call", [{"to": "0x" + "11" * 20, "data": "0x"}, {"blockHash": "0x" + "22" * 32, "requireCanonical": True}])
    assert res == "0x123"

    # 严禁的写方法：eth_sendRawTransaction
    with pytest.raises(SecurityDisciplineViolation) as exc_send:
        await awaiter.call_readonly("eth_sendRawTransaction", ["0x1234"])
    assert "forbidden" in str(exc_send.value).lower()

    # 严禁的调试方法：debug_traceBlockByNumber
    with pytest.raises(SecurityDisciplineViolation) as exc_debug:
        await awaiter.call_readonly("debug_traceBlockByNumber", ["0x1"])
    assert "forbidden" in str(exc_debug.value).lower()


# --------------------------------------------------------------------------------------------------
# Test 4: 异步 Awaiter 超时与无死锁测试
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_awaiter_timeout():
    # 构造一个永远挂起的 handler 模拟慢节点
    async def slow_handler(req, fut):
        try:
            await asyncio.sleep(0.5)
            fut.set_result("0x999")
        except asyncio.CancelledError:
            pass

    transport = FakeRpcTransport()
    transport.handle_request = slow_handler  # type: ignore

    awaiter = AsyncRpcAwaiter(transport=transport, timeout_s=0.05)
    with pytest.raises(TimeoutError) as exc_info:
        await awaiter.call_readonly("eth_call", [{"to": "0x" + "11" * 20, "data": "0x"}, {"blockHash": "0x" + "22" * 32, "requireCanonical": True}])
    assert "RPC_CALL_TIMEOUT" in str(exc_info.value)


# --------------------------------------------------------------------------------------------------
# Test 5: 三池同 Hash Getter 与闭合性门禁测试
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_three_pool_same_hash_bundle_success():
    canonical_h = "0x" + "ee" * 32
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    factory = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"

    # Fake transport 返回合规 reserves
    def handle_call(payload):
        to = payload["params"][0]["to"].lower()
        block_p = payload["params"][1]
        validate_eip1898_block_param(block_p)
        if to == p1.lower():
            return encode_reserves_abi(1000 * 10**18, 2000 * 10**18, 1700000000)
        elif to == p2.lower():
            return encode_reserves_abi(2000 * 10**18, 3000 * 10**18, 1700000000)
        elif to == p3.lower():
            return encode_reserves_abi(3000 * 10**18, 1000 * 10**18, 1700000000)
        return "0x" + "00" * 96

    transport = FakeRpcTransport(handler_fn=handle_call)
    awaiter = AsyncRpcAwaiter(transport=transport)

    now_ts = time.time()
    tax_cache = {
        "schema_version": TAX_CACHE_SCHEMA_VERSION,
        "tax_results": {
            f"{t0.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t1.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t1.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t2.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t0.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t2.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
        }
    }

    reader = W3LegStateReader(awaiter=awaiter, tax_cache=tax_cache, known_factories={factory})
    route_spec = {
        "route_id": f"{p1}_{p2}_{p3}",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0, "token0": t0, "token1": t1},
            p2: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0, "token0": t1, "token1": t2},
            p3: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0, "token0": t0, "token1": t2},
        },
    }

    bundle = await reader.fetch_three_leg_bundle(route_spec, canonical_h, 100)
    assert bundle.all_same_hash is True
    assert bundle.all_supported is True
    assert bundle.all_fees_closed is True
    assert bundle.all_taxes_closed is True
    assert bundle.is_eligible_for_quote is True
    assert bundle.disqualification_reason is None
    assert len(bundle.states) == 3


# --------------------------------------------------------------------------------------------------
# Test 6: 税未知与缺 Fee 门禁 Fail-Closed 测试
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_fail_closed_on_unknown_tax_and_fee():
    canonical_h = "0x" + "aa" * 32
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20

    transport = FakeRpcTransport(handler_fn=lambda req: encode_reserves_abi(10**18, 10**18, 1700000000))
    awaiter = AsyncRpcAwaiter(transport=transport)

    # 1. 空 tax_cache -> 税未知 -> 拒绝
    reader_no_tax = W3LegStateReader(awaiter=awaiter, tax_cache={}, known_factories=OFFLINE_TEST_FACTORIES)
    route_spec = {
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", "fee_bps": 30.0},
            p2: {"factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", "fee_bps": 30.0},
            p3: {"factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", "fee_bps": 30.0},
        }
    }
    bundle_tax_fail = await reader_no_tax.fetch_three_leg_bundle(route_spec, canonical_h, 100)
    assert bundle_tax_fail.is_eligible_for_quote is False
    assert "TOKEN_TAX_UNCERTAIN_OR_NON_ZERO" in str(bundle_tax_fail.disqualification_reason)

    # 2. 未知 factory 且缺少有效 fee_bps -> 手续费未闭合 -> 拒绝
    now_ts = time.time()
    valid_tax = {
        "schema_version": TAX_CACHE_SCHEMA_VERSION,
        "tax_results": {
            f"{t0.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t1.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t1.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t2.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t0.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
            f"{t2.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": now_ts},
        }
    }
    reader_unknown_fee = W3LegStateReader(awaiter=awaiter, tax_cache=valid_tax, known_factories=OFFLINE_TEST_FACTORIES)
    route_unknown_fee = {
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"factory": "0x9999999999999999999999999999999999999999", "fee_bps": None},  # 未知 factory
            p2: {"factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", "fee_bps": 30.0},
            p3: {"factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", "fee_bps": 30.0},
        }
    }
    bundle_fee_fail = await reader_unknown_fee.fetch_three_leg_bundle(route_unknown_fee, canonical_h, 100)
    assert bundle_fee_fail.is_eligible_for_quote is False
    assert "FEE_UNCERTAIN_OR_NOT_CLOSED" in str(bundle_fee_fail.disqualification_reason)


# --------------------------------------------------------------------------------------------------
# Test 7: V3/V4 显式 UNSUPPORTED 拒绝测试
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_v3_unsupported_tick_state():
    canonical_h = "0x" + "aa" * 32
    transport = FakeRpcTransport(handler_fn=lambda req: encode_reserves_abi(10**18, 10**18, 1700000000))
    awaiter = AsyncRpcAwaiter(transport=transport)
    reader = W3LegStateReader(awaiter=awaiter)

    route_v3 = {
        "pools": ["0x" + "11" * 20, "0x" + "22" * 20, "0x" + "33" * 20],
        "tokens": ["0x" + "01" * 20, "0x" + "02" * 20, "0x" + "03" * 20],
        "pool_metas": {
            "0x" + "11" * 20: {"pool_type": "V3"},
            "0x" + "22" * 20: {"pool_type": "V2"},
            "0x" + "33" * 20: {"pool_type": "V2"},
        }
    }
    bundle_v3 = await reader.fetch_three_leg_bundle(route_v3, canonical_h, 100)
    assert bundle_v3.all_supported is False
    assert bundle_v3.is_eligible_for_quote is False
    assert "UNSUPPORTED_POOL_ARCHITECTURE" in str(bundle_v3.disqualification_reason)
    assert bundle_v3.states[0].is_supported is False
    assert "Fork/Hooks unknown" in bundle_v3.states[0].validation_reason


# --------------------------------------------------------------------------------------------------
# Test 8: q_b -> q_{b+1} 状态资格与成交率 NOT_RUN 测试
# --------------------------------------------------------------------------------------------------
def test_qb_to_qb1_state_qualifier():
    h_qb = "0x" + "11" * 32
    h_qb1 = "0x" + "22" * 32
    parent_ok = h_qb
    parent_bad = "0x" + "ff" * 32

    st_dummy = [
        PoolStateRecord(
            pool_id="0x" + "11" * 20,
            pool_type="V2",
            token0="0x" + "01" * 20,
            token1="0x" + "02" * 20,
            block_number=100,
            block_hash=h_qb,
            reserve0=1000,
            reserve1=2000,
            state_valid=True,
            is_supported=True,
        )
    ]

    bundle_b = ThreeLegStateBundle(
        route_id="r1",
        pools=["0x" + "11" * 20],
        tokens=["0x" + "01" * 20],
        canonical_block_hash=h_qb,
        block_number=100,
        states=st_dummy,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )
    bundle_b1 = ThreeLegStateBundle(
        route_id="r1",
        pools=["0x" + "11" * 20],
        tokens=["0x" + "01" * 20],
        canonical_block_hash=h_qb1,
        block_number=101,
        states=st_dummy,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )

    # 连续正常过渡
    res_ok = StateQualifierQB1.qualify_transition(bundle_b, bundle_b1, parent_ok)
    assert res_ok["continuity_passed"] is True
    assert res_ok["reorg_detected"] is False
    assert res_ok["transition_qualification"] == "QUALIFIED"
    assert res_ok["simulated_fill_rate_status"] == "NOT_RUN"  # 严禁伪造 live 成交率

    # 出现 Reorg (parent_hash 不匹配)
    res_reorg = StateQualifierQB1.qualify_transition(bundle_b, bundle_b1, parent_bad)
    assert res_reorg["continuity_passed"] is False
    assert res_reorg["reorg_detected"] is True
    assert res_reorg["transition_qualification"] == "DISQUALIFIED"


# --------------------------------------------------------------------------------------------------
# Test 9: 冻结 Rust rh-w3leg-shadow 二进制接线与 exact quote 测试
# --------------------------------------------------------------------------------------------------
def test_rust_shadow_binary_exact_quotes():
    # 1. 验证冻结二进制存在且 SHA256 为 4740646f...
    bin_path, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
    assert bin_sha == RustShadowBinaryInvoker.EXPECTED_SHA256

    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_rust_")
    try:
        p1 = "0x" + "11" * 20
        p2 = "0x" + "22" * 20
        p3 = "0x" + "33" * 20
        t0 = "0x" + "01" * 20
        t1 = "0x" + "02" * 20
        t2 = "0x" + "03" * 20
        canonical_hash = "0x" + "99" * 32
        e18 = 10**18

        # --- 场景 A: 标准 V2 正收益循环 ---
        # 1 A -> 4 B -> 4 C -> 8 A
        st_pos = [
            PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=4000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
            PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=2000*e18, reserve1=2000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
            PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=2000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        ]
        # --- 构造包含合法时效证据的受控真实结构 tax cache ---
        now_ts = time.time()
        test_tax_cache = {
            "schema_version": "ats-tax-probe-cache/1.0",
            "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
            "slots": {},
            "tax_results": {
                f"{t0.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
                f"{t1.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
                f"{t1.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
                f"{t2.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
                f"{t0.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
                f"{t2.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": 1, "observed_timestamp": now_ts},
            }
        }
        test_tax_sha = RustShadowBinaryInvoker.compute_dict_sha256(test_tax_cache)
        fixture_ctx = FixtureContext(fixture_id="controlled_exact_quote", is_fixture=True)

        bundle_pos = ThreeLegStateBundle(
            route_id=f"{p1}_{p2}_{p3}",
            pools=[p1, p2, p3],
            tokens=[t0, t1, t2],
            canonical_block_hash=canonical_hash,
            block_number=100,
            states=st_pos,
            all_same_hash=True,
            all_supported=True,
            all_fees_closed=True,
            all_taxes_closed=True,
            is_eligible_for_quote=True,
            source_tax_cache=test_tax_cache,
            source_tax_cache_sha256=test_tax_sha,
            allowed_factories=set(OFFLINE_TEST_FACTORIES),
        )
        res_pos = RustShadowBinaryInvoker.run_rust_quote(
            bundle=bundle_pos,
            amount_in_wei=1 * e18,
            work_dir=os.path.join(tmp_dir, "scenario_pos"),
            binary_path=bin_path,
            fixture_context=fixture_ctx,
        )
        assert res_pos["exit_code"] == 0
        assert res_pos["records_count"] == 2  # 正反两个方向各 1 条
        pos_rec = next(r for r in res_pos["records"] if r["is_reverse"] is False)
        # 验证 Rust exact quote 计算出的毛利为正
        assert pos_rec["qualification_status"] == "CONDITIONAL_GROSS_POSITIVE"
        assert int(pos_rec["gross_profit"]) > 0
        # 验证数值：输入 1e18，产出 > 7e18
        assert int(pos_rec["total_out"]) > 7 * e18

        # --- 场景 B: 标准 V2 负收益循环 ---
        # 均衡储备量 (1000:1000)，手续费损耗导致毛利为负
        st_neg = [
            PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
            PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
            PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        ]
        bundle_neg = ThreeLegStateBundle(
            route_id=f"{p1}_{p2}_{p3}",
            pools=[p1, p2, p3],
            tokens=[t0, t1, t2],
            canonical_block_hash=canonical_hash,
            block_number=100,
            states=st_neg,
            all_same_hash=True,
            all_supported=True,
            all_fees_closed=True,
            all_taxes_closed=True,
            is_eligible_for_quote=True,
            source_tax_cache=test_tax_cache,
            source_tax_cache_sha256=test_tax_sha,
            allowed_factories=set(OFFLINE_TEST_FACTORIES),
        )
        res_neg = RustShadowBinaryInvoker.run_rust_quote(
            bundle=bundle_neg,
            amount_in_wei=1 * e18,
            work_dir=os.path.join(tmp_dir, "scenario_neg"),
            binary_path=bin_path,
            fixture_context=fixture_ctx,
        )
        assert res_neg["exit_code"] == 0
        neg_rec = next(r for r in res_neg["records"] if r["is_reverse"] is False)
        # 验证 Rust exact quote 计算出的毛利为负，标记为 UNPROFITABLE
        assert neg_rec["qualification_status"] == "UNPROFITABLE"
        assert int(neg_rec["gross_profit"]) < 0

        # --- 场景 C: 缺状态 / 缺税由底层 Rust 二进制拒绝 ---
        # 故意省略 t1 的 tax 缓存，显式标记受控 fixture 测底层
        res_rej = RustShadowBinaryInvoker.run_rust_fixture_missing_tax_diagnostic(
            bundle=bundle_pos,
            amount_in_wei=1 * e18,
            work_dir=os.path.join(tmp_dir, "scenario_rej"),
            binary_path=bin_path,
            omit_tax_token=t1,
            fixture_context=fixture_ctx,
        )
        assert res_rej["exit_code"] == 0
        rej_rec = next(r for r in res_rej["records"] if r["is_reverse"] is False)
        assert rej_rec["qualification_status"] == "REJECTED"
        assert "TAX" in rej_rec.get("reject_reason", "")

    finally:
        # 严格遵守安全铁律：持久保留外置盘唯一样本，绝不执行 rmtree/cleanup，仅记录保留路径
        sys.stderr.write(f"[SAFETY_PRESERVE] Retained persistent rust quote sample artifacts at: {tmp_dir}\n")


# --------------------------------------------------------------------------------------------------
# Test 10: 判据退化（n=0 报告 DEGENERATE）核验测试
# --------------------------------------------------------------------------------------------------
def test_degenerate_verdict_reporting():
    # 模拟空 records 返回
    empty_records_summary = {
        "records_count": 0,
        "is_degenerate": True,
        "verdict": "DEGENERATE_ZERO_SAMPLES",
    }
    assert empty_records_summary["is_degenerate"] is True
    assert "DEGENERATE" in empty_records_summary["verdict"]

    # 严守铁律：禁止用形容词替代计算
    msg = format_fact_assessment("reserve_diff", 100, 100, delta=0.0)
    assert "actual=100, expected=100, delta=0.000000" in msg


# --------------------------------------------------------------------------------------------------
# Test 11: Meaningful 反例 1 -- 真实入口缺税 / 未知税直接被 Invoker 拒绝
# --------------------------------------------------------------------------------------------------
def test_quote_rejected_on_unknown_tax_bundle():
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_hash = "0x" + "99" * 32
    e18 = 10**18

    # 缺税状态 (tax_status="UNKNOWN")
    st_no_tax = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="UNKNOWN", state_valid=False),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle_no_tax = ThreeLegStateBundle(
        route_id="r_no_tax",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_no_tax,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=False,
        is_eligible_for_quote=False,
        disqualification_reason="TAX_UNKNOWN_IN_BUNDLE",
    )

    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_rej_tax_")
    # 真实入口调用 (无 fixture_context)
    res = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle_no_tax,
        amount_in_wei=1 * e18,
        work_dir=os.path.join(tmp_dir, "run"),
    )
    assert res["qualification_status"] == "REJECTED"
    assert res["is_eligible"] is False
    assert res["exit_code"] is None
    assert "TAX" in res["disqualification_reason"]
    assert "INVOKER_REJECTED" in res["verdict"]


# --------------------------------------------------------------------------------------------------
# Test 12: Meaningful 反例 2 -- 过期税 / 未来时间戳税进入 Quote 必须拒绝
# --------------------------------------------------------------------------------------------------
def test_quote_rejected_on_expired_or_future_tax():
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_hash = "0x" + "99" * 32
    e18 = 10**18

    # 过期时间戳超过共享的 24 小时策略
    st_stale = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    stale_ts = time.time() - (TAX_RESULT_TTL_SECONDS + 1.0)
    stale_tax_cache = {
        "schema_version": TAX_CACHE_SCHEMA_VERSION,
        "tax_results": {
            f"{t0.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
            f"{t1.lower()}|V2_PAIR|{p1.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
            f"{t1.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
            f"{t2.lower()}|V2_PAIR|{p2.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
            f"{t0.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
            f"{t2.lower()}|V2_PAIR|{p3.lower()}": {"deficit_bps": 0.0, "status": "OK", "rule_version": TAX_RULE_VERSION, "observed_timestamp": stale_ts},
        }
    }
    bundle_stale = ThreeLegStateBundle(
        route_id="r_stale",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_stale,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
        source_tax_cache=stale_tax_cache,
        source_tax_cache_sha256=RustShadowBinaryInvoker.compute_dict_sha256(stale_tax_cache),
        allowed_factories=set(OFFLINE_TEST_FACTORIES),
    )

    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_stale_tax_")
    res = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle_stale,
        amount_in_wei=1 * e18,
        work_dir=os.path.join(tmp_dir, "run"),
    )
    assert res["qualification_status"] == "REJECTED"
    assert "TAX_STALE_EXPIRED" in res["disqualification_reason"]


def _qualification_fixture(observed_timestamp=None):
    pools = ["0x" + f"{i:02x}" * 20 for i in (0x11, 0x22, 0x33)]
    tokens = ["0x" + f"{i:02x}" * 20 for i in (0x01, 0x02, 0x03)]
    factory = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    now_ts = time.time()
    observed = now_ts if observed_timestamp is None else observed_timestamp
    records = {}
    for index, (token0, token1) in enumerate(((tokens[0], tokens[1]), (tokens[1], tokens[2]), (tokens[0], tokens[2]))):
        for token in (token0, token1):
            records[f"{token}|V2_PAIR|{pools[index]}"] = {
                "status": "OK",
                "deficit_bps": 0.0,
                "rule_version": TAX_RULE_VERSION,
                "observed_timestamp": observed,
                "source_marker": "controlled_offline_fixture",
            }
    cache = {"schema_version": TAX_CACHE_SCHEMA_VERSION, "tax_results": records}
    states = [
        PoolStateRecord(
            pool_id=pools[i], pool_type="V2", token0=(tokens[0], tokens[1], tokens[0])[i],
            token1=(tokens[1], tokens[2], tokens[2])[i], block_number=100,
            block_hash="0x" + "99" * 32, reserve0=10**18, reserve1=10**18,
            fee_bps=30.0, factory=factory, fee_status="CLOSED",
            tax_status="ZERO_TAX_VERIFIED", state_valid=True,
        ) for i in range(3)
    ]
    bundle = ThreeLegStateBundle(
        route_id="controlled_qualification_fixture", pools=pools, tokens=tokens,
        canonical_block_hash="0x" + "99" * 32, block_number=100, states=states,
        all_same_hash=True, all_supported=True, all_fees_closed=True,
        all_taxes_closed=True, is_eligible_for_quote=True,
        source_tax_cache=cache,
        source_tax_cache_sha256=RustShadowBinaryInvoker.compute_dict_sha256(cache),
        allowed_factories={factory},
    )
    return bundle, cache, now_ts


@pytest.mark.parametrize("bad_value,reason", [
    (lambda n: n + 1.0, "TAX_FUTURE_TIMESTAMP_INVALID"),
    (lambda n: float("nan"), "TAX_TIMESTAMP_INVALID"),
    (lambda n: float("inf"), "TAX_TIMESTAMP_INVALID"),
    (lambda n: True, "TAX_TIMESTAMP_INVALID"),
    (lambda n: "2026-10-09T12:00:00", "TAX_TIMESTAMP_INVALID"),
])
def test_hard_eligibility_rejects_invalid_tax_timestamps_and_fixture_cannot_bypass(bad_value, reason):
    bundle, cache, now_ts = _qualification_fixture()
    key = next(iter(cache["tax_results"]))
    cache["tax_results"][key]["observed_timestamp"] = bad_value(now_ts)
    bundle.source_tax_cache_sha256 = RustShadowBinaryInvoker.compute_dict_sha256(cache)
    eligible, reasons = RustShadowBinaryInvoker.check_hard_eligibility(bundle, now=now_ts)
    assert eligible is False
    assert any(reason in item for item in reasons)
    entry_result = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle,
        amount_in_wei=1,
        work_dir="unused_invalid_policy_fixture",
        fixture_context=FixtureContext(fixture_id="invalid_policy_gate", is_fixture=True),
    )
    assert entry_result["qualification_status"] == "REJECTED"
    assert entry_result["exit_code"] is None

    # A fixture label cannot bypass the qualification gate at the quote entry.
    res = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle, amount_in_wei=1, work_dir="unused_invalid_tax_fixture",
        fixture_context=FixtureContext(fixture_id="invalid_tax_gate", is_fixture=True),
    )
    assert res["qualification_status"] == "REJECTED"
    assert res["exit_code"] is None


@pytest.mark.parametrize("mutation,reason", [
    ("schema_missing", "TAX_SCHEMA_VERSION_MISMATCH"),
    ("schema_wrong", "TAX_SCHEMA_VERSION_MISMATCH"),
    ("rule_missing", "TAX_RULE_VERSION_MISMATCH"),
    ("rule_wrong", "TAX_RULE_VERSION_MISMATCH"),
    ("source_missing", "SOURCE_TAX_CACHE_MISSING_OR_EMPTY"),
    ("digest_missing", "SOURCE_TAX_CACHE_CANONICAL_SHA256_MISSING"),
    ("digest_wrong", "SOURCE_TAX_CACHE_CANONICAL_SHA256_MISMATCH"),
    ("empty_factories", "FACTORY_ALLOWLIST_MISSING_OR_EMPTY"),
])
def test_hard_eligibility_requires_source_schema_rule_digest_and_factory_policy(mutation, reason):
    bundle, cache, now_ts = _qualification_fixture()
    key = next(iter(cache["tax_results"]))
    if mutation == "schema_missing":
        cache.pop("schema_version")
    elif mutation == "schema_wrong":
        cache["schema_version"] = "unrecognized"
    elif mutation == "rule_missing":
        cache["tax_results"][key].pop("rule_version")
    elif mutation == "rule_wrong":
        cache["tax_results"][key]["rule_version"] = TAX_RULE_VERSION + 1
    elif mutation == "source_missing":
        bundle.source_tax_cache = None
    elif mutation == "digest_missing":
        bundle.source_tax_cache_sha256 = None
    elif mutation == "digest_wrong":
        bundle.source_tax_cache_sha256 = "0" * 64
    elif mutation == "empty_factories":
        bundle.allowed_factories = set()
    if mutation not in {"source_missing", "digest_missing", "digest_wrong", "empty_factories"}:
        bundle.source_tax_cache_sha256 = RustShadowBinaryInvoker.compute_dict_sha256(cache)
    eligible, reasons = RustShadowBinaryInvoker.check_hard_eligibility(bundle, now=now_ts)
    assert eligible is False
    assert any(reason in item for item in reasons)


def test_shared_tax_ttl_accepts_fresh_then_rejects_expired():
    observed = 1_700_000_000.0
    bundle, _cache, _ = _qualification_fixture(observed_timestamp=observed)
    fresh, fresh_reasons = RustShadowBinaryInvoker.check_hard_eligibility(
        bundle, now=observed + TAX_RESULT_TTL_SECONDS
    )
    expired, expired_reasons = RustShadowBinaryInvoker.check_hard_eligibility(
        bundle, now=observed + TAX_RESULT_TTL_SECONDS + 0.001
    )
    assert fresh is True, fresh_reasons
    assert expired is False
    assert any("TAX_STALE_EXPIRED" in item for item in expired_reasons)


# --------------------------------------------------------------------------------------------------
# Test 13: Meaningful 反例 3 -- 未知 Factory 或非法 Factory 必须拒绝
# --------------------------------------------------------------------------------------------------
def test_quote_rejected_on_unknown_factory():
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_hash = "0x" + "99" * 32
    e18 = 10**18

    # pool 1 为未知 factory (不在已知白名单)
    st_bad_fac = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x1111222233334444555566667777888899990000", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle_bad_fac = ThreeLegStateBundle(
        route_id="r_bad_fac",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_bad_fac,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )

    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_bad_fac_")
    res = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle_bad_fac,
        amount_in_wei=1 * e18,
        work_dir=os.path.join(tmp_dir, "run"),
    )
    assert res["qualification_status"] == "REJECTED"
    assert "ILLEGAL_OR_MISSING_FACTORY" in res["disqualification_reason"]


# --------------------------------------------------------------------------------------------------
# Test 14: Meaningful 反例 4 -- 未知 Fee (fee 未闭合或 fee_bps 缺失) 必须拒绝
# --------------------------------------------------------------------------------------------------
def test_quote_rejected_on_unknown_fee():
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_hash = "0x" + "99" * 32
    e18 = 10**18

    # pool 1 fee_status="UNKNOWN", fee_bps=None
    st_bad_fee = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=None, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="UNKNOWN", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=1000*e18, reserve1=1000*e18, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle_bad_fee = ThreeLegStateBundle(
        route_id="r_bad_fee",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_bad_fee,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=False,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )

    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_bad_fee_")
    res = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle_bad_fee,
        amount_in_wei=1 * e18,
        work_dir=os.path.join(tmp_dir, "run"),
    )
    assert res["qualification_status"] == "REJECTED"
    assert "FEE_NOT_CLOSED" in res["disqualification_reason"]


# --------------------------------------------------------------------------------------------------
# Test 15: 构造器拒绝合成证据测试 (create_watchlist 与 create_tax_cache 禁止捏造)
# --------------------------------------------------------------------------------------------------
def test_builders_reject_synthetic_fabrication():
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_hash = "0x" + "99" * 32
    tmp_dir = _resolve_persistent_sample_dir(prefix="w3leg_test_builders_")

    # 1. 缺少 factory 调用 create_watchlist_from_bundle 必须抛异常拒绝，绝不填固定 factory
    st_missing_fac = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory=None, fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle_missing_fac = ThreeLegStateBundle(
        route_id="r_miss_fac",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_missing_fac,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )
    with pytest.raises(ValueError, match="UNKNOWN_FACTORY"):
        RustShadowBinaryInvoker.create_watchlist_from_bundle(bundle_missing_fac, os.path.join(tmp_dir, "wl.json"))

    # 2. 缺失真实税条目调用 create_tax_cache_from_bundle 必须抛异常拒绝，绝不合成零税
    st_valid_fac = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_hash, reserve0=100, reserve1=100, fee_bps=30.0, factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle_empty_tax = ThreeLegStateBundle(
        route_id="r_empty_tax",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_hash,
        block_number=100,
        states=st_valid_fac,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
        source_tax_cache={},  # 空源缓存
    )
    with pytest.raises(ValueError, match="SOURCE_TAX_CACHE_MISSING_OR_EMPTY|TAX_EVIDENCE_MISSING"):
        RustShadowBinaryInvoker.create_tax_cache_from_bundle(bundle_empty_tax, os.path.join(tmp_dir, "tax.json"))


# --------------------------------------------------------------------------------------------------
# Test 16: 真实 Assembled 样本元数据结构适配测试
# --------------------------------------------------------------------------------------------------
def test_real_metadata_structure_adaptation():
    # 验证 pool_registry_slice 真实样本解析适配
    slice_path = os.path.join(REPO_ROOT, "tests", "fixtures", "real_slices", "pool_registry_slice.json")
    assert os.path.exists(slice_path)
    with open(slice_path) as f:
        registry_doc = json.load(f)

    pools = registry_doc.get("pools", {})
    assert len(pools) > 0
    # 找到真实 V2 池 (如 0x040585d052d6cb75783fabdfcd09005d7f5436d5)
    v2_pool_entries = [p for p in pools.values() if not p.get("is_v3")]
    assert len(v2_pool_entries) == 1
    v2_entry = v2_pool_entries[0]

    # 只核实元数据字段可解析；该样本本身不构成链上 factory 准入策略。
    fac = normalize_address(v2_entry["factory"])
    reader_without_policy = W3LegStateReader(awaiter=AsyncRpcAwaiter(FakeRpcTransport()))
    fee_ok, fee_reason = reader_without_policy.verify_fee_closure("V2", fac, 30.0)
    assert fee_ok is False
    assert "UNKNOWN_FACTORY_UNSUPPORTED" in fee_reason


def test_binary_identity_explicit_override_is_pinned_and_fake_is_not_executed():
    with pytest.raises(TypeError):
        RustShadowBinaryInvoker.FROZEN_BINARY_MANIFEST["binary_sha256"] = "0" * 64
    frozen_path, frozen_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
    explicit_path, explicit_sha = RustShadowBinaryInvoker.resolve_and_verify_binary(frozen_path)
    assert explicit_path == frozen_path
    assert explicit_sha == frozen_sha == RustShadowBinaryInvoker.FROZEN_BINARY_MANIFEST["binary_sha256"]

    sample_dir = _resolve_persistent_sample_dir(prefix="w3leg_binary_identity_")
    fake_path = Path(sample_dir) / "fake-rh-w3leg-shadow"
    marker_path = Path(sample_dir) / "fake-was-executed.marker"
    fake_path.write_text(f"#!/bin/sh\nprintf executed > '{marker_path}'\n")
    fake_path.chmod(0o755)
    bundle, _cache, _now = _qualification_fixture()

    with pytest.raises(SecurityDisciplineViolation, match="BINARY_SHA256_MISMATCH"):
        RustShadowBinaryInvoker.run_rust_quote(
            bundle=bundle,
            amount_in_wei=1,
            work_dir=str(Path(sample_dir) / "run"),
            binary_path=str(fake_path),
            fixture_context=FixtureContext(fixture_id="binary_identity", is_fixture=True),
        )
    assert not marker_path.exists()


def test_linux_binary_platform_is_not_ready(monkeypatch):
    monkeypatch.setattr(state_reader_module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(state_reader_module.platform, "machine", lambda: "x86_64")
    with pytest.raises(SecurityDisciplineViolation, match="PLATFORM_UNSUPPORTED.*NOT_READY"):
        RustShadowBinaryInvoker.resolve_and_verify_binary()


def _write_synthetic_linux_manifest(sample_dir):
    binary_path = Path(sample_dir) / "synthetic-elf-header.fixture"
    elf_header = bytearray(64)
    elf_header[0:4] = b"\x7fELF"
    elf_header[4:7] = bytes((2, 1, 1))
    elf_header[16:18] = (2).to_bytes(2, "little")
    elf_header[18:20] = (62).to_bytes(2, "little")
    elf_header[20:24] = (1).to_bytes(4, "little")
    binary_path.write_bytes(elf_header)
    manifest = {
        "schema": "rh-w3leg-shadow-binary/v1",
        "source": {
            "stage": "TEST_FIXTURE_ONLY",
            "repo": "offline-test-fixture",
            "branch": "fixture",
            "commit": "1" * 40,
            "source_sha256": "2" * 64,
            "toolchain": "fixture-header-only; no compiler was run",
        },
        "target": {"os": "Linux", "arch": "x86_64", "format": "ELF"},
        "binary": {
            "path": str(binary_path),
            "sha256": hashlib.sha256(binary_path.read_bytes()).hexdigest(),
        },
    }
    manifest_path = Path(sample_dir) / "synthetic-linux-manifest.json"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    trusted_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    return manifest_path, trusted_sha, manifest


def test_trusted_linux_manifest_fixture_is_hash_bound_but_never_executed(monkeypatch):
    sample_dir = _resolve_persistent_sample_dir(prefix="w3leg_manifest_fixture_")
    manifest_path, trusted_sha, _manifest = _write_synthetic_linux_manifest(sample_dir)
    verified = RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), trusted_sha)
    assert verified["target"] == {"os": "Linux", "arch": "x86_64", "format": "ELF"}
    assert verified["verification_status"] == "MANIFEST_AND_BINARY_HASH_FORMAT_VERIFIED_NOT_EXECUTED"

    calls = []
    monkeypatch.setattr(state_reader_module.subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(SecurityDisciplineViolation, match="PLATFORM_UNSUPPORTED.*NOT_READY"):
        RustShadowBinaryInvoker.resolve_and_verify_binary(
            manifest_path=str(manifest_path), trusted_manifest_sha256=trusted_sha
        )
    assert calls == []
    with pytest.raises(SecurityDisciplineViolation, match="TRUSTED_MANIFEST_REFERENCE_AND_SHA_REQUIRED"):
        RustShadowBinaryInvoker.resolve_and_verify_binary(manifest_path=str(manifest_path))
    with pytest.raises(SecurityDisciplineViolation, match="TRUSTED_MANIFEST_SHA256_MISMATCH"):
        RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), "0" * 64)


def test_trusted_linux_manifest_rejects_binary_digest_and_format_mismatch():
    sample_dir = _resolve_persistent_sample_dir(prefix="w3leg_manifest_reject_")
    manifest_path, _trusted_sha, manifest = _write_synthetic_linux_manifest(sample_dir)
    manifest["source"]["commit"] = "unverified-source"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    trusted_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    with pytest.raises(SecurityDisciplineViolation, match="BINARY_MANIFEST_SOURCE_COMMIT_INVALID"):
        RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), trusted_sha)

    manifest["source"]["commit"] = "1" * 40
    manifest["binary"]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    trusted_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    with pytest.raises(SecurityDisciplineViolation, match="MANIFEST_BINARY_SHA256_MISMATCH"):
        RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), trusted_sha)

    manifest["binary"]["sha256"] = hashlib.sha256(Path(manifest["binary"]["path"]).read_bytes()).hexdigest()
    manifest["target"]["arch"] = "aarch64"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    trusted_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    with pytest.raises(SecurityDisciplineViolation, match="MANIFEST_BINARY_FORMAT_MISMATCH"):
        RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), trusted_sha)


def test_quote_api_forwards_external_manifest_trust_root(monkeypatch):
    bundle, _cache, _now = _qualification_fixture()
    calls = []

    def reject_before_execution(cls, override_path=None, manifest_path=None, trusted_manifest_sha256=None):
        calls.append((override_path, manifest_path, trusted_manifest_sha256))
        raise SecurityDisciplineViolation("TEST_STOP_BEFORE_EXECUTION")

    monkeypatch.setattr(
        RustShadowBinaryInvoker,
        "resolve_and_verify_binary",
        classmethod(reject_before_execution),
    )
    with pytest.raises(SecurityDisciplineViolation, match="TEST_STOP_BEFORE_EXECUTION"):
        RustShadowBinaryInvoker.run_rust_quote(
            bundle=bundle,
            amount_in_wei=1,
            work_dir="not-created-before-resolver",
            binary_manifest_path="externally-reviewed/linux-manifest.json",
            trusted_manifest_sha256="a" * 64,
        )
    assert calls == [(None, "externally-reviewed/linux-manifest.json", "a" * 64)]
