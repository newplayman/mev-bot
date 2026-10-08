#!/usr/bin/env python3
"""Offline meaningful tests for same-WS log/header ordering buffer (G5).

Five pinned, independent offline test scenarios:
1. Target log arrives before head, matching head dispatches exactly 1 job (preserving timing evidence).
2. Non-target pool log is never buffered (dropped immediately, no job dispatched).
3. Block hash mismatch drops without job execution (both log-first and head-first mismatch).
4. Capacity overflow (bounded at 64) and age expiry (bounded at 250ms) drop correctly.
5. Removed logs and duplicate touches drop without job dispatch; mismatched parentHash never forges terminal.

No external network or node required; pure memory fixture over NitroWSShadowCollector & TouchWindowTracker.
"""
import asyncio
import json
import time
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w3leg_g2_candidate_builder import ROUTES
from w3leg_g2_diagnostic import TARGET_POOLS, TouchWindowTracker
from w3leg_node_adapter import HostGuardrail, NitroWSShadowCollector


class MemoryFixtureWS:
    """Deterministic in-memory bidirectional WebSocket transport for offline tests."""

    def __init__(self, frames_to_feed=None):
        self.queue = asyncio.Queue()
        self.sent = []
        if frames_to_feed:
            for f in frames_to_feed:
                self.queue.put_nowait(f)

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)
        if msg.get("method") == "eth_subscribe":
            topic = msg["params"][0]
            sub_id = "sub-nh-001" if topic == "newHeads" else "sub-logs-002"
            await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": sub_id})
        elif msg.get("method") == "eth_getBlockByNumber":
            req_block = msg["params"][0]
            await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": {"hash": "0x" + "a" * 64}})
        elif msg.get("method") == "eth_getCode":
            await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": "0x00"})

    async def recv(self) -> str:
        frame = await asyncio.wait_for(self.queue.get(), timeout=2.0)
        return json.dumps(frame)

    async def close(self) -> None:
        pass


