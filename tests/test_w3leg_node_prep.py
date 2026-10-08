import asyncio
import json
import os
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.w3leg_node_adapter import (
    HostGuardrail,
    HeadLagGuardrail,
    PoolGetterBudget,
    PoolGetterDecoder,
    ThreePoolConsistencyGate,
    SecurityDisciplineViolation,
    validate_nitro_ws_endpoint,
    guard_shadow_rpc_method,
    NitroWSShadowCollector,
    FakeWsTransport,
    build_rust_batch_touched_record,
    ALLOWLIST_READONLY_RPC_METHODS,
)
from tools.shadow.w3leg_gate_verdict import evaluate_gate_records


def test_nitro_ws_endpoint_validation():
    # 1. 合法本地 Nitro 8548 WS
    assert validate_nitro_ws_endpoint("ws://127.0.0.1:8548") == "ws://127.0.0.1:8548"
    assert validate_nitro_ws_endpoint("ws://localhost:8548") == "ws://localhost:8548"
    assert validate_nitro_ws_endpoint("ws://127.0.0.1:8548/ws") == "ws://127.0.0.1:8548/ws"

    # 2. 拒绝官方/外部 host
    with pytest.raises(SecurityDisciplineViolation, match="HOST_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://arbitrum-one.alchemyapi.io:8548")

    with pytest.raises(SecurityDisciplineViolation, match="HOST_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://192.168.1.100:8548")

    # 3. 拒绝非 8548 端口
    with pytest.raises(SecurityDisciplineViolation, match="PORT_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://127.0.0.1:8545")

    with pytest.raises(SecurityDisciplineViolation, match="PORT_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://127.0.0.1:8080")

    # 4. 拒绝 userinfo
    with pytest.raises(SecurityDisciplineViolation, match="USERINFO_FORBIDDEN"):
        validate_nitro_ws_endpoint("ws://user:pass@127.0.0.1:8548")

    # 5. 拒绝代理环境变量
    os.environ["HTTP_PROXY"] = "http://127.0.0.1:7890"
    try:
        with pytest.raises(SecurityDisciplineViolation, match="PROXY_ENVIRONMENT_FORBIDDEN"):
            validate_nitro_ws_endpoint("ws://127.0.0.1:8548")
    finally:
        os.environ.pop("HTTP_PROXY", None)


def test_shadow_rpc_method_allowlist():
    # 允许的方法
    allowed = [
        ("eth_subscribe", ["logs"]),
        ("eth_subscribe", ["newHeads"]),
        ("eth_unsubscribe", ["0x1"]),
        ("eth_getLogs", [{}]),
        ("eth_getBlockByHash", ["0x123", False]),
        ("eth_blockNumber", []),
        ("eth_call", [{"to": "0x123", "data": "0x3850c7bd"}, "latest"]),
    ]
    for method, params in allowed:
        guard_shadow_rpc_method(method, params)

    # 拒绝写方法或非只读方法
    forbidden = [
        ("eth_sendTransaction", [{}]),
        ("eth_sign", []),
        ("personal_sign", []),
        ("eth_estimateGas", [{}]),
        ("net_version", []),
    ]
    for method, params in forbidden:
        with pytest.raises(SecurityDisciplineViolation, match="METHOD_NOT_ALLOWED"):
            guard_shadow_rpc_method(method, params)

    # 拒绝非法订阅主题 (仅 logs/newHeads 允许)
    with pytest.raises(SecurityDisciplineViolation, match="SUBSCRIBE_TOPIC_NOT_ALLOWED"):
        guard_shadow_rpc_method("eth_subscribe", ["pendingTransactions"])


def test_pool_getter_decoder_v2_v3():
    # 1. V2 getReserves 解码
    # reserve0 = 1000 (0x3e8), reserve1 = 2000 (0x7d0), timestamp = 1700000000 (0x65540100)
    word0 = "00000000000000000000000000000000000000000000000000000000000003e8"
    word1 = "00000000000000000000000000000000000000000000000000000000000007d0"
    word2 = hex(1700000000)[2:].zfill(64)
    hex_reserves = "0x" + word0 + word1 + word2
    r0, r1, ts = PoolGetterDecoder.decode_v2_reserves(hex_reserves)
    assert r0 == 1000
    assert r1 == 2000
    assert ts == 1700000000

    # 畸形长度报错
    with pytest.raises(ValueError, match="HEX_TOO_SHORT"):
        PoolGetterDecoder.decode_v2_reserves("0x1234")

    # 2. V3 slot0 解码 (正 tick)
    # sqrtPriceX96 = 79228162514264337593543950336, tick = 5000 (0x1388)
    w_sqrt = hex(79228162514264337593543950336)[2:].zfill(64)
    w_tick = hex(5000)[2:].zfill(64)
    res_slot0 = PoolGetterDecoder.decode_v3_slot0("0x" + w_sqrt + w_tick)
    assert res_slot0["sqrt_price_x96"] == 79228162514264337593543950336
    assert res_slot0["tick"] == 5000

    # 3. V3 slot0 解码 (负 tick 补码还原)
    # tick = -200 -> uint256 补码 = 2^256 - 200
    neg_tick_val = (1 << 256) - 200
    w_neg_tick = hex(neg_tick_val)[2:].zfill(64)
    res_neg = PoolGetterDecoder.decode_v3_slot0("0x" + w_sqrt + w_neg_tick)
    assert res_neg["tick"] == -200

    # 4. V3 liquidity 与 fee
    w_liq = "0000000000000000000000000000000000000000000000000000000000002710"  # 10000
    assert PoolGetterDecoder.decode_v3_liquidity("0x" + w_liq) == 10000

    w_fee = "00000000000000000000000000000000000000000000000000000000000001f4"  # 500 (0.05%)
    assert PoolGetterDecoder.decode_v3_fee("0x" + w_fee) == 500


