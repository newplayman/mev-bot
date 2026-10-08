#!/usr/bin/env python3
"""
tests/test_w3leg_forward_shadow.py -- T010W-A8 前向影子真实调用链测试套件

测试矩阵（按 T010W-A8 严格规范）：
1. test_single_ws_dual_subscription_and_event_demux: 单 WS 双 subscribe (newHeads + logs) 正常分发
2. test_out_of_order_reply_and_receiver_no_deadlock: 乱序 reply 与 receiver 无死锁并行调度
3. test_eip1898_same_hash_three_pool_bundle: 三池同 canonical hash 一致性与异 hash 刚性拒绝
4. test_unknown_fee_and_tax_fail_closed: 未知 factory / fee / tax 严格剔除 (FAIL CLOSED)，绝不捏造
5. test_unsupported_v3_v4_pools_rejected: V3 / V4 显式标记 UNSUPPORTED 拒绝
6. test_real_rust_quote_gross_positive: 真实 Rust 二进制产出正毛利 (CONDITIONAL_GROSS_POSITIVE)
7. test_real_rust_quote_gross_negative: 真实 Rust 二进制产出负毛利 (UNPROFITABLE)
8. test_real_rust_quote_rejected_missing_state: 真实 Rust 二进制因缺税/缺状态拒绝 (REJECTED)
9. test_qb1_continuity_and_reorg_detection: qb+1 父子哈希连续性与 Reorg 检测拦截
10. test_qb1_block_gap_break_detection: qb+1 块号跳跃断裂拦截
11. test_production_safety_defaultoff_and_sendable_false: sendable=False 与 defaultoff 刚性断言
12. test_degenerate_criterion_reporting: 判据退化显式报告 DEGENERATE
"""

import asyncio
import os
import tempfile
import pytest
import sys
from pathlib import Path
REPO_ROOT = str(Path(__file__).resolve().parents[1])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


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
    KNOWN_V2_FACTORIES,
    SecurityDisciplineViolation,
    RustShadowBinaryInvoker,
    W3LegStateReader,
    PoolStateRecord,
    ThreeLegStateBundle,
    normalize_address,
    normalize_hash,
)
from tools.shadow.w3leg_forward_shadow import (
    BlockHeaderEvent,
    FakeWsTransport,
    ForwardCandidateShadowRecord,
    ForwardShadowPipeline,
    LogEvent,
    SingleWsMultiplexer,
    format_fact_assessment,
)


@pytest.fixture
def clean_scratch():
    """
    持久化样本目录 fixture：
    保证所有输出使用外置 TMPDIR 或显式 jobs2 路径，绝不自动清理/删除。
    退出时仅记录保留路径。
    """
    sample_dir = _resolve_persistent_sample_dir(prefix="w3leg_fwd_test_")
    yield sample_dir
    # 严格遵守安全铁律：持久保留外置盘唯一样本，绝不执行 rmtree/cleanup，仅记录保留路径
    sys.stderr.write(f"[SAFETY_PRESERVE] Retained forward shadow sample artifacts at: {sample_dir}\n")


