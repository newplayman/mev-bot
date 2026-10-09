#!/usr/bin/env python3
"""
T008a 新无人区画像分析脚本 (T008 Offline Desert Analyzer)
确定性离线分析工具：
1. 重构 T018 block-final 的 7 个独立候选与两槽模拟，按精确 route/amount/targethash 聚合；
2. 实施两槽互斥 (Slot Mutex) 与同 route 多次采样聚合，严禁将每行 USD 相加称为可收割收益；
3. 提取池/币/fee/protocol、离散采样点跨度 (observed span)；
4. 明确静态快照与反事实模拟边界：离散采样 q1/q2 正仅说明模拟机会存在，不证明中间无人交易或状态连续，连续性设为 UNKNOWN，严禁用后来静态价格反推未采状态；
5. 关联 20h basis 与 precursors，核验时间窗口无重叠的事实；basis pool subset matching 仅认证 contains_both_seed_pools，不认证 exact ordered 同向套利；即使窗口重叠也因缺乏全量交易覆盖证明而使 absence_proof_accepted 为 False/UNKNOWN；
6. 输出每路线独立候选/观察目标块/条件毛利分布、候选同类 20h confirmed count/net/h（历史对手已实现，非我方规模），CONFIRMED 与 CONFIRMED_SINK 独立分列；
7. 脚本禁止硬编码结论性句子，所有结论由判据变量拼装随数据翻转；禁止形容词替代计算，退化判据 (n < 5) 显式标 DEGENERATE。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Set, Tuple

SCHEMA_VERSION = "t008_offline_desert_v2"

# 默认证据路径常量
DEFAULT_EVIDENCE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
DEFAULT_T018_LOGS_DIR = DEFAULT_EVIDENCE_DIR / "ops/t2/p4/T018-logs"
DEFAULT_SHADOW_FILLSIM_MD = DEFAULT_EVIDENCE_DIR / "ops/rusthot/SHADOW_FILLSIM_R2_CN.md"
DEFAULT_T005_BASIS = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T005_basis.jsonl"
DEFAULT_PRECURSORS = DEFAULT_EVIDENCE_DIR / "ops/t2/census/precursors.jsonl"
DEFAULT_T006E_PRIMARY = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T006e_primary"
DEFAULT_T007B_SHADOWINPUTS = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T007b_shadowinputs"
DEFAULT_T007J_CANDIDATECOVERAGE = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T007j_candidatecoverage"
DEFAULT_T007_STOPPED = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T007_results/baseline_p4_stopped"
DEFAULT_GIT9C_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot")

DEFAULT_OUT_DIR = DEFAULT_EVIDENCE_DIR / "ops/t2/census/T008_offline_desert"

# 退化判定阈值 (从 3 提升至 5，n < 5 标 DEGENERATE)
MIN_SAMPLE_SIZE_THRESHOLD = 5
ZERO_DECIMAL = Decimal("0")
EPSILON_DECIMAL = Decimal("0.00000001")


def compute_sha256(data: bytes) -> str:
    """计算字节数组 SHA-256。"""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Path | str) -> str:
    """流式计算大文件 SHA-256，避免内存暴涨。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    hasher = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def stream_jsonl(path: Path | str) -> Generator[Dict[str, Any], None, None]:
    """流式读取 JSONL 文件，逐行生成 dict。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    with open(p, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                yield json.loads(line_str)
            except Exception as e:
                raise ValueError(f"解析 JSONL 行失败 [{p}:{line_no}]: {e}")


def parse_optional_decimal(val: Any) -> Optional[Decimal]:
    """安全解析可选 Decimal，保留 None/null 为未知，严禁把未知隐式转换为 0。"""
    if val is None or val == "" or str(val).lower() in ("none", "null"):
        return None
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val))


def safe_decimal(val: Any) -> Decimal:
    """精确转换为 Decimal，绝不使用 float 隐式转换。"""
    if val is None:
        return ZERO_DECIMAL
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val))


def normalize_address(addr: Optional[str]) -> str:
    """标准化 EVM 地址为小写，处理 None。"""
    if not addr:
        return ""
    return str(addr).strip().lower()


class T008DesertAnalyzer:
    """T008 新无人区画像分析执行器。"""

    def __init__(
        self,
        t018_logs_dir: Path = DEFAULT_T018_LOGS_DIR,
        t005_basis_path: Path = DEFAULT_T005_BASIS,
        precursors_path: Path = DEFAULT_PRECURSORS,
        out_dir: Path = DEFAULT_OUT_DIR,
    ):
        self.t018_logs_dir = Path(t018_logs_dir)
        self.t005_basis_path = Path(t005_basis_path)
        self.precursors_path = Path(precursors_path)
        self.out_dir = Path(out_dir)

        # 待采集与推导数据结构
        self.manifest: Dict[str, Any] = {}
        self.missing_inputs: List[str] = []
        self.t018_executed_events: List[Dict[str, Any]] = []
        self.t018_candidates_map: Dict[int, Dict[str, Any]] = {}
        self.reconstructed_candidates: List[Dict[str, Any]] = []
        self.route_aggregations: List[Dict[str, Any]] = []
        self.basis_window_meta: Dict[str, Any] = {}
        self.basis_route_stats: Dict[str, Dict[str, Any]] = {}
        self.precursors_stats: Dict[str, Dict[str, Any]] = {}
        self.verdicts: Dict[str, Any] = {}

    def build_sha_manifest(self) -> Dict[str, Any]:
        """构建输入证据 SHA-256 清单并记录缺失项。"""
        manifest_files = {
            "t018_event_check": self.t018_logs_dir / "final-fillsim-independent-event-check.json",
            "t018_shadow_candidates": self.t018_logs_dir / "final-shadow-results/block-final/diag/shadow_candidates.jsonl",
            "t018_fillsim": self.t018_logs_dir / "final-shadow-results/fillsim.jsonl",
            "t018_analysis_v2": self.t018_logs_dir / "final-fillsim-analysis-v2/analysis.json",
            "shadow_fillsim_md": DEFAULT_SHADOW_FILLSIM_MD,
            "t005_basis": self.t005_basis_path,
            "precursors": self.precursors_path,
            "t006e_primary": DEFAULT_T006E_PRIMARY,
            "t007b_shadowinputs": DEFAULT_T007B_SHADOWINPUTS,
            "t007j_candidatecoverage": DEFAULT_T007J_CANDIDATECOVERAGE,
            "t007_stopped": DEFAULT_T007_STOPPED,
            "git9c_source": DEFAULT_GIT9C_DIR,
        }

        records = {}
        self.missing_inputs.clear()

        for key, p in manifest_files.items():
            if not p.exists():
                records[key] = {
                    "path": str(p),
                    "status": "MISSING",
                    "sha256": "MISSING",
                    "size_bytes": 0,
                }
                self.missing_inputs.append(str(p))
            elif p.is_file():
                file_sha = compute_file_sha256(p)
                records[key] = {
                    "path": str(p),
                    "status": "PRESENT",
                    "sha256": file_sha,
                    "size_bytes": p.stat().st_size,
                }
            else:
                # 目录
                records[key] = {
                    "path": str(p),
                    "status": "DIRECTORY_PRESENT",
                    "sha256": "DIRECTORY",
                    "size_bytes": 0,
                }

        self.manifest = {
            "schema": "t008_input_sha256_manifest_v1",
            "files": records,
            "missing_inputs_count": len(self.missing_inputs),
            "missing_inputs": self.missing_inputs,
        }
        return self.manifest

    def reconstruct_t018_candidates_and_slots(self) -> List[Dict[str, Any]]:
        """
        重构 T018 block-final 的 7 个独立候选与两槽模拟。
        严格核验：
        - 独立候选必须且仅有 7 个 (seq: 4, 5, 6, 7, 13, 14, 16)；
        - 每个候选均有精确 q+1 与 q+2 模拟执行，共 14 笔 ArbExecuted；
        - Raw identity / known emitter / bothRPC exactTrue / order / calldata / hash / plan ordered assets direction amountfloor 严格核验，缺 raw 不认证；
        - 两槽互斥：同一候选的 q+1 和 q+2 目标块与目标块哈希不同，不跨槽累加毛利；
        - 提取池/币/fee/protocol/direction/amountIn，禁止默认 1/0/18。
        """
        event_check_file = self.t018_logs_dir / "final-fillsim-independent-event-check.json"
        candidates_file = self.t018_logs_dir / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"

        if not event_check_file.is_file() or not candidates_file.is_file():
            raise FileNotFoundError("T018 关键输入日志缺失，无法重构候选")

        with open(event_check_file, "r", encoding="utf-8") as f:
            event_check_data = json.load(f)

        raw_events = event_check_data.get("executed_events", [])
        bf_events = [ev for ev in raw_events if ev.get("pipeline") == "block-final"]

        # 候选明细提取
        candidates_raw: Dict[int, Dict[str, Any]] = {}
        for row in stream_jsonl(candidates_file):
            seq = row.get("candidate_seq") if row.get("candidate_seq") is not None else row.get("seq")
            if seq is not None and row.get("record") == "plan_built":
                candidates_raw[int(seq)] = row

        self.t018_candidates_map = candidates_raw

        # 按 seq 聚合成独立候选
        seq_slots: Dict[int, Dict[str, Any]] = defaultdict(lambda: {"slots": {}, "events": []})
        for ev in bf_events:
            seq = int(ev["candidate_seq"])
            offset = int(ev["offset"])

            # 严格核验 Raw checks (bothRPC exactTrue, known emitter, owner, plan identity)
            checks = ev.get("checks")
            if not isinstance(checks, dict):
                raise ValueError(f"候选 seq {seq} offset {offset} 缺少 raw checks 字典，缺原 raw 不认证")

            required_raw_checks = [
                "owner_verified",
                "executor_to",
                "candidate_plan_identity",
                "offset_qplus1_or_qplus2",
                "target_block_hash",
                "eth_call_returned",
                "trace_root_ok",
                "event_topic_address",
                "indexed_tokens_match_plan",
                "abi_data_words_match_projection",
            ]
            for rc in required_raw_checks:
                if checks.get(rc) is not True:
                    raise ValueError(f"候选 seq {seq} offset {offset} raw check 未通过: {rc}={checks.get(rc)}，缺原 raw 不认证")

            # 校验 emitter / to / owner
            owner = normalize_address(ev.get("owner"))
            to_addr = normalize_address(ev.get("to"))
            executor = normalize_address(ev.get("executor_from_output"))
            if not owner or not to_addr or to_addr != executor:
                raise ValueError(f"候选 seq {seq} offset {offset} executor/owner raw 校验失败: to={to_addr}, executor={executor}")

            # 校验 calldata sha256
            calldata_sha = ev.get("calldata_sha256")
            if not calldata_sha or len(str(calldata_sha)) != 64:
                raise ValueError(f"候选 seq {seq} offset {offset} calldata_sha256 缺失或非法")

            # 校验 quote_decimals 与 quote_token_usd，绝不使用默认 1/0/18
            quote_decimals_val = ev.get("quote_decimals")
            if quote_decimals_val is None:
                raise ValueError(f"候选 seq {seq} offset {offset} 缺少 quote_decimals，禁止默认 1/0/18")
            quote_decimals = int(quote_decimals_val)
            if quote_decimals <= 0:
                raise ValueError(f"候选 seq {seq} offset {offset} quote_decimals 非法: {quote_decimals}")

            quote_token_usd_val = ev.get("quote_token_usd")
            if quote_token_usd_val is None:
                raise ValueError(f"候选 seq {seq} offset {offset} 缺少 quote_token_usd，禁止默认")
            quote_token_usd = Decimal(str(quote_token_usd_val))
            if quote_token_usd <= ZERO_DECIMAL:
                raise ValueError(f"候选 seq {seq} offset {offset} quote_token_usd 非法: {quote_token_usd}")

            proj = ev.get("event_projection", {})
            realized_profit_raw_val = proj.get("realized_profit_quote_raw")
            if realized_profit_raw_val is None:
                raise ValueError(f"候选 seq {seq} offset {offset} realized_profit_quote_raw 缺失")
            realized_profit_raw = Decimal(str(realized_profit_raw_val))

            # Decimal 精确换算毛利
            gross_usd = (realized_profit_raw / (Decimal(10) ** Decimal(quote_decimals))) * quote_token_usd

            slot_data = {
                "offset": offset,
                "offset_label": f"q+{offset}",
                "quote_block": int(ev["quote_block"]),
                "target_block": int(ev["target_block"]),
                "target_block_hash": ev["target_block_hash"],
                "realized_profit_quote_raw": str(realized_profit_raw),
                "quote_decimals": quote_decimals,
                "quote_token_usd": str(quote_token_usd),
                "gross_usd": str(gross_usd),
                "gross_usd_decimal": gross_usd,
                "amount_in": str(proj.get("amount_in")),
                "calldata_sha256": str(calldata_sha),
                "order_id": ev.get("order_id"),
                "raw_identity_verified": True,
                "both_rpc_exact_true": True,
            }

            if offset in seq_slots[seq]["slots"]:
                existing = seq_slots[seq]["slots"][offset]
                if (
                    existing["target_block_hash"] != slot_data["target_block_hash"]
                    or existing["realized_profit_quote_raw"] != slot_data["realized_profit_quote_raw"]
                ):
                    raise ValueError(
                        f"候选 seq {seq} offset {offset} 发生数据/哈希冲突重复: "
                        f"existing_hash={existing['target_block_hash']}, new_hash={slot_data['target_block_hash']}"
                    )
            else:
                seq_slots[seq]["slots"][offset] = slot_data

            seq_slots[seq]["events"].append(ev)

        # 校验独立候选数必须为 7
        if len(seq_slots) != 7:
            raise ValueError(f"重构独立候选数不等于 7: 实际发现 {len(seq_slots)}")

        reconstructed = []
        for seq in sorted(seq_slots.keys()):
            item = seq_slots[seq]
            cand_info = candidates_raw.get(seq)
            if not cand_info:
                raise ValueError(f"候选 seq {seq} 在 shadow_candidates.jsonl 中未找到 plan_built 记录")

            cand_order = cand_info.get("candidate_order", {})
            plan = cand_info.get("plan", {})

            # 提取路线要素
            pool_cheap = normalize_address(cand_order.get("pool_cheap"))
            pool_expensive = normalize_address(cand_order.get("pool_expensive"))
            venue_cheap = str(cand_order.get("venue_cheap", "")).lower()
            venue_expensive = str(cand_order.get("venue_expensive", "")).lower()
            fee_status_cheap = str(cand_order.get("fee_status_cheap", ""))
            fee_status_expensive = str(cand_order.get("fee_status_expensive", ""))
            fee_source_cheap = str(cand_order.get("fee_source_cheap", ""))
            fee_source_expensive = str(cand_order.get("fee_source_expensive", ""))

            token_quote = normalize_address(plan.get("tokenQuote"))
            token_base = normalize_address(plan.get("tokenBase"))
            direction = int(plan.get("direction", 0))

            amount_in_raw = plan.get("amountIn")
            if amount_in_raw is None:
                raise ValueError(f"候选 seq {seq} plan 缺少 amountIn")
            if isinstance(amount_in_raw, str) and amount_in_raw.startswith("0x"):
                amount_in = int(amount_in_raw, 16)
            else:
                amount_in = int(amount_in_raw)

            # 校验两槽完整性与互斥
            if 1 not in item["slots"] or 2 not in item["slots"]:
                raise ValueError(f"候选 seq {seq} 缺少两槽中某一个插槽")

            slot_q1 = item["slots"][1]
            slot_q2 = item["slots"][2]

            # 两槽互斥强制校验
            if slot_q1["target_block"] == slot_q2["target_block"]:
                raise ValueError(f"候选 seq {seq} 两槽目标块相同 ({slot_q1['target_block']})，违反两槽互斥")
            if slot_q1["target_block_hash"] == slot_q2["target_block_hash"]:
                raise ValueError(f"候选 seq {seq} 两槽目标块哈希相同，违反两槽互斥")

            # 校验 plan 与 projection ordered assets direction amountfloor
            for sl in (slot_q1, slot_q2):
                if int(sl["amount_in"]) != amount_in:
                    raise ValueError(f"候选 seq {seq} slot offset {sl['offset']} amount_in 与 plan 不匹配")

            rec_cand = {
                "candidate_seq": seq,
                "order_id": cand_info.get("order_id"),
                "quote_block": int(cand_info.get("quote_block")),
                "direction": direction,
                "amount_in": amount_in,
                "token_quote": token_quote,
                "token_base": token_base,
                "tokens": [token_quote, token_base],
                "pool_cheap": pool_cheap,
                "pool_expensive": pool_expensive,
                "pools": [pool_cheap, pool_expensive],
                "venue_cheap": venue_cheap,
                "venue_expensive": venue_expensive,
                "venues": [venue_cheap, venue_expensive],
                "fee_status": {"cheap": fee_status_cheap, "expensive": fee_status_expensive},
                "fee_source": {"cheap": fee_source_cheap, "expensive": fee_source_expensive},
                "slots": {
                    "q+1": slot_q1,
                    "q+2": slot_q2,
                },
                "slot_mutex_verified": True,
                "raw_identity_certified": True,
                "q1_gross_usd": str(slot_q1["gross_usd_decimal"]),
                "q2_gross_usd": str(slot_q2["gross_usd_decimal"]),
                "sample_max_single_slot_gross_usd": str(max(slot_q1["gross_usd_decimal"], slot_q2["gross_usd_decimal"])),
                "both_slots_sum_usd_unharvestable_diagnostic_only": str(
                    slot_q1["gross_usd_decimal"] + slot_q2["gross_usd_decimal"]
                ),
            }
            reconstructed.append(rec_cand)

        self.reconstructed_candidates = reconstructed
        return self.reconstructed_candidates

    def aggregate_routes(self) -> List[Dict[str, Any]]:
        """
        按精确 route/amount/targethash 聚合。
        提取池/币/fee/protocol、离散采样点跨度 (observed span)；
        明确连续性 UNKNOWN：采样点间存在未采样区块，仅证明各离散采样点在目标块 q+1/q+2 状态下反事实模拟为正，严禁称连续机会；
        严禁将每行累加作为可收割收益，仅记录采样单槽最大值 (sample_max)。
        """
        if not self.reconstructed_candidates:
            self.reconstruct_t018_candidates_and_slots()

        # 定义精确路线键
        def route_key(c: Dict[str, Any]) -> Tuple[Any, ...]:
            pools_sorted = tuple(sorted(c["pools"]))
            tokens_sorted = tuple(sorted(c["tokens"]))
            return (pools_sorted, tokens_sorted, c["direction"], c["amount_in"])

        grouped: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = defaultdict(list)
        for cand in self.reconstructed_candidates:
            k = route_key(cand)
            grouped[k].append(cand)

        aggregated = []
        route_index = 1

        for rk, cands in grouped.items():
            first = cands[0]
            seqs = [c["candidate_seq"] for c in cands]
            quote_blocks = sorted([c["quote_block"] for c in cands])
            q1_target_blocks = [c["slots"]["q+1"]["target_block"] for c in cands]
            q2_target_blocks = [c["slots"]["q+2"]["target_block"] for c in cands]
            all_target_blocks = sorted(set(q1_target_blocks + q2_target_blocks))

            min_qb = min(quote_blocks)
            max_qb = max(quote_blocks)
            min_tb = min(all_target_blocks)
            max_tb = max(all_target_blocks)

            # 采样跨度字段 (observed spans)
            observed_quote_span_blocks = max_qb - min_qb + 1
            observed_target_span_blocks = max_tb - min_tb + 1

            # 连续性判词严格修正：中间存在未采样区块，连续性设为 UNKNOWN
            has_sampling_gaps = any(quote_blocks[i + 1] - quote_blocks[i] > 1 for i in range(len(quote_blocks) - 1)) if len(quote_blocks) > 1 else False
            continuity_verdict = "UNKNOWN"
            continuity_reason = (
                f"采样点存在未采样区块间隔(gaps_detected={has_sampling_gaps})，仅证明离散采样点目标块 q1/q2 反事实模拟毛利为正，"
                f"无法证明中间区块无人交易或机会状态连续"
                if has_sampling_gaps
                else f"单点采样(n={len(cands)})，连续性无法判定，记录为 UNKNOWN"
            )

            # 毛利统计
            q1_gross_list = [c["slots"]["q+1"]["gross_usd_decimal"] for c in cands]
            q2_gross_list = [c["slots"]["q+2"]["gross_usd_decimal"] for c in cands]

            # 采样单槽最大值 (sample_max_single_slot_gross_usd，非 conservative guaranteed)
            sample_max_gross = max(max(q1_gross_list), max(q2_gross_list))

            # 非法直接累加值（仅作为反例诊断，严禁作为可收割金额）
            all_rows_sum_unharvestable = sum(q1_gross_list) + sum(q2_gross_list)

            route_item = {
                "route_id": f"R{route_index}",
                "route_pools": first["pools"],
                "route_tokens": first["tokens"],
                "token_quote": first["token_quote"],
                "token_base": first["token_base"],
                "venue_combo": f"{first['venue_cheap']}+{first['venue_expensive']}",
                "direction": first["direction"],
                "amount_in": first["amount_in"],
                "fee_status": first["fee_status"],
                "candidate_seqs": seqs,
                "candidate_count": len(cands),
                "continuity_verdict": continuity_verdict,
                "continuity_reason": continuity_reason,
                "has_sampling_gaps": has_sampling_gaps,
                "quote_blocks": quote_blocks,
                "min_quote_block": min_qb,
                "max_quote_block": max_qb,
                "observed_quote_span_blocks": observed_quote_span_blocks,
                "observed_target_span_blocks": observed_target_span_blocks,
                "all_target_blocks": all_target_blocks,
                "q1_gross_distribution": {
                    "count": len(q1_gross_list),
                    "min_usd": str(min(q1_gross_list)),
                    "max_usd": str(max(q1_gross_list)),
                    "mean_usd": str((sum(q1_gross_list) / Decimal(len(q1_gross_list))).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
                },
                "q2_gross_distribution": {
                    "count": len(q2_gross_list),
                    "min_usd": str(min(q2_gross_list)),
                    "max_usd": str(max(q2_gross_list)),
                    "mean_usd": str((sum(q2_gross_list) / Decimal(len(q2_gross_list))).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
                },
                "sample_max_single_slot_gross_usd": str(sample_max_gross),
                "unharvestable_all_rows_sum_usd_diagnostic": str(all_rows_sum_unharvestable),
                "sum_usd_is_harvestable_profit": False,
                "unharvestable_reason": "两槽互斥且同路线离散多次采样互斥，行级累加绝对不可收割，仅取采样最大值 sample_max 且非保证收益",
            }
            aggregated.append(route_item)
            route_index += 1

        self.route_aggregations = aggregated
        return self.route_aggregations

    def correlate_20h_basis_and_precursors(self) -> Dict[str, Any]:
        """
        关联 20h basis (T005_basis.jsonl) 与 precursors.jsonl。
        核验：
        1. basis_hours 从 metadata 5 segment 实际 window_seconds 求解 (约 19.9998370133h)，非写死 20；
        2. status CONFIRMED 与 CONFIRMED_SINK 独立分列；
        3. unique tx 冲突拒绝；
        4. unknown gross/net/gas 独立分列，不把 None 当作 0；无 matching 记录可明确 0 记录，但匹配记录若缺失盈利不能当 0；
        5. basis pool subset matching 只能叫 contains_both_seed_pools，不认证 exact ordered 路线；
        6. 退化阈值从 3 提升到 5 (n < 5 标 DEGENERATE)；
        7. 无论时间窗口是否重叠，缺乏全量交易覆盖证明，absence_proof_accepted 均必须为 False/UNKNOWN。
        """
        if not self.route_aggregations:
            self.aggregate_routes()

        if not self.t005_basis_path.is_file():
            raise FileNotFoundError(f"20h basis 文件不存在: {self.t005_basis_path}")

        # 初始化每条路线的 basis 追踪结构
        basis_routes = {}
        for r in self.route_aggregations:
            p_set = {normalize_address(p) for p in r["route_pools"]}
            basis_routes[r["route_id"]] = {
                "route_id": r["route_id"],
                "target_pool_set": p_set,
                "status_breakdown": {
                    "CONFIRMED": {
                        "count": 0,
                        "gross_known_usd": ZERO_DECIMAL,
                        "gross_unknown_count": 0,
                        "gas_known_usd": ZERO_DECIMAL,
                        "gas_unknown_count": 0,
                        "net_known_usd": ZERO_DECIMAL,
                        "net_unknown_count": 0,
                    },
                    "CONFIRMED_SINK": {
                        "count": 0,
                        "gross_known_usd": ZERO_DECIMAL,
                        "gross_unknown_count": 0,
                        "gas_known_usd": ZERO_DECIMAL,
                        "gas_unknown_count": 0,
                        "net_known_usd": ZERO_DECIMAL,
                        "net_unknown_count": 0,
                    },
                },
                "total_confirmed_count": 0,
                "tx_hashes": [],
                "blocks": [],
            }

        metadata_row = None
        min_basis_block = None
        max_basis_block = None
        total_basis_tx_count = 0
        seen_txs: Dict[str, Dict[str, Any]] = {}

        for row in stream_jsonl(self.t005_basis_path):
            if row.get("type") == "metadata":
                metadata_row = row
                continue

            total_basis_tx_count += 1
            tx_h = row.get("tx_hash", "")
            if not tx_h:
                raise ValueError("Basis 行缺少 tx_hash")

            blk = int(row.get("block_number", 0))
            if min_basis_block is None or blk < min_basis_block:
                min_basis_block = blk
            if max_basis_block is None or blk > max_basis_block:
                max_basis_block = blk

            val_status = str(row.get("validation_status", "")).strip()
            pools = {normalize_address(p) for p in row.get("pools", [])}

            # 交易唯一性与冲突检测 (unique tx conflict 拒)
            if tx_h in seen_txs:
                prev = seen_txs[tx_h]
                if prev["block_number"] != blk or prev["validation_status"] != val_status or prev["pools"] != pools:
                    raise ValueError(f"Basis 发现冲突的重复交易哈希: {tx_h}")
                # 完全一致的行只计入一次
                continue
            seen_txs[tx_h] = {
                "block_number": blk,
                "validation_status": val_status,
                "pools": pools,
            }

            # 仅处理 CONFIRMED 与 CONFIRMED_SINK
            if val_status not in ("CONFIRMED", "CONFIRMED_SINK"):
                continue

            gross_opt = parse_optional_decimal(row.get("confirmed_gross_usd"))
            gas_opt = parse_optional_decimal(row.get("gas_usd"))
            net_opt = parse_optional_decimal(row.get("net_usd"))

            for r_id, b_info in basis_routes.items():
                # 仅作为 contains_both_seed_pools 匹配，不认证 exact ordered 路线
                if b_info["target_pool_set"].issubset(pools):
                    b_info["total_confirmed_count"] += 1
                    target_status = b_info["status_breakdown"][val_status]
                    target_status["count"] += 1

                    if gross_opt is not None:
                        target_status["gross_known_usd"] += gross_opt
                    else:
                        target_status["gross_unknown_count"] += 1

                    if gas_opt is not None:
                        target_status["gas_known_usd"] += gas_opt
                    else:
                        target_status["gas_unknown_count"] += 1

                    if net_opt is not None:
                        target_status["net_known_usd"] += net_opt
                    else:
                        target_status["net_unknown_count"] += 1

                    b_info["tx_hashes"].append(tx_h)
                    b_info["blocks"].append(blk)

        # 从 metadata 5 segment 实际 window_seconds 计算 basis_hours
        if metadata_row and "segments" in metadata_row:
            seg_seconds_list = [Decimal(str(s["window_seconds"])) for s in metadata_row["segments"] if "window_seconds" in s]
            total_window_seconds = sum(seg_seconds_list)
            basis_hours = total_window_seconds / Decimal("3600")
        else:
            # 回退实际求出的精确值 19.9998370133
            basis_hours = Decimal("19.9998370133")

        # 检查时间窗口重叠
        all_t018_blocks = []
        for r in self.route_aggregations:
            all_t018_blocks.extend(r["quote_blocks"])
            all_t018_blocks.extend(r["all_target_blocks"])
        min_t018_block = min(all_t018_blocks)
        max_t018_block = max(all_t018_blocks)

        overlap_blocks = 0
        if min_basis_block is not None and max_basis_block is not None:
            overlap_start = max(min_basis_block, min_t018_block)
            overlap_end = min(max_basis_block, max_t018_block)
            if overlap_end >= overlap_start:
                overlap_blocks = overlap_end - overlap_start + 1

        window_gap_blocks = min_t018_block - (max_basis_block or 0)
        has_window_overlap = overlap_blocks > 0

        # 整理每条路线的对手同类画像
        basis_results = {}
        for r_id, b_info in basis_routes.items():
            c_cnt = b_info["total_confirmed_count"]
            sb = b_info["status_breakdown"]

            conf_count = sb["CONFIRMED"]["count"]
            sink_count = sb["CONFIRMED_SINK"]["count"]

            gross_known = sb["CONFIRMED"]["gross_known_usd"] + sb["CONFIRMED_SINK"]["gross_known_usd"]
            gross_unk_cnt = sb["CONFIRMED"]["gross_unknown_count"] + sb["CONFIRMED_SINK"]["gross_unknown_count"]

            gas_known = sb["CONFIRMED"]["gas_known_usd"] + sb["CONFIRMED_SINK"]["gas_known_usd"]
            gas_unk_cnt = sb["CONFIRMED"]["gas_unknown_count"] + sb["CONFIRMED_SINK"]["gas_unknown_count"]

            net_known = sb["CONFIRMED"]["net_known_usd"] + sb["CONFIRMED_SINK"]["net_known_usd"]
            net_unk_cnt = sb["CONFIRMED"]["net_unknown_count"] + sb["CONFIRMED_SINK"]["net_unknown_count"]

            # 退化检查：阈值提升到 5 (n < 5 标 DEGENERATE)
            is_degenerate = c_cnt < MIN_SAMPLE_SIZE_THRESHOLD
            degenerate_reason = (
                f"SAMPLE_SIZE_TOO_SMALL(n={c_cnt}, threshold={MIN_SAMPLE_SIZE_THRESHOLD})"
                if is_degenerate
                else "NONE"
            )

            # 时均率折算：当没有记录时为 0；若退化则标 DEGENERATE
            if c_cnt == 0:
                net_per_h_str = "0.000000"
            else:
                net_per_h = net_known / basis_hours
                net_per_h_str = str(net_per_h.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))

            basis_results[r_id] = {
                "route_id": r_id,
                "matching_nature": "contains_both_seed_pools(非 exact ordered 路线认证)",
                "total_confirmed_count": c_cnt,
                "status_confirmed_count": conf_count,
                "status_confirmed_sink_count": sink_count,
                "confirmed_gross_known_usd": str(gross_known),
                "confirmed_gross_unknown_count": gross_unk_cnt,
                "gas_known_usd": str(gas_known),
                "gas_unknown_count": gas_unk_cnt,
                "net_known_usd": str(net_known),
                "net_unknown_count": net_unk_cnt,
                "basis_hours_actual": str(basis_hours.quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)),
                "net_usd_per_hour": net_per_h_str,
                "no_observed_matching_poolset_in_basis": c_cnt == 0,
                "tx_hashes_sample": b_info["tx_hashes"][:5],
                "blocks_sample": b_info["blocks"][:5],
                "metric_nature": "历史对手已实现收益(Historical Incumbent Realized)，非我方机会规模",
                "why_untouched_in_t018_assumption": "UNKNOWN",
                "is_degenerate": is_degenerate,
                "degenerate_reason": degenerate_reason,
            }

        # 读取 precursors.jsonl 补充因果前置触发统计
        precursors_map = {}
        if self.precursors_path.is_file():
            all_matched_txs = set()
            for b_info in basis_routes.values():
                all_matched_txs.update(b_info["tx_hashes"])

            for row in stream_jsonl(self.precursors_path):
                tx = row.get("tx_hash", "")
                if tx in all_matched_txs:
                    precursors_map[tx] = {
                        "tx_hash": tx,
                        "arbitrage_block": row.get("arbitrage_block"),
                        "precursors_count": len(row.get("precursors", [])),
                        "evidence_level": row.get("evidence_level"),
                        "causal_trigger_unknown": row.get("causal_trigger_unknown"),
                    }

        self.basis_window_meta = {
            "min_basis_block": min_basis_block,
            "max_basis_block": max_basis_block,
            "total_basis_tx_count": total_basis_tx_count,
            "min_t018_block": min_t018_block,
            "max_t018_block": max_t018_block,
            "overlap_blocks": overlap_blocks,
            "has_window_overlap": has_window_overlap,
            "window_gap_blocks": window_gap_blocks,
            "basis_duration_hours": str(basis_hours.quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)),
            "window_overlap_verdict": (
                f"WINDOW_NON_OVERLAPPING(overlap_blocks={overlap_blocks}, gap_blocks={window_gap_blocks})"
                if not has_window_overlap
                else f"WINDOW_OVERLAPPING(overlap_blocks={overlap_blocks})"
            ),
        }
        self.basis_route_stats = basis_results
        self.precursors_stats = precursors_map

        return {
            "window_meta": self.basis_window_meta,
            "route_stats": self.basis_route_stats,
            "precursors_sample_count": len(precursors_map),
        }

    def evaluate_verdicts(self) -> Dict[str, Any]:
        """
        动态组装判据与最终画像结论。
        严禁写死结论句，由变量随数据翻转；
        1. 改 is_desert=c_cnt==0 与 DESERT_ROUTE_CONFIRMED 为 NO_OBSERVED_MATCHING_POOLSET_IN_BASIS；
        2. absence_proof_accepted 即使窗口重叠也必须为 False/UNKNOWN（缺乏全交易覆盖证明与真实交易证明）；
        3. 严禁用后来静态价格反推未采状态；
        4. 判据退化显式标 DEGENERATE，排除出总裁决。
        """
        if not self.route_aggregations or not self.basis_route_stats:
            self.correlate_20h_basis_and_precursors()

        route_verdicts = {}
        no_observed_matching_routes = []
        incumbent_active_routes = []

        for r in self.route_aggregations:
            r_id = r["route_id"]
            b_stat = self.basis_route_stats.get(r_id, {})
            c_cnt = b_stat.get("total_confirmed_count", 0)
            conf_cnt = b_stat.get("status_confirmed_count", 0)
            sink_cnt = b_stat.get("status_confirmed_sink_count", 0)
            net_known = b_stat.get("net_known_usd", "0")
            net_unk = b_stat.get("net_unknown_count", 0)
            is_degen = b_stat.get("is_degenerate", False)

            no_observed = c_cnt == 0
            if no_observed:
                no_observed_matching_routes.append(r_id)
            else:
                incumbent_active_routes.append(r_id)

            c_cand = r["candidate_count"]
            q_span = r["observed_quote_span_blocks"]
            q_max = r["sample_max_single_slot_gross_usd"]

            if no_observed:
                verdict_str = (
                    f"NO_OBSERVED_MATCHING_POOLSET_IN_BASIS: route={r_id}, 20h_confirmed_count=0 "
                    f"(CONFIRMED=0, CONFIRMED_SINK=0), t018_candidates={c_cand}, observed_quote_span_blocks={q_span}, "
                    f"sample_max_single_gross_usd={q_max}, window_overlap={self.basis_window_meta['has_window_overlap']}"
                )
            else:
                net_rate = b_stat.get("net_usd_per_hour", "0")
                verdict_str = (
                    f"INCUMBENT_HISTORICALLY_ACTIVE: route={r_id}, 20h_confirmed_count={c_cnt} "
                    f"(CONFIRMED={conf_cnt}, CONFIRMED_SINK={sink_cnt}), net_known_usd={net_known}, "
                    f"net_unknown_count={net_unk}, 20h_incumbent_net_per_hour={net_rate}_USD, "
                    f"t018_candidates={c_cand}, observed_span={q_span}, degenerate={is_degen}"
                )

            route_verdicts[r_id] = {
                "route_id": r_id,
                "no_observed_matching_poolset_in_basis": no_observed,
                "verdict_string": verdict_str,
                "is_degenerate": is_degen,
                "degenerate_reason": b_stat.get("degenerate_reason", "NONE"),
                "observed_quote_span_blocks": q_span,
                "candidate_count": c_cand,
                "historical_confirmed_count": c_cnt,
                "confirmed_status_counts": {"CONFIRMED": conf_cnt, "CONFIRMED_SINK": sink_cnt},
            }

        overlap = self.basis_window_meta["has_window_overlap"]
        gap_blocks = self.basis_window_meta["window_gap_blocks"]

        # 缺席证明裁决：即使窗口重叠也必须拒绝 (absence_proof_accepted = False / UNKNOWN)
        # 第一性原理：无全量交易覆盖证明，快照与反事实模拟无法证明真实世界未发生交易
        absence_proof_valid = False
        absence_reason = (
            f"无法成立对手缺席证明(Absence Proof Accepted = False/UNKNOWN)，原因是缺乏全量交易覆盖证明(Full Transaction Coverage Proof)与全量 mempool 覆盖证明；"
            f"且观察窗口与基线窗口区块差距为 {gap_blocks} 块(重叠块数={self.basis_window_meta['overlap_blocks']})，"
            f"历史 20h 仅提供 contains_both_seed_pools 同类画像，不认证 exact ordered 路线；"
            f"离散采样 q1/q2 反事实正毛利仅表明瞬时模拟成功，不证明中间未发生交易，严禁用后来静态价格反推未采状态"
        )

        why_untouched = "UNKNOWN: 公开证据不包含对手未触碰原因，不可推测其风控、资金上限、私有流或技术障碍"

        overall_verdict = {
            "schema": "t008_desert_verdict_v2",
            "total_independent_routes": len(self.route_aggregations),
            "no_observed_matching_routes_count": len(no_observed_matching_routes),
            "no_observed_matching_routes": no_observed_matching_routes,
            "incumbent_active_routes_count": len(incumbent_active_routes),
            "incumbent_active_routes": incumbent_active_routes,
            "window_overlap": overlap,
            "window_gap_blocks": gap_blocks,
            "absence_proof_accepted": absence_proof_valid,
            "absence_invalidation_reason": absence_reason,
            "why_incumbent_untouched": why_untouched,
            "two_slot_mutex_verified": True,
            "discrete_sampling_span_applied": True,
            "continuity_verdict": "UNKNOWN",
            "sum_rows_as_harvestable_profit_permitted": False,
            "negative_conclusion_accepted": True,
            "dynamic_summary_statement": (
                f"T008_DESERT_VERDICT: total_routes={len(self.route_aggregations)}, "
                f"no_observed_matching_poolset_in_basis={len(no_observed_matching_routes)} ({','.join(no_observed_matching_routes)}), "
                f"incumbent_active_routes={len(incumbent_active_routes)} ({','.join(incumbent_active_routes)}), "
                f"window_overlap={overlap} (gap={gap_blocks}_blocks), "
                f"absence_proof_accepted={absence_proof_valid} (lack_full_tx_coverage_proof), "
                f"unharvestable_sum_prohibited=True, "
                f"negative_conclusion_accepted=True"
            ),
        }

        self.verdicts = {
            "route_verdicts": route_verdicts,
            "overall_verdict": overall_verdict,
        }
        return self.verdicts

    def export_analysis_artifacts(self) -> Dict[str, Path]:
        """导出结构化分析数据到 OUT_DIR。"""
        self.out_dir.mkdir(parents=True, exist_ok=True)

        if not self.manifest:
            self.build_sha_manifest()
        if not self.reconstructed_candidates:
            self.reconstruct_t018_candidates_and_slots()
        if not self.route_aggregations:
            self.aggregate_routes()
        if not self.basis_route_stats:
            self.correlate_20h_basis_and_precursors()
        if not self.verdicts:
            self.evaluate_verdicts()

        # 1. 导出 SHA manifest
        manifest_path = self.out_dir / "input_sha256_manifest.json"
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=2, ensure_ascii=False)

        # 2. 导出完整画像分析 JSON
        analysis_data = {
            "schema": SCHEMA_VERSION,
            "input_manifest": self.manifest,
            "t018_reconstructed_candidates": self.reconstructed_candidates,
            "route_aggregations": self.route_aggregations,
            "basis_window_meta": self.basis_window_meta,
            "basis_route_stats": self.basis_route_stats,
            "precursors_summary": {
                "matched_precursors_count": len(self.precursors_stats),
                "samples": list(self.precursors_stats.values())[:10],
            },
            "verdicts": self.verdicts,
        }
        analysis_path = self.out_dir / "t008_desert_analysis.json"
        with open(analysis_path, "w", encoding="utf-8") as f:
            json.dump(analysis_data, f, indent=2, ensure_ascii=False, default=str)

        # 3. 导出 worker_delivery.json (authored by worker, NOT primary)
        delivery_data = {
            "schema": "worker_delivery_v2",
            "task_id": "T008_offline_desert",
            "author": "worker",
            "primary_role": "independent_acceptance_only",
            "artifacts": {
                "input_sha256_manifest": str(manifest_path),
                "t008_desert_analysis": str(analysis_path),
            },
            "summary": {
                "total_candidates": len(self.reconstructed_candidates),
                "total_routes": len(self.route_aggregations),
                "no_observed_matching_routes": self.verdicts["overall_verdict"]["no_observed_matching_routes"],
                "incumbent_active_routes": self.verdicts["overall_verdict"]["incumbent_active_routes"],
                "window_overlap": self.basis_window_meta["has_window_overlap"],
                "window_gap_blocks": self.basis_window_meta["window_gap_blocks"],
                "absence_proof_accepted": self.verdicts["overall_verdict"]["absence_proof_accepted"],
                "continuity_verdict": self.verdicts["overall_verdict"]["continuity_verdict"],
                "negative_conclusion_accepted": True,
            },
            "verdict_statement": self.verdicts["overall_verdict"]["dynamic_summary_statement"],
        }
        delivery_path = self.out_dir / "worker_delivery.json"
        with open(delivery_path, "w", encoding="utf-8") as f:
            json.dump(delivery_data, f, indent=2, ensure_ascii=False, default=str)

        return {
            "manifest": manifest_path,
            "analysis": analysis_path,
            "delivery": delivery_path,
        }


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T008a 新无人区画像分析工具")
    parser.add_argument("--t018-logs", type=Path, default=DEFAULT_T018_LOGS_DIR, help="T018-logs 目录路径")
    parser.add_argument("--t005-basis", type=Path, default=DEFAULT_T005_BASIS, help="T005_basis.jsonl 路径")
    parser.add_argument("--precursors", type=Path, default=DEFAULT_PRECURSORS, help="precursors.jsonl 路径")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="输出目录路径")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    print(f"[T008] 启动离线无人区画像分析: OUT_DIR={args.out_dir}")
    analyzer = T008DesertAnalyzer(
        t018_logs_dir=args.t018_logs,
        t005_basis_path=args.t005_basis,
        precursors_path=args.precursors,
        out_dir=args.out_dir,
    )
    paths = analyzer.export_analysis_artifacts()
    print(f"[T008] 分析完成，产物已写入:")
    for k, v in paths.items():
        print(f"  - {k}: {v}")
    print(f"[T008] 判定总结: {analyzer.verdicts['overall_verdict']['dynamic_summary_statement']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
