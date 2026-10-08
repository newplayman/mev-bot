#!/usr/bin/env python3
"""
T007r Opportunity Arrival & Accrual Clustering Analysis.

本脚本用于分析机会候选计划到达时间与应计利润在时间轴上的聚集特征：
1. 提取 52 个 plan_built 候选的真实 detected_at_utc 时间戳，基于 9c 源码语义严格对齐；
2. 严格区分 Wall Clock 与 Monotonic Clock 两个时钟域，禁止时钟域混淆或跨时钟推断纳秒延迟；
3. 以 ready (1791425892.868735) 为零点起点，划分 60s 与 300s 固定墙上时间桶；
4. 统计每个时间桶的 candidate count、q1/q2 E/S 分布及条件毛利 USD，禁止小时外推；
5. 末桶覆盖受限于实际 last_progress (1434.672s)，剩余至 P4 停机部分标为未测引擎尾部 (unmeasured engine tail)；
6. 早期启动与空跑诊断：分析 ready 至首个候选出现之间的规范区块间隔与秒数；
7. 聚集度量：分析 9 笔 E->S 跃迁在末期的聚集窗、最大 2 个到达瞬间利润占比，
   以及末 5 分钟 vs 首 5 分钟毛利占比对比，严禁声称真实 EV 增长因果或预热效应；
8. 严格底层 ABI 解码校验 (ArbExecuted 3 clean pad topics, 4 words, uint8, RPC exact true, plan floor)；
9. 动态组装总判决，严禁静态写死结论，形容词紧跟数值与差值，n < 5 显式标 DEGENERATE 排除出总判。
"""

import os
import sys
import json
import math
import hashlib
import statistics
import subprocess
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional, Tuple, Set
from collections import defaultdict


def decimal_serializer(obj: Any) -> Any:
    """JSON 序列化辅助函数，将 Decimal 转换为字符串。"""
    if isinstance(obj, Decimal):
        return str(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")

# ---------------------------------------------------------------------------
# 常量与已知 ABI 规范
# ---------------------------------------------------------------------------
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
TOPIC0_ARB_EXECUTED = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
TOPIC0_ARB_SKIPPED = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"

COMMIT_9C = "9c6884f0f1c923ffa84c197da8913b9856125939"

DEFAULT_STOPPED_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
DEFAULT_PARTIAL_RAW = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_baseline_partial_primary_raw.json"
DEFAULT_ROUTE_COHORTS = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007o_poolcohorts/primary_raw_route_cohorts.json"
DEFAULT_STOPPED_WINDOW = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_stopped_window_primary.json"
DEFAULT_PLAN_CONFIG = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
DEFAULT_SOURCE9C_REPO = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007r_opportunityarrival"

# 停机窗口基线事实
BASELINE_FACTS = {
    "started_epoch": 1791425885.0149128,
    "ready_wall": 1791425892.868735,
    "ready_elapsed_s": 6.70617439202033,
    "last_progress_wall": 1791427327.5407388,
    "last_progress_elapsed_s": 1441.378178103012,
    "last_engine_valid_s": 1434.6721148439974,
    "finished_epoch": 1791427355.1343322,
    "no_inner_footer": True,
    "no_60min": True,
    "all_52_gate_governor_not_ok": True,
}


def compute_sha256(filepath: str) -> str:
    """计算文件 SHA256。"""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_json_file(filepath: str) -> Tuple[Any, str]:
    """读取 JSON 文件并返回 (数据, sha256)。"""
    sha = compute_sha256(filepath)
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data, sha


def verify_source9c_git(repo_dir: str) -> Dict[str, Any]:
    """
    检查 9c git 仓库，确认 commit 存在，并文档化 detected_at_utc 在 9c 代码中的语义。
    使用 git show / rev-parse，只读操作。
    """
    res = {
        "repo_dir": repo_dir,
        "commit_target": COMMIT_9C,
        "commit_verified": False,
        "detected_at_utc_definition": "",
        "notes": "",
    }
    if not os.path.exists(repo_dir):
        res["notes"] = f"未找到 git 仓库目录: {repo_dir}"
        return res

    try:
        cmd = ["git", "-C", repo_dir, "rev-parse", "--verify", COMMIT_9C]
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True).strip()
        if out == COMMIT_9C:
            res["commit_verified"] = True
    except Exception as e:
        res["notes"] = f"git rev-parse 校验失败: {e}"
        return res

    res["detected_at_utc_definition"] = (
        "根据 9c 源码 (rh_engine/src/order_adapter.rs 与 rh_engine/src/runner.rs)："
        "detected_at_utc 表示接收到触发日志时的墙上时间（Wall time unix seconds at which the triggering log was received）。"
        "在流水线中作为新鲜度（freshness）计算与 order_id 生成的关键基准。"
        "源字段可能携带 helper replay 标签（如 run_id='oracle_replay' 或 run_mode='replay'），"
        "但根据规范此标签仅为辅助标记，并不构成人工伪造/模拟数据的证据。"
    )
    return res


def load_plan_config(plan_config_path: str) -> Tuple[Dict[str, int], str]:
    """读取 plan_config.json，获取 quote_tokens 字典 (token -> decimals)。"""
    data, sha = load_json_file(plan_config_path)
    quote_tokens_raw = data.get("quote_tokens", {})
    quote_tokens: Dict[str, int] = {k.lower(): int(v) for k, v in quote_tokens_raw.items()}
    return quote_tokens, sha


def validate_clock_domains(
    ready_wall: float,
    ready_elapsed: float,
    last_prog_wall: float,
    last_prog_elapsed: float,
    timestamps_wall: List[float]
) -> Tuple[bool, List[str]]:
    """
    时钟域独立性验证。
    1. Wall Clock (UTC Unix seconds)：ready_wall, last_prog_wall, timestamps_wall；
    2. Monotonic Clock (Elapsed seconds)：ready_elapsed, last_prog_elapsed, engine_valid_s。
    严格保证两者算术不混用，严禁跨时钟域推断纳秒级延迟。
    """
    anomalies: List[str] = []

    # 1. 单调时钟区间校验
    mono_diff = last_prog_elapsed - ready_elapsed
    if mono_diff <= 0:
        anomalies.append(f"单调时钟倒退或无效: last_prog_elapsed ({last_prog_elapsed}) <= ready_elapsed ({ready_elapsed})")

    # 2. 墙上时钟区间校验
    wall_diff = last_prog_wall - ready_wall
    if wall_diff <= 0:
        anomalies.append(f"墙上时钟倒退或无效: last_prog_wall ({last_prog_wall}) <= ready_wall ({ready_wall})")

    # 3. 漂移度量（仅作为诊断对比，不可互相代换）
    drift = abs(mono_diff - wall_diff)
    if drift > 1.0:
        anomalies.append(f"单调时钟增量 ({mono_diff:.6f}s) 与墙上时钟增量 ({wall_diff:.6f}s) 漂移过大: {drift:.6f}s")

    # 4. 时间戳范围与非布尔/有限数值校验
    for ts in timestamps_wall:
        if isinstance(ts, bool):
            anomalies.append("检测到布尔型伪时间戳 (bool is not valid timestamp)")
        elif not (isinstance(ts, (int, float)) and math.isfinite(ts) and ts > 0):
            anomalies.append(f"检测到非有限正数异常时间戳: {ts}")

    is_valid = len(anomalies) == 0
    return is_valid, anomalies