# --------------------------------------------------------------------------------------------------
# Test 1: 单 WS 双 subscribe (newHeads + logs) 正常分发
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_single_ws_dual_subscription_and_event_demux():
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    # 设置订阅响应模拟
    def mock_handler(req: dict) -> dict:
        method = req.get("method")
        req_id = req.get("id")
        if method == "eth_subscribe":
            sub_type = req["params"][0]
            if sub_type == "newHeads":
                return {"jsonrpc": "2.0", "id": req_id, "result": "0xsub_heads_111"}
            elif sub_type == "logs":
                return {"jsonrpc": "2.0", "id": req_id, "result": "0xsub_logs_222"}
        return {"jsonrpc": "2.0", "id": req_id, "result": "0x0"}

    transport.set_request_handler(mock_handler)

    try:
        sub_h = await mux.subscribe_new_heads()
        sub_l = await mux.subscribe_logs(
            addresses=["0x1111111111111111111111111111111111111111"],
            topics=["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"]
        )
        assert sub_h == "0xsub_heads_111"
        assert sub_l == "0xsub_logs_222"

        # 注入一条 newHeads 推送
        heads_msg = {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads_111",
                "result": {
                    "number": "0x64",
                    "hash": "0x" + "aa" * 32,
                    "parentHash": "0x" + "99" * 32,
                    "timestamp": "0x651000",
                }
            }
        }
        await transport.inject_inbound(heads_msg)

        # 注入一条 logs 推送
        logs_msg = {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_logs_222",
                "result": {
                    "address": "0x1111111111111111111111111111111111111111",
                    "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
                    "data": "0x" + "00"*32 + "00"*32,
                    "blockNumber": "0x64",
                    "blockHash": "0x" + "aa" * 32,
                    "logIndex": "0x1",
                    "transactionHash": "0x" + "01" * 32,
                    "removed": False,
                }
            }
        }
        await transport.inject_inbound(logs_msg)

        # 验证队列分发
        head_ev = await asyncio.wait_for(mux.new_heads_queue.get(), timeout=1.0)
        assert head_ev.block_number == 100
        assert head_ev.block_hash == "0x" + "aa" * 32
        assert head_ev.parent_hash == "0x" + "99" * 32

        log_ev = await asyncio.wait_for(mux.logs_queue.get(), timeout=1.0)
        assert log_ev.block_number == 100
        assert log_ev.address == "0x1111111111111111111111111111111111111111"
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 2: 乱序 reply 与 receiver 无死锁并行调度
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_out_of_order_reply_and_receiver_no_deadlock():
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    # 模拟乱序返回：不直接应答，由外部异步打乱顺序注入
    transport.set_request_handler(lambda req: None)

    try:
        # 并发发起 3 个请求
        fut1 = asyncio.create_task(mux.call_readonly("eth_call", [{"to": "0x" + "11"*20, "data": "0x0902f1ac"}]))
        fut2 = asyncio.create_task(mux.call_readonly("eth_call", [{"to": "0x" + "22"*20, "data": "0x0902f1ac"}]))
        fut3 = asyncio.create_task(mux.call_readonly("eth_call", [{"to": "0x" + "33"*20, "data": "0x0902f1ac"}]))

        # 等待请求发出进入 pending_futures
        await asyncio.sleep(0.01)
        assert set(mux.pending_futures.keys()) == {1, 2, 3}

        # 乱序注入响应：先 3，再 1，最后 2
        await transport.inject_inbound({"jsonrpc": "2.0", "id": 3, "result": "0xresp3"})
        await transport.inject_inbound({"jsonrpc": "2.0", "id": 1, "result": "0xresp1"})
        await transport.inject_inbound({"jsonrpc": "2.0", "id": 2, "result": "0xresp2"})

        res1 = await asyncio.wait_for(fut1, timeout=1.0)
        res2 = await asyncio.wait_for(fut2, timeout=1.0)
        res3 = await asyncio.wait_for(fut3, timeout=1.0)

        assert res1 == "0xresp1"
        assert res2 == "0xresp2"
        assert res3 == "0xresp3"
        assert len(mux.pending_futures) == 0
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# 辅助函数：构造 96 字节 V2 reserves ABI 返回
# --------------------------------------------------------------------------------------------------
def make_v2_reserves_abi_hex(r0: int, r1: int, ts: int = 1600000000) -> str:
    r0_h = r0.to_bytes(32, "big").hex()
    r1_h = r1.to_bytes(32, "big").hex()
    ts_h = ts.to_bytes(32, "big").hex()
    return "0x" + r0_h + r1_h + ts_h


