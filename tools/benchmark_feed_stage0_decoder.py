#!/usr/bin/env python3
"""
tools/benchmark_feed_stage0_decoder.py -- 6 帧真实 Sequencer Feed 样本离线微基准测试

测试内容：
1. 收集机器环境参数（CPU 架构、操作系统、Python 版本）。
2. 在 6 帧真实 BroadcastFeedMessage 样本（共 30 笔签名交易）上执行多轮迭代基准。
3. 高精度（纳秒级）拆分各阶段耗时（单位：微秒 us）：
   - JSON 反序列化 (json.loads)
   - Base64 解码 (base64.b64decode)
   - 交易 Hash 计算与 RLP 解析 (keccak256 + rlp.decode)
   - 发起者地址恢复 (Account.recover_transaction)
   - EVM 模拟 (未测，按第一性原理声明原因)
4. 输出 P50/P90/P95/mean/min/max 分布指标。
5. 交叉核验：独立实现与旧 seq_feed.py 解码结果哈希比对。
   明确标注反造假说明：“只是独立实现交叉核验，不等于节点 200 块”。
"""

import base64
import json
import math
import os
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import rlp
from Crypto.Hash import keccak
from eth_account import Account

# 确保无论在哪个 CWD 下运行都能导入 tools
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.feed_stage0_decoder import (
    FeedStage0Decoder,
    decode_raw_signed_transaction,
    keccak256,
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_SIGNED_TX,
)
from tools.shadow.seq_feed import decode_l2_msg_tx_hashes as legacy_decode_l2_msg_tx_hashes

FIXTURE_PATH = Path("tools/fixtures/seqfeed/rh_seq_feed_raw_2026-09-26T0714Z.jsonl")