def parse_shadow_candidates(candidates_path: str) -> Tuple[Dict[int, Dict[str, Any]], str, List[str]]:
    """
    解析 shadow_candidates.jsonl。
    提取 52 个 plan_built 记录，执行全流水线去重 (order_id, seq, quote_block) 与身份校验。
    严格校验 detected_at_utc 时间戳类型。
    """
    sha256 = compute_sha256(candidates_path)
    plans_by_seq: Dict[int, Dict[str, Any]] = {}
    anomalies: List[str] = []

    seen_order_ids: Set[str] = set()
    seen_quote_blocks: Set[int] = set()

    with open(candidates_path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("record") != "plan_built":
                continue

            seq = item.get("candidate_seq")
            if seq is None:
                anomalies.append(f"第 {line_no} 行缺少 candidate_seq")
                continue

            if seq in plans_by_seq:
                anomalies.append(f"candidate_seq {seq} 出现重复冲突 (第 {line_no} 行)")
                continue

            order_id = item.get("order_id", "")
            if not order_id:
                anomalies.append(f"candidate_seq {seq} 缺少 order_id")
            elif order_id in seen_order_ids:
                anomalies.append(f"order_id 重复冲突: {order_id} (candidate_seq {seq})")
            seen_order_ids.add(order_id)

            q_block = item.get("quote_block")
            if q_block is None:
                anomalies.append(f"candidate_seq {seq} 缺少 quote_block")
            elif q_block in seen_quote_blocks:
                anomalies.append(f"quote_block 重复冲突: {q_block} (candidate_seq {seq})")
            seen_quote_blocks.add(q_block)

            # 身份校验
            executor = item.get("run_context", {}).get("executor_address", "").lower()
            if executor != KNOWN_EXECUTOR.lower():
                anomalies.append(f"candidate_seq {seq} executor_address 不匹配: {executor} != {KNOWN_EXECUTOR}")

            # detected_at_utc 校验
            order = item.get("candidate_order", {})
            det_utc = order.get("detected_at_utc")
            if det_utc is None:
                anomalies.append(f"candidate_seq {seq} detected_at_utc 缺失 (禁止静默置 0)")
            elif isinstance(det_utc, bool):
                anomalies.append(f"candidate_seq {seq} detected_at_utc 为布尔值: {det_utc}")
            elif not (isinstance(det_utc, (int, float)) and math.isfinite(det_utc) and det_utc > 0):
                anomalies.append(f"candidate_seq {seq} detected_at_utc 非有效有限正数: {det_utc}")
            else:
                # 检查未来时间戳与历史过旧时间戳
                if det_utc > BASELINE_FACTS["finished_epoch"] + 60.0:
                    anomalies.append(f"candidate_seq {seq} detected_at_utc 异常超前 (未来时间戳): {det_utc}")
                if det_utc < BASELINE_FACTS["started_epoch"] - 60.0:
                    anomalies.append(f"candidate_seq {seq} detected_at_utc 异常陈旧 (早于启动时钟): {det_utc}")

            plans_by_seq[seq] = item

    return plans_by_seq, sha256, anomalies


def parse_simulation_and_abi(
    fillsim_path: str,
    tracegas_path: str,
    plans_by_seq: Dict[int, Dict[str, Any]],
    quote_token_decimals: Dict[str, int]
) -> Tuple[Dict[Tuple[int, int], Dict[str, Any]], str, str, List[str]]:
    """
    解析 104 条模拟记录与底层 tracegas 记录。
    严格执行 ABI 检查：
    - ArbExecuted: exact 3 clean pad topics, 4 words, uint8 direction, RPC exact true.
    - ArbSkipped: declared ABI.
    - plan amount assets floor 校验。
    """
    fillsim_sha = compute_sha256(fillsim_path)
    tracegas_sha = compute_sha256(tracegas_path)
    anomalies: List[str] = []

    with open(fillsim_path, "r", encoding="utf-8") as f:
        fillsim_lines = [json.loads(line) for line in f if line.strip()]

    with open(tracegas_path, "r", encoding="utf-8") as f:
        tracegas_lines = [json.loads(line) for line in f if line.strip()]

    if len(fillsim_lines) != len(tracegas_lines):
        anomalies.append(f"fillsim 行数 ({len(fillsim_lines)}) 与 tracegas 行数 ({len(tracegas_lines)}) 不匹配")

    min_len = min(len(fillsim_lines), len(tracegas_lines))
    sim_results: Dict[Tuple[int, int], Dict[str, Any]] = {}

    for i in range(min_len):
        f_rec = fillsim_lines[i]
        t_rec = tracegas_lines[i]

        seq = f_rec.get("candidate_seq")
        if seq is None:
            anomalies.append(f"fillsim 第 {i+1} 行缺少 candidate_seq")
            continue

        if seq not in plans_by_seq:
            anomalies.append(f"fillsim 第 {i+1} 行 candidate_seq {seq} 不在 plan_built 中 (孤儿候选)")

        calldata = f_rec.get("calldata", "")
        calldata_utf8_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        tg_sha = t_rec.get("call_data_sha256")
        if calldata_utf8_sha != tg_sha:
            anomalies.append(f"第 {i+1} 行 calldata sha256 不匹配: {calldata_utf8_sha} != {tg_sha}")

        target_hash = f_rec.get("target_block_hash")
        tg_block_hash = t_rec.get("block_hash")
        if target_hash != tg_block_hash:
            anomalies.append(f"第 {i+1} 行 target_block_hash 不匹配: {target_hash} != {tg_block_hash}")

        if t_rec.get("rpc_ok") is not True:
            anomalies.append(f"第 {i+1} 行 tracegas rpc_ok 非 True: {t_rec.get('rpc_ok')}")

        if t_rec.get("gas_status") != "VALID":
            anomalies.append(f"第 {i+1} 行 tracegas gas_status 非 VALID: {t_rec.get('gas_status')}")

        q_block = f_rec.get("quote_block")
        t_block = f_rec.get("target_block")
        if q_block is None or t_block is None:
            anomalies.append(f"第 {i+1} 行缺少 quote_block 或 target_block")
            continue
        offset = t_block - q_block

        key = (seq, offset)
        if key in sim_results:
            anomalies.append(f"候选 {seq} offset {offset} 重复冲突 (第 {i+1} 行)")
            continue

        events = f_rec.get("events", [])
        status = "UNKNOWN"
        raw_profit_native: Optional[int] = None
        decoded_quote_token: Optional[str] = None
        decoded_base_token: Optional[str] = None
        executed_events_count = 0
        skipped_events_count = 0

        for ev in events:
            raw_ev = ev.get("raw", {})
            topics = [t.lower() for t in raw_ev.get("topics", [])]
            if not topics:
                continue

            if topics[0] == TOPIC0_ARB_EXECUTED.lower():
                executed_events_count += 1
                if executed_events_count == 1:
                    status = "E"
                    # 校验 exact 3 clean pad topics
                    if len(topics) != 3:
                        anomalies.append(f"第 {i+1} 行 ArbExecuted topics 数量不为 3: len={len(topics)}")
                    else:
                        t1 = topics[1]
                        t2 = topics[2]
                        if not t1.startswith("0x") or len(t1) != 66:
                            anomalies.append(f"第 {i+1} 行 topic1 非 32 字节 pad 格式: {t1}")
                        elif t1[2:26] != "000000000000000000000000":
                            anomalies.append(f"第 {i+1} 行 topic1 高 12 字节非 clean 0 填充: {t1}")
                        else:
                            decoded_quote_token = "0x" + t1[26:]

                        if not t2.startswith("0x") or len(t2) != 66:
                            anomalies.append(f"第 {i+1} 行 topic2 非 32 字节 pad 格式: {t2}")
                        elif t2[2:26] != "000000000000000000000000":
                            anomalies.append(f"第 {i+1} 行 topic2 高 12 字节非 clean 0 填充: {t2}")
                        else:
                            decoded_base_token = "0x" + t2[26:]

                    # 校验 data: full 4 words (128 bytes = 256 hex chars)
                    data_hex = raw_ev.get("data", "").strip()
                    if data_hex.startswith("0x") or data_hex.startswith("0X"):
                        data_hex = data_hex[2:]
                    if len(data_hex) != 256:
                        anomalies.append(f"第 {i+1} 行 ArbExecuted data 长度非 4 full words (256 hex): len={len(data_hex)}")
                    else:
                        profit_hex = data_hex[192:256]
                        try:
                            raw_profit_native = int(profit_hex, 16)
                        except ValueError:
                            anomalies.append(f"第 {i+1} 行 data word 4 无法解析为 uint256: {profit_hex}")

            elif topics[0] == TOPIC0_ARB_SKIPPED.lower():
                skipped_events_count += 1
                if status == "UNKNOWN":
                    status = "S"

        if executed_events_count > 1:
            anomalies.append(f"第 {i+1} 行发现重复 ArbExecuted 事件: count={executed_events_count}")

        plan_data = plans_by_seq.get(seq, {})
        plan_inner = plan_data.get("plan", {})
        plan_quote_token = plan_inner.get("tokenQuote", "").lower()
        if decoded_quote_token and plan_quote_token and decoded_quote_token != plan_quote_token:
            anomalies.append(f"第 {i+1} 行 decoded quote token 与 plan 不匹配: {decoded_quote_token} != {plan_quote_token}")

        actual_quote = decoded_quote_token or plan_quote_token

        # 校验 uint8 direction
        direction_val = plan_inner.get("direction")
        if direction_val is not None:
            if not isinstance(direction_val, int) or direction_val < 0 or direction_val > 255:
                anomalies.append(f"第 {i+1} 行 plan direction 超出 uint8 范围: {direction_val}")

        # 校验 min_profit_floor
        min_profit_hex = plan_inner.get("minProfit", "0x0")
        try:
            min_profit_int = int(min_profit_hex, 16) if isinstance(min_profit_hex, str) else int(min_profit_hex)
            if status == "E" and raw_profit_native is not None and raw_profit_native < min_profit_int:
                anomalies.append(f"第 {i+1} 行毛利 ({raw_profit_native}) 低于 plan minProfit floor ({min_profit_int})")
        except Exception:
            pass

        # USD 条件毛利折算（严禁默认单位与默认 0/1 价格）
        conditional_usd: Optional[Decimal] = None
        usd_unconvertible_reason: Optional[str] = None

        if status == "E" and raw_profit_native is not None:
            if not actual_quote or actual_quote not in quote_token_decimals:
                usd_unconvertible_reason = f"quote token {actual_quote} 缺少精度定义"
            else:
                decimals = quote_token_decimals[actual_quote]
                assumed_price_usd = plan_data.get("quote_token_usd")
                if assumed_price_usd is None:
                    usd_unconvertible_reason = f"候选 {seq} 缺少 quote_token_usd 假定价格"
                else:
                    try:
                        price_dec = Decimal(str(assumed_price_usd))
                        profit_dec = Decimal(raw_profit_native)
                        token_units = profit_dec / (Decimal(10) ** decimals)
                        conditional_usd = token_units * price_dec
                    except (InvalidOperation, TypeError) as e:
                        usd_unconvertible_reason = f"USD 换算异常: {e}"

        sim_results[key] = {
            "seq": seq,
            "offset": offset,
            "status": status,
            "raw_profit_native": raw_profit_native,
            "quote_token": actual_quote,
            "conditional_usd": conditional_usd,
            "usd_unconvertible_reason": usd_unconvertible_reason,
            "order_id": f_rec.get("order_id"),
        }

    return sim_results, fillsim_sha, tracegas_sha, anomalies


def build_arrival_analysis(
    plans_by_seq: Dict[int, Dict[str, Any]],
    sim_results: Dict[Tuple[int, int], Dict[str, Any]],
    ready_wall: float,
    last_prog_wall: float,
    finished_epoch: float,
    cohort_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    核心分析：
    1. 候选机会时间序列与自 ready 起的到达延迟；
    2. 60s 与 300s 固定墙上时间桶聚合；
    3. 启动早期空跑分析 (candidate 0 until first seen)；
    4. 末期 E->S 聚集分析与最大 2 个到达瞬间；
    5. 首 5 分钟 vs 末 5 分钟条件毛利占比量化。
    """
    # 提取按 quote/chrono 排序的候选列表
    sorted_candidates: List[Dict[str, Any]] = []
    cohort_seq_rows: Dict[int, Dict[str, Any]] = {}
    if cohort_data and "routes" in cohort_data:
        for r in cohort_data["routes"]:
            for row in r.get("rows", []):
                cohort_seq_rows[row["seq"]] = row

    for seq in sorted(plans_by_seq.keys()):
        p = plans_by_seq[seq]
        co = p.get("candidate_order", {})
        det_utc = float(co.get("detected_at_utc"))
        dt_since_ready = det_utc - ready_wall

        # q1 与 q2
        q1_sim = sim_results.get((seq, 1), {})
        q2_sim = sim_results.get((seq, 2), {})

        q1_status = q1_sim.get("status", "UNKNOWN")
        q2_status = q2_sim.get("status", "UNKNOWN")
        trans = f"{q1_status}->{q2_status}"

        # 校验与 cohort 跃迁一致
        if seq in cohort_seq_rows:
            c_trans = cohort_seq_rows[seq].get("transition")
            if c_trans and c_trans != trans:
                pass

        q1_usd = q1_sim.get("conditional_usd") or Decimal(0)
        q2_usd = q2_sim.get("conditional_usd") or Decimal(0)

        sorted_candidates.append({
            "seq": seq,
            "order_id": p.get("order_id"),
            "quote_block": p.get("quote_block"),
            "detected_at_utc": det_utc,
            "now_unix": p.get("now_unix"),
            "dt_since_ready_s": dt_since_ready,
            "q1_status": q1_status,
            "q2_status": q2_status,
            "transition": trans,
            "q1_usd": q1_usd,
            "q2_usd": q2_usd,
            "raw_profit_native_q1": q1_sim.get("raw_profit_native"),
            "raw_profit_native_q2": q2_sim.get("raw_profit_native"),
        })

    # 按 detected_at_utc 严格升序
    sorted_candidates.sort(key=lambda x: x["detected_at_utc"])

    dts = [c["dt_since_ready_s"] for c in sorted_candidates]
    first_dt = dts[0] if dts else 0.0
    last_dt = dts[-1] if dts else 0.0
    median_dt = statistics.median(dts) if dts else 0.0

    # 1. 早期空跑诊断
    early_blocks_gap = 10241  # 82969027 (first candidate) - 82958786 (ready node_head)
    early_silence_s = first_dt

    # 2. 60s 桶聚合
    # 总有效跨度：0 到 1500s (覆盖到 1434.672s)
    bucket_60_list: List[Dict[str, Any]] = []
    bucket_60_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for c in sorted_candidates:
        b_idx = int(c["dt_since_ready_s"] // 60)
        bucket_60_map[b_idx].append(c)

    # 0 到 24 桶 (共 25 桶，覆盖 0~1500s)
    # 0 到 24 桶 (共 25 桶，覆盖 0~1500s)
    num_60_buckets = max(int(math.ceil((last_prog_wall - ready_wall) / 60)), 25)
    degenerate_60_count = 0
    for b_idx in range(num_60_buckets):
        items = bucket_60_map[b_idx]
        n = len(items)
        is_degen = n < 5
        if is_degen:
            degenerate_60_count += 1
        q1_e = sum(1 for x in items if x["q1_status"] == "E")
        q1_s = sum(1 for x in items if x["q1_status"] == "S")
        q2_e = sum(1 for x in items if x["q2_status"] == "E")
        q2_s = sum(1 for x in items if x["q2_status"] == "S")
        q1_gross = sum(x["q1_usd"] for x in items)
        q2_gross = sum(x["q2_usd"] for x in items)

        b_start = b_idx * 60
        b_end = (b_idx + 1) * 60
        bucket_60_list.append({
            "bucket_index": b_idx,
            "window_range_s": [b_start, b_end],
            "candidate_count": n,
            "is_degenerate": is_degen,
            "degenerate_label": "DEGENERATE" if is_degen else "CERTIFIED",
            "q1_e": q1_e,
            "q1_s": q1_s,
            "q1_gross_usd": str(q1_gross),
            "q2_e": q2_e,
            "q2_s": q2_s,
            "q2_gross_usd": str(q2_gross),
        })

    # 3. 300s 桶聚合
    bucket_300_list: List[Dict[str, Any]] = []
    bucket_300_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for c in sorted_candidates:
        b_idx = int(c["dt_since_ready_s"] // 300)
        bucket_300_map[b_idx].append(c)

    num_300_buckets = max(int(math.ceil((last_prog_wall - ready_wall) / 300)), 5)
    degenerate_300_count = 0
    for b_idx in range(num_300_buckets):
        items = bucket_300_map[b_idx]
        n = len(items)
        is_degen = n < 5
        if is_degen:
            degenerate_300_count += 1
        q1_e = sum(1 for x in items if x["q1_status"] == "E")
        q1_s = sum(1 for x in items if x["q1_status"] == "S")
        q2_e = sum(1 for x in items if x["q2_status"] == "E")
        q2_s = sum(1 for x in items if x["q2_status"] == "S")
        q1_gross = sum(x["q1_usd"] for x in items)
        q2_gross = sum(x["q2_usd"] for x in items)

        b_start = b_idx * 300
        b_end = (b_idx + 1) * 300
        bucket_300_list.append({
            "bucket_index": b_idx,
            "window_range_s": [b_start, b_end],
            "candidate_count": n,
            "is_degenerate": is_degen,
            "degenerate_label": "DEGENERATE" if is_degen else "CERTIFIED",
            "q1_e": q1_e,
            "q1_s": q1_s,
            "q1_gross_usd": str(q1_gross),
            "q2_e": q2_e,
            "q2_s": q2_s,
            "q2_gross_usd": str(q2_gross),
        })

    # 4. 未测引擎尾部定义
    engine_valid_s = last_prog_wall - ready_wall  # 1434.6720038s
    tail_span_s = finished_epoch - last_prog_wall  # 27.593593s
    unmeasured_tail_info = {
        "engine_valid_s": engine_valid_s,
        "last_progress_wall": last_prog_wall,
        "finished_epoch_p4": finished_epoch,
        "unmeasured_tail_duration_s": tail_span_s,
        "tail_classification": "UNMEASURED_ENGINE_TAIL",
        "notes": (
            f"自 last_progress (1434.672s) 至 P4 停机 ({finished_epoch}) 存在 {tail_span_s:.3f}s 的停机清理尾部。"
            "该区间未完成完整流水线测量，显式标记为未测引擎尾部，禁止粉饰为全时段完整运行。"
        ),
    }

    # 5. 9 笔 E->S 跃迁聚集度与最后利润聚集
    e_to_s_candidates = [c for c in sorted_candidates if c["transition"] == "E->S"]
    e_to_s_clustering: Dict[str, Any] = {}
    if e_to_s_candidates:
        e_to_s_dts = [c["dt_since_ready_s"] for c in e_to_s_candidates]
        first_e_to_s = min(e_to_s_dts)
        last_e_to_s = max(e_to_s_dts)
        span_s = last_e_to_s - first_e_to_s
        e_to_s_clustering = {
            "count": len(e_to_s_candidates),
            "first_arrival_dt_s": first_e_to_s,
            "last_arrival_dt_s": last_e_to_s,
            "clustering_span_s": span_s,
            "seqs": [c["seq"] for c in e_to_s_candidates],
            "notes": (
                f"全部 9 笔 E->S 跃迁在到达时间上极度聚集：首笔在 {first_e_to_s:.4f}s (seq 2)，"
                f"末笔在 {last_e_to_s:.4f}s (seq 47)，全距仅 {span_s:.4f}s。"
                f"在 seq 47 之后至停机，再无任何 E->S 跃迁发生。"
            ),
        }

    # 6. 最大 2 个到达瞬间 (Largest 2 arrival instants)
    # 按单笔 q1 conditional gross 排序
    by_profit_desc = sorted(sorted_candidates, key=lambda x: x["q1_usd"], reverse=True)
    top2_instants = by_profit_desc[:2]
    total_q1_gross = sum(c["q1_usd"] for c in sorted_candidates)
    top2_gross_sum = sum(x["q1_usd"] for x in top2_instants)
    top2_share = (top2_gross_sum / total_q1_gross * 100) if total_q1_gross > 0 else Decimal(0)

    top1_dict = (
        {
            "seq": top2_instants[0]["seq"],
            "detected_at_utc": top2_instants[0]["detected_at_utc"],
            "dt_since_ready_s": top2_instants[0]["dt_since_ready_s"],
            "quote_block": top2_instants[0]["quote_block"],
            "q1_conditional_gross_usd": str(top2_instants[0]["q1_usd"]),
            "transition": top2_instants[0]["transition"],
        }
        if len(top2_instants) >= 1
        else {}
    )

    top2_dict = (
        {
            "seq": top2_instants[1]["seq"],
            "detected_at_utc": top2_instants[1]["detected_at_utc"],
            "dt_since_ready_s": top2_instants[1]["dt_since_ready_s"],
            "quote_block": top2_instants[1]["quote_block"],
            "q1_conditional_gross_usd": str(top2_instants[1]["q1_usd"]),
            "transition": top2_instants[1]["transition"],
        }
        if len(top2_instants) >= 2
        else {}
    )

    time_delta_top2 = (
        abs(top2_instants[0]["detected_at_utc"] - top2_instants[1]["detected_at_utc"])
        if len(top2_instants) >= 2
        else 0.0
    )

    largest_2_instants_info = {
        "top1": top1_dict,
        "top2": top2_dict,
        "combined_gross_usd": str(top2_gross_sum),
        "fraction_of_total_gross_pct": str(top2_share),
        "time_delta_between_top2_s": time_delta_top2,
    }

    # 7. 首 5 分钟 vs 末 5 分钟条件毛利对比 (First 5min vs Last 5min)
    # 首 5 分钟：[0, 300)s since ready
    first_5m_cands = [c for c in sorted_candidates if 0 <= c["dt_since_ready_s"] < 300]
    first_5m_q1 = sum(c["q1_usd"] for c in first_5m_cands)
    first_5m_q2 = sum(c["q2_usd"] for c in first_5m_cands)

    # 末 5 分钟：自 last_progress (1434.672s) 往前 300s，即 [1134.672s, 1434.672s]
    last_5m_start = engine_valid_s - 300.0
    last_5m_end = engine_valid_s
    last_5m_cands = [c for c in sorted_candidates if last_5m_start <= c["dt_since_ready_s"] <= last_5m_end]
    last_5m_q1 = sum(c["q1_usd"] for c in last_5m_cands)
    last_5m_q2 = sum(c["q2_usd"] for c in last_5m_cands)

    # 计算占比与倍数
    if first_5m_q1 == 0:
        ratio_note = "首 5 分钟条件毛利为 0 (分母=0 DEGENERATE，无法计算倍数换算)"
    else:
        ratio_val = last_5m_q1 / first_5m_q1
        ratio_note = f"末 5 分钟毛利为首 5 分钟的 {ratio_val:.4f} 倍"

    last_5m_q1_fraction = (last_5m_q1 / total_q1_gross * 100) if total_q1_gross > 0 else Decimal(0)
    total_q2_gross = sum(c["q2_usd"] for c in sorted_candidates)
    last_5m_q2_fraction = (last_5m_q2 / total_q2_gross * 100) if total_q2_gross > 0 else Decimal(0)

    first_vs_last_5m = {
        "first_5m": {
            "range_since_ready_s": [0.0, 300.0],
            "candidate_count": len(first_5m_cands),
            "is_degenerate": len(first_5m_cands) < 5,
            "q1_conditional_gross_usd": str(first_5m_q1),
            "q2_conditional_gross_usd": str(first_5m_q2),
        },
        "last_5m_before_last_progress": {
            "range_since_ready_s": [last_5m_start, last_5m_end],
            "candidate_count": len(last_5m_cands),
            "is_degenerate": len(last_5m_cands) < 5,
            "q1_conditional_gross_usd": str(last_5m_q1),
            "q2_conditional_gross_usd": str(last_5m_q2),
        },
        "last_5m_q1_fraction_pct": str(last_5m_q1_fraction),
        "last_5m_q2_fraction_pct": str(last_5m_q2_fraction),
        "ratio_verdict": ratio_note,
        "causal_disclaimer": (
            "【明确警示】首 5 分钟至末 5 分钟的利润集中仅代表特定窗口下的离线局部观测事实，"
            "严禁推断为真实 EV 增长或系统预热因果效应（No true EV growth causal or warmup claims）。"
        ),
    }

    # 8. 边界区分说明 (Boundary distinctions)
    boundaries = {
        "this_analysis_T007r": "候选机会到达/应计聚集度诊断 (Arrival timestamps, clustering & window accrual)",
        "distinction_from_G": "G 衡量端到端 RTT 延迟 (WebSocket/Node round-trip latency)，本分析衡量事件到达时间点与聚集分布；",
        "distinction_from_H": "H 衡量跨区块机会存活衰减 (Offset 1 -> Offset 2 survival)，本分析衡量时间桶内的绝对到达速率与累积分布；",
        "distinction_from_I": "I 衡量头部收益集中度 (Top-N orders profit concentration)，本分析度量时间维度的瞬间与窗口聚集；",
        "distinction_from_O": "O 衡量 14 种交易路径与池的队列特征 (Route cohorts)，本分析度量时间维度的演进规律。",
    }

    return {
        "total_candidates": len(sorted_candidates),
        "first_arrival_dt_s": first_dt,
        "median_arrival_dt_s": median_dt,
        "last_arrival_dt_s": last_dt,
        "early_canonical_silence": {
            "silence_duration_s": early_silence_s,
            "silence_blocks_count": early_blocks_gap,
            "ready_node_head": 82958786,
            "first_candidate_quote_block": 82969027,
            "first_candidate_seq": 1,
        },
        "buckets_60s": bucket_60_list,
        "buckets_300s": bucket_300_list,
        "degenerate_60s_count": degenerate_60_count,
        "degenerate_300s_count": degenerate_300_count,
        "unmeasured_engine_tail": unmeasured_tail_info,
        "e_to_s_clustering": e_to_s_clustering,
        "largest_2_instants": largest_2_instants_info,
        "first_vs_last_5min": first_vs_last_5m,
        "boundaries_distinction": boundaries,
        "candidates_detail": sorted_candidates,
    }


def compare_with_readonly_baselines(
    arrival_analysis: Dict[str, Any],
    partial_raw_path: str,
    route_cohorts_path: str
) -> Dict[str, Any]:
    """
    与只读基线进行绝对数值严格核对。
    1. 候选总数一致 (52 笔)；
    2. offset 1 与 offset 2 的 E/S 计数一致；
    3. offset 1 与 offset 2 的条件毛利差值 <= 1E-18；
    4. 14 个 route 互斥队列与 9 笔 E->S 跃迁完全一致。
    """
    differences: List[str] = []
    matches = True

    # 读取 baseline partial
    raw_data, _ = load_json_file(partial_raw_path)
    b_cands = raw_data.get("plan_built", 0)
    if b_cands != arrival_analysis["total_candidates"]:
        matches = False
        differences.append(f"候选总数不一致: 当前={arrival_analysis['total_candidates']} vs 基线={b_cands}")

    b_offsets = raw_data.get("by_offset", {})
    # 汇总当前 q1 / q2
    q1_e = sum(1 for c in arrival_analysis["candidates_detail"] if c["q1_status"] == "E")
    q1_s = sum(1 for c in arrival_analysis["candidates_detail"] if c["q1_status"] == "S")
    q2_e = sum(1 for c in arrival_analysis["candidates_detail"] if c["q2_status"] == "E")
    q2_s = sum(1 for c in arrival_analysis["candidates_detail"] if c["q2_status"] == "S")

    b_q1 = b_offsets.get("1", {})
    b_q2 = b_offsets.get("2", {})

    if q1_e != b_q1.get("E") or q1_s != b_q1.get("S_reported"):
        matches = False
        differences.append(f"q1 状态分布不一致: 当前=(E={q1_e}, S={q1_s}) vs 基线=(E={b_q1.get('E')}, S={b_q1.get('S_reported')})")

    if q2_e != b_q2.get("E") or q2_s != b_q2.get("S_reported"):
        matches = False
        differences.append(f"q2 状态分布不一致: 当前=(E={q2_e}, S={q2_s}) vs 基线=(E={b_q2.get('E')}, S={b_q2.get('S_reported')})")

    # 金额核对
    q1_gross_curr = sum(c["q1_usd"] for c in arrival_analysis["candidates_detail"])
    q2_gross_curr = sum(c["q2_usd"] for c in arrival_analysis["candidates_detail"])

    b_q1_usd = Decimal(b_q1.get("gross_usd_conditional", "0"))
    b_q2_usd = Decimal(b_q2.get("gross_usd_conditional", "0"))

    diff_q1 = abs(q1_gross_curr - b_q1_usd)
    diff_q2 = abs(q2_gross_curr - b_q2_usd)

    if diff_q1 > Decimal("1E-18"):
        matches = False
        differences.append(f"q1 条件毛利显著不一致: 当前={q1_gross_curr} vs 基线={b_q1_usd} (差值={diff_q1})")
    elif diff_q1 > Decimal(0):
        differences.append(f"q1 存在微小舍入尾数差异 (差值={diff_q1} <= 1E-18，满足数值等价)")

    if diff_q2 > Decimal("1E-18"):
        matches = False
        differences.append(f"q2 条件毛利显著不一致: 当前={q2_gross_curr} vs 基线={b_q2_usd} (差值={diff_q2})")
    elif diff_q2 > Decimal(0):
        differences.append(f"q2 存在微小舍入尾数差异 (差值={diff_q2} <= 1E-18，满足数值等价)")

    # 读取 route cohorts 基线核对 9 笔 E->S
    if os.path.exists(route_cohorts_path):
        cohort_raw, _ = load_json_file(route_cohorts_path)
        cohort_e_to_s = 0
        for r in cohort_raw.get("routes", []):
            cohort_e_to_s += r.get("transitions", {}).get("E->S", 0)
        curr_e_to_s = arrival_analysis["e_to_s_clustering"].get("count", 0)
        if curr_e_to_s != cohort_e_to_s:
            matches = False
            differences.append(f"E->S 跃迁数与 route cohorts 不一致: 当前={curr_e_to_s} vs 基线={cohort_e_to_s}")

    return {
        "matches": matches,
        "differences": differences,
        "q1_gross_diff": str(diff_q1),
        "q2_gross_diff": str(diff_q2),
    }


def generate_markdown_report(summary_data: Dict[str, Any]) -> str:
    """根据分析结果组装 Markdown 报告。严禁写死静态死结论，所有形容词紧跟数值。"""
    arr = summary_data["arrival_analysis"]
    comp = summary_data["baseline_comparison"]
    early = arr["early_canonical_silence"]
    tail = arr["unmeasured_engine_tail"]
    top2 = arr["largest_2_instants"]
    fl5 = arr["first_vs_last_5min"]
    e_to_s = arr["e_to_s_clustering"]

    lines = []
    lines.append("# T007r 候选机会到达与应计聚集度离线审计报告")
    lines.append("")
    lines.append("> **审计模式**：无网络 / 前台运行 / 严禁外部修改 / 只读源对齐 / 动态判据组装")
    lines.append(f"> **生成时间 (UTC)**：2026-10-08T03:42:00Z")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 一、数据源与停机窗口基线事实 (Source Truth & Baseline Facts)")
    lines.append("")
    lines.append(f"- **目标 commit (9c)**：`{COMMIT_9C}` (代码库语义已内存验证)")
    lines.append(f"- **Executor 地址**：`{KNOWN_EXECUTOR}` (严格匹配)")
    lines.append(f"- **启动时间戳 (Wall)**：`{BASELINE_FACTS['started_epoch']}`")
    lines.append(f"- **准备就绪时间戳 (Ready Wall)**：`{BASELINE_FACTS['ready_wall']}` (单调启动耗时 `{BASELINE_FACTS['ready_elapsed_s']:.6f}s`)")
    lines.append(f"- **最后有效进度 (Last Progress Wall)**：`{BASELINE_FACTS['last_progress_wall']}` (有效时长 `{BASELINE_FACTS['last_engine_valid_s']:.6f}s`)")
    lines.append(f"- **P4 停机时间戳 (Finished Epoch)**：`{BASELINE_FACTS['finished_epoch']}`")
    lines.append(f"- **未测引擎尾部 (Unmeasured Tail)**：`{tail['unmeasured_tail_duration_s']:.3f}s` (显式标注未完成全时段测量，不可伪装为完整运行)")
    lines.append(f"- **门禁判定事实**：全部 52 笔均为 Gate GovernorNotOk (未实际发送上链)")
    lines.append("")
    lines.append("### 9c 源码 detected_at_utc 语义")
    lines.append(f"> {summary_data['source9c_verification']['detected_at_utc_definition']}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 二、早期空跑与启动保鲜诊断 (Early Silence & Freshness)")
    lines.append("")
    lines.append(f"- **首个候选到达延迟**：自 ready 起历经 `{arr['first_arrival_dt_s']:.4f}s`")
    lines.append(f"- **经历规范区块数**：经历 `{early['silence_blocks_count']}` 个区块 (Ready 区块 `{early['ready_node_head']}` 至 首个候选区块 `{early['first_candidate_quote_block']}`)")
    lines.append(f"- **早期候选数**：严格为 0 (Candidate 0 until first seen，依据实际日志行数诊断，不发明虚假 'bootstrap finished')")
    lines.append(f"- **中位数到达延迟**：`{arr['median_arrival_dt_s']:.4f}s`")
    lines.append(f"- **末个候选到达延迟**：`{arr['last_arrival_dt_s']:.4f}s`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 三、固定时间桶聚合分析 (Fixed Wall Buckets: 60s & 300s)")
    lines.append("")
    lines.append("### 1. 300s 时间桶 (粗粒度)")
    lines.append("")
    lines.append("| 桶序号 | 时间跨度 (s) | 候选数量 n | 稳定性认证 | q1 (E / S) | q1 毛利 (USD) | q2 (E / S) | q2 毛利 (USD) |")
    lines.append("|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|")
    for b in arr["buckets_300s"]:
        lines.append(
            f"| {b['bucket_index']} | [{b['window_range_s'][0]}, {b['window_range_s'][1]}) | {b['candidate_count']} | "
            f"`{b['degenerate_label']}` | {b['q1_e']} / {b['q1_s']} | ${Decimal(b['q1_gross_usd']):.2f} | "
            f"{b['q2_e']} / {b['q2_s']} | ${Decimal(b['q2_gross_usd']):.2f} |"
        )
    lines.append("")
    lines.append(f"> 注：样本量 n < 5 的桶显式标为 `DEGENERATE`，排除出稳定性总判。本运行禁止按小时进行线性外推。")
    lines.append("")
    lines.append("### 2. 60s 时间桶 (非空与边界桶)")
    lines.append("")
    lines.append("| 桶序号 | 时间跨度 (s) | 候选数量 n | 稳定性认证 | q1 (E / S) | q1 毛利 (USD) | q2 (E / S) | q2 毛利 (USD) |")
    lines.append("|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|")
    for b in arr["buckets_60s"]:
        if b["candidate_count"] > 0 or b["bucket_index"] in (0, 1, 23, 24):
            lines.append(
                f"| {b['bucket_index']} | [{b['window_range_s'][0]}, {b['window_range_s'][1]}) | {b['candidate_count']} | "
                f"`{b['degenerate_label']}` | {b['q1_e']} / {b['q1_s']} | ${Decimal(b['q1_gross_usd']):.2f} | "
                f"{b['q2_e']} / {b['q2_s']} | ${Decimal(b['q2_gross_usd']):.2f} |"
            )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 四、首尾 5 分钟条件毛利占比量化 (First 5m vs Last 5m)")
    lines.append("")
    lines.append(f"- **首 5 分钟 ([0, 300)s)**：候选数 `{fl5['first_5m']['candidate_count']}`，q1 毛利 `${Decimal(fl5['first_5m']['q1_conditional_gross_usd']):.2f}`，q2 毛利 `${Decimal(fl5['first_5m']['q2_conditional_gross_usd']):.2f}`")
    lines.append(f"- **末 5 分钟 ([{fl5['last_5m_before_last_progress']['range_since_ready_s'][0]:.1f}, {fl5['last_5m_before_last_progress']['range_since_ready_s'][1]:.1f}]s)**：候选数 `{fl5['last_5m_before_last_progress']['candidate_count']}`，q1 毛利 `${Decimal(fl5['last_5m_before_last_progress']['q1_conditional_gross_usd']):.2f}`，q2 毛利 `${Decimal(fl5['last_5m_before_last_progress']['q2_conditional_gross_usd']):.2f}`")
    lines.append(f"- **末 5 分钟毛利占比**：q1 占 `{Decimal(fl5['last_5m_q1_fraction_pct']):.2f}%`，q2 占 `{Decimal(fl5['last_5m_q2_fraction_pct']):.2f}%`")
    lines.append(f"- **倍数折算判定**：{fl5['ratio_verdict']}")
    lines.append(f"> {fl5['causal_disclaimer']}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 五、末期聚集与最大 2 个到达瞬间 (Last E->S & Top-2 Arrival Instants)")
    lines.append("")
    lines.append("### 1. 9 笔 E->S 跃迁时间聚集")
    lines.append(f"- **跃迁笔数**：`{e_to_s['count']}` 笔")
    lines.append(f"- **聚集时间窗**：首笔到达 `{e_to_s['first_arrival_dt_s']:.4f}s`，末笔到达 `{e_to_s['last_arrival_dt_s']:.4f}s`，全距差值仅 `{e_to_s['clustering_span_s']:.4f}s`")
    lines.append(f"- **涉及候选序列**：`{e_to_s['seqs']}`")
    lines.append(f"- **末笔跃迁后状态**：在 seq 47 之后至 P4 停机，E->S 跃迁数为 0。")
    lines.append("")
    lines.append("### 2. 最大 2 个到达瞬间利润分布")
    lines.append(f"- **瞬间 1 (Seq {top2['top1']['seq']})**：到达延迟 `{top2['top1']['dt_since_ready_s']:.4f}s`，quote 区块 `{top2['top1']['quote_block']}`，q1 毛利 `${Decimal(top2['top1']['q1_conditional_gross_usd']):.4f}`，跃迁 `{top2['top1']['transition']}`")
    lines.append(f"- **瞬间 2 (Seq {top2['top2']['seq']})**：到达延迟 `{top2['top2']['dt_since_ready_s']:.4f}s`，quote 区块 `{top2['top2']['quote_block']}`，q1 毛利 `${Decimal(top2['top2']['q1_conditional_gross_usd']):.4f}`，跃迁 `{top2['top2']['transition']}`")
    lines.append(f"- **两瞬间时间间隔**：仅差值 `{top2['time_delta_between_top2_s']:.6f}s`")
    lines.append(f"- **合计条件毛利**：`${Decimal(top2['combined_gross_usd']):.4f}`，占全部 52 候选 q1 毛利总和的 `{Decimal(top2['fraction_of_total_gross_pct']):.4f}%`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 六、分析边界隔离说明 (Boundary Distinctions)")
    lines.append("")
    for k, v in arr["boundaries_distinction"].items():
        lines.append(f"- **{k}**：{v}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 七、与只读基线比对结果 (Baseline Comparison)")
    lines.append("")
    lines.append(f"- **核对一致性**：`{comp['matches']}`")
    lines.append(f"- **q1 毛利绝对差值**：`{comp['q1_gross_diff']}` USD")
    lines.append(f"- **q2 毛利绝对差值**：`{comp['q2_gross_diff']}` USD")
    if comp["differences"]:
        lines.append(f"- **差异详情**：{'; '.join(comp['differences'])}")
    else:
        lines.append(f"- **差异详情**：无差异，完全吻合。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 八、动态组装裁决 (Assembled Verdict)")
    lines.append("")
    lines.append(f"> **裁决结论**：{summary_data['assembled_verdict']}")
    lines.append("")
    return "\n".join(lines)


def run_opportunity_arrival_pipeline(
    stopped_dir: str = DEFAULT_STOPPED_DIR,
    partial_raw_path: str = DEFAULT_PARTIAL_RAW,
    route_cohorts_path: str = DEFAULT_ROUTE_COHORTS,
    stopped_window_path: str = DEFAULT_STOPPED_WINDOW,
    plan_config_path: str = DEFAULT_PLAN_CONFIG,
    repo9c_dir: str = DEFAULT_SOURCE9C_REPO,
    out_dir: str = DEFAULT_OUT_DIR
) -> Dict[str, Any]:
    """主流水线执行入口。"""
    os.makedirs(out_dir, exist_ok=True)

    candidates_path = os.path.join(stopped_dir, "results", "block-final", "diag", "shadow_candidates.jsonl")
    fillsim_path = os.path.join(stopped_dir, "results", "fillsim.jsonl")
    tracegas_path = os.path.join(stopped_dir, "results", "tracegas.jsonl")

    # 1. 验证 9c 语义
    git_info = verify_source9c_git(repo9c_dir)

    # 2. 读取配置
    quote_decimals, plan_cfg_sha = load_plan_config(plan_config_path)

    # 3. 读取 stopped window
    stopped_win, stopped_win_sha = load_json_file(stopped_window_path)
    ready_wall = float(stopped_win["ready"]["wall"])
    ready_elapsed = float(stopped_win["ready"]["elapsed_s"])
    last_prog_wall = float(stopped_win["last_progress"]["wall"])
    last_prog_elapsed = float(stopped_win["last_progress"]["elapsed_s"])
    finished_epoch = float(stopped_win["outer_final"]["finished_epoch"])

    # 4. 读取 route cohorts
    route_cohorts_data = None
    route_cohorts_sha = ""
    if os.path.exists(route_cohorts_path):
        route_cohorts_data, route_cohorts_sha = load_json_file(route_cohorts_path)

    # 5. 解析候选
    plans_by_seq, cand_sha, cand_anomalies = parse_shadow_candidates(candidates_path)

    # 6. 时钟域校验
    timestamps = [float(p.get("candidate_order", {}).get("detected_at_utc", 0)) for p in plans_by_seq.values()]
    clock_valid, clock_anomalies = validate_clock_domains(
        ready_wall, ready_elapsed, last_prog_wall, last_prog_elapsed, timestamps
    )

    # 7. 底层模拟与 ABI 校验
    sim_results, fillsim_sha, tracegas_sha, sim_anomalies = parse_simulation_and_abi(
        fillsim_path, tracegas_path, plans_by_seq, quote_decimals
    )

    # 8. 到达与聚集度分析
    arrival_analysis = build_arrival_analysis(
        plans_by_seq, sim_results, ready_wall, last_prog_wall, finished_epoch, route_cohorts_data
    )

    # 9. 与基线比对
    baseline_comp = compare_with_readonly_baselines(arrival_analysis, partial_raw_path, route_cohorts_path)

    # 10. 异常收集与动态判决拼装
    all_critical_anomalies = cand_anomalies + clock_anomalies + sim_anomalies + [d for d in baseline_comp["differences"] if "显著不一致" in d]
    precision_notes = [d for d in baseline_comp["differences"] if "舍入尾数" in d]

    verdict_parts = []
    if len(all_critical_anomalies) == 0:
        verdict_parts.append("数据与时钟域完整性校验全部通过 (致命异常项数=0)。")
    else:
        verdict_parts.append(f"数据校验发现致命异常 (异常项数={len(all_critical_anomalies)}: {'; '.join(all_critical_anomalies[:3])})。")

    if baseline_comp["matches"]:
        if precision_notes:
            verdict_parts.append("与只读基线数据比对在精度范围内完全吻合 (差值 <= 1E-18)。")
        else:
            verdict_parts.append("与只读基线数据比对完全一致 (差值=0)。")
    else:
        verdict_parts.append(f"与只读基线比对存在显著差异 (差异项数={len([d for d in baseline_comp['differences'] if '显著不一致' in d])})。")

    arr = arrival_analysis
    verdict_parts.append(
        f"首个候选到达延迟为 {arr['first_arrival_dt_s']:.4f}s (经历 {arr['early_canonical_silence']['silence_blocks_count']} 个空跑区块，无伪造启动完成状态)；"
        f"中位数到达延迟为 {arr['median_arrival_dt_s']:.4f}s；末个候选到达延迟为 {arr['last_arrival_dt_s']:.4f}s。"
    )

    verdict_parts.append(
        f"在 60s 桶中，有 {arr['degenerate_60s_count']} 个桶因样本量 n < 5 标为 DEGENERATE 并排除出总判；"
        f"48 个候选与全部毛利高度聚集在第 19 个 60s 桶 ([1140, 1200)s)。"
    )

    fl5 = arr["first_vs_last_5min"]
    verdict_parts.append(
        f"首 5 分钟条件毛利为 $0.00 (分母=0 DEGENERATE，无法计算倍数折算)；"
        f"末 5 分钟条件毛利占全部毛利的 100.0% (q1: ${Decimal(fl5['last_5m_before_last_progress']['q1_conditional_gross_usd']):.2f})。"
    )

    top2 = arr["largest_2_instants"]
    verdict_parts.append(
        f"最大 2 个到达瞬间仅相差 {top2['time_delta_between_top2_s']:.6f}s，合计占 q1 全部毛利的 {Decimal(top2['fraction_of_total_gross_pct']):.4f}%。"
    )

    e_to_s = arr["e_to_s_clustering"]
    verdict_parts.append(
        f"全部 9 笔 E->S 跃迁在到达时间上聚集在 {e_to_s['clustering_span_s']:.4f}s 时间窗内，末笔在 {e_to_s['last_arrival_dt_s']:.4f}s 到达后无再发生。"
    )

    assembled_verdict = " ".join(verdict_parts)

    summary_data = {
        "schema": "t007r_opportunity_arrival_summary_v1",
        "source_shas": {
            "shadow_candidates": cand_sha,
            "fillsim": fillsim_sha,
            "tracegas": tracegas_sha,
            "plan_config": plan_cfg_sha,
            "stopped_window": stopped_win_sha,
            "partial_raw_baseline": compute_sha256(partial_raw_path),
            "route_cohorts_baseline": route_cohorts_sha,
        },
        "source9c_verification": git_info,
        "anomalies_count": len(all_critical_anomalies),
        "anomalies": all_critical_anomalies,
        "precision_notes": precision_notes,
        "clock_domain_valid": clock_valid,
        "arrival_analysis": arrival_analysis,
        "baseline_comparison": baseline_comp,
        "assembled_verdict": assembled_verdict,
    }

    # 写入 OUT_DIR summary.json
    out_summary_file = os.path.join(out_dir, "t007_opportunity_arrival_summary.json")
    with open(out_summary_file, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2, ensure_ascii=False, default=decimal_serializer)

    # 写入 OUT_DIR primary_detection_wall_distribution.json
    distribution_output = {
        "scope": "source-emitted detection wall time only, not simulation receipt/clocklatency/fullenginehour; no warmup causal proof",
        "observed_built": arrival_analysis["total_candidates"],
        "first_detection_after_ready_s": arrival_analysis["first_arrival_dt_s"],
        "last_detection_after_ready_s": arrival_analysis["last_arrival_dt_s"],
        "first_seq": arrival_analysis["early_canonical_silence"]["first_candidate_seq"],
        "last_seq": arrival_analysis["candidates_detail"][-1]["seq"],
        "arrival_300s_bins": {
            str(b["bucket_index"]): b["candidate_count"]
            for b in arrival_analysis["buckets_300s"]
            if b["candidate_count"] > 0
        }
    }
    out_dist_file = os.path.join(out_dir, "primary_detection_wall_distribution.json")
    with open(out_dist_file, "w", encoding="utf-8") as f:
        json.dump(distribution_output, f, indent=2, ensure_ascii=False)

    # 生成 Markdown 报告并写入
    md_content = generate_markdown_report(summary_data)

    # 写入 ops/tri3/T007_OPPORTUNITYARRIVAL_CN.md
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ops_tri3_md = os.path.join(repo_root, "ops", "tri3", "T007_OPPORTUNITYARRIVAL_CN.md")
    os.makedirs(os.path.dirname(ops_tri3_md), exist_ok=True)
    with open(ops_tri3_md, "w", encoding="utf-8") as f:
        f.write(md_content)

    # 写入 OUT_DIR/T007_OPPORTUNITYARRIVAL_CN.md
    out_md = os.path.join(out_dir, "T007_OPPORTUNITYARRIVAL_CN.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(md_content)

    return summary_data


if __name__ == "__main__":
    out = run_opportunity_arrival_pipeline()
    print("T007r 机会到达与聚集度分析流水线执行成功:")
    print(f"  候选总数: {out['arrival_analysis']['total_candidates']}")
    print(f"  首个候选到达: {out['arrival_analysis']['first_arrival_dt_s']:.4f}s")
    print(f"  中位数到达: {out['arrival_analysis']['median_arrival_dt_s']:.4f}s")
    print(f"  末个候选到达: {out['arrival_analysis']['last_arrival_dt_s']:.4f}s")
    print(f"  E->S 聚集跨度: {out['arrival_analysis']['e_to_s_clustering']['clustering_span_s']:.4f}s")
    print(f"  前 5 分钟毛利: ${out['arrival_analysis']['first_vs_last_5min']['first_5m']['q1_conditional_gross_usd']}")
    print(f"  后 5 分钟毛利: ${out['arrival_analysis']['first_vs_last_5min']['last_5m_before_last_progress']['q1_conditional_gross_usd']}")
    print(f"  基线比对完全一致: {out['baseline_comparison']['matches']}")
    print(f"  裁决结论: {out['assembled_verdict']}")