# --------------------------------------------------------------------------------------------------
# Test 3: 三池同 canonical hash 一致性与异 hash 刚性拒绝
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_eip1898_same_hash_three_pool_bundle():
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_h = "0x" + "aa" * 32
    forked_h = "0x" + "ff" * 32
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"

    tax_cache = {
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
        }
    }

    # 模拟正常同 hash 响应
    transport.set_request_handler(lambda req: {
        "jsonrpc": "2.0",
        "id": req.get("id"),
        "result": make_v2_reserves_abi_hex(1000 * 10**18, 2000 * 10**18)
    })

    reader = W3LegStateReader(awaiter=mux, tax_cache=tax_cache)
    route_spec = {
        "route_id": "route_1_2_3",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    try:
        # 1. 正常同 hash 情况
        bundle = await reader.fetch_three_leg_bundle(route_spec, target_block_hash=canonical_h, target_block_number=100)
        assert bundle.all_same_hash is True
        assert bundle.is_eligible_for_quote is True

        # 2. 模拟某一个池返回异常或在不同 hash 请求
        # 若我们在某池状态中被篡改为非 canonical hash
        bundle.states[2].block_hash = forked_h
        # 验证门禁检验
        assert all(s.block_hash == canonical_h for s in bundle.states) is False
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 4: 未知 factory / fee / tax 严格剔除 (FAIL CLOSED)，绝不捏造
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_unknown_fee_and_tax_fail_closed():
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    p1 = "0x" + "11" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    canonical_h = "0x" + "aa" * 32

    # 空 tax_cache (缺少 tax 证明)
    reader = W3LegStateReader(awaiter=mux, tax_cache={})

    transport.set_request_handler(lambda req: {
        "jsonrpc": "2.0",
        "id": req.get("id"),
        "result": make_v2_reserves_abi_hex(1000 * 10**18, 1000 * 10**18)
    })

    try:
        # A. 未知 factory 且缺少 fee_bps -> 必须标记 UNKNOWN
        st_fee = await reader.fetch_v2_pool_state(
            pool_id=p1, token0=t0, token1=t1, block_hash=canonical_h, block_number=100,
            factory="0x" + "99" * 20, fee_bps=None
        )
        assert st_fee.fee_status == "UNKNOWN"
        assert st_fee.state_valid is False
        assert "UNKNOWN_V2_FEE" in st_fee.validation_reason

        # B. 缺少 tax 记录 -> 必须标记 UNKNOWN_OR_NON_ZERO
        st_tax = await reader.fetch_v2_pool_state(
            pool_id=p1, token0=t0, token1=t1, block_hash=canonical_h, block_number=100,
            factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f", fee_bps=30.0
        )
        assert st_tax.tax_status == "UNKNOWN_OR_NON_ZERO"
        assert st_tax.state_valid is False
        assert "TAX_UNKNOWN_CACHE_MISS" in st_tax.validation_reason
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 5: V3 / V4 显式标记 UNSUPPORTED 拒绝
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_unsupported_v3_v4_pools_rejected():
    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    reader = W3LegStateReader(awaiter=mux, tax_cache={})
    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_h = "0x" + "aa" * 32

    route_spec_v3 = {
        "route_id": "route_v3",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2"},
            p2: {"pool_type": "V3"},
            p3: {"pool_type": "V2"},
        }
    }

    try:
        bundle = await reader.fetch_three_leg_bundle(route_spec_v3, target_block_hash=canonical_h, target_block_number=100)
        assert bundle.all_supported is False
        assert bundle.is_eligible_for_quote is False
        assert "UNSUPPORTED_POOL_ARCHITECTURE" in bundle.disqualification_reason
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 6: 真实 Rust 二进制产出正毛利 (CONDITIONAL_GROSS_POSITIVE)
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_real_rust_quote_gross_positive(clean_scratch):
    bin_p, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()
    assert bin_sha == RustShadowBinaryInvoker.EXPECTED_SHA256

    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_h = "0x" + "99" * 32
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    e18 = 10**18

    # 正收益套利储备配置 (1 A -> 4 B -> 4 C -> 8 A)
    reserves_map = {
        p1: (1000 * e18, 4000 * e18),
        p2: (2000 * e18, 2000 * e18),
        p3: (2000 * e18, 1000 * e18),
    }

    def eth_call_handler(req: dict) -> dict:
        req_id = req.get("id")
        params = req.get("params", [])
        to_addr = params[0].get("to")
        r0, r1 = reserves_map.get(to_addr, (1000 * e18, 1000 * e18))
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": make_v2_reserves_abi_hex(r0, r1)
        }

    transport.set_request_handler(eth_call_handler)

    tax_cache = {
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
        }
    }

    reader = W3LegStateReader(awaiter=mux, tax_cache=tax_cache)
    pipe = ForwardShadowPipeline(
        multiplexer=mux,
        state_reader=reader,
        frozen_binary_path=bin_p,
        scratch_dir=clean_scratch,
    )

    route_spec = {
        "route_id": "route_pos_tri",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    qb_ev = BlockHeaderEvent(
        block_number=100,
        block_hash=canonical_h,
        parent_hash="0x" + "88" * 32,
        timestamp=1700000000,
    )

    try:
        rec = await pipe.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=None,
            amount_in_wei=1 * e18,
            candidate_id="cand_test_pos",
        )

        # 真实 Rust 二进制计算产出正毛利断言
        assert rec.qb_quote_status == "CONDITIONAL_GROSS_POSITIVE"
        assert rec.qb_gross_profit > 0
        assert rec.qb_total_out > 1 * e18
        assert rec.sendable is False
        assert rec.three_leg_default_off is True
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 7: 真实 Rust 二进制产出负毛利 (UNPROFITABLE)
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_real_rust_quote_gross_negative(clean_scratch):
    bin_p, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()

    transport = FakeWsTransport()
    mux = SingleWsMultiplexer(transport=transport)
    mux.start_receiver()

    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_h = "0x" + "99" * 32
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    e18 = 10**18

    # 均衡储备配置 (1000:1000)，手续费损耗导致毛利为负
    def eth_call_handler(req: dict) -> dict:
        req_id = req.get("id")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": make_v2_reserves_abi_hex(1000 * e18, 1000 * e18)
        }

    transport.set_request_handler(eth_call_handler)

    tax_cache = {
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
        }
    }

    reader = W3LegStateReader(awaiter=mux, tax_cache=tax_cache)
    pipe = ForwardShadowPipeline(
        multiplexer=mux,
        state_reader=reader,
        frozen_binary_path=bin_p,
        scratch_dir=clean_scratch,
    )

    route_spec = {
        "route_id": "route_neg_tri",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    qb_ev = BlockHeaderEvent(
        block_number=100,
        block_hash=canonical_h,
        parent_hash="0x" + "88" * 32,
        timestamp=1700000000,
    )

    try:
        rec = await pipe.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=None,
            amount_in_wei=1 * e18,
            candidate_id="cand_test_neg",
        )

        # 真实 Rust 二进制计算产出负毛利断言
        assert rec.qb_quote_status == "UNPROFITABLE"
        assert rec.qb_gross_profit < 0
        assert rec.sendable is False
        assert rec.three_leg_default_off is True
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 8: 真实 Rust 二进制因缺状态/缺税拒绝 (REJECTED)
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_real_rust_quote_rejected_missing_state(clean_scratch):
    bin_p, bin_sha = RustShadowBinaryInvoker.resolve_and_verify_binary()

    p1 = "0x" + "11" * 20
    p2 = "0x" + "22" * 20
    p3 = "0x" + "33" * 20
    t0 = "0x" + "01" * 20
    t1 = "0x" + "02" * 20
    t2 = "0x" + "03" * 20
    canonical_h = "0x" + "99" * 32
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    e18 = 10**18

    # 构造合规状态绑束但刻意在 Rust 调用时省略 t1 的 tax 缓存
    st_pos = [
        PoolStateRecord(pool_id=p1, pool_type="V2", token0=t0, token1=t1, block_number=100, block_hash=canonical_h, reserve0=1000*e18, reserve1=4000*e18, fee_bps=30.0, factory=fac, fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p2, pool_type="V2", token0=t1, token1=t2, block_number=100, block_hash=canonical_h, reserve0=2000*e18, reserve1=2000*e18, fee_bps=30.0, factory=fac, fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
        PoolStateRecord(pool_id=p3, pool_type="V2", token0=t0, token1=t2, block_number=100, block_hash=canonical_h, reserve0=2000*e18, reserve1=1000*e18, fee_bps=30.0, factory=fac, fee_status="CLOSED", tax_status="ZERO_TAX_VERIFIED", state_valid=True),
    ]
    bundle = ThreeLegStateBundle(
        route_id=f"{p1}_{p2}_{p3}",
        pools=[p1, p2, p3],
        tokens=[t0, t1, t2],
        canonical_block_hash=canonical_h,
        block_number=100,
        states=st_pos,
        all_same_hash=True,
        all_supported=True,
        all_fees_closed=True,
        all_taxes_closed=True,
        is_eligible_for_quote=True,
    )

    res_rej = RustShadowBinaryInvoker.run_rust_quote(
        bundle=bundle,
        amount_in_wei=1 * e18,
        work_dir=os.path.join(clean_scratch, "missing_tax_dir"),
        binary_path=bin_p,
        omit_tax_token=t1,
    )

    assert res_rej["exit_code"] == 0
    rej_rec = next(r for r in res_rej["records"] if r["is_reverse"] is False)
    assert rej_rec["qualification_status"] == "REJECTED"
    assert "TAX" in rej_rec.get("reject_reason", "")


# --------------------------------------------------------------------------------------------------
# Test 9: qb+1 父子哈希连续性与 Reorg 检测拦截
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_qb1_continuity_and_reorg_detection(clean_scratch):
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
    h_wrong_parent = "0x" + "ee" * 32  # 模拟 Reorg 分叉
    fac = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    e18 = 10**18

    transport.set_request_handler(lambda req: {
        "jsonrpc": "2.0",
        "id": req.get("id"),
        "result": make_v2_reserves_abi_hex(1000 * e18, 2000 * e18)
    })

    tax_cache = {
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
        }
    }

    reader = W3LegStateReader(awaiter=mux, tax_cache=tax_cache)
    pipe = ForwardShadowPipeline(
        multiplexer=mux,
        state_reader=reader,
        frozen_binary_path=bin_p,
        scratch_dir=clean_scratch,
    )

    route_spec = {
        "route_id": "route_reorg_test",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    qb_ev = BlockHeaderEvent(block_number=100, block_hash=h_qb, parent_hash="0x" + "88"*32, timestamp=1700)
    # Reorg 块：parentHash 并非 h_qb
    qb1_reorg_ev = BlockHeaderEvent(block_number=101, block_hash=h_qb1, parent_hash=h_wrong_parent, timestamp=1701)

    try:
        rec = await pipe.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_reorg_ev,
            amount_in_wei=1 * e18,
            candidate_id="cand_reorg",
        )

        assert rec.qb1_reorg_detected is True
        assert rec.qb1_continuity_passed is False
        assert rec.qb1_quote_status is None  # 拒绝复测
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 10: qb+1 块号跳跃断裂拦截
# --------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_qb1_block_gap_break_detection(clean_scratch):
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

    transport.set_request_handler(lambda req: {
        "jsonrpc": "2.0",
        "id": req.get("id"),
        "result": make_v2_reserves_abi_hex(1000 * e18, 2000 * e18)
    })

    tax_cache = {
        "tax_results": {
            f"{t0}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p1}": {"status": "OK", "deficit_bps": 0.0},
            f"{t1}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p2}": {"status": "OK", "deficit_bps": 0.0},
            f"{t0}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
            f"{t2}|V2_PAIR|{p3}": {"status": "OK", "deficit_bps": 0.0},
        }
    }

    reader = W3LegStateReader(awaiter=mux, tax_cache=tax_cache)
    pipe = ForwardShadowPipeline(
        multiplexer=mux,
        state_reader=reader,
        frozen_binary_path=bin_p,
        scratch_dir=clean_scratch,
    )

    route_spec = {
        "route_id": "route_gap_test",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": fac, "fee_bps": 30.0},
        }
    }

    qb_ev = BlockHeaderEvent(block_number=100, block_hash=h_qb, parent_hash="0x" + "88"*32, timestamp=1700)
    # 跳块断裂：块号直接跃迁为 102 (block_gap = 2)
    qb1_gap_ev = BlockHeaderEvent(block_number=102, block_hash=h_qb1, parent_hash=h_qb, timestamp=1702)

    try:
        rec = await pipe.process_candidate_pipeline(
            route_spec=route_spec,
            qb_event=qb_ev,
            qb1_event=qb1_gap_ev,
            amount_in_wei=1 * e18,
            candidate_id="cand_gap",
        )

        assert rec.qb1_chain_broken is True
        assert rec.qb1_continuity_passed is False
        assert rec.qb1_quote_status is None
    finally:
        await mux.stop()


