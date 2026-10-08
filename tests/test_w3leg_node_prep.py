import asyncio
import json
import os
import subprocess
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
    APPROVED_POOL_WHITELIST_SHA256,
    load_formal_pool_whitelist,
    main as node_adapter_main,
)
from tools.shadow.w3leg_gate_verdict import evaluate_gate_records


def test_nitro_ws_endpoint_validation():
    # 1. 合法本地 Nitro 8548 WS
    assert validate_nitro_ws_endpoint("ws://127.0.0.1:8548") == "ws://127.0.0.1:8548"
    assert validate_nitro_ws_endpoint("ws://localhost:8548") == "ws://localhost:8548"
    with pytest.raises(SecurityDisciplineViolation, match="ENDPOINT_PATH_QUERY_FRAGMENT_FORBIDDEN"):
        validate_nitro_ws_endpoint("ws://127.0.0.1:8548/ws")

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
    assert summary.disconnect_count == 1
    assert summary.is_mock_fixture is True
    assert len(summary.data_sha256) == 64

    # 验证 stdout 捕获到的 JSONL 流
    captured = capsys.readouterr()
    lines = [json.loads(line.strip()) for line in captured.out.strip().splitlines() if line.strip()]
    types = [r["type"] for r in lines]
    assert "READY" in types
    assert "CANONICAL_HEAD" in types
    assert "FILTERED_LOG" in types
    assert "CLOSEOUT_EOF" in types

    rec_head = next(r for r in lines if r["type"] == "CANONICAL_HEAD")
    assert rec_head["block_number"] == 1000
    assert rec_head["block_hash"] == "0x1000hash"

    rec_log = next(r for r in lines if r["type"] == "FILTERED_LOG")
    assert rec_log["address"] == "0xpool_a"

    rec_eof = next(r for r in lines if r["type"] == "CLOSEOUT_EOF")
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


def test_nitro_ws_single_connection_out_of_order_sub_ids(capsys):
    # 1. 测试单连接双订阅响应乱序返回：id 2 (logs) 先于 id 1 (newHeads) 返回
    messages = [
        {"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs_reordered"},
        {"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads_reordered"},
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads_reordered",
                "result": {
                    "number": "0x400",  # 1024
                    "hash": "0xhash1024",
                    "parentHash": "0xhash1023",
                    "timestamp": hex(1700000100),
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_logs_reordered",
                "result": {
                    "address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640",
                    "topics": ["0x1111"],
                    "data": "0x00",
                    "blockNumber": "0x400",
                    "blockHash": "0xhash1024",
                    "transactionHash": "0xtx1024",
                    "logIndex": "0x3",
                    "removed": False,
                },
            },
        },
    ]
    transport = FakeWsTransport(scripted_messages=messages)
    guard = HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19)
    lag_guard = HeadLagGuardrail(mock_now_s=1700000105.0)
    collector = NitroWSShadowCollector(
        guardrail=guard,
        lag_guard=lag_guard,
        is_mock_fixture=True,
        stream_to_stdout=True,
        transport=transport,
    )
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=2.0))
    assert summary.exit_code == 0
    assert summary.newheads_received == 1
    assert summary.logs_received == 1

    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.strip().splitlines() if line.strip()]
    types = [r["type"] for r in lines]
    assert "READY" in types
    assert "CANONICAL_HEAD" in types
    assert "FILTERED_LOG" in types
    assert "CLOSEOUT_EOF" in types

    rec_head = next(r for r in lines if r["type"] == "CANONICAL_HEAD")
    assert rec_head["block_number"] == 1024

    rec_log = next(r for r in lines if r["type"] == "FILTERED_LOG")
    assert rec_log["log_index"] == 3
    assert rec_log["tx_hash"] == "0xtx1024"
    assert rec_log["block_hash"] == "0xhash1024"
    assert rec_log["removed"] is False
    assert "wall_ns" in rec_log and "mono_ns" in rec_log