def test_01_log_before_head_target_dispatches_single_job_on_matching_head():
    """1. 日志先到target经exactsamehashhead只发1job，保留时间与事件证据。"""
    tracker = TouchWindowTracker()
    assert tracker.pending_capacity == 64
    assert tracker.max_pending_age_ms == 250.0

    target_pool = sorted(TARGET_POOLS)[0]
    block_num = 8803100
    block_hash = "0x" + "1a" * 32
    tx_hash = "0x" + "ee" * 32
    log_mono_ns = 1_000_000_000
    head_mono_ns = 1_000_300_000  # 0.3ms 之后 head 到达

    # 步骤 1: target log 先到达（此时 canonical_heads 为空，head 未到）
    log_event = {
        "address": target_pool,
        "blockNumber": hex(block_num),
        "blockHash": block_hash,
        "transactionHash": tx_hash,
        "logIndex": 3,
        "removed": False,
        "mono_ns": log_mono_ns,
    }
    plan = tracker.on_touch(log_event, canonical_heads={}, segment_id="seg-order-01")
    assert plan is None
    assert tracker.active is None
    assert len(tracker.pending_logs) == 1
    assert block_num in tracker.pending_logs
    assert tracker.pending_logs[block_num]["log_receive_mono_ns"] == log_mono_ns
    assert tracker.pending_logs[block_num]["tx_hash"] == tx_hash
    assert tracker.pending_logs[block_num]["log_index"] == 3

    # 步骤 2: 同一 WS 真实 matching head 到达 (height + hash 严格一致)
    plan_from_head = tracker.match_pending_head(
        number=block_num,
        block_hash=block_hash,
        mono_ns=head_mono_ns,
        segment_id="seg-order-01",
    )
    assert plan_from_head is not None
    assert plan_from_head["case_count"] == 4
    assert len(tracker.pending_logs) == 0
    assert tracker.active is not None
    assert tracker.active["block_number"] == block_num
    assert tracker.active["block_hash"] == block_hash.lower()
    assert tracker.active["log_receive_mono_ns"] == log_mono_ns
    assert tracker.active["laterhead_mono_ns"] == head_mono_ns
    assert tracker.active["address"] == target_pool
    assert tracker.active["tx_hash"] == tx_hash
    assert tracker.active["log_index"] == 3

    # 步骤 3: 验证同一 block 随后再收到重复 head 或 log 时，不会重复派发第 2 个 job
    plan_dup_head = tracker.match_pending_head(
        number=block_num,
        block_hash=block_hash,
        mono_ns=head_mono_ns + 1000,
        segment_id="seg-order-01",
    )
    assert plan_dup_head is None
    heads_known = {block_num: block_hash.lower()}
    plan_dup_log = tracker.on_touch(log_event, canonical_heads=heads_known, segment_id="seg-order-01")
    assert plan_dup_log is None
    assert tracker.drop_counts["duplicate"] == 1

    # 步骤 4: 端到端 NitroWSShadowCollector 内存 transport 验证
    class LogFirstFixtureWS:
        def __init__(self, target_p, b_num, b_hash, b_next_hash):
            self.queue = asyncio.Queue()
            self.target_p = target_p
            self.b_num = b_num
            self.b_hash = b_hash
            self.b_next_hash = b_next_hash
            self.sent = []
            self.code_count = 0

        async def send(self, raw: str) -> None:
            msg = json.loads(raw)
            self.sent.append(msg)
            if msg.get("method") == "eth_subscribe":
                topic = msg["params"][0]
                result = "nh-sub" if topic == "newHeads" else "logs-sub"
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                if topic == "logs":
                    # 日志先于 head 到达 WS 接收流
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "logs-sub", "result": {
                            "address": self.target_p, "blockNumber": hex(self.b_num),
                            "blockHash": self.b_hash, "transactionHash": "0x" + "88" * 32,
                            "logIndex": "0x1", "removed": False, "topics": [], "data": "0x",
                        }},
                    })
                    # 随后到达 matching newHeads
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "nh-sub", "result": {
                            "number": hex(self.b_num), "hash": self.b_hash,
                            "parentHash": "0x" + "77" * 32, "timestamp": hex(1700000100),
                        }},
                    })
            elif msg.get("method") == "eth_getBlockByNumber":
                result = {"hash": self.b_next_hash if msg["params"][0] == hex(self.b_num + 1) else self.b_hash}
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            elif msg.get("method") == "eth_getCode":
                self.code_count += 1
                await self.queue.put({"jsonrpc": "2.0", "id": msg["id"], "result": "0x00"})
                if self.code_count == 4:
                    await self.queue.put({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "nh-sub", "result": {
                            "number": hex(self.b_num + 1), "hash": self.b_next_hash,
                            "parentHash": self.b_hash, "timestamp": hex(1700000112),
                        }},
                    })

        async def recv(self) -> str:
            frame = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            return json.dumps(frame)

        async def close(self) -> None:
            pass

    async def scenario():
        ws = LogFirstFixtureWS(target_pool, block_num + 50, "0x" + "bb" * 32, "0x" + "cc" * 32)
        events = []
        collector = NitroWSShadowCollector(
            ws_url="ws://fixture.offline",
            guardrail=HostGuardrail(mock_disk_used_pct=30.0, mock_nice_level=19, p4_window_active=False),
            is_mock_fixture=True,
            stream_to_stdout=False,
            transport=ws,
            pool_address_whitelist=sorted(TARGET_POOLS),
            segment_id="seg-log-first-loop",
            g2_diagnostic_compare=True,
        )
        collector.lag_guard.mock_now_s = 1700000112
        collector.emit_jsonl = events.append
        summary = await collector.run_collector_loop(max_duration_s=4.0)
        assert summary.exit_code == 0
        closeout = [e for e in events if e.get("type") == "G2_DIAGNOSTIC_CLOSEOUT"]
        assert len(closeout) == 1
        assert closeout[0]["terminal_observed"] is True
        assert closeout[0]["cases_expected"] == 8
        assert closeout[0]["cases_observed"] == 8
        cases = [e for e in events if e.get("type") == "G2_DIAGNOSTIC_CASE"]
        assert len(cases) == 8
        assert all(c["log_receive_mono_ns"] is not None for c in cases)
        assert all(c["laterhead_mono_ns"] is not None for c in cases)
        assert all(c["laterhead_mono_ns"] >= c["log_receive_mono_ns"] for c in cases)

    asyncio.run(scenario())


def test_02_non_target_log_never_buffered():
    """2. 非target不缓存：非3个TARGET_POOLS日志直接drop为unmatched_pool，绝不进pending。"""
    tracker = TouchWindowTracker()
    outside_pool = "0x000000000000000000000000000000000000dead"
    block_num = 8803200
    block_hash = "0x" + "2b" * 32
    head_mono_ns = 2_000_100_000

    log_outside = {
        "address": outside_pool,
        "blockNumber": hex(block_num),
        "blockHash": block_hash,
        "removed": False,
        "mono_ns": 2_000_000_000,
    }
    plan = tracker.on_touch(log_outside, canonical_heads={}, segment_id="seg-order-02")
    assert plan is None
    assert tracker.drop_counts["unmatched_pool"] == 1
    assert len(tracker.pending_logs) == 0  # 绝不进入 pending 缓存

    # 随后到达该 block 的 head，因无 pending target log，绝不触发任何 job
    plan_head = tracker.match_pending_head(
        number=block_num,
        block_hash=block_hash,
        mono_ns=head_mono_ns,
        segment_id="seg-order-02",
    )
    assert plan_head is None
    assert tracker.active is None


