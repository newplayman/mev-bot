#!/usr/bin/env python3
"""
tools/shadow/run_node_shadow_fixture.py -- 离线前向 Node-Shadow 适配器与数据闸门端到端验证运行器

运行流程：
1. 模拟输入 5 个连续 Canonical 区块 (b=1000..1004) 及一个分叉孤块；
2. 注入 3-leg 环路池事件 (包含 V2、V3 正常池、跨 Hash 异常池、Tick 范围不足池、未知税率池)；
3. 执行 ThreePoolConsistencyGate、DynamicTickRange 判定与 PoolGetter 只读预算监控；
4. 记录完备的 CandidatePhaseTimingRecord (包含纳秒级 Phase Timing)；
5. 输出到指定的 session 目录，并自动调用 w3leg_gate_verdict.py 生成客观裁决报告。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.w3leg_node_adapter import (
    HostGuardrail,
    PoolGetterBudget,
    ThreePoolConsistencyGate,
    CandidatePhaseTimingRecord,
)
from tools.shadow.w3leg_gate_verdict import evaluate_gate_records, render_markdown_summary


def run_fixture_simulation(out_dir: Path, duration_s: float = 1800.0) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = out_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    candidates_jsonl = artifacts_dir / "candidates.jsonl"
    summary_json = out_dir / "CLOSEOUT_SUMMARY.json"
    report_md = out_dir / "CLOSEOUT_REPORT_CN.md"

    # 初始化只读闸门与模拟护栏 (root盘 45%, nice 19)
    guard = HostGuardrail(mock_disk_used_pct=45.0, mock_nice_level=19, p4_window_active=False)
    budget = PoolGetterBudget(max_qps=10, max_calls_per_block=2, max_pools_per_batch=64)
    gate = ThreePoolConsistencyGate(guardrail=guard, budget=budget)

    # 1. 建立基础区块 1000
    b1000_hash = "0x1000000000000000000000000000000000000000000000000000000000000001"
    b999_hash = "0x0999000000000000000000000000000000000000000000000000000000000001"
    gate.process_new_head(1000, b1000_hash, b999_hash, 1700000000000000000)

    # 基础池状态 (pA, pB, pC 构成一个三腿闭包: token0->token1->token2->token0)
    pA = "0x000000000000000000000000000000000000000a"
    pB = "0x000000000000000000000000000000000000000b"
    pC = "0x000000000000000000000000000000000000000c"

    # pA 为 V2, pB 为 V3 (流动性大，tick 覆盖广), pC 为 V2
    gate.update_pool_from_event(pA, 1000, b1000_hash, "V2", "0xt0", "0xt1", reserve0=10**22, reserve1=10**22)
    gate.update_pool_from_event(
        pB, 1000, b1000_hash, "V3", "0xt1", "0xt2",
        sqrt_price_x96=79228162514264337593543950336,
        tick=5000,
        liquidity=10**24,
        ticks_initialized={4900, 4950, 5000, 5050, 5100},
    )
    gate.update_pool_from_event(pC, 1000, b1000_hash, "V2", "0xt2", "0xt0", reserve0=10**22, reserve1=10**22)

    generated_records: List[Dict[str, Any]] = []

    # 2. 模拟跨 5 个区块的候选评估，生成 35 条候选记录
    # 构造：
    # - 20 条正常合格候选 (部分在 qb+1 成交, 部分在 qb+1 未成交)
    # - 3 条未知税率被排除
    # - 3 条未知 gas 被排除
    # - 3 条分叉孤块被排除
    # - 3 条 Tick 不足被排除 (输入金额过大)
    # - 3 条跨 Hash 混用被排除
    current_time_ns = 1700000000000000000

    # 生成 20 条合格候选
    for i in range(20):
        current_time_ns += 1000000
        t_ws = current_time_ns
        t_parse = t_ws + 5000
        t_req = t_parse + 2000
        t_resp = t_req + 15000
        t_gate = t_resp + 3000
        t_enum_s = t_gate + 2000
        t_enum_e = t_enum_s + 12000
        t_quote_s = t_enum_e + 2000
        t_quote_e = t_quote_s + 8000
        t_emit = t_quote_e + 1000

        # 每 5 个候选推进一个区块
        blk = 1000 + (i // 5)
        blk_hash = f"0x100{blk}000000000000000000000000000000000000000000000000000000000001"
        if blk > gate.latest_block_number:
            prev_hash = gate.latest_block_hash
            gate.process_new_head(blk, blk_hash, prev_hash, current_time_ns)

        passed, status, meta = gate.evaluate_three_leg_gate([pA, pB, pC], amount_in=10**18)
        assert passed is True, f"Gate failed unexpectedly: {meta}"

        is_win = (i % 3 == 0)
        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_eligible_{i:03d}",
            block_number=blk,
            block_hash=blk_hash,
            route_id=f"route_{pA}_{pB}_{pC}",
            pools=[pA, pB, pC],
            tokens=["0xt0", "0xt1", "0xt2"],
            amount_in=str(10**18),
            gross_profit_qb="150000000000000",
            timing_ns={
                "t_ws_receive_ns": t_ws,
                "t_log_parse_ns": t_parse,
                "t_poolgetter_req_ns": t_req,
                "t_poolgetter_resp_ns": t_resp,
                "t_gate_pass_ns": t_gate,
                "t_enum_start_ns": t_enum_s,
                "t_enum_end_ns": t_enum_e,
                "t_quote_start_ns": t_quote_s,
                "t_quote_end_ns": t_quote_e,
                "t_candidate_emit_ns": t_emit,
            },
            eligibility_status="ELIGIBLE",
            qb_state_hash=blk_hash,
            qb1_state_hash=f"0x100{blk+1}000000000000000000000000000000000000000000000000000000000001",
            qb1_eval_gross_profit="120000000000000" if is_win else "0",
            simulated_fill_result="WIN" if is_win else "LOST",
        )
        generated_records.append(rec.to_dict())

    # 生成 3 条未知税率被排除
    for i in range(3):
        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_rej_tax_{i:03d}",
            block_number=1003,
            block_hash=gate.latest_block_hash,
            route_id="route_unknown_tax",
            pools=[pA, pB, "0xpool_tax_unknown"],
            tokens=["0xt0", "0xt1", "0xt_tax"],
            amount_in=str(10**18),
            gross_profit_qb="0",
            timing_ns={"t_ws_receive_ns": current_time_ns, "t_candidate_emit_ns": current_time_ns + 10000},
            eligibility_status="UNKNOWN_FEE_OR_TAX",
            rejection_detail="Token 0xt_tax has unknown transfer fee/tax",
            qb_state_hash=gate.latest_block_hash,
        )
        generated_records.append(rec.to_dict())

    # 生成 3 条未知 gas 被排除
    for i in range(3):
        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_rej_gas_{i:03d}",
            block_number=1003,
            block_hash=gate.latest_block_hash,
            route_id="route_unknown_gas",
            pools=[pA, pB, pC],
            tokens=["0xt0", "0xt1", "0xt2"],
            amount_in=str(10**18),
            gross_profit_qb="0",
            timing_ns={"t_ws_receive_ns": current_time_ns, "t_candidate_emit_ns": current_time_ns + 10000},
            eligibility_status="UNKNOWN_GAS",
            rejection_detail="Gas estimation model missing for complex 3-leg hop",
            qb_state_hash=gate.latest_block_hash,
        )
        generated_records.append(rec.to_dict())

    # 生成 3 条分叉孤块被排除
    for i in range(3):
        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_rej_fork_{i:03d}",
            block_number=1003,
            block_hash="0xfork_isolated_block_hash_000000000000000000000000000000000000000001",
            route_id=f"route_{pA}_{pB}_{pC}",
            pools=[pA, pB, pC],
            tokens=["0xt0", "0xt1", "0xt2"],
            amount_in=str(10**18),
            gross_profit_qb="0",
            timing_ns={"t_ws_receive_ns": current_time_ns, "t_candidate_emit_ns": current_time_ns + 10000},
            eligibility_status="REORG_OR_FORK",
            rejection_detail="Block hash detected as orphaned short-fork",
            qb_state_hash="0xfork_isolated_block_hash",
        )
        generated_records.append(rec.to_dict())

    # 生成 3 条 Tick 不足被排除 (极大输入 10^25)
    for i in range(3):
        passed, status, meta = gate.evaluate_three_leg_gate([pA, pB, pC], amount_in=10**25)
        assert passed is False and status == "INSUFFICIENT_TICKS"
        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_rej_ticks_{i:03d}",
            block_number=gate.latest_block_number,
            block_hash=gate.latest_block_hash,
            route_id=f"route_{pA}_{pB}_{pC}",
            pools=[pA, pB, pC],
            tokens=["0xt0", "0xt1", "0xt2"],
            amount_in=str(10**25),
            gross_profit_qb="0",
            timing_ns={"t_ws_receive_ns": current_time_ns, "t_candidate_emit_ns": current_time_ns + 10000},
            eligibility_status="INSUFFICIENT_TICKS",
            rejection_detail=meta["failure_reason"],
            qb_state_hash=gate.latest_block_hash,
        )
        generated_records.append(rec.to_dict())

    # 生成 3 条跨 Hash 混用被排除
    for i in range(3):
        # 临时将 pC 的 hash 改偏离
        gate.pool_states[pC].block_hash = "0xstale_hash_mismatched"
        passed, status, meta = gate.evaluate_three_leg_gate([pA, pB, pC], amount_in=10**18)
        assert passed is False and status == "INCONSISTENT_BLOCK_HASH"
        gate.pool_states[pC].block_hash = gate.latest_block_hash  # 恢复

        rec = CandidatePhaseTimingRecord(
            candidate_id=f"cand_rej_hash_{i:03d}",
            block_number=gate.latest_block_number,
            block_hash=gate.latest_block_hash,
            route_id=f"route_{pA}_{pB}_{pC}",
            pools=[pA, pB, pC],
            tokens=["0xt0", "0xt1", "0xt2"],
            amount_in=str(10**18),
            gross_profit_qb="0",
            timing_ns={"t_ws_receive_ns": current_time_ns, "t_candidate_emit_ns": current_time_ns + 10000},
            eligibility_status="INCONSISTENT_BLOCK_HASH",
            rejection_detail=meta["failure_reason"],
            qb_state_hash=gate.latest_block_hash,
        )
        generated_records.append(rec.to_dict())

    # 3. 写入 candidates.jsonl
    with open(candidates_jsonl, "w", encoding="utf-8") as f:
        for r in generated_records:
            f.write(json.dumps(r) + "\n")

    # 4. 执行严苛分母裁决与结账计算
    verdict = evaluate_gate_records(generated_records, duration_s=duration_s)
    with open(summary_json, "w", encoding="utf-8") as f:
        json.dump(verdict, f, indent=2, ensure_ascii=False)

    md_text = render_markdown_summary(verdict)
    with open(report_md, "w", encoding="utf-8") as f:
        f.write(md_text)

    print(f"Simulation completed. Output: {out_dir}")
    print(f"Total records written: {len(generated_records)}")
    print(f"Eligible records: {verdict['raw_counts']['eligible_count']}")
    print(f"Is degenerate: {verdict['degeneracy']['is_denominator_degenerate']}")
    return verdict


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", "-o", type=str, required=True)
    parser.add_argument("--duration", "-d", type=float, default=1800.0)
    args = parser.parse_args()

    run_fixture_simulation(Path(args.out_dir), args.duration)