def test_logs_subscription_address_whitelist_enforced():
    guard = HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19)
    # 1. 尝试传入空白名单地址列表，必须刚性拦截
    collector = NitroWSShadowCollector(guardrail=guard, is_mock_fixture=True, transport=FakeWsTransport())
    with pytest.raises(SecurityDisciplineViolation, match="SUBSCRIBE_LOGS_REQUIRES_WHITELIST_ADDRESSES"):
        asyncio.run(collector.subscribe_logs(FakeWsTransport(), addresses=[]))

    # 2. 尝试传入畸形地址
    with pytest.raises(SecurityDisciplineViolation, match="INVALID_WHITELIST_ADDRESS"):
        NitroWSShadowCollector(
            guardrail=guard,
            is_mock_fixture=True,
            transport=FakeWsTransport(),
            pool_address_whitelist=["0xinvalid"],
        )


def test_fake_mode_rejects_missing_transport():
    # 离线 fixture 模式必须显式注入 transport，无注入立即拒绝，严禁隐式真实 socket
    guard = HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19)
    collector = NitroWSShadowCollector(guardrail=guard, is_mock_fixture=True, transport=None)
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=1.0))
    assert summary.exit_code == 86
    assert "FIXTURE_MODE_REQUIRES_EXPLICIT_TRANSPORT" in summary.reason


def test_guardrail_nice_level_check_all_fails():
    # nice 优先级不足 19 时，check_all 刚性失败并拦截
    g_low_nice = HostGuardrail(mock_disk_used_pct=40.0, mock_nice_level=0)
    passed, reason = g_low_nice.check_all()
    assert passed is False
    assert "NICE_LEVEL_INSUFFICIENT" in reason

    collector = NitroWSShadowCollector(guardrail=g_low_nice, is_mock_fixture=True, transport=FakeWsTransport())
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=1.0))
    assert summary.exit_code == 85
    assert "NICE_LEVEL_INSUFFICIENT" in summary.reason


def test_p4_window_appears_during_active_session():
    # 模拟在消息流运行中突发 P4 窗口：第 1 个块正常，随后 P4 标记被激活
    state = {"p4_active": False}
    messages = [
        {"jsonrpc": "2.0", "id": 1, "result": "0xsub_heads"},
        {"jsonrpc": "2.0", "id": 2, "result": "0xsub_logs"},
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads",
                "result": {
                    "number": "0x1",
                    "hash": "0x1",
                    "parentHash": "0x0",
                    "timestamp": hex(1700000000),
                },
            },
        },
        # 此时 P4 窗口生效，下一帧将触发中止
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads",
                "result": {
                    "number": "0x2",
                    "hash": "0x2",
                    "parentHash": "0x1",
                    "timestamp": hex(1700000012),
                },
            },
        },
    ]

    class P4TriggerFakeTransport(FakeWsTransport):
        async def recv(self) -> str:
            if self._msg_index >= 3:
                state["p4_active"] = True
            return await super().recv()

    transport = P4TriggerFakeTransport(scripted_messages=messages)
    guard = HostGuardrail(
        mock_disk_used_pct=30.0,
        mock_nice_level=19,
        mock_p4_checker=lambda: state["p4_active"],
    )
    collector = NitroWSShadowCollector(
        guardrail=guard,
        lag_guard=HeadLagGuardrail(mock_now_s=1700000005.0),
        is_mock_fixture=True,
        transport=transport,
    )
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=5.0))
    assert summary.exit_code == 86
    assert "P4_WINDOW_ACTIVE" in summary.reason


def test_head_lag_drops_single_block_but_continues():
    # 单块短 lag 超限丢弃：block 1000 延迟 65s (阈值 60s) 丢弃；block 1001 延迟 5s 正常接收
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
                    "hash": "0xhash_lagged",
                    "parentHash": "0x0",
                    "timestamp": hex(1700000000),  # lag = 1700000065 - 1700000000 = 65s (>60s)
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0xsub_heads",
                "result": {
                    "number": "0x3e9",  # 1001
                    "hash": "0xhash_normal",
                    "parentHash": "0xhash_lagged",
                    "timestamp": hex(1700000060),  # lag = 1700000065 - 1700000060 = 5s (<=60s)
                },
            },
        },
    ]
    transport = FakeWsTransport(scripted_messages=messages)
    guard = HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19)
    lag_guard = HeadLagGuardrail(mock_now_s=1700000065.0)
    collector = NitroWSShadowCollector(
        guardrail=guard,
        lag_guard=lag_guard,
        is_mock_fixture=True,
        transport=transport,
    )
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=2.0))
    assert summary.exit_code == 0
    assert summary.newheads_received == 2
    assert summary.head_lag_violations == 1
    # 只有正常块 1001 被摄入，超限块 1000 被丢弃
    assert summary.blocks_processed == 1


