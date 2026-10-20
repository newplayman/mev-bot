#!/usr/bin/env python3
"""
analyze_summary.py:
汇总 l1_rows.jsonl 生成报告表 a, 表 b，并输出判定指标。
"""
import os
import sys
import json
from collections import Counter, defaultdict

def main():
    rows_path = "l1_rows.jsonl"
    if not os.path.exists(rows_path):
        print("未找到 l1_rows.jsonl")
        return

    with open(rows_path, "r", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]

    print(f"[*] 读取 l1_rows.jsonl 共 {len(rows)} 行")

    # 按协议分组
    proto_rows = defaultdict(list)
    for r in rows:
        proto_rows[r["protocol"]].append(r)

    for proto, p_rows in proto_rows.items():
        print(f"\n==========================================")
        print(f"协议: {proto} (共 {len(p_rows)} 笔)")
        print(f"==========================================")

        calm = [r for r in p_rows if not r.get("is_burst")]
        burst = [r for r in p_rows if r.get("is_burst")]

        print(f"平静日笔数: {len(calm)}, 爆发日笔数: {len(burst)}")

        # 清算人集中度
        liq_counts = Counter([r.get("liquidator", "").lower() for r in p_rows])
        liq_gross = defaultdict(float)
        for r in p_rows:
            l = r.get("liquidator", "").lower()
            liq_gross[l] += r.get("gross_bonus_usd", 0.0)

        total_gross = sum(liq_gross.values())
        top_liq, top_cnt = liq_counts.most_common(1)[0]
        top_gross_liq, top_g_val = sorted(liq_gross.items(), key=lambda x: x[1], reverse=True)[0]

        print(f"不同清算人数: {len(liq_counts)}")
        print(f"头号清算人 (按笔数): {top_liq} ({top_cnt}/{len(p_rows)}, {top_cnt/len(p_rows)*100:.1f}%)")
        print(f"头号清算人 (按Gross): {top_gross_liq} (${top_g_val:.2f}/{total_gross:.2f}, {top_g_val/total_gross*100 if total_gross>0 else 0:.1f}%)")

        # 表 b：分类分布与金额
        classes = ["SELF_UPDATE", "PRE_BLOCK", "SAME_BLOCK_PUSH", "IN_BLOCK_UNEXPLAINED", "HEALTHY_PRICE_UNCHANGED", "UNKNOWN"]
        print(f"\n--- 分类分布 (平静日 vs 爆发日) ---")
        print(f"{'类别':<24} | {'平静日笔数':<10} | {'平静日Net($)':<14} | {'爆发日笔数':<10} | {'爆发日Net($)':<14}")
        print("-" * 80)

        calm_total_net = sum([r.get("net_est_usd", 0.0) for r in calm])
        pre_block_ge_2_calm_net = 0.0

        for c in classes:
            c_calm = [r for r in calm if r.get("trigger_class") == c]
            c_burst = [r for r in burst if r.get("trigger_class") == c]
            net_c = sum([r.get("net_est_usd", 0.0) for r in c_calm])
            net_b = sum([r.get("net_est_usd", 0.0) for r in c_burst])
            print(f"{c:<24} | {len(c_calm):<10} | {net_c:<14.4f} | {len(c_burst):<10} | {net_b:<14.4f}")

            if c == "PRE_BLOCK":
                ge_2 = [r for r in c_calm if (r.get("window_blocks") or 0) >= 2]
                pre_block_ge_2_calm_net = sum([r.get("net_est_usd", 0.0) for r in ge_2])

        # PRE_BLOCK window_blocks 分布
        pre_rows = [r for r in p_rows if r.get("trigger_class") == "PRE_BLOCK"]
        if pre_rows:
            bins = {"=1": 0, "2-5": 0, "6-30": 0, "31-300": 0, ">300": 0}
            lags = {"0": 0, "1-4": 0, "5-29": 0, "30-299": 0, ">=300": 0}
            for r in pre_rows:
                w = r.get("window_blocks") or 0
                lag = r.get("winner_lag_blocks") or 0
                if w == 1:
                    bins["=1"] += 1
                elif 2 <= w <= 5:
                    bins["2-5"] += 1
                elif 6 <= w <= 30:
                    bins["6-30"] += 1
                elif 31 <= w <= 300:
                    bins["31-300"] += 1
                else:
                    bins[">300"] += 1

                if lag == 0:
                    lags["0"] += 1
                elif 1 <= lag <= 4:
                    lags["1-4"] += 1
                elif 5 <= lag <= 29:
                    lags["5-29"] += 1
                elif 30 <= lag <= 299:
                    lags["30-299"] += 1
                else:
                    lags[">=300"] += 1

            print(f"\n--- PRE_BLOCK window_blocks 分布 (共 {len(pre_rows)} 笔) ---")
            print(f"  =1: {bins['=1']}, 2-5: {bins['2-5']}, 6-30: {bins['6-30']}, 31-300: {bins['31-300']}, >300: {bins['>300']}")
            print(f"--- 赢家滞后块数分布 ---")
            print(f"  0块: {lags['0']}, 1-4块: {lags['1-4']}, 5-29块: {lags['5-29']}, 30-299块: {lags['30-299']}, >=300块: {lags['>=300']}")

        # 核心判定指标
        # 平静日口径：平静日合计 ÷ 27 个平静日
        daily_pre_2_net = pre_block_ge_2_calm_net / 27.0
        share_calm_net = (pre_block_ge_2_calm_net / calm_total_net * 100) if calm_total_net > 0 else 0.0

        print(f"\n--- 核心判定指标核算 ---")
        print(f"  非 SELF_UPDATE 且 window_blocks >= 2 平静日净额: ${pre_block_ge_2_calm_net:.4f}")
        print(f"  折合每日 (÷ 27 天): ${daily_pre_2_net:.4f} USDC/天 (门槛: >= 150 USDC/天)")
        print(f"  占该协议平静日总净额比例: {share_calm_net:.2f}% (门槛: >= 30%)")
        print(f"  清算人数量: {len(liq_counts)} (门槛: >= 3)")
        print(f"  头号清算人份额: {top_cnt/len(p_rows)*100:.1f}% (门槛: < 60%)")

        passed = (daily_pre_2_net >= 150.0 and share_calm_net >= 30.0 and len(liq_counts) >= 3 and (top_cnt/len(p_rows) < 0.6))
        print(f"  判定结果: {'CANDIDATE' if passed else 'FAIL (不满足机会条件)'}")

if __name__ == "__main__":
    main()
