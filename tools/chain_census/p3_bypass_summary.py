"""P3 Bypass Summary: Offline analysis and summarization of on-chain & triangular quoter bypass data.

Scope & Rules:
1. All conclusions are dynamically assembled from metric variables and can flip based on data.
   Negative conclusions are acceptable and expected where data dictates; never sugarcoat.
2. No adjectives in place of calculation. All comparisons require exact values and differences.
   If conversion cannot be performed, explicitly state "无法折算，原因是 X".
3. Degradation must be self-detected and reported. When denominators are near zero or sample size
   n is too small, explicitly mark DEGENERATE and exclude from overall judgment.
   A denominator of zero never means passed.
4. Refuses execution if P4_WINDOW exists before any expensive operation.
5. All writes strictly inside --out-dir, zero deletions, no RPC/network.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from tools.chain_census.onchain_stock_flow import PoolVersions, build_pool_versions
from tools.chain_census.report import CONTROL_NAME, onchain_quotes_section, tri_quotes_section

SNAPSHOT_SUFFIX = ".snapshot.jsonl.gz"
DEFAULT_SNAPSHOT_NAMES = (
    "oq_p3a.snapshot.jsonl.gz",
    "oq_p3b.snapshot.jsonl.gz",
    "tri_p3a.snapshot.jsonl.gz",
    "tri_p3b.snapshot.jsonl.gz",
    "tri_p3c.snapshot.jsonl.gz",
)
MIN_NON_DEGENERATE_N = 5


class P4WindowActiveError(RuntimeError):
    """Raised when /data/census_work/P4_WINDOW exists."""
    pass


def check_p4_window(work_root: Path) -> None:
    """Refuse execution immediately when P4_WINDOW exists."""
    p4_flag = Path(work_root) / "P4_WINDOW"
    if p4_flag.exists():
        raise P4WindowActiveError(
            f"P4_WINDOW 标志文件存在 ({p4_flag})，拒绝执行昂贵操作以保护生产窗口"
        )


def compute_file_sha256(path: Path) -> str:
    """Calculate SHA256 of a local file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _parse_int(val: Any) -> Optional[int]:
    """Safely parse integer or hex string to integer."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    try:
        s = str(val).strip()
        if s.startswith("0x") or s.startswith("0X"):
            return int(s, 16)
        return int(s)
    except (ValueError, TypeError):
        return None


def is_assumed_record(row: Dict[str, Any]) -> bool:
    """Determine if a row relies on assumed v2 fee (never mix with verified)."""
    vfa = row.get("v2_fee_assumed")
    vfal = row.get("v2_fee_assumed_legs")

    if isinstance(vfa, bool) and vfa:
        return True
    if isinstance(vfa, (list, tuple)) and any(bool(x) for x in vfa):
        return True

    if isinstance(vfal, bool) and vfal:
        return True
    if isinstance(vfal, (list, tuple)) and any(bool(x) for x in vfal):
        return True

    return False


def is_tri_record(row: Dict[str, Any]) -> bool:
    """Identify if row is triangular quoter output vs onchain quoter output."""
    if "trigger_source" in row or "trigger_pool" in row or "venue_combo" in row:
        return True
    if "pools" in row and isinstance(row.get("pools"), list):
        return True
    return False


@dataclass
class SegmentMetadata:
    segment_id: int
    available: bool
    from_block: Optional[int] = None
    to_block: Optional[int] = None
    report_path: Optional[str] = None
    shards_dir: Optional[str] = None
    reason: Optional[str] = None


def load_segment_metadata(
    data_root: Path, segments: Sequence[int]
) -> Dict[int, SegmentMetadata]:
    """Load census_report.json and shards availability for each segment."""
    meta: Dict[int, SegmentMetadata] = {}
    for seg in sorted(segments):
        seg_dir = Path(data_root) / f"census_p3as{seg}"
        cand_reports = [
            seg_dir / "report_final" / "census_report.json",
            seg_dir / "census_report.json",
        ]
        rep_file: Optional[Path] = None
        for cand in cand_reports:
            if cand.exists():
                rep_file = cand
                break

        if not rep_file:
            meta[seg] = SegmentMetadata(
                segment_id=seg,
                available=False,
                reason="census_report.json 未找到",
            )
            continue

        try:
            with open(rep_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as ex:
            meta[seg] = SegmentMetadata(
                segment_id=seg,
                available=False,
                report_path=str(rep_file),
                reason=f"census_report.json 解析失败: {ex}",
            )
            continue

        fb = _parse_int(data.get("from_block"))
        tb = _parse_int(data.get("to_block"))
        if fb is None or tb is None or fb > tb:
            meta[seg] = SegmentMetadata(
                segment_id=seg,
                available=False,
                report_path=str(rep_file),
                reason=f"区间边界缺失或无效 (from_block={fb}, to_block={tb})",
            )
            continue

        # Check shards directory
        shards_dir = seg_dir / "shards"
        has_shards = shards_dir.is_dir() and any(
            shards_dir.glob("logs_*_*.jsonl*")
        )

        meta[seg] = SegmentMetadata(
            segment_id=seg,
            available=True,
            from_block=fb,
            to_block=tb,
            report_path=str(rep_file),
            shards_dir=str(shards_dir) if has_shards else None,
        )
    return meta


def discover_snapshots(
    snapshots_dir: Optional[Path],
    quotes_paths: Optional[Sequence[Path]],
    work_root: Path,
    allow_growing: bool = False,
) -> List[Path]:
    """Locate immutable snapshot gzip files. Refuse growing gzips by default."""
    found: List[Path] = []
    if quotes_paths:
        for p in quotes_paths:
            path_obj = Path(p)
            if not allow_growing and not path_obj.name.endswith(SNAPSHOT_SUFFIX):
                raise ValueError(
                    f"输入文件 {path_obj.name} 不具有快照后缀 {SNAPSHOT_SUFFIX}。"
                    "按规范默认严禁直接读取增长中 gzip；若经授权请显式使用 --allow-growing。"
                )
            if path_obj.exists():
                found.append(path_obj)
            else:
                raise FileNotFoundError(f"指定的快照文件不存在: {path_obj}")

    if snapshots_dir:
        s_dir = Path(snapshots_dir)
        if s_dir.is_dir():
            for f in sorted(s_dir.iterdir()):
                if f.name.endswith(SNAPSHOT_SUFFIX):
                    if f not in found:
                        found.append(f)

    # If neither explicitly given, try standard locations under work_root
    if not quotes_paths and not snapshots_dir:
        candidates = [
            work_root / "onchain",
            work_root / "snapshots",
            work_root,
        ]
        for c in candidates:
            if c.is_dir():
                for name in DEFAULT_SNAPSHOT_NAMES:
                    target = c / name
                    if target.exists() and target not in found:
                        found.append(target)

    return sorted(found)


@dataclass
class SegmentRowsAccumulator:
    oq_verified: List[Dict[str, Any]]
    oq_assumed: List[Dict[str, Any]]
    tri_verified: List[Dict[str, Any]]
    tri_assumed: List[Dict[str, Any]]
    fallback_head_count: int = 0


def stream_snapshots_to_segments(
    snapshot_files: Sequence[Path],
    segment_meta: Dict[int, SegmentMetadata],
    work_root: Path,
) -> Tuple[
    Dict[int, SegmentRowsAccumulator],
    Dict[str, Dict[str, Any]],
    Dict[str, Dict[str, int]],
    Dict[str, int],
]:
    """Stream once over all snapshots and group by segment.

    Tracks SHA256, row counts, exclusions, and per-source per-segment counts.
    """
    check_p4_window(work_root)

    accumulators: Dict[int, SegmentRowsAccumulator] = {
        seg: SegmentRowsAccumulator([], [], [], [])
        for seg in segment_meta.keys()
    }

    source_stats: Dict[str, Dict[str, Any]] = {}
    per_source_per_seg: Dict[str, Dict[str, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    global_exclusions = {
        "pre_signal_status": 0,
        "head_lag_pre_signal": 0,
        "missing_or_corrupt_fields": 0,
        "unrecognized_row_type": 0,
        "out_of_segments_range": 0,
    }

    # Prepare active segment boundaries
    active_ranges: List[Tuple[int, int, int]] = []
    for seg, m in segment_meta.items():
        if m.available and m.from_block is not None and m.to_block is not None:
            active_ranges.append((m.from_block, m.to_block, seg))
    active_ranges.sort()

    for snap in snapshot_files:
        check_p4_window(work_root)
        source_name = snap.name
        sha256 = compute_file_sha256(snap)
        file_size = snap.stat().st_size

        total_lines = 0
        accepted_lines = 0
        file_exclusions = Counter()

        with gzip.open(snap, "rt", encoding="utf-8", errors="replace") as gz:
            for line in gz:
                total_lines += 1
                line = line.strip()
                if not line:
                    continue

                try:
                    row = json.loads(line)
                except Exception:
                    file_exclusions["missing_or_corrupt_fields"] += 1
                    global_exclusions["missing_or_corrupt_fields"] += 1
                    continue

                if not isinstance(row, dict):
                    file_exclusions["missing_or_corrupt_fields"] += 1
                    global_exclusions["missing_or_corrupt_fields"] += 1
                    continue

                is_tri = is_tri_record(row)
                is_oq = not is_tri and (
                    "pool_cheap" in row or "category" in row
                )

                if not is_tri and not is_oq:
                    file_exclusions["unrecognized_row_type"] += 1
                    global_exclusions["unrecognized_row_type"] += 1
                    continue

                head = _parse_int(row.get("head"))
                is_fallback = False

                if is_oq:
                    block = _parse_int(row.get("block"))
                else:
                    tb = _parse_int(row.get("trigger_block"))
                    if tb is not None:
                        block = tb
                    else:
                        block = head
                        is_fallback = True

                if block is None or head is None:
                    file_exclusions["missing_or_corrupt_fields"] += 1
                    global_exclusions["missing_or_corrupt_fields"] += 1
                    continue

                # PRE_SIGNAL exclusion: r.status == PRE_SIGNAL or head < trigger/block
                if row.get("status") == "PRE_SIGNAL":
                    file_exclusions["pre_signal_status"] += 1
                    global_exclusions["pre_signal_status"] += 1
                    continue

                if head < block:
                    file_exclusions["head_lag_pre_signal"] += 1
                    global_exclusions["head_lag_pre_signal"] += 1
                    continue

                # Segment boundary assignment: integer block in [from_block, to_block]
                target_seg: Optional[int] = None
                for fb, tb_lim, seg_id in active_ranges:
                    if fb <= block <= tb_lim:
                        target_seg = seg_id
                        break

                if target_seg is None:
                    file_exclusions["out_of_segments_range"] += 1
                    global_exclusions["out_of_segments_range"] += 1
                    continue

                # Assign row to verified / assumed
                acc = accumulators[target_seg]
                if is_fallback:
                    acc.fallback_head_count += 1

                assumed = is_assumed_record(row)
                is_control = (row.get("category") == CONTROL_NAME)

                if is_oq:
                    if is_control:
                        # Retain CONTROL in both for agreement evaluation
                        acc.oq_verified.append(row)
                        acc.oq_assumed.append(row)
                    elif assumed:
                        acc.oq_assumed.append(row)
                    else:
                        acc.oq_verified.append(row)
                else:
                    if assumed:
                        acc.tri_assumed.append(row)
                    else:
                        acc.tri_verified.append(row)

                accepted_lines += 1
                per_source_per_seg[source_name][str(target_seg)] += 1

        source_stats[source_name] = {
            "path": str(snap),
            "sha256": sha256,
            "bytes": file_size,
            "total_lines": total_lines,
            "accepted_lines": accepted_lines,
            "exclusions": dict(file_exclusions),
        }

    return (
        accumulators,
        source_stats,
        dict(per_source_per_seg),
        global_exclusions,
    )


def build_dynamic_conclusion(
    segment_id: int,
    oq_v_sec: Dict[str, Any],
    oq_a_sec: Dict[str, Any],
    tri_v_sec: Dict[str, Any],
    tri_a_sec: Dict[str, Any],
) -> Dict[str, Any]:
    """Dynamically assemble conclusions from numeric criteria.

    Strict rules:
    - No static conclusion strings.
    - Zero denominator never means passed.
    - Low sample size (n < 5) is marked DEGENERATE and excluded from judgment.
    - No adjectives: all assertions must follow exact numbers and differences.
    - Explicitly state negative results are expected and acceptable where data dictates.
    """
    oq_v_tot = oq_v_sec.get("non_control_total", {})
    oq_v_quoted = oq_v_tot.get("quoted", 0)
    oq_v_pos = oq_v_tot.get("positive_gross", 0)
    oq_v_val = oq_v_tot.get("clusters", {}).get("value_sum_usd", 0.0)

    oq_a_tot = oq_a_sec.get("non_control_total", {})
    oq_a_quoted = oq_a_tot.get("quoted", 0)
    oq_a_pos = oq_a_tot.get("positive_gross", 0)
    oq_a_val = oq_a_tot.get("clusters", {}).get("value_sum_usd", 0.0)

    tri_v_quoted = tri_v_sec.get("quoted", 0)
    tri_v_pos_n = tri_v_sec.get("positive_net", 0)
    tri_a_quoted = tri_a_sec.get("quoted", 0)
    tri_a_pos_n = tri_a_sec.get("positive_net", 0)

    # Agreement metrics
    ctl = oq_v_sec.get("control_consistency", {})
    n_cmp = ctl.get("n_compared", 0)
    rate = ctl.get("sign_agreement")
    threshold = ctl.get("threshold", 0.95)

    degenerate_reasons: List[str] = []
    is_degenerate = False

    if oq_v_quoted == 0 and tri_v_quoted == 0:
        is_degenerate = True
        degenerate_reasons.append("该段验证组报价总数 n=0，分母为 0，不构成判定样本")
    elif (oq_v_quoted + tri_v_quoted) < MIN_NON_DEGENERATE_N:
        is_degenerate = True
        degenerate_reasons.append(
            f"该段验证组报价总数 n={oq_v_quoted + tri_v_quoted} < {MIN_NON_DEGENERATE_N}，样本过小"
        )

    if n_cmp == 0:
        degenerate_reasons.append("对照组比对数 n=0，分母为 0，对照一致率无法计算")
    elif n_cmp < MIN_NON_DEGENERATE_N:
        degenerate_reasons.append(
            f"对照组比对数 n={n_cmp} < {MIN_NON_DEGENERATE_N}，样本过小"
        )

    # Numerical difference vs threshold
    diff_rate_str = "无法折算，原因是 对照组有效比对数 n=0"
    agreement_passed = False
    if rate is not None:
        diff = rate - threshold
        diff_rate_str = f"数值={rate:.4f}，阈值={threshold:.4f}，差值={diff:+.4f}"
        if diff >= 0:
            agreement_passed = True

    # Assemble verdict sentences
    sentences: List[str] = []
    if is_degenerate:
        verdict_code = "DEGENERATE"
        sentences.append(
            f"[DEGENERATE 退化] 段 {segment_id} 判据退化: {'; '.join(degenerate_reasons)}。排除出总判。"
        )
    else:
        if (oq_v_pos + tri_v_pos_n) == 0:
            verdict_code = "ZERO_POSITIVE_OPPORTUNITY"
            sentences.append(
                f"段 {segment_id} 验证组正利润机会为 0（oq_pos={oq_v_pos}, tri_pos={tri_v_pos_n}）。"
                "结论为负是可接受且符合预期的统计结果，严禁粉饰。"
            )
        else:
            verdict_code = "POSITIVE_OBSERVED"
            sentences.append(
                f"段 {segment_id} 验证组观测到正利润机会：两腿净毛利>0 {oq_v_pos} 条（簇值 {oq_v_val:.6g} USD），"
                f"三角净利>0 {tri_v_pos_n} 条。"
            )

    sentences.append(
        f"对照组一致性：比对样本数 n={n_cmp}，符合率 {diff_rate_str}（判定={'达标' if agreement_passed else '未达标或退化'}）。"
    )
    sentences.append(
        f"假设费率组（隔离观察，不计入主判）：oq_assumed 报价 {oq_a_quoted} 条，毛利>0 {oq_a_pos} 条（簇值 {oq_a_val:.6g} USD）；"
        f"tri_assumed 报价 {tri_a_quoted} 条，净利>0 {tri_a_pos_n} 条。"
    )

    full_conclusion = " ".join(sentences)
    return {
        "verdict_code": verdict_code,
        "is_degenerate": is_degenerate,
        "degenerate_reasons": degenerate_reasons,
        "agreement_evaluation": {
            "n_compared": n_cmp,
            "sign_agreement": rate,
            "threshold": threshold,
            "comparison_detail": diff_rate_str,
            "passed": agreement_passed,
        },
        "conclusion_text": full_conclusion,
    }


def analyze_segment(
    seg: int,
    meta: SegmentMetadata,
    acc: SegmentRowsAccumulator,
    static_min_blocks: int,
    work_root: Path,
) -> Dict[str, Any]:
    """Execute offline section evaluations for a single segment."""
    check_p4_window(work_root)

    if not meta.available:
        return {
            "segment_id": seg,
            "available": False,
            "reason": meta.reason,
            "bounds": None,
        }

    shards_dir = Path(meta.shards_dir) if meta.shards_dir else None

    # Verified versions
    ver_oq_v = None
    ver_tri_v = None
    # Assumed versions
    ver_oq_a = None
    ver_tri_a = None

    if shards_dir and shards_dir.is_dir():
        pools_oq_v = {
            p
            for r in acc.oq_verified
            for p in (r.get("pool_cheap"), r.get("pool_expensive"))
            if p
        }
        if pools_oq_v:
            ver_oq_v = build_pool_versions(shards_dir, pools_oq_v)

        pools_oq_a = {
            p
            for r in acc.oq_assumed
            for p in (r.get("pool_cheap"), r.get("pool_expensive"))
            if p
        }
        if pools_oq_a:
            ver_oq_a = build_pool_versions(shards_dir, pools_oq_a)

        pools_tri_v = {p for r in acc.tri_verified for p in (r.get("pools") or []) if p}
        if pools_tri_v:
            ver_tri_v = build_pool_versions(shards_dir, pools_tri_v)

        pools_tri_a = {p for r in acc.tri_assumed for p in (r.get("pools") or []) if p}
        if pools_tri_a:
            ver_tri_a = build_pool_versions(shards_dir, pools_tri_a)

    oq_v_sec = onchain_quotes_section(
        acc.oq_verified, stats=None, versions=ver_oq_v, static_min_blocks=static_min_blocks
    )
    oq_a_sec = onchain_quotes_section(
        acc.oq_assumed, stats=None, versions=ver_oq_a, static_min_blocks=static_min_blocks
    )
    tri_v_sec = tri_quotes_section(
        acc.tri_verified, stats=None, versions=ver_tri_v, static_min_blocks=static_min_blocks
    )
    tri_a_sec = tri_quotes_section(
        acc.tri_assumed, stats=None, versions=ver_tri_a, static_min_blocks=static_min_blocks
    )

    verdict = build_dynamic_conclusion(seg, oq_v_sec, oq_a_sec, tri_v_sec, tri_a_sec)

    return {
        "segment_id": seg,
        "available": True,
        "from_block": meta.from_block,
        "to_block": meta.to_block,
        "shards_present": shards_dir is not None,
        "fallback_head_count": acc.fallback_head_count,
        "counts": {
            "oq_verified_rows": len(acc.oq_verified),
            "oq_assumed_rows": len(acc.oq_assumed),
            "tri_verified_rows": len(acc.tri_verified),
            "tri_assumed_rows": len(acc.tri_assumed),
        },
        "onchain_quotes_verified": oq_v_sec,
        "onchain_quotes_assumed": oq_a_sec,
        "tri_quotes_verified": tri_v_sec,
        "tri_quotes_assumed": tri_a_sec,
        "hook_reachable_revert_summary": {
            "oq_verified": oq_v_sec.get("hook_revert"),
            "tri_verified": tri_v_sec.get("hook_revert"),
        },
        "next_block_persistence": {
            "oq_verified_known": oq_v_sec.get("non_control_total", {}).get(
                "next_block_known"
            ),
            "oq_verified_share": oq_v_sec.get("non_control_total", {}).get(
                "next_block_still_positive_share"
            ),
            "tri_verified_known": tri_v_sec.get("next_block_known"),
            "tri_verified_share": tri_v_sec.get(
                "next_block_still_positive_share"
            ),
        },
        "verdict": verdict,
        "caveats": {
            "gas_estimate": "tri_scanner 采用 2 腿中位 x 1.5 估算，未实测 3 腿实际执行 gas；hook 额外 gas 未建模时净利偏高",
            "protocol_versions": "仅包含窗口内已建模池协议；无全局 24h 存量外推，不采用伪顶层 cluster top5 汇总",
            "negative_verdict_acceptable": "结论为负是可接受、甚至预期的结果，不要粉饰",
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="P3 Bypass Summary: Offline analysis of onchain and tri quoter bypass snapshots."
    )
    parser.add_argument(
        "--segments",
        type=int,
        nargs="+",
        default=[1, 2, 3, 4, 5, 6],
        help="Segment numbers to process (default: 1 2 3 4 5 6)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path("/data"),
        help="Root path containing census_p3asN directories (default: /data)",
    )
    parser.add_argument(
        "--work-root",
        type=Path,
        default=Path("/data/census_work"),
        help="Root path containing work control flags (default: /data/census_work)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Directory to write output JSON files (required)",
    )
    parser.add_argument(
        "--quotes",
        type=Path,
        action="append",
        default=None,
        help="Explicit snapshot gzip file paths (can repeat)",
    )
    parser.add_argument(
        "--snapshots-dir",
        type=Path,
        default=None,
        help="Directory to search for .snapshot.jsonl.gz files",
    )
    parser.add_argument(
        "--static-min-blocks",
        type=int,
        default=600,
        help="Minimum static blocks to classify as stock (default: 600)",
    )
    parser.add_argument(
        "--allow-growing",
        action="store_true",
        default=False,
        help="Explicitly permit reading non-snapshot files (default: False)",
    )

    args = parser.parse_args(argv)

    # 1. P4_WINDOW guard check before any work
    check_p4_window(args.work_root)

    # 2. Locate snapshot files
    snapshots = discover_snapshots(
        snapshots_dir=args.snapshots_dir,
        quotes_paths=args.quotes,
        work_root=args.work_root,
        allow_growing=args.allow_growing,
    )
    if not snapshots:
        sys.stderr.write(
            "错误: 未找到任何有效的快照文件 (.snapshot.jsonl.gz)。请检查 --quotes 或 --snapshots-dir。\n"
        )
        return 1

    # 3. Load segment metadata
    check_p4_window(args.work_root)
    segment_meta = load_segment_metadata(args.data_root, args.segments)

    # 4. Stream once through snapshots and group by segment
    accumulators, source_stats, per_source_per_seg, global_exclusions = (
        stream_snapshots_to_segments(snapshots, segment_meta, args.work_root)
    )

    # 5. Output directory preparation strictly inside --out-dir
    check_p4_window(args.work_root)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 6. Analyze each segment and write per-segment compact JSON
    segment_summaries: Dict[str, Any] = {}
    for seg in sorted(args.segments):
        check_p4_window(args.work_root)
        meta = segment_meta[seg]
        acc = accumulators[seg]
        seg_res = analyze_segment(
            seg, meta, acc, args.static_min_blocks, args.work_root
        )
        segment_summaries[str(seg)] = seg_res

        seg_file = out_dir / f"segment_{seg}_bypass_summary.json"
        with open(seg_file, "w", encoding="utf-8") as f:
            json.dump(seg_res, f, ensure_ascii=False, indent=2)

    # 7. Write combined JSON summary
    check_p4_window(args.work_root)
    combined = {
        "schema_version": "p3_bypass_summary_v1.0",
        "segments": list(sorted(args.segments)),
        "sources": source_stats,
        "per_source_per_segment_counts": per_source_per_seg,
        "global_exclusions": global_exclusions,
        "segment_summaries": segment_summaries,
        "method_caveats": [
            "全部为理论值（eth_call 精确往返/三腿报价）；无全局 24h 存量外推；无伪顶层 cluster top5 虚构数字",
            "gas 为 ESTIMATE（三角采用 2 腿中位 x 1.5），hook 未建模 gas 时净利偏高",
            "PRE_SIGNAL（含 head < trigger/block 滞后）已显式排除并计数",
            "假设费率组（v2_fee_assumed / v2_fee_assumed_legs）与验证组严格隔离，不混入主判",
            "分母为 0 或样本量 n < 5 显式标 DEGENERATE 并排除出总判；分母为 0 绝不代表通过",
            "结论为负是可接受、甚至预期的结果，严禁粉饰",
        ],
    }
    combined_file = out_dir / "p3_bypass_combined_summary.json"
    with open(combined_file, "w", encoding="utf-8") as f:
        json.dump(combined, f, ensure_ascii=False, indent=2)

    sys.stdout.write(
        f"P3 Bypass Summary 成功完成。已写入 {len(segment_summaries)} 个段报告与合并报告至 {out_dir}\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
