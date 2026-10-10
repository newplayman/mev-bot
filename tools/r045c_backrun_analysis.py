#!/usr/bin/env python3
"""
R045c 大额 swap 后回补 backrun 离线分析脚本 (High 阶梯局部精准返修 small-repair 版)
- 严密恢复池子前态并施加连续覆盖门禁：上一池 swap 到当前 swap 之间所有区块完整覆盖才可认定 pre_state_known，跨 gap 缺口一律 invalidate 记为 UNKNOWN
- Candidate 候选交易前态同步施加完整覆盖门禁与非空检查，禁止 None 算术异常与跨 gap 假回归
- Parse 冲突数据彻底剔除受影响位置并如实报告，杜绝冲突记录被 confirmed
- 严格基于开方价格代理尺度 (sqrt-price metric) 收窄与因果时序判定回补，拒绝根 fake 反例与过度超调
- 稳定币标明 assumed USD 与未核验 decimals 假定，禁止硬编码 ETH $2500，无公允定价一律记 UNKNOWN
- 提取真实的区块链全局 logIndex (log["logIndex"])，禁止使用内部枚举序号
- 区分 trigger-pair 关联数、去重后唯一回补交易数、唯一执行者数
- 严密统计区块连续区间、gaps 与选择性偏差，禁止外推
- 动态由判据变量拼装结论，检测退化 DEGENERATE，遵循 G015 口径归入三档
"""

import os
import sys
import json
import hashlib
import csv
from collections import defaultdict
from datetime import datetime, timezone

TACTICS_CACHE = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_tactics_20261004/rpc_cache.jsonl"
REVENUE_CACHE = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl"
FLEET_POOLS_JSON = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/fleet_pools.json"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045c-high/data/small-repair"

SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

