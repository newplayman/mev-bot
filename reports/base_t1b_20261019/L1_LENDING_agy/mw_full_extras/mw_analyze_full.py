#!/usr/bin/env python3
"""mw_analyze_full.py: 对 l1_rows_moonwell_full.jsonl 计算报告所需全部统计（只读）。输出 JSON + 文本表。"""
import json
import sys
import collections
import os

D = sys.argv[1] if len(sys.argv) > 1 else "."
rows = [json.loads(l) for l in open(os.path.join(D, "l1_rows_moonwell_full.jsonl")) if l.strip()]
prev = [json.loads(l) for l in open(os.path.join(D, "l1_rows_prev_final_0424.jsonl")) if l.strip()]
old_mw = {(r["tx_hash"], r["log_index"]): r for r in prev if r["protocol"] == "Moonwell"}
CALM_DAYS = 27
CLASSES = ["SELF_UPDATE", "PRE_BLOCK", "SAME_BLOCK_PUSH", "IN_BLOCK_UNEXPLAINED", "HEALTHY_PRICE_UNCHANGED", "UNKNOWN"]


def net(r):
    return r["net_est_usd"] if r.get("net_est_usd") is not None else 0.0


def netl(r):
    return r["net_liq_usd"] if r.get("net_liq_usd") is not None else 0.0