def test_nitro_ws_single_connection_multiplex_and_closeout(capsys):
    # 模拟一个 Fake WS 流：
    # 1. 响应 req 1 (newHeads 订阅) -> "0xsub_heads"
    # 2. 响应 req 2 (logs 订阅) -> "0xsub_logs"
    # 3. 推送 block 1000 newHeads
    # 4. 推送 pool log
    # 5. 响应 req 3 (eth_call slot0)
    messages = [
        {"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads"},
        {"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs"},
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads",
                "result": {
                    "number": "0x3e8",  # 1000
                    "hash": "0x1000hash",
                    "parentHash": "0x999hash",
                    "timestamp": hex(1700000000),
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_logs",
                "result": {
                    "address": "0xpool_a",
                    "topics": ["0xswap_topic"],
                    "data": "0x00",
                    "blockNumber": "0x3e8",
                },
            },
        },
    ]

    transport = FakeWsTransport(scripted_messages=messages)
    guard = HostGuardrail(mock_disk_used_pct=35.0, mock_nice_level=19)
    lag_guard = HeadLagGuardrail(mock_now_s=1700000005.0)  # lag 5s < 60s
    collector = NitroWSShadowCollector(
        guardrail=guard,
        lag_guard=lag_guard,
        is_mock_fixture=True,
        stream_to_stdout=True,
        transport=transport,
    )

    summary = asyncio.run(collector.run_collector_loop(max_duration_s=2.0, max_blocks=5))

    # 验证各项计数与凭据
    assert summary.reason == "TRANSPORT_EOF_REACHED"
    assert summary.exit_code == 0
    assert summary.total_frames_received == 4
    assert summary.newheads_received == 1
    assert summary.logs_received == 1
    assert summary.blocks_processed == 1
    assert summary.head_lag_violations == 0
    assert summary.is_mock_fixture is True
    assert len(summary.data_sha256) == 64

    # 验证 stdout 捕获到的 JSONL 流
    captured = capsys.readouterr()
    lines = [line.strip() for line in captured.out.strip().splitlines() if line.strip()]
    assert len(lines) == 3  # 1 newHead + 1 log + 1 CLOSEOUT_EOF
    rec_head = json.loads(lines[0])
    assert rec_head["type"] == "CANONICAL_HEAD"
    assert rec_head["block_number"] == 1000
    assert rec_head["block_hash"] == "0x1000hash"

    rec_log = json.loads(lines[1])
    assert rec_log["type"] == "FILTERED_LOG"
    assert rec_log["address"] == "0xpool_a"

    rec_eof = json.loads(lines[2])
    assert rec_eof["type"] == "CLOSEOUT_EOF"
    assert rec_eof["summary"]["reason"] == "TRANSPORT_EOF_REACHED"
    assert rec_eof["summary"]["evidence"]["source_attribute"] == "FIXTURE"


def test_guardrails_active_branches():
    # 1. 测试根盘超 85% 启动立即拦截并退出 85
    g_disk = HostGuardrail(mock_disk_used_pct=88.0, mock_nice_level=19)
    c_disk = NitroWSShadowCollector(guardrail=g_disk, is_mock_fixture=True)
    summary_disk = asyncio.run(c_disk.run_collector_loop(max_duration_s=1.0))
    assert summary_disk.exit_code == 85
    assert "DISK_CAPACITY_EXCEEDED" in summary_disk.reason

    # 2. 测试 P4 窗口激活时立即拦截
    g_p4 = HostGuardrail(mock_disk_used_pct=40.0, mock_nice_level=19, p4_window_active=True)
    c_p4 = NitroWSShadowCollector(guardrail=g_p4, is_mock_fixture=True)
    summary_p4 = asyncio.run(c_p4.run_collector_loop(max_duration_s=1.0))
    assert summary_p4.exit_code == 85
    assert "P4_WINDOW_ACTIVE" in summary_p4.reason


def test_rust_batch_touched_record_contract():
    rec = build_rust_batch_touched_record(
        block_number=1005,
        block_hash="0xhash1005",
        touched_pools=["0xpool1", "0xpool2", "0xpool3"],
        amount_in="2000000000000000000",
        batch_idx=1,
    )
    assert rec["id"] == "0xhash1005_1"
    assert rec["block"] == 1005
    assert rec["block_hash"] == "0xhash1005"
    assert rec["touched"] == ["0xpool1", "0xpool2", "0xpool3"]
    assert rec["amount_in"] == "2000000000000000000"


def test_anti_whitewashing_fixture_source_attribution():
    # 验证无论样本量多大，FIXTURE 数据源都绝不能伪称真实网络
    summary = FakeWsTransport()
    collector = NitroWSShadowCollector(is_mock_fixture=True, transport=summary)
    res = asyncio.run(collector.run_collector_loop(max_duration_s=0.5))
    summary_dict = res.to_dict()
    assert summary_dict["evidence"]["source_attribute"] == "FIXTURE"
