#!/usr/bin/env python3
"""
tools/persistence_table.py -- Offline Pair Persistence Table Builder (Zero RPC).

Aggregates remote census episodes (episodes.jsonl.gz) by unordered pool pairs
({pool_a, pool_b} sorted as key; V4 pools use poolId).
Computes:
  - n (non-left-censored episodes)
  - uncensored duration p50 / p25
  - P(duration <= 1) among closed episodes
  - P(alive_end_of_plus3)
  - arbitrage-closed fraction
  - last seen block number
  - insufficient mark (n < 5)

Outputs:
  - JSON table (key -> pair metrics)
  - Markdown summary (percentile distributions, counts meeting thresholds)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def canonical_pool_key(key: str) -> str:
    """Normalize pool address or V4 poolId: lowercase with 0x prefix."""
    k = (key or "").strip().lower()
    if not k:
        return k
    return k if k.startswith("0x") else "0x" + k


def make_pair_key(pool_a: str, pool_b: str) -> str:
    """Create canonical unordered pool pair key: min(a,b):max(a,b)."""
    pa = canonical_pool_key(pool_a)
    pb = canonical_pool_key(pool_b)
    return f"{min(pa, pb)}:{max(pa, pb)}"


def _calc_p25(sorted_vals: Sequence[float]) -> Optional[float]:
    """Nearest-rank 25th percentile."""
    if not sorted_vals:
        return None
    k = max(1, math.ceil(0.25 * len(sorted_vals)))
    return float(sorted_vals[k - 1])


def _pct(values: Sequence[float], p: float) -> Optional[float]:
    """Nearest-rank percentile for summary reporting."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(p / 100.0 * len(s)))
    return float(s[min(k, len(s)) - 1])