def test_head_lag_continuous_mismatch_terminates_session():
    # 连续失配 >= 30s 必须终止整窗并退场，不能仅警告
    lag_guard = HeadLagGuardrail(max_head_lag_s=60.0, continuous_mismatch_threshold_s=30.0)
    # 第 1 次失配: t = 1000, block_ts = 900 (lag 100s > 60s)
    ok1, lag1, term1, _ = lag_guard.check_head_lag(block_timestamp_s=900.0, current_time_s=1000.0)
    assert ok1 is False
    assert term1 is False  # 首次超限，持续时长 0s < 30s

    # 持续失配: t = 1031 (持续 31s >= 30s)
    ok2, lag2, term2, msg2 = lag_guard.check_head_lag(block_timestamp_s=900.0, current_time_s=1031.0)
    assert ok2 is False
    assert term2 is True  # 触发终止整窗！
    assert "continuous mismatch duration 31.00s" in msg2


def test_ws_endpoint_rejects_85480_and_bad_port():
    # 严格端口判定: 必须为 8548，不能为 85480
    with pytest.raises(SecurityDisciplineViolation, match="PORT_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://127.0.0.1:85480")

    with pytest.raises(SecurityDisciplineViolation, match="PORT_NOT_ALLOWED"):
        validate_nitro_ws_endpoint("ws://localhost:85480")


def test_stop_script_identity_and_pid_audit_preserved(tmp_path):
    # 测试 stop_node_shadow.sh 脚本的防 PID 复用保护与审计文件保留
    session_dir = tmp_path / "test_session"
    session_dir.mkdir(parents=True)
    pid_file = session_dir / "node_shadow.pid"
    identity_file = session_dir / "node_shadow.identity.json"

    # 当前同用户进程，但启动时间不同，脚本必须 fail closed。
    import os, subprocess
    my_pid = os.getpid()
    owner, started, command = _process_identity(my_pid)
    pid_file.write_text(str(my_pid))
    identity_data = {
        "session_id": "test_session_123",
        "pid": my_pid,
        "user": owner,
        "process_owner": owner,
        "process_started": "Thu Jan  1 00:00:00 1970",
        "process_command": command,
        "command_signature": "totally_different_service",
    }
    identity_file.write_text(json.dumps(identity_data))

    stop_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/stop_node_shadow.sh"
    # 执行 stop_node_shadow.sh，预期因为身份不匹配而拒绝终止并报错退出
    res = subprocess.run([str(stop_script), str(session_dir)], capture_output=True, text=True)
    assert res.returncode in (3, 4)
    assert "PID_IDENTITY_MISMATCH" in res.stdout or "PID_IDENTITY_MISMATCH" in res.stderr

    # 严格验证：绝不 rm/unlink PID 文件与 identity 文件
    assert pid_file.exists()
    assert identity_file.exists()


