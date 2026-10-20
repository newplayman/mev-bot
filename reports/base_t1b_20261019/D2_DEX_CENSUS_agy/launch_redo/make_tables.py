#!/usr/bin/env python3
"""make_tables.py - prints report tables (markdown) strictly from the result files in this directory.
Run:  python3 make_tables.py > tables.md
Nothing here is typed in by hand; every number is read from summary*.json / spread_*.json* / classify_summary*.json /
top_pools*.json / targets*.json / rpc_log.jsonl / bset_proxy.json etc. Missing files are reported as MISSING, never filled in.
"""
import collections
import json
import statistics
from pathlib import Path

H = Path(__file__).resolve().parent


def J(name):
    p = H / name
    return json.loads(p.read_text()) if p.exists() else None


def JL(name):
    p = H / name
    return [json.loads(ln) for ln in p.open()] if p.exists() else None


def fm(x, f="{:,.2f}", na="n/a"):
    return na if x is None else f.format(x)


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


ROWS = [("循环套利笔数（唯一 tx）", "cyclic_txs", "{:,}"), ("  其中已定价", "priced", "{:,}"),
        ("  其中 suspect/lp_op 剔除", "suspect_excluded", "{:,}"), ("  其中未定价", "unpriced", "{:,}"),
        ("计入统计笔数 (priced 且非 suspect)", "clean_n", "{:,}"),
        ("毛利合计 USD", "gross_usd", "{:,.2f}"), ("gas 合计 USD", "gas_usd", "{:,.2f}"),
        ("净利合计 USD (剔除 suspect/lp_op)", "net_usd", "{:,.2f}"), ("净利>0 笔数", "net_positive_txs", "{:,}"),
        ("优先费/毛利 中位", "priority_fee_ratio_median", "pct"), ("优先费/毛利 p25", "priority_fee_ratio_p25", "pct"),
        ("优先费/毛利 p75", "priority_fee_ratio_p75", "pct"),
        ("同块比例 (分母=全部循环 tx)", "same_block_ratio_all_cyclic", "pct"),
        ("不同 bot 合约数 (计入统计)", "distinct_bot_contracts_clean", "{:,}"),
        ("不同 bot 合约数 (全部循环 tx)", "distinct_bot_contracts_all", "{:,}"),
        ("不同 EOA 数 (全部循环 tx)", "distinct_eoas_all", "{:,}"),
        ("头号 bot 毛利份额", "top1_share_gross", "pct"), ("头号 bot 笔数份额", "top1_share_txcount", "pct")]


