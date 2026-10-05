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
  - insufficient mark (uncensored_n < min_samples)

Outputs:
  - JSON table (key -> pair metrics)
  - Markdown summary (percentile distributions, counts meeting thresholds)
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
import resource
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def get_rss_mb() -> float:
    """Return maximum resident set size in MB across Darwin and Linux."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss / (1024.0 * 1024.0)
    return rss / 1024.0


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


def _quantile_from_hist(sorted_items: Sequence[Tuple[int, int]], total: int, target_idx: int) -> float:
    """Find the value at 0-based target_idx (0 <= target_idx < total) from sorted (value, count) pairs."""
    cum = 0
    for val, count in sorted_items:
        cum += count
        if cum > target_idx:
            return float(val)
    return float(sorted_items[-1][0])


def _calc_p50_from_hist(dur_hist: Counter[int]) -> Optional[float]:
    """
    Compute exact statistics.median equivalent from integer duration histogram.
    - Odd N: exact middle element (index N // 2)
    - Even N: mean of two middle elements (index N // 2 - 1 and index N // 2)
    """
    hist_count = sum(dur_hist.values())
    if hist_count == 0:
        return None
    sorted_items = sorted(dur_hist.items())
    if hist_count % 2 == 1:
        return _quantile_from_hist(sorted_items, hist_count, hist_count // 2)
    else:
        v1 = _quantile_from_hist(sorted_items, hist_count, hist_count // 2 - 1)
        v2 = _quantile_from_hist(sorted_items, hist_count, hist_count // 2)
        return (v1 + v2) / 2.0


def _calc_p25_from_hist(dur_hist: Counter[int]) -> Optional[float]:
    """
    Compute nearest-rank 25th percentile from integer duration histogram.
    k = max(1, math.ceil(0.25 * n))
    0-based index is k - 1.
    """
    hist_count = sum(dur_hist.values())
    if hist_count == 0:
        return None
    sorted_items = sorted(dur_hist.items())
    k = max(1, math.ceil(0.25 * hist_count))
    return _quantile_from_hist(sorted_items, hist_count, k - 1)


def _pct(values: Sequence[float], p: float) -> Optional[float]:
    """Nearest-rank percentile for summary reporting across pairs."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(p / 100.0 * len(s)))
    return float(s[min(k, len(s)) - 1])


def iter_episodes_from_file(
    path: Union[str, Path],
    max_bad_rate: float = 0.001,
) -> Iterable[Dict[str, Any]]:
    """Iterate over episode dicts from a .jsonl or .jsonl.gz file."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Input file not found: {p}")
    open_fn = gzip.open if p.name.endswith(".gz") else open
    total_lines = 0
    bad_lines = 0
    with open_fn(p, "rt", encoding="utf-8") as f:
        for line in f:
            total_lines += 1
            line_str = line.strip()
            if not line_str:
                continue
            try:
                yield json.loads(line_str)
            except Exception:
                bad_lines += 1
                if total_lines >= 1000 and (bad_lines / total_lines) > max_bad_rate:
                    raise RuntimeError(
                        f"Bad line rate in {p.name} exceeded {max_bad_rate * 100:.1f}% ({bad_lines}/{total_lines})"
                    )
                continue

    if total_lines > 0 and (bad_lines / total_lines) > max_bad_rate:
        raise RuntimeError(
            f"Bad line rate in {p.name} exceeded {max_bad_rate * 100:.1f}% ({bad_lines}/{total_lines})"
        )


class PairStats:
    __slots__ = (
        "n",
        "uncensored_n",
        "censored_n",
        "censored_long_n",
        "dur_hist",
        "alive_den",
        "alive_true",
        "arb_close_count",
        "last_seen_block",
    )

    def __init__(self) -> None:
        self.n: int = 0
        self.uncensored_n: int = 0
        self.censored_n: int = 0
        self.censored_long_n: int = 0
        self.dur_hist: Counter[int] = Counter()
        self.alive_den: int = 0
        self.alive_true: int = 0
        self.arb_close_count: int = 0
        self.last_seen_block: Optional[int] = None


def build_persistence_table(
    episodes: Iterable[Dict[str, Any]],
    min_samples: int = 5,
    censored_long_threshold: int = 3,
    max_rss_mb: float = 3000.0,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Build persistence table from episode records using streaming aggregation.
    Does not retain raw episode dicts in memory (Counter histogram per pair).
    Filters:
      - Only type == CROSS_POOL (default CROSS_POOL if type omitted).
      - Excludes hurdle_status == UNKNOWN.
      - Excludes left_censored episodes.
      - Deduplicates repeated episode_id across inputs.
    Returns:
      (table, meta_stats)
    """
    pairs_map: Dict[str, PairStats] = {}
    seen_episode_ids: set = set()
    total_episodes = 0
    left_censored_count = 0
    excluded_type_or_hurdle = 0
    dedup_dropped = 0
    source_max_block: Optional[int] = None

    for ep in episodes:
        total_episodes += 1

        if total_episodes % 1_000_000 == 0:
            rss_mb = get_rss_mb()
            print(
                f"[persistence_table] Processed {total_episodes:,} episodes, pairs: {len(pairs_map):,}, RSS: {rss_mb:.1f} MB",
                file=sys.stderr,
            )
            if rss_mb > max_rss_mb:
                raise RuntimeError(f"Maximum RSS exceeded: {rss_mb:.1f} MB > {max_rss_mb} MB")

        # MINOR-5: Only CROSS_POOL and hurdle_status != UNKNOWN
        ep_type = ep.get("type", "CROSS_POOL")
        if ep_type != "CROSS_POOL":
            excluded_type_or_hurdle += 1
            continue
        if ep.get("hurdle_status") == "UNKNOWN":
            excluded_type_or_hurdle += 1
            continue

        # MINOR-6: Dedup across multiple files / repeated inputs by episode_id
        ep_id = ep.get("episode_id")
        if ep_id is not None:
            if ep_id in seen_episode_ids:
                dedup_dropped += 1
                continue
            seen_episode_ids.add(ep_id)

        if bool(ep.get("left_censored")):
            left_censored_count += 1
            continue

        pa_raw = str(ep.get("pool_a") or "")
        pb_raw = str(ep.get("pool_b") or "")
        if not pa_raw or not pb_raw:
            continue

        pair_key = make_pair_key(pa_raw, pb_raw)
        stats = pairs_map.get(pair_key)
        if stats is None:
            stats = PairStats()
            pairs_map[pair_key] = stats

        stats.n += 1
        is_censored = bool(ep.get("censored"))

        if is_censored:
            stats.censored_n += 1
            dur = ep.get("duration_blocks")
            if (dur is not None and dur >= censored_long_threshold) or (
                censored_long_threshold <= 3 and bool(ep.get("alive_end_of_plus3"))
            ):
                stats.censored_long_n += 1
        else:
            stats.uncensored_n += 1
            dur = ep.get("duration_blocks")
            if dur is not None:
                stats.dur_hist[int(round(float(dur)))] += 1

            if bool(ep.get("is_arbitrage_close")) or bool(ep.get("is_competitor_close")):
                stats.arb_close_count += 1

        val = ep.get("alive_end_of_plus3")
        if val is None:
            val = ep.get("alive_at_plus_3")
        if val is not None:
            stats.alive_den += 1
            if bool(val):
                stats.alive_true += 1

        op_blk = ep.get("open_block")
        if op_blk is not None:
            op_int = int(op_blk)
            if stats.last_seen_block is None or op_int > stats.last_seen_block:
                stats.last_seen_block = op_int
            if source_max_block is None or op_int > source_max_block:
                source_max_block = op_int

    # Final RSS check
    final_rss_mb = get_rss_mb()
    if final_rss_mb > max_rss_mb:
        raise RuntimeError(f"Maximum RSS exceeded: {final_rss_mb:.1f} MB > {max_rss_mb} MB")

    table: Dict[str, Dict[str, Any]] = {}
    for pair_key, stats in sorted(pairs_map.items()):
        pa, pb = pair_key.split(":")
        dur_p50 = _calc_p50_from_hist(stats.dur_hist)
        dur_p25 = _calc_p25_from_hist(stats.dur_hist)

        if stats.uncensored_n > 0:
            le1_count = sum(cnt for d, cnt in stats.dur_hist.items() if d <= 1)
            close_le1_frac = round(le1_count / stats.uncensored_n, 6)
            arb_close_frac = round(stats.arb_close_count / stats.uncensored_n, 6)
        else:
            close_le1_frac = None
            arb_close_frac = None

        p_alive_plus3 = (
            round(stats.alive_true / stats.alive_den, 6) if stats.alive_den > 0 else None
        )

        # MAJOR-4: insufficient based on uncensored_n < min_samples
        insufficient = bool(stats.uncensored_n < min_samples)

        # MAJOR-4: censored_long_frac
        censored_long_frac = (
            round(stats.censored_long_n / stats.n, 6) if stats.n > 0 else None
        )

        table[pair_key] = {
            "pair_key": pair_key,
            "pool_a": pa,
            "pool_b": pb,
            "n": stats.n,
            "uncensored_n": stats.uncensored_n,
            "censored_n": stats.censored_n,
            "duration_p50": dur_p50,
            "duration_p25": dur_p25,
            "close_le1_frac": close_le1_frac,
            "p_duration_le1": close_le1_frac,
            "p_alive_end_of_plus3": p_alive_plus3,
            "arbitrage_close_frac": arb_close_frac,
            "last_seen_block": stats.last_seen_block,
            "insufficient": insufficient,
            "censored_long_frac": censored_long_frac,
        }

    meta = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_max_block": source_max_block,
        "total_episodes_processed": total_episodes,
        "left_censored_excluded": left_censored_count,
        "excluded_type_or_hurdle": excluded_type_or_hurdle,
        "dedup_dropped": dedup_dropped,
        "valid_episodes": total_episodes - left_censored_count - excluded_type_or_hurdle - dedup_dropped,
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
    sufficient_pairs = [v for v in table.values() if not v.get("insufficient", False)]
    insufficient_pairs = [v for v in table.values() if v.get("insufficient", False)]

    lines = [
        "# 池对历史持续性分析摘要（Persistence Table Summary）",
        "",
        "## 1. 概况",
        f"- **处理 Episode 总数**：{meta.get('total_episodes_processed', 'N/A')}",
        f"- **排除左截尾（left_censored）**：{meta.get('left_censored_excluded', 'N/A')}",
        f"- **聚合无序池对数**：{total_pairs}",
        f"- **充足样本池对数 (uncensored_n >= {meta.get('min_samples', 5)})**：{len(sufficient_pairs)}",
        f"- **样本不足标记 (insufficient, uncensored_n < {meta.get('min_samples', 5)})**：{len(insufficient_pairs)}",
        "",
        "> **统计口径说明**：",
        "> - 表中各指标宏观分布的 min/p25/p50/p75/p90/max 均采用最近秩（nearest-rank, ceil(p*n)）算法统计跨池对分布。",
        "> - 各池对在 JSON 数据集中的 `duration_p50` 字段则严格遵循 `statistics.median`（偶数个取中位数两数平均）语义，两者定义明确区分。",
        "> - 样本充分性标记 `insufficient` 基于未截尾样本数 `uncensored_n < min_samples` 判定，避免截尾长寿命池对被短截误判。",
        "",
        "## 2. 持续性指标分布（仅在充足样本池对中）",
    ]

    p50_vals = [v["duration_p50"] for v in sufficient_pairs if v.get("duration_p50") is not None]
    p25_vals = [v["duration_p25"] for v in sufficient_pairs if v.get("duration_p25") is not None]
    le1_vals = [v["close_le1_frac"] for v in sufficient_pairs if v.get("close_le1_frac") is not None]
    alive_vals = [v["p_alive_end_of_plus3"] for v in sufficient_pairs if v.get("p_alive_end_of_plus3") is not None]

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
            if (v.get("duration_p50") is not None and v["duration_p50"] >= min_p50)
            and (v.get("close_le1_frac") is not None and v["close_le1_frac"] <= max_le1)
        )
        pct_str = f"{(cnt / len(sufficient_pairs) * 100):.1f}%" if sufficient_pairs else "0.0%"
        lines.append(f"| p50 >= {min_p50} 块, le1 <= {max_le1:.1f} | {cnt} | {pct_str} |")

    lines.extend([
        "",
        "---",
        "*Report generated by tools/persistence_table.py (Offline Zero-RPC)*",
    ])
    return "\n".join(lines)


class PersistenceTable(dict):
    """Dictionary holding pair persistence records with attached metadata."""

    def __init__(self, *args, meta: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.meta = meta or {}


def _validate_table_entry(pair_key: str, entry: Any) -> None:
    """MINOR-D: Validate persistence table entry shape before running pipeline."""
    if not isinstance(entry, dict):
        raise ValueError(f"Invalid persistence table entry for {pair_key}: expected dict, got {type(entry).__name__}")

    numeric_fields = {
        "duration_p50",
        "duration_p25",
        "close_le1_frac",
        "p_duration_le1",
        "censored_long_frac",
        "p_alive_end_of_plus3",
        "arbitrage_close_frac",
        "n",
        "uncensored_n",
        "censored_n",
        "last_seen_block",
    }
    for k, v in entry.items():
        if k in numeric_fields:
            if v is None:
                continue
            if type(v) is bool or not isinstance(v, (int, float)):
                raise ValueError(
                    f"Invalid numeric value for {k} in entry {pair_key}: expected finite float/int, got {v!r}"
                )
            if not math.isfinite(v):
                raise ValueError(
                    f"Invalid numeric value for {k} in entry {pair_key}: non-finite value ({v})"
                )
        elif k == "insufficient":
            if v is not None and not isinstance(v, bool):
                raise ValueError(f"Invalid boolean value for insufficient in entry {pair_key}: got {v!r}")


def load_persistence_table(path: Union[str, Path]) -> Tuple[PersistenceTable, str]:
    """Load JSON persistence table and compute its raw SHA256 hex string."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Persistence table file not found: {p}")
    raw_bytes = p.read_bytes()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid persistence table format in {path}: expected dict")

    meta: Dict[str, Any] = {}
    if "pairs" in data and isinstance(data["pairs"], dict):
        table = data["pairs"]
        if isinstance(data.get("_meta"), dict):
            meta = data["_meta"]
    else:
        table = {k: v for k, v in data.items() if k != "_meta"}
        if isinstance(data.get("_meta"), dict):
            meta = data["_meta"]

    for k, v in table.items():
        _validate_table_entry(k, v)

    return PersistenceTable(table, meta=meta), sha256_hex


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Robinhood Chain Pair Persistence Table Builder (Zero RPC)")
    parser.add_argument("episodes_files", nargs="+", type=Path, help="Input episodes.jsonl or episodes.jsonl.gz files")
    parser.add_argument("--out-json", type=Path, required=True, help="Output JSON persistence table path")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown summary path")
    parser.add_argument("--min-samples", type=int, default=5, help="Minimum uncensored samples to not mark insufficient (default 5)")
    parser.add_argument("--censored-long-threshold", type=int, default=3, help="Minimum duration blocks to consider a censored episode as long-lived (default 3)")
    parser.add_argument("--max-rss-mb", type=float, default=3000.0, help="Maximum allowed RSS in MB before non-zero exit (default 3000)")
    parser.add_argument("--full", action="store_true", default=False, help="Output full metrics in JSON table instead of compact filter fields")

    args = parser.parse_args(argv)

    def _all_episodes():
        for f in args.episodes_files:
            yield from iter_episodes_from_file(f)

    try:
        table, meta = build_persistence_table(
            _all_episodes(),
            min_samples=args.min_samples,
            censored_long_threshold=args.censored_long_threshold,
            max_rss_mb=args.max_rss_mb,
        )
    except (RuntimeError, MemoryError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        md_text = generate_markdown_summary(table, meta)
        with open(args.out_md, "w", encoding="utf-8") as f:
            f.write(md_text)

    # Determine JSON output format: compact (default) or full
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    out_meta = {
        "generated_at_utc": meta["generated_at_utc"],
        "source_max_block": meta["source_max_block"],
        "total_episodes_processed": meta["total_episodes_processed"],
        "valid_episodes": meta["valid_episodes"],
        "unique_pairs": meta["unique_pairs"],
        "sufficient_pairs": meta["sufficient_pairs"],
        "insufficient_pairs": meta["insufficient_pairs"],
        "min_samples": meta["min_samples"],
    }
    if not args.full:
        compact_table = {
            k: {
                "duration_p50": v["duration_p50"],
                "close_le1_frac": v["close_le1_frac"],
                "p_duration_le1": v["p_duration_le1"],
                "insufficient": v["insufficient"],
                "censored_long_frac": v["censored_long_frac"],
            }
            for k, v in table.items()
        }
        out_payload = {
            "_meta": out_meta,
            "pairs": compact_table,
        }
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(out_payload, f, separators=(",", ":"), ensure_ascii=False)
    else:
        out_payload = {
            "_meta": out_meta,
            "pairs": table,
        }
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(out_payload, f, indent=2, sort_keys=True, ensure_ascii=False)

    print(f"[*] Persistence table built: {meta['unique_pairs']} pairs ({meta['sufficient_pairs']} sufficient, {meta['insufficient_pairs']} insufficient).")
    print(f"[*] Written JSON to {args.out_json}")
    if args.out_md is not None:
        print(f"[*] Written Markdown summary to {args.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