def test_start_script_no_node_disk_write_contract():
    # 验证 start_node_shadow.sh 遵循节点 0 文件写：纯通过 SSH stdin/内存传递代码
    start_script = (ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/start_node_shadow.sh").read_text()
    assert "python3 -u -c" in start_script
    assert "--pool-whitelist-stdin" in start_script
    assert "--max-duration-s 1800" in start_script
    assert "#--W3LEG-WHITELIST--" in start_script
    assert "eval" not in start_script  # 杜绝 eval
    assert "8548*" not in start_script  # 杜绝通配符 8548*


FORMAL_POOL_WHITELIST = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/pool_whitelist.json")


def test_formal_whitelist_hash_and_address_poolid_split():
    addresses, pool_ids, digest = load_formal_pool_whitelist(FORMAL_POOL_WHITELIST)
    assert digest == APPROVED_POOL_WHITELIST_SHA256
    assert len(addresses) > 0 and len(pool_ids) > 0
    assert all(len(a) == 42 for a in addresses)
    assert all(len(pid) == 66 for pid in pool_ids)


def test_formal_poolid_entries_never_enter_logs_subscription():
    addresses, pool_ids, digest = load_formal_pool_whitelist(FORMAL_POOL_WHITELIST)
    transport = FakeWsTransport()
    collector = NitroWSShadowCollector(
        is_mock_fixture=True, transport=transport,
        pool_address_whitelist=addresses, pool_ids=pool_ids, whitelist_sha256=digest,
    )
    asyncio.run(collector.subscribe_logs(transport, addresses=collector.pool_address_whitelist))
    filt = transport.sent_messages[0]["params"][1]
    assert filt["address"] == addresses
    assert all(len(address) == 42 for address in filt["address"])
    assert digest == APPROVED_POOL_WHITELIST_SHA256


def test_wrong_formal_whitelist_sha_is_rejected_before_any_connection(tmp_path):
    bad_input = tmp_path / "wrong_chain_whitelist.json"
    bad_input.write_text(json.dumps(["0x" + "a" * 40]))
    with pytest.raises(SecurityDisciplineViolation, match="POOL_WHITELIST_SHA256_MISMATCH"):
        load_formal_pool_whitelist(bad_input)


def test_live_cli_requires_formal_input_and_rejects_mock_guards(capsys):
    assert node_adapter_main(["--mode", "live_ws", "--max-duration-s", "1800"]) == 86
    assert "FORMAL_POOL_WHITELIST_FILE_REQUIRED" in capsys.readouterr().err
    assert node_adapter_main(["--mode", "live_ws", "--max-duration-s", "1800", "--pool-whitelist-file", str(FORMAL_POOL_WHITELIST), "--mock-nice", "19"]) == 86
    assert "MOCK_GUARDS_FORBIDDEN_IN_LIVE_MODE" in capsys.readouterr().err
    assert node_adapter_main(["--mode", "live_ws", "--max-duration-s", "30"]) == 86
    assert "LIVE_DURATION_MUST_BE_AT_LEAST_1800_SECONDS" in capsys.readouterr().err
    assert node_adapter_main(["--mode", "live_ws", "--max-duration-s", "1800", "--max-blocks", "50"]) == 86
    assert "LIVE_BLOCK_CAP_FORBIDDEN_USE_DURATION_LIMIT" in capsys.readouterr().err
    assert node_adapter_main(["--mode", "live_ws", "--max-duration-s", "1800", "--fake-transport"]) == 86
    assert "MOCK_GUARDS_FORBIDDEN_IN_LIVE_MODE" in capsys.readouterr().err


def _process_identity(pid):
    user = subprocess.check_output(["ps", "-p", str(pid), "-o", "user="], text=True).strip()
    started = subprocess.check_output(["ps", "-p", str(pid), "-o", "lstart="], text=True).strip()
    command = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True).strip()
    return user, started, command


def _write_stop_audit(session_dir, pid, identity):
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "node_shadow.pid").write_text(str(pid))
    (session_dir / "node_shadow.identity.json").write_text(json.dumps(identity))


def test_stop_rejects_same_user_same_command_with_different_start_identity(tmp_path):
    pid = os.getpid()
    user, started, command = _process_identity(pid)
    session_dir = tmp_path / "pid_reuse"
    _write_stop_audit(session_dir, pid, {
        "pid": pid, "user": user, "process_owner": user,
        "process_started": "Thu Jan  1 00:00:00 1970", "process_command": command,
    })
    stop_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/stop_node_shadow.sh"
    result = subprocess.run([str(stop_script), str(session_dir)], text=True, capture_output=True)
    assert result.returncode == 3
    assert "PID_IDENTITY_MISMATCH" in result.stderr
    assert _process_identity(pid)[0] == user
    assert (session_dir / "node_shadow.pid").exists()
    assert (session_dir / "node_shadow.identity.json").exists()