def test_03_hash_mismatch_prevents_job_execution():
    """3. hashmismatch不执行：无论是日志先到还是头先到，hash失配均明确drop mismatch且不派发job。"""
    tracker = TouchWindowTracker()
    target_pool = sorted(TARGET_POOLS)[1]

    # 情况 A: 日志先到 (block 8803300, hash_A)，随后到来的 head 8803300 其 hash 为 hash_B (mismatch)
    block_a = 8803300
    hash_log = "0x" + "3c" * 32
    hash_head_diff = "0x" + "3d" * 32
    log_a = {
        "address": target_pool,
        "blockNumber": hex(block_a),
        "blockHash": hash_log,
        "removed": False,
        "mono_ns": 3_000_000_000,
    }
    assert tracker.on_touch(log_a, canonical_heads={}, segment_id="seg-order-03") is None
    assert len(tracker.pending_logs) == 1

    plan_mismatch = tracker.match_pending_head(
        number=block_a,
        block_hash=hash_head_diff,
        mono_ns=3_000_200_000,
        segment_id="seg-order-03",
    )
    assert plan_mismatch is None
    assert tracker.active is None
    assert len(tracker.pending_logs) == 0  # 失配条目已清除，不可残留
    assert tracker.drop_counts["mismatch"] == 1
    assert any(e["reason"] == "mismatch" for e in tracker.drop_events)

    # 情况 B: 头先到 (block 8803301, hash_C)，随后到来的 log 其 blockHash 为 hash_D (mismatch)
    block_b = 8803301
    hash_canonical = "0x" + "4e" * 32
    hash_log_diff = "0x" + "4f" * 32
    canonical_heads = {block_b: hash_canonical}
    log_b = {
        "address": target_pool,
        "blockNumber": hex(block_b),
        "blockHash": hash_log_diff,
        "removed": False,
        "mono_ns": 3_001_000_000,
    }
    plan_head_first_mismatch = tracker.on_touch(log_b, canonical_heads=canonical_heads, segment_id="seg-order-03")
    assert plan_head_first_mismatch is None
    assert tracker.active is None
    assert tracker.drop_counts["mismatch"] == 2


def test_04_pending_buffer_capacity_overflow_and_age_expiry():
    """4. 容量/超时drop：容量显式限制为64，超过64丢弃为overflow；超时显式限制250ms，超时丢弃为expiry。"""
    # 子项 A: 容量上限 64 测试
    tracker_overflow = TouchWindowTracker(pending_capacity=64)
    target_pool = sorted(TARGET_POOLS)[0]

    # 推入 64 条来自不同 block 的 target logs
    for idx in range(64):
        b_num = 10000 + idx
        h = f"0x{idx:064x}"
        log = {
            "address": target_pool,
            "blockNumber": hex(b_num),
            "blockHash": h,
            "removed": False,
            "mono_ns": 4_000_000_000 + idx * 10,
        }
        plan = tracker_overflow.on_touch(log, canonical_heads={}, segment_id="seg-order-04")
        assert plan is None

    assert len(tracker_overflow.pending_logs) == 64
    assert tracker_overflow.drop_counts["overflow"] == 0

    # 推入第 65 条 target log，应触发 overflow drop
    b_65 = 10000 + 64
    h_65 = f"0x{64:064x}"
    log_65 = {
        "address": target_pool,
        "blockNumber": hex(b_65),
        "blockHash": h_65,
        "removed": False,
        "mono_ns": 4_000_000_000 + 64 * 10,
    }
    plan_overflow = tracker_overflow.on_touch(log_65, canonical_heads={}, segment_id="seg-order-04")
    assert plan_overflow is None
    assert tracker_overflow.drop_counts["overflow"] == 1
    assert len(tracker_overflow.pending_logs) == 64  # 不允许超限存入
    assert any(e["reason"] == "overflow" for e in tracker_overflow.drop_events)

    # 子项 B: 超时 250ms 测试 (max_pending_age_ms = 250.0)
    tracker_expiry = TouchWindowTracker(max_pending_age_ms=250.0)
    b_expiry = 20000
    h_expiry = "0x" + "5a" * 32
    t0_ns = 5_000_000_000  # 基准单调时钟
    log_exp = {
        "address": target_pool,
        "blockNumber": hex(b_expiry),
        "blockHash": h_expiry,
        "removed": False,
        "mono_ns": t0_ns,
    }
    assert tracker_expiry.on_touch(log_exp, canonical_heads={}, segment_id="seg-order-04") is None
    assert len(tracker_expiry.pending_logs) == 1

    # 在 251ms 后 head 才到达 (超时 1ms，超过 250ms 阈值)
    t_late_ns = t0_ns + 251_000_000
    plan_exp = tracker_expiry.match_pending_head(
        number=b_expiry,
        block_hash=h_expiry,
        mono_ns=t_late_ns,
        segment_id="seg-order-04",
    )
    assert plan_exp is None
    assert tracker_expiry.active is None
    assert len(tracker_expiry.pending_logs) == 0  # 超时已清理
    assert tracker_expiry.drop_counts["expiry"] == 1
    assert any(e["reason"] == "expiry" for e in tracker_expiry.drop_events)