def iter_episodes_from_file(path: Union[str, Path]) -> Iterable[Dict[str, Any]]:
    """Iterate over episode dicts from a .jsonl or .jsonl.gz file."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Input file not found: {p}")
    open_fn = gzip.open if p.name.endswith(".gz") else open
    with open_fn(p, "rt", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                yield json.loads(line_str)
            except Exception:
                continue


def build_persistence_table(
    episodes: Iterable[Dict[str, Any]],
    min_samples: int = 5,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Build persistence table from episode records.
    Filters:
      - Only non-left-censored episodes are included.
    Returns:
      (table, meta_stats)
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    total_episodes = 0
    left_censored_count = 0

    for ep in episodes:
        total_episodes += 1
        if bool(ep.get("left_censored")):
            left_censored_count += 1
            continue
        pa_raw = str(ep.get("pool_a") or "")
        pb_raw = str(ep.get("pool_b") or "")
        if not pa_raw or not pb_raw:
            continue
        key = make_pair_key(pa_raw, pb_raw)
        grouped.setdefault(key, []).append(ep)

    table: Dict[str, Dict[str, Any]] = {}

    for pair_key, eps in sorted(grouped.items()):
        pa, pb = pair_key.split(":")
        n = len(eps)

        uncensored_eps = [e for e in eps if not bool(e.get("censored"))]
        censored_eps = [e for e in eps if bool(e.get("censored"))]

        uncensored_n = len(uncensored_eps)
        censored_n = len(censored_eps)

        uncensored_durs: List[float] = [float(e["duration_blocks"]) for e in uncensored_eps if "duration_blocks" in e]

        if uncensored_durs:
            sorted_durs = sorted(uncensored_durs)
            dur_p50 = float(statistics.median(sorted_durs))
            dur_p25 = _calc_p25(sorted_durs)
            le1_count = sum(1 for d in uncensored_durs if d <= 1)
            # Denominator MUST be uncensored_n (closed episodes)
            close_le1_frac = round(le1_count / uncensored_n, 6)
        else:
            dur_p50 = None
            dur_p25 = None
            close_le1_frac = None

        # Alive at end of +3
        alive_den = 0
        alive_true = 0
        for e in eps:
            val = e.get("alive_end_of_plus3")
            if val is None:
                val = e.get("alive_at_plus_3")
            if val is not None:
                alive_den += 1
                if bool(val):
                    alive_true += 1
        p_alive_plus3 = round(alive_true / alive_den, 6) if alive_den > 0 else None

        # Arbitrage closed fraction among uncensored
        if uncensored_n > 0:
            arb_close_count = sum(
                1 for e in uncensored_eps
                if bool(e.get("is_arbitrage_close")) or bool(e.get("is_competitor_close"))
            )
            arb_close_frac = round(arb_close_count / uncensored_n, 6)
        else:
            arb_close_frac = None

        # Last seen block
        open_blocks = [int(e["open_block"]) for e in eps if e.get("open_block") is not None]
        last_seen = max(open_blocks) if open_blocks else None

        insufficient = bool(n < min_samples)

        table[pair_key] = {
            "pair_key": pair_key,
            "pool_a": pa,
            "pool_b": pb,
            "n": n,
            "uncensored_n": uncensored_n,
            "censored_n": censored_n,
            "duration_p50": dur_p50,
            "duration_p25": dur_p25,
            "close_le1_frac": close_le1_frac,
            "p_duration_le1": close_le1_frac,
            "p_alive_end_of_plus3": p_alive_plus3,
            "arbitrage_close_frac": arb_close_frac,
            "last_seen_block": last_seen,
            "insufficient": insufficient,
        }

    meta = {
        "total_episodes_processed": total_episodes,
        "left_censored_excluded": left_censored_count,
        "valid_episodes": total_episodes - left_censored_count,
        "unique_pairs": len(table),
        "sufficient_pairs": sum(1 for v in table.values() if not v["insufficient"]),
        "insufficient_pairs": sum(1 for v in table.values() if v["insufficient"]),
        "min_samples": min_samples,
    }
    return table, meta


def generate_markdown_summary(
    table: Dict[str, Dict[str, Any]],
    meta: Optional[Dict[str, Any]] = None,
) -> str:
    """Generate Markdown report summarizing distributions and threshold meeting pairs."""
    meta = meta or {}
    total_pairs = len(table)
    sufficient_pairs = [v for v in table.values() if not v["insufficient"]]
    insufficient_pairs = [v for v in table.values() if v["insufficient"]]

    lines = [
        "# 池对历史持续性分析摘要（Persistence Table Summary）",
        "",
        "## 1. 概况",
        f"- **处理 Episode 总数**：{meta.get('total_episodes_processed', 'N/A')}",
        f"- **排除左截尾（left_censored）**：{meta.get('left_censored_excluded', 'N/A')}",
        f"- **聚合无序池对数**：{total_pairs}",
        f"- **样本充足池对数 (n >= {meta.get('min_samples', 5)})**：{len(sufficient_pairs)}",
        f"- **样本不足标记 (insufficient, n < {meta.get('min_samples', 5)})**：{len(insufficient_pairs)}",
        "",
        "## 2. 持续性指标分布（仅在样本充足池对中）",
    ]

    p50_vals = [v["duration_p50"] for v in sufficient_pairs if v["duration_p50"] is not None]
    p25_vals = [v["duration_p25"] for v in sufficient_pairs if v["duration_p25"] is not None]
    le1_vals = [v["close_le1_frac"] for v in sufficient_pairs if v["close_le1_frac"] is not None]
    alive_vals = [v["p_alive_end_of_plus3"] for v in sufficient_pairs if v["p_alive_end_of_plus3"] is not None]

    if p50_vals:
        lines.extend([
            "| 指标 | 样本池数 | min | p25 | p50 (中位) | p75 | p90 | max |",
            "|---|---|---|---|---|---|---|---|",
            f"| 未截尾 duration p50 (块) | {len(p50_vals)} | {min(p50_vals):.1f} | {_pct(p50_vals, 25):.1f} | {_pct(p50_vals, 50):.1f} | {_pct(p50_vals, 75):.1f} | {_pct(p50_vals, 90):.1f} | {max(p50_vals):.1f} |",
            f"| 未截尾 duration p25 (块) | {len(p25_vals)} | {min(p25_vals):.1f} | {_pct(p25_vals, 25):.1f} | {_pct(p25_vals, 50):.1f} | {_pct(p25_vals, 75):.1f} | {_pct(p25_vals, 90):.1f} | {max(p25_vals):.1f} |",
            f"| P(duration <= 1) 关闭比例 | {len(le1_vals)} | {min(le1_vals):.3f} | {_pct(le1_vals, 25):.3f} | {_pct(le1_vals, 50):.3f} | {_pct(le1_vals, 75):.3f} | {_pct(le1_vals, 90):.3f} | {max(le1_vals):.3f} |",
            f"| P(alive_end_of_plus3) 存活率 | {len(alive_vals)} | {min(alive_vals):.3f} | {_pct(alive_vals, 25):.3f} | {_pct(alive_vals, 50):.3f} | {_pct(alive_vals, 75):.3f} | {_pct(alive_vals, 90):.3f} | {max(alive_vals):.3f} |",
            "",
        ])
    else:
        lines.append("- （无充足未截尾样本可供计算分布）\n")

    lines.extend([
        "## 3. 典型过滤阈值下的通过池对数",
        "| 阈值组合 (min_p50_blocks, max_le1_frac) | 满足池对数 (仅充足样本) | 占充足池对比例 |",
        "|---|---|---|",
    ])

    combos = [
        (0, 1.0),
        (2, 1.0),
        (3, 0.5),
        (5, 0.4),
        (10, 0.3),
        (24, 0.2),
    ]
    for min_p50, max_le1 in combos:
        cnt = sum(
            1 for v in sufficient_pairs
            if (v["duration_p50"] is not None and v["duration_p50"] >= min_p50)
            and (v["close_le1_frac"] is not None and v["close_le1_frac"] <= max_le1)
        )
        pct_str = f"{(cnt / len(sufficient_pairs) * 100):.1f}%" if sufficient_pairs else "0.0%"
        lines.append(f"| p50 >= {min_p50} 块, le1 <= {max_le1:.1f} | {cnt} | {pct_str} |")

    lines.extend([
        "",
        "---",
        "*Report generated by tools/persistence_table.py (Offline Zero-RPC)*",
    ])
    return "\n".join(lines)


def load_persistence_table(path: Union[str, Path]) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Load JSON persistence table and compute its raw SHA256 hex string."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Persistence table file not found: {p}")
    raw_bytes = p.read_bytes()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    data = json.loads(raw_bytes.decode("utf-8"))
    if isinstance(data, dict) and "pairs" in data and isinstance(data["pairs"], dict):
        table = data["pairs"]
    elif isinstance(data, dict):
        table = data
    else:
        raise ValueError(f"Invalid persistence table format in {path}: expected dict")
    return table, sha256_hex


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Robinhood Chain Pair Persistence Table Builder (Zero RPC)")
    parser.add_argument("episodes_files", nargs="+", type=Path, help="Input episodes.jsonl or episodes.jsonl.gz files")
    parser.add_argument("--out-json", type=Path, required=True, help="Output JSON persistence table path")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown summary path")
    parser.add_argument("--min-samples", type=int, default=5, help="Minimum non-left-censored samples to not mark insufficient (default 5)")

    args = parser.parse_args(argv)

    def _all_episodes():
        for f in args.episodes_files:
            yield from iter_episodes_from_file(f)

    table, meta = build_persistence_table(_all_episodes(), min_samples=args.min_samples)

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(table, f, indent=2, sort_keys=True, ensure_ascii=False)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        md_text = generate_markdown_summary(table, meta)
        with open(args.out_md, "w", encoding="utf-8") as f:
            f.write(md_text)

    print(f"[*] Persistence table built: {meta['unique_pairs']} pairs ({meta['sufficient_pairs']} sufficient, {meta['insufficient_pairs']} insufficient).")
    print(f"[*] Written JSON to {args.out_json}")
    if args.out_md is not None:
        print(f"[*] Written Markdown summary to {args.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