def test_stop_signals_only_matching_mock_session_and_preserves_audit(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        user, started, command = _process_identity(child.pid)
        session_dir = tmp_path / "matching_mock"
        _write_stop_audit(session_dir, child.pid, {
            "pid": child.pid, "user": user, "process_owner": user,
            "process_started": started, "process_command": command,
        })
        stop_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/stop_node_shadow.sh"
        result = subprocess.run([str(stop_script), str(session_dir)], text=True, capture_output=True, timeout=15)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "STOPPED_AFTER_SIGTERM" in result.stdout
        assert child.wait(timeout=3) is not None
        assert (session_dir / "node_shadow.pid").exists()
        assert (session_dir / "node_shadow.identity.json").exists()
        stopped = json.loads((session_dir / "node_shadow.stopped.json").read_text())
        assert stopped["identity_rechecked_before_each_signal"] is True
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_stop_records_early_exit_without_signalling_or_deleting(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.05)"])
    child.wait(timeout=3)
    session_dir = tmp_path / "early_exit"
    _write_stop_audit(session_dir, child.pid, {
        "pid": child.pid, "session_id": "early_exit", "status": "EARLY_EXIT_OR_IDENTITY_UNAVAILABLE",
    })
    stop_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/stop_node_shadow.sh"
    result = subprocess.run([str(stop_script), str(session_dir)], text=True, capture_output=True)
    assert result.returncode == 0
    assert json.loads((session_dir / "node_shadow.stopped.json").read_text())["action"] == "ALREADY_EXITED"
    assert (session_dir / "node_shadow.pid").exists()
    assert (session_dir / "node_shadow.identity.json").exists()


def test_silent_mock_transport_stops_on_continuous_head_lag(capsys):
    class SilentTransport:
        def __init__(self):
            self.responses = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "result": "heads"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "result": "logs"}),
            ]
        async def send(self, payload):
            return None
        async def recv(self):
            if self.responses:
                return self.responses.pop(0)
            await asyncio.Event().wait()
        async def close(self):
            return None

    class FastForwardLagGuard(HeadLagGuardrail):
        logical_time_s = 1000.0
        def check_head_lag(self, block_timestamp_s, current_time_s=None):
            now = self.logical_time_s
            self.logical_time_s += 15.0
            return super().check_head_lag(block_timestamp_s=now - 61.0, current_time_s=now)

    collector = NitroWSShadowCollector(
        guardrail=HostGuardrail(mock_disk_used_pct=1, mock_nice_level=19),
        lag_guard=FastForwardLagGuard(max_head_lag_s=60, continuous_mismatch_threshold_s=30),
        is_mock_fixture=True,
        transport=SilentTransport(),
    )
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=10, max_blocks=1))
    capsys.readouterr()
    assert summary.exit_code == 86
    assert "HEAD_LAG_CONTINUOUS_MISMATCH_TERMINATION" in summary.reason
    assert "continuous mismatch duration 30.00s" in summary.reason


def test_p4_window_appearing_while_socket_is_silent_causes_exit(capsys):
    state = {"p4_active": False}
    class P4WhileSilentTransport:
        def __init__(self):
            self.responses = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "result": "heads"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "result": "logs"}),
            ]
        async def send(self, payload):
            return None
        async def recv(self):
            if self.responses:
                return self.responses.pop(0)
            state["p4_active"] = True
            await asyncio.Event().wait()
        async def close(self):
            return None

    collector = NitroWSShadowCollector(
        guardrail=HostGuardrail(mock_disk_used_pct=1, mock_nice_level=19,
                                mock_p4_checker=lambda: state["p4_active"]),
        lag_guard=HeadLagGuardrail(max_head_lag_s=1000),
        is_mock_fixture=True, transport=P4WhileSilentTransport(),
    )
    summary = asyncio.run(collector.run_collector_loop(max_duration_s=5, max_blocks=1))
    capsys.readouterr()
    assert summary.exit_code == 86
    assert "P4_WINDOW_ACTIVE" in summary.reason