def test_05_removed_duplicate_and_no_forged_parent_terminal():
    """5. removed/重复及父链接不虚造：removed与重复事件drop且只发1job；非严格父哈希绝不虚造QB+1 terminal。"""
    tracker = TouchWindowTracker()
    target_pool = sorted(TARGET_POOLS)[2]

    # 子项 A: removed 日志直接 drop 为 removed
    log_removed = {
        "address": target_pool,
        "blockNumber": "0x100",
        "blockHash": "0x" + "6b" * 32,
        "removed": True,
        "mono_ns": 6_000_000_000,
    }
    assert tracker.on_touch(log_removed, canonical_heads={}, segment_id="seg-order-05") is None
    assert tracker.drop_counts["removed"] == 1
    assert len(tracker.pending_logs) == 0

    # 子项 B: 真实中同一 block 收到 Sync 又收到 Swap 的重复事件
    b_sync_swap = 8803500
    h_sync_swap = "0x" + "7c" * 32
    log_sync = {
        "address": target_pool,
        "blockNumber": hex(b_sync_swap),
        "blockHash": h_sync_swap,
        "transactionHash": "0x" + "81" * 32,
        "logIndex": 10,
        "removed": False,
        "mono_ns": 6_000_100_000,
    }
    log_swap = {
        "address": target_pool,
        "blockNumber": hex(b_sync_swap),
        "blockHash": h_sync_swap,
        "transactionHash": "0x" + "81" * 32,
        "logIndex": 11,
        "removed": False,
        "mono_ns": 6_000_150_000,
    }
    # Sync 先到：入 pending
    assert tracker.on_touch(log_sync, canonical_heads={}, segment_id="seg-order-05") is None
    assert len(tracker.pending_logs) == 1

    # Swap 随后到：同 block 重复，drop duplicate，pending 仍维持 1
    assert tracker.on_touch(log_swap, canonical_heads={}, segment_id="seg-order-05") is None
    assert tracker.drop_counts["duplicate"] == 1
    assert len(tracker.pending_logs) == 1

    # head 到达，派发 exactly 1 job
    plan_job = tracker.match_pending_head(
        number=b_sync_swap,
        block_hash=h_sync_swap,
        mono_ns=6_000_300_000,
        segment_id="seg-order-05",
    )
    assert plan_job is not None
    assert tracker.active is not None
    assert tracker.active["block_number"] == b_sync_swap

    # 子项 C: 父链接不虚造 (QB+1 的 parent_hash 必须严格等于原 block_hash)
    # 模拟到达 block 8803501，但 parent_hash 是伪造或失配的 hash_WRONG
    fake_parent_hash = "0x" + "99" * 32
    head_qb1_mismatch = tracker.on_head(
        number=b_sync_swap + 1,
        block_hash="0x" + "aa" * 32,
        parent_hash=fake_parent_hash,
        mono_ns=6_000_500_000,
    )
    assert head_qb1_mismatch is False
    assert tracker.active["next_head_terminal"] is None  # 绝对不记录为 terminal

    # close_window 时 terminal_observed 必须是 False，绝不可凭空伪造
    closed = tracker.close_window(close_mono_ns=6_000_600_000)
    assert closed["next_head_terminal"] is None
    assert closed["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
    assert closed["formal_candidate_qualified"] is False
    assert closed["qualification"] == "UNKNOWN"
