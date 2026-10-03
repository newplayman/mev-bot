#!/usr/bin/env python3
"""tools/live/analyze_latency_trace.py -- Offline latency trace analyzer.

Usage:
    python3 -m tools.live.analyze_latency_trace --run-dir <dir> [--state-dir <dir>] --out <md>
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MIN_N = 20


def pct(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    return s[f] * (c - k) + s[c] * (k - f)


def calc_stats(values: List[float]) -> Dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "status": "DEGENERATE", "reason": "n=0", "p50": None, "p90": None, "max": None, "min": None}
    status = "OK" if n >= MIN_N else "DEGENERATE"
    reason = f"n={n} < {MIN_N}" if n < MIN_N else None
    rd = lambda v: None if v is None else round(v, 2)  # noqa: E731
    return {
        "n": n,
        "status": status,
        "reason": reason,
        "p50": rd(pct(values, 50)),
        "p90": rd(pct(values, 90)),
        "min": rd(min(values)),
        "max": rd(max(values)),
    }


def load_block_arrivals(path: Path) -> Dict[str, Dict[int, float]]:
    arrivals: Dict[str, Dict[int, float]] = {"feed": {}, "logs": {}}
    if not path.is_file():
        return arrivals
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    src = row.get("source")
                    bn = row.get("block_number")
                    ts = row.get("arrival_utc") or row.get("arrival_wall_utc") or row.get("wall_utc") or row.get("ts")
                    if isinstance(bn, int) and isinstance(ts, (int, float)):
                        if src in ("block_clock", "feed"):
                            arrivals["feed"].setdefault(bn, float(ts))
                        elif src == "logs":
                            arrivals["logs"].setdefault(bn, float(ts))
                except Exception:
                    continue
    except Exception:
        pass
    return arrivals


def load_order_settlements(run_dir: Path, state_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    settled: Dict[str, Dict[str, Any]] = {}

    ledger_candidates: List[Path] = []
    if state_dir is not None:
        ledger_candidates.extend([
            state_dir / "ledger" / "receipt_ledger.jsonl",
            state_dir / "receipt_ledger.jsonl",
        ])
    ledger_candidates.extend([
        run_dir / "receipt_ledger.jsonl",
        run_dir / "ledger" / "receipt_ledger.jsonl",
        run_dir.parent / "live_state_v2" / "ledger" / "receipt_ledger.jsonl",
    ])

    for ledger_path in ledger_candidates:
        if ledger_path.is_file():
            try:
                with open(ledger_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                            oid = row.get("order_id")
                            if not oid:
                                continue
                            bn = None
                            settlement = row.get("settlement")
                            if isinstance(settlement, dict):
                                bn = settlement.get("block_number")
                            if bn is None:
                                bn = row.get("block_number") or row.get("receipt_block")
                            if isinstance(bn, int):
                                settled.setdefault(oid, {})
                                settled[oid]["mined_block"] = bn
                        except Exception:
                            continue
            except Exception:
                pass

    # 1. runner_orders.jsonl
    ro_path = run_dir / "runner_orders.jsonl"
    if ro_path.is_file():
        try:
            with open(ro_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        oid = row.get("order_id")
                        outcome = row.get("outcome")
                        if oid and outcome in ("settled", "sent"):
                            settled.setdefault(oid, {})
                            if "tx_hash" in row:
                                settled[oid]["tx_hash"] = row["tx_hash"]
                            if "block_number" in row and "mined_block" not in settled[oid]:
                                settled[oid]["mined_block"] = row["block_number"]
                    except Exception:
                        continue
        except Exception:
            pass

    return settled


def analyze(run_dir: Path, out_path: Path, state_dir: Optional[Path] = None) -> int:
    run_dir = Path(run_dir)
    trace_path = run_dir / "latency_trace.jsonl"
    block_arr_path = run_dir / "block_arrivals.jsonl"

    block_arrivals = load_block_arrivals(block_arr_path)
    settlements = load_order_settlements(run_dir, state_dir=state_dir)

    orders: List[Dict[str, Any]] = []
    if trace_path.is_file():
        try:
            with open(trace_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and "order_id" in row:
                            orders.append(row)
                    except Exception:
                        continue
        except Exception:
            pass

    # Process metrics
    seg_log_to_built: List[float] = []
    seg_built_to_deq: List[float] = []
    seg_deq_to_send_start: List[float] = []
    seg_send_duration: List[float] = []
    send_start_rel_qb_feed: List[float] = []
    k_distribution: Dict[int, List[float]] = {}  # k -> list of send_start_rel_qb_feed

    rows_detail: List[Dict[str, Any]] = []

    for o in orders:
        oid = o.get("order_id", "")
        qb = o.get("quote_block")
        settle_info = settlements.get(oid, {})
        mined_b = settle_info.get("mined_block")
        k = (mined_b - qb) if (isinstance(mined_b, int) and isinstance(qb, int)) else None

        # Timestamps
        log_mono = (o.get("signal_log_arrival") or {}).get("mono_ns") or o.get("signal_log_arrival_mono_ns")
        built_mono = (o.get("order_built") or {}).get("mono_ns") or o.get("order_built_mono_ns")
        deq_mono = (o.get("dequeued") or {}).get("mono_ns") or o.get("dequeued_mono_ns")

        send_raw = o.get("send_raw") or {}
        send_start_mono = send_raw.get("start_mono_ns") or o.get("send_start_mono_ns")
        send_return_mono = send_raw.get("return_mono_ns") or o.get("send_return_mono_ns")
        send_start_utc = send_raw.get("start_utc") or o.get("send_start_utc")

        # Delays
        d_log_built = ((built_mono - log_mono) / 1e6) if (built_mono and log_mono) else None
        d_built_deq = ((deq_mono - built_mono) / 1e6) if (deq_mono and built_mono) else None
        d_deq_send = ((send_start_mono - deq_mono) / 1e6) if (send_start_mono and deq_mono) else None
        d_send = ((send_return_mono - send_start_mono) / 1e6) if (send_return_mono and send_start_mono) else None

        if d_log_built is not None:
            seg_log_to_built.append(d_log_built)
        if d_built_deq is not None:
            seg_built_to_deq.append(d_built_deq)
        if d_deq_send is not None:
            seg_deq_to_send_start.append(d_deq_send)
        if d_send is not None:
            seg_send_duration.append(d_send)

        # Rel to qb feed
        rel_qb_feed = None
        if isinstance(qb, int) and qb in block_arrivals["feed"] and send_start_utc:
            qb_feed_utc = block_arrivals["feed"][qb]
            rel_qb_feed = round((send_start_utc - qb_feed_utc) * 1000.0, 2)
            send_start_rel_qb_feed.append(rel_qb_feed)
            if k is not None:
                k_distribution.setdefault(k, []).append(rel_qb_feed)

        fsync_info = o.get("fsync") or {}
        fsync_cnt = fsync_info.get("count", o.get("fsync_count", 0))
        fsync_ms = fsync_info.get("total_ms", o.get("fsync_total_ms", 0.0))

        rows_detail.append({
            "oid": oid,
            "quote_block": qb if qb is not None else "无数据",
            "mined_block": mined_b if mined_b is not None else "无数据",
            "k": f"{k:+d}" if k is not None else "无数据",
            "log_to_built": f"{d_log_built:.2f}" if d_log_built is not None else "无数据",
            "built_to_deq": f"{d_built_deq:.2f}" if d_built_deq is not None else "无数据",
            "deq_to_send": f"{d_deq_send:.2f}" if d_deq_send is not None else "无数据",
            "send_dur": f"{d_send:.2f}" if d_send is not None else "无数据",
            "rel_qb_feed": f"{rel_qb_feed:.2f}" if rel_qb_feed is not None else "无数据",
            "fsync": f"{fsync_cnt}次/{fsync_ms:.1f}ms",
            "new_conn": "是" if (send_raw.get("new_connection") or o.get("new_connection")) else "否",
            "tx_hash": (send_raw.get("tx_hash") or o.get("tx_hash") or "")[:10] or "无数据",
        })

    # Summary statistics
    st_log_built = calc_stats(seg_log_to_built)
    st_built_deq = calc_stats(seg_built_to_deq)
    st_deq_send = calc_stats(seg_deq_to_send_start)
    st_send_dur = calc_stats(seg_send_duration)
    st_rel_feed = calc_stats(send_start_rel_qb_feed)

    # Render Markdown
    md: List[str] = [
        f"# 延迟埋点分析报告: `{run_dir.name}`",
        "",
        f"- **数据来源目录**: `{run_dir}`",
        f"- **有效订单总数**: {len(orders)}",
        f"- **样本充分性评估**: {'DEGENERATE (n < 20)' if len(orders) < MIN_N else 'OK (n >= 20)'}",
        "",
        "## 1. 耗时分段统计 (单位: ms)",
        "",
        "| 分段 | 状态 | 样本数 (n) | p50 (ms) | p90 (ms) | min (ms) | max (ms) | 说明 |",
        "|---|---|---|---|---|---|---|---|",
        f"| `log_arrival_to_order_built` | {st_log_built['status']} | {st_log_built['n']} | {st_log_built['p50']} | {st_log_built['p90']} | {st_log_built['min']} | {st_log_built['max']} | 信号到达 Ohio 到 ShadowOrder 构造完成 |",
        f"| `order_built_to_dequeued` | {st_built_deq['status']} | {st_built_deq['n']} | {st_built_deq['p50']} | {st_built_deq['p90']} | {st_built_deq['min']} | {st_built_deq['max']} | 建单完成到执行器线程出队 (邮箱+GIL交接) |",
        f"| `dequeued_to_send_start` | {st_deq_send['status']} | {st_deq_send['n']} | {st_deq_send['p50']} | {st_deq_send['p90']} | {st_deq_send['min']} | {st_deq_send['max']} | 出队到 send_raw 请求发起前 (含head/reserve/sign/fsync) |",
        f"| `send_raw_duration` | {st_send_dur['status']} | {st_send_dur['n']} | {st_send_dur['p50']} | {st_send_dur['p90']} | {st_send_dur['min']} | {st_send_dur['max']} | send_raw HTTP 阻塞耗时 (等排序器槽位与封块) |",
        "",
        "## 2. send_raw 开始相对报价块 Feed 到达时刻分布",
        "",
        f"- **样本数**: {st_rel_feed['n']} ({st_rel_feed['status']})",
        f"- **p50**: {st_rel_feed['p50']} ms",
        f"- **p90**: {st_rel_feed['p90']} ms",
        f"- **范围**: {st_rel_feed['min']} ~ {st_rel_feed['max']} ms",
        "",
        "## 3. 落块块数 (k = 落块 - 报价块) 与发送时刻关系",
        "",
    ]

    if k_distribution:
        md.append("| 落块差异 k | 订单数 | send_start 相对 qb feed 到达 p50 (ms) | 范围 (ms) |")
        md.append("|---|---|---|---|")
        for k_val in sorted(k_distribution.keys()):
            v_list = k_distribution[k_val]
            k_st = calc_stats(v_list)
            md.append(f"| {k_val:+d} | {len(v_list)} | {k_st['p50']} | {k_st['min']} ~ {k_st['max']} |")
    else:
        md.append("> *未发现链上落块确认记录或缺乏报价块 feed 到达时刻，无法构建落块关系表。*")

    md.extend([
        "",
        "## 4. 逐单明细表",
        "",
        "| Order ID | 报价块 | 落块 | k | 识别→建单 | 建单→出队 | 出队→发单 | 发单阻塞 | 发单相对qb feed | fsync | 新建连接 | TxHash |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ])

    if rows_detail:
        for r in rows_detail:
            md.append(f"| {r['oid']} | {r['quote_block']} | {r['mined_block']} | {r['k']} | {r['log_to_built']} | {r['built_to_deq']} | {r['deq_to_send']} | {r['send_dur']} | {r['rel_qb_feed']} | {r['fsync']} | {r['new_conn']} | {r['tx_hash']} |")
    else:
        md.append("| (无数据) | - | - | - | - | - | - | - | - | - | - | - |")

    md.append("")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(md), encoding="utf-8")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Analyze per-order latency trace jsonl.")
    p.add_argument("--run-dir", type=Path, required=True, help="Directory containing latency_trace.jsonl")
    p.add_argument("--state-dir", type=Path, default=None, help="Directory containing ledger/receipt_ledger.jsonl")
    p.add_argument("--out", type=Path, required=True, help="Output markdown path")
    args = p.parse_args(argv)
    return analyze(args.run_dir, args.out, state_dir=args.state_dir)


if __name__ == "__main__":
    sys.exit(main())