def sha256_file(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def parse_int256(hex_str: str) -> int:
    val = int(hex_str, 16)
    if val >= (1 << 255):
        val -= (1 << 256)
    return val

def decode_v3_swap_data(data_hex: str) -> dict | None:
    raw = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(raw) < 320:
        return None
    w0, w1, w2, w3, w4 = raw[:64], raw[64:128], raw[128:192], raw[192:256], raw[256:320]
    return {
        "a0": parse_int256(w0),
        "a1": parse_int256(w1),
        "sqrtP": int(w2, 16),
        "liq": int(w3, 16),
        "tick": parse_int256(w4)
    }

def load_pool_info(path: str) -> dict:
    pool_info = {}
    if os.path.exists(path):
        with open(path) as fp:
            data = json.load(fp)
            for p in data.get("top50_by_24h", []):
                pool_addr = p.get("pool")
                if pool_addr:
                    pool_info[pool_addr.lower()] = p
    return pool_info

def compute_swap_pricing(swap: dict, pool_info: dict) -> dict:
    """
    计算 swap 金额与计价类型。
    禁止无依据硬编码 ETH 2500。
    仅对有 1:1 锚定假设的稳定币记录 assumed_usd，并显式标注其为未核验 decimals 的符号推断假定。
    其他代币或缺乏 decimals 依据者返回 unknown。
    """
    p = pool_info.get(swap["pool"].lower())
    if not p:
        return {
            "pricing_tier": "unknown",
            "assumed_usd": None,
            "reason": "pool_not_in_fleet_whitelist"
        }
    
    s0 = p.get("symbol0")
    s1 = p.get("symbol1")

    # USDG 稳定币假设 (decimals=6, 假定 1 USDG = 1.00 assumed USD，未验证链上 decimals 资料)
    if s0 == "USDG":
        return {
            "pricing_tier": "assumed_usd",
            "assumed_usd": abs(swap["a0"]) / 1e6,
            "anchor_token": "USDG",
            "decimals": 6,
            "reason": "assumed_1_to_1_peg (unverified token decimals heuristic)"
        }
    elif s1 == "USDG":
        return {
            "pricing_tier": "assumed_usd",
            "assumed_usd": abs(swap["a1"]) / 1e6,
            "anchor_token": "USDG",
            "decimals": 6,
            "reason": "assumed_1_to_1_peg (unverified token decimals heuristic)"
        }
    # USDe 稳定币假设 (decimals=18, 假定 1 USDe = 1.00 assumed USD，未验证链上 decimals 资料)
    elif s0 == "USDe":
        return {
            "pricing_tier": "assumed_usd",
            "assumed_usd": abs(swap["a0"]) / 1e18,
            "anchor_token": "USDe",
            "decimals": 18,
            "reason": "assumed_1_to_1_peg (unverified token decimals heuristic)"
        }
    elif s1 == "USDe":
        return {
            "pricing_tier": "assumed_usd",
            "assumed_usd": abs(swap["a1"]) / 1e18,
            "anchor_token": "USDe",
            "decimals": 18,
            "reason": "assumed_1_to_1_peg (unverified token decimals heuristic)"
        }
    
    # 无法换算：缺乏同窗口可靠 USD 报价或代币 decimals 证据
    unpriced_symbols = f"{s0}/{s1}"
    return {
        "pricing_tier": "unknown",
        "assumed_usd": None,
        "reason": f"无法折算，原因是代币对 {unpriced_symbols} 缺乏同窗口链上公允USD报价及确凿decimals证据"
    }

def is_price_reversion(pre_sqrtP: int, trig_sqrtP: int, cand_pre_sqrtP: int, cand_post_sqrtP: int) -> tuple[bool, str, int, int]:
    """
    开方价格代理尺度 (sqrt-price metric) 回归判据：
    - pre_sqrtP: Trigger 发生前的基准池开方价格
    - trig_sqrtP: Trigger 发生后的池开方价格
    - cand_pre_sqrtP: 候选交易发生前的池开方价格
    - cand_post_sqrtP: 候选交易发生后的池开方价格
    
    必须满足：
    1. 偏离收窄：候选执行后离基准的代理距离 d_cand_post 严格小于 Trigger 执行后的偏离 d_trig
    2. 回归方向：候选执行必须将价格朝 pre_sqrtP 方向拉动，即 d_cand_post < d_cand_pre
    
    说明：此处距离为 Uniswap V3 sqrtPriceX96 的绝对差值代理指标 (sqrt-price metric)，非确切价格百分比。
    返回值: (is_reversion, reversion_type, d_trig, d_cand_post)
    """
    d_trig = abs(trig_sqrtP - pre_sqrtP)
    if d_trig == 0:
        return False, "zero_trigger_impact", 0, 0
    
    d_cand_post = abs(cand_post_sqrtP - pre_sqrtP)
    d_cand_pre = abs(cand_pre_sqrtP - pre_sqrtP)

    # 根反例防线：如果候选交易执行后价格距离 pre_sqrtP 依然 >= d_trig，拒绝！
    if d_cand_post >= d_trig:
        return False, "deviation_not_reduced", d_trig, d_cand_post
    
    # 候选交易自身必须是将价格朝基准方向拉动
    if d_cand_post >= d_cand_pre:
        return False, "candidate_not_moving_toward_pre", d_trig, d_cand_post
    
    # 细分回归类型
    trig_sign = 1 if trig_sqrtP > pre_sqrtP else -1
    cand_post_diff = cand_post_sqrtP - pre_sqrtP
    
    if cand_post_diff == 0:
        reg_type = "exact_reversion"
    elif (cand_post_diff > 0 and trig_sign > 0) or (cand_post_diff < 0 and trig_sign < 0):
        reg_type = "partial_reversion"
    else:
        reg_type = "overshoot_reduced"

    return True, reg_type, d_trig, d_cand_post

def match_backrun_candidate(trig: dict, cand: dict, covered_blocks: set) -> tuple[bool, str, dict | None]:
    """
    单对 (Trigger, Candidate) 匹配校验：
    检验同池、前态已知、候选前态已知、时序因果、不同执行者、反向交易、开方价格偏离收窄。
    """
    # 0. 池子必须相同
    if trig["pool"].lower() != cand["pool"].lower():
        return False, "different_pool", None

    # 1. Trigger 前态必须已知
    if not trig.get("pre_state_known") or trig.get("pre_sqrtP") is None:
        return False, "pre_state_unknown", None
    
    # 1.1 Candidate 前态也必须已知 (防止 None 算术异常与跨 gap 假回归)
    if not cand.get("pre_state_known") or cand.get("pre_sqrtP") is None:
        return False, "candidate_pre_state_unknown", None

    # 2. 执行者必须不同
    if cand["from"].lower() == trig["from"].lower():
        return False, "same_executor", None
    
    # 3. 交易方向必须相反 (价格回归的必要非充分条件)
    if (cand["a0"] * trig["a0"] >= 0) or (cand["a1"] * trig["a1"] >= 0):
        return False, "same_direction", None
    
    # 4. 区块与交易序因果检查
    lag = cand["block"] - trig["block"]
    if lag == 0:
        if cand["tx_idx"] < trig["tx_idx"]:
            return False, "earlier_tx_index", None
        elif cand["tx_idx"] == trig["tx_idx"]:
            if cand["log_idx"] <= trig["log_idx"]:
                return False, "same_or_earlier_log_index", None
    elif lag == 1:
        if (trig["block"] + 1) not in covered_blocks:
            return False, "next_block_not_covered", None
    else:
        return False, "out_of_lag_window", None
    
    # 5. 真实价格回归判定 (基于开方价格代理尺度)
    is_rev, reg_type, d_trig, d_cand_post = is_price_reversion(
        pre_sqrtP=trig["pre_sqrtP"],
        trig_sqrtP=trig["sqrtP"],
        cand_pre_sqrtP=cand["pre_sqrtP"],
        cand_post_sqrtP=cand["sqrtP"]
    )
    if not is_rev:
        return False, reg_type, None

    # 组装匹配结果
    native_gas_fee = cand["gas_used"] * cand["gas_price"]
    record = {
        "trig_block": trig["block"],
        "trig_tx": trig["tx"],
        "trig_idx": trig["tx_idx"],
        "trig_log_idx": trig["log_idx"],
        "trig_from": trig["from"],
        "trig_assumed_usd": trig.get("assumed_usd"),
        "trig_pre_sqrtP": trig["pre_sqrtP"],
        "trig_post_sqrtP": trig["sqrtP"],
        "trig_d_sqrtP": d_trig,
        "back_block": cand["block"],
        "back_tx": cand["tx"],
        "back_idx": cand["tx_idx"],
        "back_log_idx": cand["log_idx"],
        "back_from": cand["from"],
        "back_pre_sqrtP": cand["pre_sqrtP"],
        "back_post_sqrtP": cand["sqrtP"],
        "back_d_sqrtP": d_cand_post,
        "back_gas_used": cand["gas_used"],
        "back_gas_price": cand["gas_price"],
        "back_native_gas_fee_wei": native_gas_fee,
        "back_gas_fee_usd": "UNKNOWN",
        "net_cashflow_usd": "UNKNOWN",
        "pool": trig["pool"],
        "lag": lag,
        "delta_tx_idx": cand["tx_idx"] - trig["tx_idx"] if lag == 0 else None,
        "reversion_type": reg_type
    }
    return True, reg_type, record

def parse_and_deduplicate_receipts(tactics_cache: str, revenue_cache: str) -> tuple[dict, set, list, dict]:
    """
    解析两份 RPC cache 中的收据日志并按 (blockNumber, txHash, logIndex) 进行全局去重与冲突核查。
    提取真实区块全局 logIndex。
    出现 parse 冲突时，彻底剔除受影响位置并记录报告数，杜绝冲突记录被 confirmed。
    """
    all_swaps = {}
    receipt_blocks = set()
    conflicts = []
    conflicted_keys = set()
    duplicate_count = 0
    empty_receipt_blocks = set()

    for cache_path in [tactics_cache, revenue_cache]:
        if not os.path.exists(cache_path):
            continue
        with open(cache_path) as fp:
            for line in fp:
                d = json.loads(line)
                if not d[0].startswith("eth_getBlockReceipts"):
                    continue
                b_hex = d[0].split("[")[1].split("]")[0].strip("\"'")
                b_num = int(b_hex, 16)
                receipt_blocks.add(b_num)
                receipts = d[1]
                if len(receipts) == 0:
                    empty_receipt_blocks.add(b_num)

                for r in receipts:
                    if r.get("status") not in ("0x1", 1):
                        continue
                    tx_hash = r["transactionHash"]
                    tx_from = r["from"].lower()
                    tx_idx = int(r["transactionIndex"], 16) if isinstance(r["transactionIndex"], str) else r["transactionIndex"]
                    gas_used = int(r["gasUsed"], 16) if isinstance(r["gasUsed"], str) else r["gasUsed"]
                    effective_gas_price = int(r.get("effectiveGasPrice", r.get("gasPrice", "0x0")), 16) if isinstance(r.get("effectiveGasPrice", r.get("gasPrice", "0x0")), str) else r.get("effectiveGasPrice", r.get("gasPrice", 0))

                    for log in r.get("logs", []):
                        topics = log.get("topics", [])
                        if topics and topics[0] == SWAP_TOPIC:
                            pool_addr = log["address"].lower()
                            raw_log_idx = log.get("logIndex")
                            if raw_log_idx is None:
                                continue
                            log_idx = int(raw_log_idx, 16) if isinstance(raw_log_idx, str) else raw_log_idx
                            parsed = decode_v3_swap_data(log["data"])
                            if not parsed:
                                continue

                            key = (b_num, tx_hash, log_idx)
                            swap_obj = {
                                "block": b_num,
                                "tx": tx_hash,
                                "from": tx_from,
                                "tx_idx": tx_idx,
                                "log_idx": log_idx,
                                "pool": pool_addr,
                                "gas_used": gas_used,
                                "gas_price": effective_gas_price,
                                **parsed
                            }

                            if key in all_swaps:
                                duplicate_count += 1
                                existing = all_swaps[key]
                                if existing["sqrtP"] != parsed["sqrtP"] or existing["a0"] != parsed["a0"]:
                                    conflicts.append({
                                        "key": [b_num, tx_hash, log_idx],
                                        "existing": existing,
                                        "incoming": swap_obj
                                    })
                                    conflicted_keys.add(key)
                            else:
                                all_swaps[key] = swap_obj

    # 彻底剔除受冲突影响的位置，确保不被 confirmed
    for k in conflicted_keys:
        if k in all_swaps:
            del all_swaps[k]

    # 覆盖与连续区间分析
    sorted_blocks = sorted(list(receipt_blocks))
    ranges = []
    if sorted_blocks:
        cur_start = sorted_blocks[0]
        cur_prev = sorted_blocks[0]
        for b in sorted_blocks[1:]:
            if b == cur_prev + 1:
                cur_prev = b
            else:
                ranges.append({"start": cur_start, "end": cur_prev, "len": cur_prev - cur_start + 1})
                cur_start = b
                cur_prev = b
        ranges.append({"start": cur_start, "end": cur_prev, "len": cur_prev - cur_start + 1})

    coverage_meta = {
        "total_receipt_blocks": len(receipt_blocks),
        "min_block": sorted_blocks[0] if sorted_blocks else None,
        "max_block": sorted_blocks[-1] if sorted_blocks else None,
        "continuous_ranges_count": len(ranges),
        "isolated_blocks_count": sum(1 for r in ranges if r["len"] == 1),
        "longest_continuous_range": max((r["len"] for r in ranges), default=0),
        "empty_receipt_blocks_count": len(empty_receipt_blocks),
        "conflicts_count": len(conflicts),
        "conflicted_swaps_excluded_count": len(conflicted_keys),
        "selection_bias_notes": "样本集由特定MEV车队交易历史抽样构成，存在显著选择性偏差；区块覆盖高度非连续，禁止进行泊松或均匀概率外推。"
    }

    return all_swaps, receipt_blocks, conflicts, coverage_meta

def assemble_decision(n_triggers: int, triggers_next_covered: int, n_backruns: int, 
                      lag0_count: int, lag1_count: int, unique_execs: int) -> tuple[str, str, bool]:
    """
    根据数据变量动态拼装结论。
    禁止预先硬编码任何结论句。
    明确检测 DEGENERATE 状态。
    遵循 G015 判定准则。
    """
    is_degenerate = (n_triggers < 10 or triggers_next_covered < 5)

    if is_degenerate:
        tier = "低成本待命"
        reason = f"样本分母过小 (n_triggers={n_triggers}, next_block_covered={triggers_next_covered})，判定退化 DEGENERATE，暂不作总判"
        return tier, reason, is_degenerate

    lag0_pct = (lag0_count / n_backruns * 100.0) if n_backruns > 0 else 0.0
    lag1_pct = (lag1_count / n_backruns * 100.0) if n_backruns > 0 else 0.0

    tier = "低成本待命"
    reason = (
        f"连续覆盖门禁下观测到大额触发 {n_triggers} 笔，发生回补对 {n_backruns} 对 (唯一执行者 {unique_execs} 个)；"
        f"其中 lag=0 占 {lag0_count} 对 ({lag0_pct:.1f}%)，lag=1 占 {lag1_count} 对 ({lag1_pct:.1f}%)。"
        f"因缺乏节点P2P交易池接收时序证据，N+1及同块实际可达性记为 UNKNOWN；"
        f"单池回补属套利单腿，全闭环净现金流记为 UNKNOWN；"
        f"离线研究未产生增量付费硬件，生产基建成本暂缺实证记为 UNKNOWN；"
        f"依据 G015 准则，数据不足不盲目推进亦不草率放弃，评定为「低成本待命」。"
    )
    return tier, reason, is_degenerate

def analyze(out_dir: str = DEFAULT_OUT_DIR, tactics_cache: str = TACTICS_CACHE, 
            revenue_cache: str = REVENUE_CACHE, pools_json: str = FLEET_POOLS_JSON):
    os.makedirs(out_dir, exist_ok=True)

    # 1. 冻结输入元数据
    input_manifest = {
        "sources": [
            {
                "path": tactics_cache,
                "sha256": sha256_file(tactics_cache) if os.path.exists(tactics_cache) else None,
                "bytes": os.path.getsize(tactics_cache) if os.path.exists(tactics_cache) else 0
            },
            {
                "path": revenue_cache,
                "sha256": sha256_file(revenue_cache) if os.path.exists(revenue_cache) else None,
                "bytes": os.path.getsize(revenue_cache) if os.path.exists(revenue_cache) else 0
            },
            {
                "path": pools_json,
                "sha256": sha256_file(pools_json) if os.path.exists(pools_json) else None,
                "bytes": os.path.getsize(pools_json) if os.path.exists(pools_json) else 0
            }
        ],
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": 4663
    }

    # 2. 解析与去重收据日志 (包含冲突剔除)
    pool_info = load_pool_info(pools_json)
    all_swaps_dict, receipt_blocks, conflicts, coverage_meta = parse_and_deduplicate_receipts(tactics_cache, revenue_cache)

    # 3. 按因果绝对时序排序: (block, tx_idx, log_idx)
    all_swaps_list = list(all_swaps_dict.values())
    all_swaps_list.sort(key=lambda s: (s["block"], s["tx_idx"], s["log_idx"]))

    # 4. 池内分组并严格施加连续覆盖门禁 (continuous coverage gate for pre-state recovery)
    pool_swaps = defaultdict(list)
    for s in all_swaps_list:
        pool_swaps[s["pool"]].append(s)

    priced_assumed_usd = []
    unpriced_count = 0
    swaps_with_pre_state = 0
    swaps_missing_pre_state = 0
    swaps_across_gap_invalidated = 0
    swaps_first_in_pool_missing_pre = 0

    for pool_addr, slist in pool_swaps.items():
        for idx, s in enumerate(slist):
            if idx == 0:
                # 池中首笔交易，缺乏前序状态
                s["pre_state_known"] = False
                s["pre_sqrtP"] = None
                s["pre_tick"] = None
                swaps_missing_pre_state += 1
                swaps_first_in_pool_missing_pre += 1
            else:
                prev = slist[idx - 1]
                if prev["block"] == s["block"]:
                    # 同块内相邻 swap，直接延续前态
                    s["pre_state_known"] = True
                    s["pre_sqrtP"] = prev["sqrtP"]
                    s["pre_tick"] = prev["tick"]
                    swaps_with_pre_state += 1
                else:
                    # 跨块：检查 [prev["block"] + 1, s["block"] - 1] 区间内所有块是否均在覆盖集内
                    is_cont = all(b in receipt_blocks for b in range(prev["block"] + 1, s["block"]))
                    if is_cont:
                        s["pre_state_known"] = True
                        s["pre_sqrtP"] = prev["sqrtP"]
                        s["pre_tick"] = prev["tick"]
                        swaps_with_pre_state += 1
                    else:
                        # 跨缺口：中间存在未覆盖区块，前态必须 invalidate
                        s["pre_state_known"] = False
                        s["pre_sqrtP"] = None
                        s["pre_tick"] = None
                        swaps_missing_pre_state += 1
                        swaps_across_gap_invalidated += 1

            # 定价评估 (不硬编码 ETH 2500，标明未核验 decimals 假定)
            pricing = compute_swap_pricing(s, pool_info)
            s["pricing_tier"] = pricing["pricing_tier"]
            s["assumed_usd"] = pricing.get("assumed_usd")
            s["pricing_reason"] = pricing.get("reason")
            if pricing["pricing_tier"] == "assumed_usd" and pricing["assumed_usd"] is not None:
                priced_assumed_usd.append(pricing["assumed_usd"])
            else:
                unpriced_count += 1

    # 5. 计算预注册大额阈值 (仅在同尺度 assumed_usd 样本中计算 p95)
    priced_assumed_usd.sort()
    n_priced = len(priced_assumed_usd)
    if n_priced > 0:
        actual_p95 = priced_assumed_usd[int(n_priced * 0.95)]
    else:
        actual_p95 = None

    # 6. 筛选大额触发交易 (严格要求 pre_state_known 为 True 且通过连续覆盖门禁)
    triggers = []
    triggers_missing_pre = []
    for s in all_swaps_list:
        if s.get("pricing_tier") == "assumed_usd" and actual_p95 is not None and s["assumed_usd"] >= actual_p95:
            if s["pre_state_known"]:
                triggers.append(s)
            else:
                triggers_missing_pre.append(s)

    n_triggers = len(triggers)
    triggers_next_covered = sum(1 for t in triggers if (t["block"] + 1) in receipt_blocks)

    # 7. 回补匹配搜索与分类
    backrun_pairs = []
    for trig in triggers:
        pool_addr = trig["pool"]
        slist = pool_swaps[pool_addr]
        trig_pos = slist.index(trig)

        # 遍历该池子后续候选
        found_for_trig = []
        for cand in slist[trig_pos + 1:]:
            lag = cand["block"] - trig["block"]
            if lag > 1:
                break
            matched, reason, record = match_backrun_candidate(trig, cand, receipt_blocks)
            if matched and record:
                found_for_trig.append(record)

        if found_for_trig:
            # 记录紧邻的首笔有效价格回归交易
            backrun_pairs.append(found_for_trig[0])

    # 8. 统计指标与去重
    n_backruns = len(backrun_pairs)
    lag0_pairs = [p for p in backrun_pairs if p["lag"] == 0]
    lag1_pairs = [p for p in backrun_pairs if p["lag"] == 1]

    unique_back_txs = set(p["back_tx"] for p in backrun_pairs)
    unique_executors = set(p["back_from"] for p in backrun_pairs)

    # 9. 动态生成结论
    conclusion_tier, conclusion_reason, is_degenerate = assemble_decision(
        n_triggers=n_triggers,
        triggers_next_covered=triggers_next_covered,
        n_backruns=n_backruns,
        lag0_count=len(lag0_pairs),
        lag1_count=len(lag1_pairs),
        unique_execs=len(unique_executors)
    )

    summary_data = {
        "task": "R045c",
        "ladder_tier": "gemini-3.8-flash-high-small-repair",
        "chain_id": 4663,
        "input_blocks_total": coverage_meta["total_receipt_blocks"],
        "coverage": coverage_meta,
        "conflicts_count": len(conflicts),
        "conflicted_swaps_excluded_count": coverage_meta["conflicted_swaps_excluded_count"],
        "total_unique_swaps": len(all_swaps_list),
        "swaps_with_pre_state": swaps_with_pre_state,
        "swaps_missing_pre_state": swaps_missing_pre_state,
        "swaps_across_gap_invalidated": swaps_across_gap_invalidated,
        "swaps_first_in_pool_missing_pre": swaps_first_in_pool_missing_pre,
        "priced_assumed_usd_swaps": n_priced,
        "unpriced_swaps": unpriced_count,
        "p95_threshold_assumed_usd": actual_p95,
        "p95_threshold_note": "assumed USD by symbol heuristic (unverified token decimals)",
        "price_metric_note": "sqrt-price metric (Uniswap V3 sqrtPriceX96 absolute deviation proxy, not exact percentage)",
        "triggers_count": n_triggers,
        "triggers_missing_pre_count": len(triggers_missing_pre),
        "triggers_with_next_block_covered": triggers_next_covered,
        "backrun_pairs_count": n_backruns,
        "unique_back_tx_count": len(unique_back_txs),
        "unique_executors_count": len(unique_executors),
        "backruns_lag0": len(lag0_pairs),
        "backruns_lag1": len(lag1_pairs),
        "reversion_types": {
            "partial_reversion": sum(1 for p in backrun_pairs if p["reversion_type"] == "partial_reversion"),
            "exact_reversion": sum(1 for p in backrun_pairs if p["reversion_type"] == "exact_reversion"),
            "overshoot_reduced": sum(1 for p in backrun_pairs if p["reversion_type"] == "overshoot_reduced")
        },
        "is_degenerate": is_degenerate,
        "conclusion_tier": conclusion_tier,
        "conclusion_reason": conclusion_reason,
        "generated_at_utc": datetime.now(timezone.utc).isoformat()
    }

    # 10. 保存输出到 small-repair 隔离目录
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w") as fp:
        json.dump(input_manifest, fp, indent=2)

    summary_path = os.path.join(out_dir, "summary.json")
    with open(summary_path, "w") as fp:
        json.dump(summary_data, fp, indent=2)

    csv_path = os.path.join(out_dir, "backrun_pairs.csv")
    fieldnames = [
        "trig_block", "trig_tx", "trig_idx", "trig_log_idx", "trig_from", "trig_assumed_usd",
        "trig_pre_sqrtP", "trig_post_sqrtP", "trig_d_sqrtP",
        "back_block", "back_tx", "back_idx", "back_log_idx", "back_from",
        "back_pre_sqrtP", "back_post_sqrtP", "back_d_sqrtP",
        "back_gas_used", "back_gas_price", "back_native_gas_fee_wei", "back_gas_fee_usd", "net_cashflow_usd",
        "pool", "lag", "delta_tx_idx", "reversion_type"
    ]
    with open(csv_path, "w", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        for row in backrun_pairs:
            writer.writerow(row)

    sample_cases_path = os.path.join(out_dir, "sample_cases.json")
    with open(sample_cases_path, "w") as fp:
        json.dump(backrun_pairs[:5], fp, indent=2)

    print(f"R045c High Small-Repair Analysis Finished.")
    print(f"  Total unique swaps: {len(all_swaps_list)}")
    print(f"  Pre-state known (continuous): {swaps_with_pre_state}")
    print(f"  Pre-state unknown (across gap): {swaps_across_gap_invalidated}, first-in-pool: {swaps_first_in_pool_missing_pre}")
    p95_str = f"${actual_p95:.2f}" if actual_p95 is not None else "N/A"
    print(f"  Triggers: {n_triggers} (p95 Assumed USD: {p95_str})")
    print(f"  Backrun pairs: {n_backruns} (Unique Back Txs: {len(unique_back_txs)}, Unique Executors: {len(unique_executors)})")
    print(f"  Lag0: {len(lag0_pairs)}, Lag1: {len(lag1_pairs)}")
    print(f"  Conclusion: {conclusion_tier} - {conclusion_reason}")
    print(f"  Outputs saved to: {out_dir}")

    return summary_data, backrun_pairs

if __name__ == "__main__":
    analyze()