def test_cancelled_mock_session_writes_closeout_and_returns_cancel_code(capsys):
    class WaitingTransport:
        def __init__(self):
            self.responses = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "result": "heads"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "result": "logs"}),
            ]
        async def send(self, payload):
            return None
        async def recv(self):
            if self.responses:
                return self.responses.pop(0)
            await asyncio.Event().wait()
        async def close(self):
            return None

    transport = WaitingTransport()
    collector = NitroWSShadowCollector(
        guardrail=HostGuardrail(mock_disk_used_pct=1, mock_nice_level=19),
        lag_guard=HeadLagGuardrail(max_head_lag_s=60),
        is_mock_fixture=True, transport=transport,
    )

    async def cancel_after_subscribe():
        task = asyncio.create_task(collector.run_collector_loop(max_duration_s=5, max_blocks=1))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_after_subscribe())
    capsys.readouterr()
    assert collector.closeout_summary.reason == "CANCELLED"
    assert collector.closeout_summary.exit_code == 130


def test_startup_mock_ssh_stdin_bundle_and_closeout_flow(tmp_path):
    stub_dir = tmp_path / "stubbin"
    run_dir = tmp_path / "sessions"
    stub_dir.mkdir()
    capture_file = tmp_path / "stdin.bundle"
    ssh_stub = stub_dir / "ssh"
    ssh_stub.write_text(r"""#!/bin/sh
printf '%s\n' "$*" >> "$MOCK_SSH_CALLS"
case "$*" in
  *--mode\ live_ws*) cat > "$MOCK_BUNDLE_CAPTURE"; printf '%s\n' '{"type": "CANONICAL_HEAD", "block_number": 1}'; printf '%s\n' '{"type": "CLOSEOUT_EOF", "summary": {"exit_code": 0}}' ;;
  *) cat >/dev/null ;;
esac
exit 0
""")
    ssh_stub.chmod(0o755)
    env = dict(os.environ)
    for key in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        env.pop(key, None)
    env.update({
        "PATH": f"{stub_dir}:{env.get('PATH', '')}",
        "MOCK_BUNDLE_CAPTURE": str(capture_file),
        "MOCK_SSH_CALLS": str(tmp_path / "ssh_calls.txt"),
        "JOB_RUN_DIR": str(run_dir),
        "SCHEDULED_BY_BRAIN": "1",
        "EXECUTE_LIVE_LAUNCH": "1",
        "NODE_SSH_HOST": "mock-node",
        "POOL_WHITELIST_FILE": str(FORMAL_POOL_WHITELIST),
    })
    start_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/start_node_shadow.sh"
    started = subprocess.run([str(start_script)], cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)
    assert started.returncode == 0, started.stdout + started.stderr
    session_dirs = list(run_dir.glob("session_*"))
    assert len(session_dirs) == 1
    session_dir = session_dirs[0]
    bundle = capture_file.read_bytes()
    assert b"class NitroWSShadowCollector" in bundle
    marker = b"\n#--W3LEG-WHITELIST--\n"
    source, whitelist = bundle.split(marker, 1)
    assert json.loads(whitelist) == json.loads(FORMAL_POOL_WHITELIST.read_bytes())
    ssh_calls = (tmp_path / "ssh_calls.txt").read_text()
    assert "nice -n 19 python3 -u -c" in ssh_calls
    assert "--pool-whitelist-stdin --max-duration-s 1800" in ssh_calls
    assert (session_dir / "node_shadow.pid").exists()
    assert (session_dir / "node_shadow.identity.json").exists()
    assert (session_dir / "node_shadow.stdin_bundle.pydata").exists()
    assert not (session_dir / "node_shadow.py").exists()

    closeout_script = ROOT / "ops/t2/feed/T010W-logs/d-stage2/scripts/closeout_node_shadow.sh"
    closed = subprocess.run([str(closeout_script), str(session_dir)], text=True, capture_output=True, timeout=10)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    summary = json.loads((session_dir / "CLOSEOUT_SUMMARY.json").read_text())
    assert summary["counts"]["canonical_heads"] == 1
    assert summary["counts"]["closeout_eofs"] == 1
    assert summary["byte_count"] == len((session_dir / "artifacts/node_stream.jsonl").read_bytes())