def cmp_table(title, sfile, tfile, cfile, tgtfile):
    s = J(sfile)
    print(f"## {title}\n")
    if not s:
        print(f"MISSING {sfile}\n")
        return
    tp = J(tfile)
    tg = J(tgtfile)
    cs = s["classify_summary"]
    if tp:
        n = len(tp["pools"])
        w1 = sum(p["swaps_0_6h"] for p in tp["pools"])
        w2 = sum((p.get("swaps_24_30h") or 0) for p in tp["pools"])
        t1 = sum((p.get("swap_txs_0_6h") or 0) for p in tp["pools"])
        t2 = sum((p.get("swap_txs_24_30h") or 0) for p in tp["pools"])
        print(f"- 池数 {n}；swap 日志数 0–6h = {w1:,}（{t1:,} 个 tx）、24–30h = {w2:,}（{t2:,} 个 tx）（{tfile}）")
    if tg:
        w1a = sum(v["txs_selected"] for v in tg["slots"].values() if v["window"] == "0-6h") if "window" in next(iter(tg["slots"].values()), {}) else None
        w2a = sum(v["txs_selected"] for v in tg["slots"].values() if v["window"] == "24-30h") if "window" in next(iter(tg["slots"].values()), {}) else None
        if w1a is not None:
            print(f"- 实际取回执并判定的 tx（缩样后，{tgtfile}）：0–6h = {w1a:,}，24–30h = {w2a:,}；每池每窗口上限 = {tg['cap_per_pool_window']}")
    print(f"- 判定总览（{cfile}）：已分析 tx {cs['analysed_tx']:,}；status=0 {cs['failed_status_tx']}；近似未中 {cs['near_miss']}；"
          f"循环 tx（native-in 过滤前）{cs['cyclic_before_native_in_filter']}，native-in 剔除 {cs['native_in_excluded']}，最终 {cs['cyclic_rows']}\n")
    w = s.get("windows")
    if not w:
        return
    print("| 指标 | 0–6 h | 24–30 h |\n|---|---|---|")
    for lab, key, f in ROWS:
        vals = []
        for win in ("0-6h", "24-30h"):
            v = w[win].get(key)
            vals.append(pct(v) if f == "pct" else fm(v, f))
        print(f"| {lab} | {vals[0]} | {vals[1]} |")
    print(f"\n- 同时落入两个窗口的 tx 数：{s.get('txs_in_both_windows')}\n")
    rows_file = {"summary.json": "launch_rows.jsonl", "summary_S.json": "launch_rows_S.jsonl"}[sfile]
    rows = JL(rows_file) or []
    print("补充派生量（直接由逐笔文件 " + rows_file + " 与 " + tgtfile + " 算术得出）：\n")
    print("| 指标 | 0–6 h | 24–30 h |\n|---|---|---|")
    ana = {"0-6h": 0, "24-30h": 0}
    for v in tg["slots"].values():
        ana[v["window"]] += v["txs_selected"]
    cells = {}
    for win in ("0-6h", "24-30h"):
        rs = [r for r in rows if any(sl["window"] == win for sl in r["launch_slots"])]
        cl = [r for r in rs if r["priced"] and not r["suspect"]]
        g = sorted(r["gross_usd"] for r in cl)
        n = sorted(r["net_usd"] for r in cl)
        cells[win] = {
            "analysed": f"{ana[win]:,}", "rate": f"{(len(rs) / ana[win] * 100):.2f}%" if ana[win] else "n/a",
            "gmed": fm(statistics.median(g), "{:.4f}") if g else "n/a", "nmed": fm(statistics.median(n), "{:.4f}") if n else "n/a",
            "n90": fm(n[int(len(n) * 0.9)], "{:.4f}") if n else "n/a", "nmax": fm(n[-1], "{:.2f}") if n else "n/a",
            "lt1c": f"{sum(1 for x in g if x < 0.01)}" if g else "n/a",
            "pools_with_arb": f"{len({sl['pool'] for r in rs for sl in r['launch_slots'] if sl['window'] == win})}"}
    for lab, k in (("实际取回执并判定的 tx 数", "analysed"), ("循环套利笔数 / 已判定 tx 数", "rate"), ("毛利中位 USD/笔（计入统计）", "gmed"),
                   ("净利中位 USD/笔", "nmed"), ("净利 p90 USD/笔", "n90"), ("净利最大 USD/笔", "nmax"),
                   ("毛利 < 0.01 USD 的笔数", "lt1c"), ("出现循环套利的池数", "pools_with_arb")):
        print(f"| {lab} | {cells['0-6h'][k]} | {cells['24-30h'][k]} |")
    print()