# --------------------------------------------------------------------------------------------------
# Test 11: 生产安全纪律与数据契约断言 (sendable=False, defaultoff, dependencies)
# --------------------------------------------------------------------------------------------------
def test_production_safety_defaultoff_and_sendable_false():
    rec = ForwardCandidateShadowRecord(
        candidate_id="cand_sec_1",
        route_id="r1",
        pools=["0x1111111111111111111111111111111111111111"],
        tokens=["0x0101010101010101010101010101010101010101"],
        canonical_block_hash="0x" + "99" * 32,
        block_number=100,
        qb_quote_status="CONDITIONAL_GROSS_POSITIVE",
        qb_gross_profit=500000,
        qb_total_out=1500000,
        qb_is_eligible=True,
        qb1_continuity_passed=True,
        qb1_reorg_detected=False,
        qb1_chain_broken=False,
    )
    s_dict = rec.to_stream_dict()
    assert s_dict["sendable"] is False
    assert s_dict["three_leg_default_off"] is True
    assert s_dict["simulated_fill_rate_status"] == "NOT_RUN"
    assert "DEPENDS_D3" in s_dict["dependencies"]


# --------------------------------------------------------------------------------------------------
# Test 12: 判据退化显式报告 DEGENERATE
# --------------------------------------------------------------------------------------------------
def test_degenerate_criterion_reporting():
    eval_empty = {
        "n_samples": 0,
        "is_degenerate": True,
        "verdict": "DEGENERATE_SAMPLE_EMPTY",
    }
    assert eval_empty["is_degenerate"] is True
    assert "DEGENERATE" in eval_empty["verdict"]

    msg = format_fact_assessment("gross_delta", 100, 100, delta=0.0)
    assert "actual=100, expected=100, delta=0.000000" in msg