out = {}
print(f"总行数 {len(rows)}; 不同 tx {len({r['tx_hash'] for r in rows})}; 金额缺失(fin FAILED) {sum(1 for r in rows if r.get('net_est_usd') is None)}")
print()
print("## 四分类 × 平静/爆发（笔数 | 净额 net_est(spec) | 净额 net_liq(清算人实收) | gross(spec)）")
print("| 类别 | 平静日笔数 | 平静日 net_est | 平静日 net_liq | 平静日 gross | 爆发日笔数 | 爆发日 net_est | 爆发日 net_liq | 爆发日 gross | 合计笔数 | 合计 net_est |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
tot = collections.defaultdict(float)
tab = {}
for c in CLASSES:
    rc = [r for r in rows if r["trigger_class"] == c]
    cal = [r for r in rc if not r["is_burst"]]
    bur = [r for r in rc if r["is_burst"]]
    vals = [len(cal), sum(net(r) for r in cal), sum(netl(r) for r in cal), sum((r.get("gross_bonus_usd") or 0) for r in cal),
            len(bur), sum(net(r) for r in bur), sum(netl(r) for r in bur), sum((r.get("gross_bonus_usd") or 0) for r in bur),
            len(rc), sum(net(r) for r in rc)]
    tab[c] = vals
    for i, v in enumerate(vals):
        tot[i] += v
    print(f"| {c} | {vals[0]} | {vals[1]:,.2f} | {vals[2]:,.2f} | {vals[3]:,.2f} | {vals[4]} | {vals[5]:,.2f} | {vals[6]:,.2f} | {vals[7]:,.2f} | {vals[8]} | {vals[9]:,.2f} |")
print(f"| **合计** | {int(tot[0])} | {tot[1]:,.2f} | {tot[2]:,.2f} | {tot[3]:,.2f} | {int(tot[4])} | {tot[5]:,.2f} | {tot[6]:,.2f} | {tot[7]:,.2f} | {int(tot[8])} | {tot[9]:,.2f} |")
out["class_table"] = tab

# PRE_BLOCK window 分布
pre = [r for r in rows if r["trigger_class"] == "PRE_BLOCK"]


def bucket(w):
    if w is None:
        return "None"
    if w == 1:
        return "=1"
    if 2 <= w <= 5:
        return "2-5"
    if 6 <= w <= 30:
        return "6-30"
    if 31 <= w <= 300:
        return "31-300"
    if w >= 1800:
        return ">300 且 =1800(上限)"
    return "301-1799"


print()
print("## PRE_BLOCK window_blocks 分布")
print("| 档位 | 笔数 | 其中平静日笔数 | 总 net_est | 平静日 net_est | net>0 笔数 | 平静日 net_liq |")
print("|---|---|---|---|---|---|---|")
order = ["=1", "2-5", "6-30", "31-300", "301-1799", ">300 且 =1800(上限)", "None"]
bk = collections.defaultdict(list)
for r in pre:
    bk[bucket(r["window_blocks"])].append(r)
btab = {}
for b in order:
    rs = bk.get(b, [])
    cal = [r for r in rs if not r["is_burst"]]
    btab[b] = [len(rs), len(cal), sum(net(r) for r in rs), sum(net(r) for r in cal), sum(1 for r in rs if net(r) > 0), sum(netl(r) for r in cal)]
    v = btab[b]
    print(f"| {b} | {v[0]} | {v[1]} | {v[2]:,.2f} | {v[3]:,.2f} | {v[4]} | {v[5]:,.2f} |")
out["bucket_table"] = btab

# window>=2 非 SELF_UPDATE 子集
sub = [r for r in rows if r["trigger_class"] != "SELF_UPDATE" and r.get("window_blocks") is not None and r["window_blocks"] >= 2]
sub_cal = [r for r in sub if not r["is_burst"]]
mw_cal_all = sum(net(r) for r in rows if not r["is_burst"])
sub_cal_net = sum(net(r) for r in sub_cal)
sub_cal_netl = sum(netl(r) for r in sub_cal)
sub_cal_pos = sum(max(0.0, net(r)) for r in sub_cal)
liqs = collections.Counter(r["liquidator"] for r in sub_cal)
liqs_tx = collections.Counter(r["tx_from"] for r in sub_cal)
liq_net = collections.defaultdict(float)
for r in sub_cal:
    liq_net[r["liquidator"]] += max(0.0, net(r))
top_cnt_share = (liqs.most_common(1)[0][1] / len(sub_cal)) if sub_cal else 0
top_net_share = (max(liq_net.values()) / sub_cal_pos) if sub_cal_pos > 0 else 0
daily = sub_cal_net / CALM_DAYS
share = (sub_cal_net / mw_cal_all) if mw_cal_all > 0 else None
cond = {
    "A_daily>=150": daily >= 150,
    "B_share>=30%": (share is not None and share >= 0.30),
    "C_liquidators>=3": len(liqs) >= 3,
    "D_top_share<60%": (top_cnt_share < 0.60 and top_net_share < 0.60),
}
verdict = "CANDIDATE" if all(cond.values()) else "FAIL"
print()
print("## window>=2 且非 SELF_UPDATE 子集（Moonwell 单独判定）")
print(f"子集总笔数 {len(sub)}（平静日 {len(sub_cal)}，爆发日 {len(sub) - len(sub_cal)}）")
print(f"平静日 net_est 合计 {sub_cal_net:,.2f} -> 日均(/27) {daily:,.4f} USDC/天 (门槛>=150)")
print(f"  敏感性: 仅计正净额 {sub_cal_pos:,.2f} -> 日均 {sub_cal_pos / CALM_DAYS:,.4f}; net_liq(扣协议 3% 分成) 合计 {sub_cal_netl:,.2f} -> 日均 {sub_cal_netl / CALM_DAYS:,.4f}")
print(f"Moonwell 平静日全类别 net_est 合计 {mw_cal_all:,.2f}；子集占比 {share if share is None else format(share, '.2%')}（门槛>=30%）")
print(f"不同清算人(liquidator 字段) {len(liqs)}；tx_from 发送者 {len(liqs_tx)}；头号清算人笔数份额 {top_cnt_share:.1%}；正净额份额 {top_net_share:.1%}")
print("条件:", cond, "=> 判定", verdict)
out["subset"] = dict(n=len(sub), n_cal=len(sub_cal), cal_net=sub_cal_net, daily=daily, cal_pos=sub_cal_pos, cal_netl=sub_cal_netl,
                     mw_cal_all=mw_cal_all, share=share, n_liq=len(liqs), n_sender=len(liqs_tx), top_cnt=top_cnt_share, top_net=top_net_share, cond=cond, verdict=verdict)

# 敏感：把 SAME_BLOCK_PUSH 等 window=None 的（其实 window=1 语义）不计入子集；列出子集中 net>0 的笔
print()
print("## 子集（window>=2，平静日）按 net_est 降序 Top 10")
print("| # | tx_hash | 日期 | 类别 | window | repay_usd | gross | gas | net_est | net_liq | 清算人 |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
for i, r in enumerate(sorted(sub_cal, key=lambda x: -net(x))[:10]):
    print(f"| {i + 1} | {r['tx_hash']} | {r['day_utc']} | {r['trigger_class']} | {r['window_blocks']} | {r.get('repay_usd')} | {r.get('gross_bonus_usd')} | {r.get('gas_usd')} | {net(r):,.2f} | {netl(r):,.2f} | {r['liquidator'][:10]} |")

print()
print("## 全量（所有类别、含 SELF_UPDATE/爆发日）按 net_est 降序 Top 10")
print("| # | tx_hash | 日期 | 类别 | window | repay_usd | gross | gas | net_est | net_liq | 清算人 |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
for i, r in enumerate(sorted(rows, key=lambda x: -net(x))[:10]):
    print(f"| {i + 1} | {r['tx_hash']} | {r['day_utc']} | {r['trigger_class']} | {r.get('window_blocks')} | {r.get('repay_usd')} | {r.get('gross_bonus_usd')} | {r.get('gas_usd')} | {net(r):,.2f} | {netl(r):,.2f} | {r['liquidator'][:10]} |")
out["top10"] = [r["tx_hash"] for r in sorted(rows, key=lambda x: -net(x))[:10]]

# 其它统计
print()
print("## 其它")
ir = [r["incentive_ratio"] for r in rows if r.get("incentive_ratio")]
print(f"incentive_ratio(seized/repay) min/median/max: {min(ir):.4f} / {sorted(ir)[len(ir) // 2]:.4f} / {max(ir):.4f}; 偏离 1.10±0.01 的笔数 {sum(1 for x in ir if abs(x - 1.10) > 0.01)}")
print("liq_tokens_src:", collections.Counter(r.get("liq_tokens_src") for r in rows))
print("UNKNOWN 原因:", [r["trigger_reason"][:120] for r in rows if r["trigger_class"] == "UNKNOWN"][:10])
print("non_monotonic 笔数:", sum(1 for r in rows if r.get("non_monotonic")))
print("按日笔数/净额(全类别):")
dd = collections.defaultdict(lambda: [0, 0.0])
for r in rows:
    dd[r["day_utc"]][0] += 1
    dd[r["day_utc"]][1] += net(r)
for d in sorted(dd):
    print(f"  {d} n={dd[d][0]} net={dd[d][1]:,.2f}{'  [爆发日]' if d in ('2026-10-08', '2026-10-15') else ''}")
sb = [r for r in rows if r["trigger_class"] == "SAME_BLOCK_PUSH"]
print("SAME_BLOCK_PUSH 明细: ", [(r["tx_hash"][:12], r["day_utc"], r["push_info"].get("gap"), r["push_info"].get("push_tx_to"), r["push_info"].get("push_selector"), net(r)) for r in sb])
su = [r for r in rows if r["trigger_class"] == "SELF_UPDATE"]
print("SELF_UPDATE 明细: ", [(r["tx_hash"][:12], r["day_utc"], r["tx_to"][:10], round(net(r), 2)) for r in su][:30])
print("liquidator 全量 Top5:", collections.Counter(r["liquidator"] for r in rows).most_common(5))

# 新旧 58 行对比
print()
print("## 新旧 58 行对比")
new_by = {(r["tx_hash"], r["log_index"]): r for r in rows}
same = 0
diffs = []
sum_old = sum_new = 0.0
for k, o in old_mw.items():
    n = new_by.get(k)
    if not n:
        continue
    sum_old += o["net_est_usd"]
    sum_new += net(n)
    if n["trigger_class"] == o["trigger_class"]:
        same += 1
    else:
        diffs.append((k[0][:12], o["trigger_class"], n["trigger_class"]))
print(f"58 行 trigger_class 一致 {same}/{len(old_mw)}; 不一致 {diffs}")
print(f"58 行 net_est 合计 旧 {sum_old:,.2f} -> 新 {sum_new:,.2f}")
bw = [(k[0][:12], o["window_blocks"], new_by[k].get("window_blocks")) for k, o in old_mw.items() if k in new_by and o.get("window_blocks") != new_by[k].get("window_blocks")]
print("window_blocks 不一致:", bw)
json.dump(out, open(os.path.join(D, "mw_analysis_summary.json"), "w"), indent=1, default=str)