def main():
    cmp_table("A 集（规格集：0–6h swap 数前 50）", "summary.json", "top_pools.json", "classify_summary.json", "targets.json")
    cmp_table("S 集（补充集：创建时已有同对兄弟池的池，≥10 swaps）", "summary_S.json", "top_pools_S.json", "classify_summary_S.json", "targets_S.json")
    b = J("summary_B.json")
    print("## B 集（补充：跨新池多腿 tx 全量普查，仅 0–6h）\n")
    if b:
        print(f"- bset_proxy.json：不同 swap 日志 {b['proxy']['distinct_swap_logs']:,}；含 swap 的 tx {b['proxy']['txs_with_swaps']:,}；"
              f"≥2 swap 的 tx {b['proxy']['multi_leg_txs']:,}；跨 ≥2 个不同新池的 tx {b['proxy']['cross_pool_multi_leg_txs']:,}")
        cs = b["classify_summary"]
        print(f"- 判定（classify_summary_B.json）：已分析 {cs['analysed_tx']}，近似未中 {cs['near_miss']}，循环（native-in 前）{cs['cyclic_before_native_in_filter']}，"
              f"native-in 剔除 {cs['native_in_excluded']}，最终 {cs['cyclic_rows']}\n")
        st = b["stats_all"]
        print("| 指标 | B 集 |\n|---|---|")
        for lab, key, f in ROWS:
            v = st.get(key)
            print(f"| {lab} | {pct(v) if f == 'pct' else fm(v, f)} |")
        print()
        print("B 集逐笔（launch_rows_B.jsonl）：\n")
        print("| block | tx | 腿数 | 毛利 USD | 净利 USD | 优先费/毛利 | 同块 | suspect | 触及新池最小年龄(块) |\n|---|---|---|---|---|---|---|---|---|")
        for r in JL("launch_rows_B.jsonl"):
            print(f"| {r['block']} | `{r['tx'][:14]}…` | {r['path_len']} | {fm(r['gross_usd'], '{:.4f}')} | {fm(r['net_usd'], '{:.4f}')} | "
                  f"{pct(r['priority_fee_ratio'])} | {r['same_block']} | {r['suspect']} | {min(sl['age_blocks'] for sl in r['launch_slots'])} |")
        print()
    else:
        print("MISSING summary_B.json\n")
    for suffix, label in (("", "A"), ("_S", "S")):
        fn = J(f"spread_funnel{suffix}.json")
        print(f"## 价差漏斗（{label} 集，spread_funnel{suffix}.json）\n")
        if fn:
            for k, v in fn["funnel"].items():
                print(f"- {k}: {v}")
            print(f"- 参数: {fn['params']}")
        else:
            print("MISSING\n")
        rf = J(f"refs{suffix}.json")
        if rf:
            print(f"- refs{suffix}.json：{len(rf)} 个池中 {sum(1 for v in rf.values() if v['chosen'])} 个找到参考池\n")
        smp = JL(f"spread_samples{suffix}.jsonl")
        print(f"### 未捕获价差样本（{label} 集，spread_samples{suffix}.jsonl，共 {len(smp) if smp else 0} 条）\n")
        if smp:
            print("深度图例：V = 新池 in-range 虚拟 quote 储备（L·√P 推出，USD）；B = 池合约持有的 quote 代币余额（所有区间，USD）；2R = 2×quote 侧储备（V2/Aerodrome，USD）。"
                  "费率 = PoolKey/PoolCreated 中的 fee 字段（百万分之一）；n/a = 无法从已存字段得出。\n")
            print("| # | 交易对 | 新池 (类型/地址/fee) | 参考池 (类型/地址) | 采样块 A / B | 偏离 A / B | 持续块数 | 区间内新池 swap tx 数 | 新池 L>0 | 新池深度 USD | 参考池深度 USD | 毛利估算 USD（非实测） |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
            vsr = {r["sample_id"]: r for r in (J("verify_samples.json") or {"rows": []})["rows"]}
            for x in smp:
                dn = x["depth_at_block_a"]["new_pool"]
                dr = x["depth_at_block_a"]["ref_pool"]
                est = vsr.get(x["sample_id"], {}).get("est_gross_usd")

                def dep(d):
                    for k, tag in (("pool_value_usd_est_2x_quote_side", "2R"), ("in_range_virtual_quote_reserve_usd", "V"), ("quote_balance_usd", "B")):
                        if d.get(k) is not None:
                            return f"{tag} {d[k]:,.2f}"
                    return "n/a"

                def dep2(d):
                    out = [dep(d)]
                    if d.get("quote_balance_usd") is not None and d.get("in_range_virtual_quote_reserve_usd") is not None:
                        out.append(f"B {d['quote_balance_usd']:,.2f}")
                    return " / ".join(out)

                liq = dn.get("liquidity_L")
                lgt0 = "n/a" if liq is None else ("是" if int(liq) > 0 else "否")
                print(f"| {x['sample_id']} | {x['base_symbol']}/{x['quote_symbol']} | {x['new_pool']['kind']} `{x['new_pool']['pool'][:10]}…` fee={x['new_pool_params'].get('fee')} | "
                      f"{x['ref_pool']['kind']} `{x['ref_pool']['pool'][:10]}…` | {x['sample_blocks'][0]} / {x['sample_blocks'][1]} | "
                      f"{x['eth_call_a']['deviation'] * 100:+.2f}% / {x['eth_call_b']['deviation'] * 100:+.2f}% | {x['persistence_blocks']} | "
                      f"{x['arb_check']['swap_txs_in_interval']} | {lgt0} | {dep2(dn)} | {dep2(dr)} | {fm(est, '{:.3f}')} |")
        print()
    if smp_all := JL("spread_samples_S.jsonl"):
        print("## 样本完整地址与证据定位（spread_samples_S.jsonl 每行 = 一条样本，按 sample_id 顺序）\n")
        print("| # | 新池地址（V4 为 poolId） | 参考池地址 | 区间块（arb_check.interval_blocks） | 服务端点 A |\n|---|---|---|---|---|")
        for x in smp_all:
            print(f"| {x['sample_id']} | `{x['new_pool']['pool']}` | `{x['ref_pool']['pool']}` | {x['arb_check']['interval_blocks'][0]}–{x['arb_check']['interval_blocks'][1]} | {x['eth_call_a']['endpoint']} |")
        print()
    vs = J("verify_samples.json")
    if vs:
        print("## 样本独立复核与分桶（verify_samples.json）\n")
        print(f"- 独立重算（不 import 主脚本，仅用样本内原始返回值 + token_meta.json）：样本 {vs['n']}；价格/偏离不一致 {vs['price_mismatch']}；采样间隔≠30 块 {vs['block_gap_bad']}；符号/阈值不符 {vs['dev_sign_bad']}；持续点不符 {vs['persistence_bad']}；套利核查不符 {vs['arb_check_bad']}\n")
        print("| 分桶（对 block A 的原始值做算术分组，不含原因推断） | 样本数 | 不同新池 | 不同交易对 |\n|---|---|---|---|")
        for k, v in vs["buckets"].items():
            print(f"| {k} | {v['samples']} | {v['distinct_pools']} | {v['distinct_pairs']} |")
        print("\n| 毛利估算分桶（**估算，非实测**：fee-less 恒定乘积模型，yeff=yA·yB/(yA+yB)，profit≈yeff·(√(1+d')−1)²，d'=ref/new−1；不计费率/gas/tick 边界） | 样本数 | 不同新池 | 不同交易对 |\n|---|---|---|---|")
        for k, v in vs["estimate_buckets_gross_usd"].items():
            print(f"| 估算毛利 ≥ {k[3:]} USD | {v['samples']} | {v['distinct_pools']} | {v['distinct_pairs']} |")
        es = vs["estimate_summary_usd"]
        print(f"\n- 估算毛利汇总（可估算 {es['n']} 条）：中位 {es['median']:.4f} USD；最大 {es['max']:.2f} USD；合计 {es['sum']:.2f} USD")
        print("\n- 各交易对样本数：" + "；".join(f"{a} {b}" for a, b in vs["samples_per_pair"]) + "\n")
    # rpc usage. Early versions of rpclib wrote TWO lines (http_error + rpc_error) for one HTTP-400 JSON-RPC error; fold such pairs
    # (same alias/method/params, rpc_error within 50 ms after an http_error) so that one line == one request.
    import datetime as dt
    rows = JL("rpc_log.jsonl")
    c = collections.Counter()
    dup = 0
    last_http = {}
    for r in rows:
        t = dt.datetime.fromisoformat(r["t"]).timestamp()
        key = (r["alias"], r["method"], r.get("params"))
        if r["status"] == "http_error":
            last_http[key] = t
        if r["alias"] != "llama" and r["status"] == "rpc_error" and "[http-wrapped]" not in (r.get("note") or "") \
                and key in last_http and 0 <= t - last_http[key] < 0.05:
            dup += 1
            continue
        c[(r["alias"], r["status"])] += 1
    tot = sum(v for (a, st), v in c.items() if a != "llama")
    print(f"## RPC 用量（rpc_log.jsonl）\n\n- 日志行数 {len(rows):,}（含 llama 价格行 {sum(v for (a, st), v in c.items() if a == 'llama')}）；"
          f"早期版本对 HTTP-400 型 JSON-RPC 错误曾重复记一行，已折叠 {dup} 行；RPC 请求数（折叠后，不含 llama）= {tot:,} / 预算 60,000\n")
    byalias = collections.defaultdict(collections.Counter)
    for (a, st), v in c.items():
        byalias[a][st] = v
    for a in sorted(byalias):
        print(f"- {a}: {dict(byalias[a])}")


if __name__ == "__main__":
    main()