def percentile(data: List[float], p: float) -> float:
    """计算分位数 (0-100)。"""
    if not data:
        return 0.0
    sorted_data = sorted(data)
    k = (len(sorted_data) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_data[int(k)]
    d0 = sorted_data[int(f)] * (c - k)
    d1 = sorted_data[int(c)] * (k - f)
    return d0 + d1


def compute_stats(times_us: List[float]) -> Dict[str, float]:
    if not times_us:
        return {"n": 0, "status": "DEGENERATE"}
    return {
        "n": len(times_us),
        "mean_us": round(statistics.mean(times_us), 2),
        "p50_us": round(percentile(times_us, 50), 2),
        "p90_us": round(percentile(times_us, 90), 2),
        "p95_us": round(percentile(times_us, 95), 2),
        "min_us": round(min(times_us), 2),
        "max_us": round(max(times_us), 2),
    }


def run_benchmark(iterations: int = 500) -> Dict[str, Any]:
    if not FIXTURE_PATH.is_file():
        raise FileNotFoundError(f"Fixture file missing: {FIXTURE_PATH}")

    raw_lines = []
    with FIXTURE_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped:
                raw_lines.append(stripped)

    sample_frame_count = len(raw_lines)
    if sample_frame_count == 0:
        return {"status": "DEGENERATE", "reason": "样本帧数为 0"}

    # 1. 独立实现 vs 旧 seq_feed 解码结果交叉核验
    new_hashes_per_frame: List[List[str]] = []
    legacy_hashes_per_frame: List[List[str]] = []

    for line in raw_lines:
        res = FeedStage0Decoder.decode_frame_line(line)
        new_hashes_per_frame.append([tx.tx_hash.lower() for tx in res.transactions])

        doc = json.loads(line)
        l2_b64 = doc["messages"][0]["message"]["message"]["l2Msg"]
        leg_res = legacy_decode_l2_msg_tx_hashes(l2_b64)
        legacy_hashes_per_frame.append([h.lower() for h in leg_res.tx_hashes])

    total_new_hashes = sum(len(h) for h in new_hashes_per_frame)
    total_legacy_hashes = sum(len(h) for h in legacy_hashes_per_frame)
    matched_hashes = 0
    mismatched_hashes = 0

    for f_idx in range(sample_frame_count):
        nh = new_hashes_per_frame[f_idx]
        lh = legacy_hashes_per_frame[f_idx]
        for h1, h2 in zip(nh, lh):
            if h1 == h2:
                matched_hashes += 1
            else:
                mismatched_hashes += 1

    hash_match_rate = (matched_hashes / total_new_hashes) if total_new_hashes > 0 else 0.0

    # 2. 微基准分阶段性能压测
    durations_json: List[float] = []
    durations_base64: List[float] = []
    durations_hash_rlp: List[float] = []
    durations_recovery: List[float] = []
    durations_full_pipeline: List[float] = []

    # 预加载一轮解析出来的交易载荷以便纯度测试
    cached_tx_bytes: List[bytes] = []
    for line in raw_lines:
        doc = json.loads(line)
        l2_b64 = doc["messages"][0]["message"]["message"]["l2Msg"]
        raw = base64.b64decode(l2_b64)
        body = raw[1:]
        off = 0
        while off < len(body):
            seg_len = int.from_bytes(body[off : off + 8], "big")
            off += 8
            seg = body[off : off + seg_len]
            off += seg_len
            if seg[0] == L2_MSG_KIND_SIGNED_TX:
                cached_tx_bytes.append(seg[1:])

    tx_count_per_iteration = len(cached_tx_bytes)

    # 预热 10 轮
    for _ in range(10):
        for line in raw_lines:
            FeedStage0Decoder.decode_frame_line(line)

    # 正式基准循环
    for _ in range(iterations):
        for line in raw_lines:
            # Stage: Full Pipeline
            t0 = time.perf_counter_ns()
            FeedStage0Decoder.decode_frame_line(line)
            t1 = time.perf_counter_ns()
            durations_full_pipeline.append((t1 - t0) / 1000.0)

            # Stage: JSON parse only
            t0 = time.perf_counter_ns()
            doc = json.loads(line)
            t1 = time.perf_counter_ns()
            durations_json.append((t1 - t0) / 1000.0)

            # Stage: Base64 decode only
            l2_b64 = doc["messages"][0]["message"]["message"]["l2Msg"]
            t0 = time.perf_counter_ns()
            raw_l2 = base64.b64decode(l2_b64, validate=True)
            t1 = time.perf_counter_ns()
            durations_base64.append((t1 - t0) / 1000.0)

        # Stage: Hash + RLP vs Sender Recovery (逐笔交易纯基准)
        for tx_b in cached_tx_bytes:
            # Stage: Hash + RLP
            t0 = time.perf_counter_ns()
            h = keccak256(tx_b)
            first_byte = tx_b[0]
            if first_byte >= 0xC0:
                rlp.decode(tx_b)
            else:
                rlp.decode(tx_b[1:])
            t1 = time.perf_counter_ns()
            durations_hash_rlp.append((t1 - t0) / 1000.0)

            # Stage: Sender Recovery
            t0 = time.perf_counter_ns()
            Account.recover_transaction(tx_b)
            t1 = time.perf_counter_ns()
            durations_recovery.append((t1 - t0) / 1000.0)

    # 机器环境信息
    machine_info = {
        "os": f"{platform.system()} {platform.release()}",
        "architecture": platform.machine(),
        "processor": platform.processor(),
        "python_version": sys.version.split()[0],
    }

    # 组装结果（遵循反造假禁令：判据变量拼装，无形容词替代计算）
    verdict_cross_check = (
        f"独立实现与旧 seq_feed 哈希交叉比对: 匹配数={matched_hashes}/{total_new_hashes} "
        f"(一致率={hash_match_rate:.4%}, 不匹配数={mismatched_hashes}); "
        "核验说明: 本项仅为独立实现交叉核验，不等于节点 200 块"
    )

    benchmark_data = {
        "machine": machine_info,
        "parameters": {
            "fixture_frames": sample_frame_count,
            "tx_count_per_frame_cycle": tx_count_per_iteration,
            "iterations": iterations,
            "total_frame_runs": sample_frame_count * iterations,
            "total_tx_runs": tx_count_per_iteration * iterations,
        },
        "per_frame_stages_us": {
            "json_loads": compute_stats(durations_json),
            "base64_decode": compute_stats(durations_base64),
            "full_frame_pipeline": compute_stats(durations_full_pipeline),
        },
        "per_transaction_stages_us": {
            "keccak256_and_rlp": compute_stats(durations_hash_rlp),
            "sender_recovery": compute_stats(durations_recovery),
            "evm_simulation": {
                "status": "NOT_MEASURED",
                "reason_cn": "未测；纯离线解码基准，不包含 revm 状态机模拟器",
            },
        },
        "cross_verification": {
            "total_new_hashes": total_new_hashes,
            "total_legacy_hashes": total_legacy_hashes,
            "matched_hashes": matched_hashes,
            "mismatched_hashes": mismatched_hashes,
            "match_rate": hash_match_rate,
            "verdict": verdict_cross_check,
        },
    }

    return benchmark_data


def main():
    out_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T001-logs/decoder-benchmark.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print("Running feed stage0 decoder benchmark...")
    res = run_benchmark(iterations=500)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    print(f"Benchmark results written to: {out_path}")
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
