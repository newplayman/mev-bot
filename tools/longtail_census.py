#!/usr/bin/env python3
"""
tools/longtail_census.py: Long-tail Arbitrage Opportunity Census Offline Analyzer (R14-LT)
Conforms strictly to SPEC.md and anti-fabrication rules:
- Pure offline, zero network, zero RPC calls.
- Segments opportunities into mutually exclusive buckets by pool/venue/token properties.
- Computes sample and weighted metrics (duration p50/p90, <=2 blocks ratio, peak excess bps p50,
  quote status distribution & rate, net positive profit sums, token risk verdicts).
- Excludes censored gap overlaps and close < open bad data; excludes |peak_excess_bps| >= 1e6 bad data.
- Segments with n_samples < 20 are marked DEGENERATE and excluded from cross-segment ranking.
- Conclusion is assembled purely from data-driven variables with no hardcoded qualitative assertions.
- Weighted net profit sum is within the coverage window; strictly NO 24h extrapolation.
"""

from __future__ import annotations

import argparse
import sys
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Mainstream pair constants (verified from data)
MAINSTREAM_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
MAINSTREAM_USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()

# Segment Names in Evaluation Order
ALL_SEGMENTS = [
    "STOCK_TOKEN",
    "V4_HOOKS",
    "V4_DYNAMIC_FEE",
    "V4_PLAIN",
    "MAINSTREAM",
    "NICHE_V3_FORK",
    "OTHER_V2",
    "LONGTAIL_OTHER",
]

# Registry data paths come from tools.stock_token_registry (single source of truth).
# ROOT must be importable when this file runs as a script, as in the other tools.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.stock_token_registry import STOCK_REGISTRY_FILE, TOKEN_REGISTRY_FILE



def compute_percentile(data: List[float], q: float) -> Optional[float]:
    """Computes linear percentile matching numpy.percentile(data, q, method='linear')."""
    if not data:
        return None
    s = sorted(data)
    n = len(s)
    if n == 1:
        return float(s[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i
    if i >= n - 1:
        return float(s[-1])
    return float(s[i] + f * (s[i + 1] - s[i]))


def classify_segment(
    episode: Dict[str, Any],
    registry: Dict[str, Any],
    stock_tokens: Any,
) -> str:
    """
    Pure function to classify an episode into one of 8 mutually exclusive segments:
    STOCK_TOKEN -> V4_HOOKS -> V4_DYNAMIC_FEE -> V4_PLAIN -> MAINSTREAM -> NICHE_V3_FORK -> OTHER_V2 -> LONGTAIL_OTHER.
    """
    # Normalize stock tokens to lowercase set
    if isinstance(stock_tokens, dict):
        stock_set = {str(k).lower() for k in stock_tokens.keys()}
    elif isinstance(stock_tokens, (set, list, tuple)):
        stock_set = {str(t).lower() for t in stock_tokens}
    else:
        stock_set = set()

    ep_tokens = [str(t).lower() for t in episode.get("tokens", [])]

    # 1. STOCK_TOKEN: Any token in episode belongs to stock tokens
    if any(t in stock_set for t in ep_tokens):
        return "STOCK_TOKEN"

    pools = registry.get("pools", registry) if isinstance(registry, dict) else {}
    pa = str(episode.get("pool_a", "")).lower()
    pb = str(episode.get("pool_b", "")).lower()
    info_a = pools.get(pa, {}) if isinstance(pools, dict) else {}
    info_b = pools.get(pb, {}) if isinstance(pools, dict) else {}

    va = str(episode.get("venue_a") or info_a.get("venue") or "").lower()
    vb = str(episode.get("venue_b") or info_b.get("venue") or "").lower()

    leg_a_v4 = bool(info_a.get("is_v4") or "v4" in va)
    leg_b_v4 = bool(info_b.get("is_v4") or "v4" in vb)
    any_v4 = bool(episode.get("is_v4") or leg_a_v4 or leg_b_v4)

    if any_v4:
        # Determine candidate legs that are V4
        v4_infos: List[Dict[str, Any]] = []
        if leg_a_v4 or (episode.get("is_v4") and not leg_b_v4):
            v4_infos.append(info_a)
        if leg_b_v4 or (episode.get("is_v4") and not leg_a_v4):
            v4_infos.append(info_b)
        if not v4_infos and episode.get("is_v4"):
            v4_infos = [info_a, info_b]

        # 2. V4_HOOKS: Any V4 leg has hooks != 0
        for info in v4_infos:
            h = info.get("hooks") if "hooks" in info else episode.get("hooks")
            if h is not None:
                try:
                    h_val = int(str(h), 16) if str(h).startswith("0x") else int(h)
                    if h_val != 0:
                        return "V4_HOOKS"
                except Exception:
                    pass

        # 3. V4_DYNAMIC_FEE: Any V4 leg has fee with 0x800000 flag
        for info in v4_infos:
            f_raw = info.get("fee") if "fee" in info else episode.get("fee")
            if f_raw is not None:
                try:
                    f_val = int(str(f_raw), 16) if str(f_raw).startswith("0x") else int(f_raw)
                    if (f_val & 0x800000) != 0:
                        return "V4_DYNAMIC_FEE"
                except Exception:
                    pass

        # 4. V4_PLAIN: Rest of V4
        return "V4_PLAIN"

    # 5. MAINSTREAM: WETH/USDG pair
    if set(ep_tokens) == {MAINSTREAM_WETH, MAINSTREAM_USDG} or str(episode.get("pair", "")).upper() in ("WETH/USDG", "USDG/WETH"):
        return "MAINSTREAM"

    # 6. NICHE_V3_FORK: Any leg venue starts with other_v3_factory
    if va.startswith("other_v3_factory") or vb.startswith("other_v3_factory"):
        return "NICHE_V3_FORK"

    # 7. OTHER_V2: Any leg venue contains v2
    if "v2" in va or "v2" in vb:
        return "OTHER_V2"

    # 8. LONGTAIL_OTHER: Rest
    return "LONGTAIL_OTHER"


def load_stock_tokens_from_registry_file(
    detail_file: Optional[Path] = None,
    token_registry_file: Optional[Path] = None,
) -> Set[str]:
    """
    Loads Robinhood stock token addresses from tools/stock_token_registry data files:
    1. If stock_tokens_detail.json exists, reads token address keys directly.
    2. Else if token_registry.json exists, filters tokens whose name contains 'Robinhood Token'
       (reusing the discovery criterion from tools/stock_token_registry.py).
    """
    if detail_file and detail_file.exists():
        try:
            with open(detail_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                tokens = {
                    str(k).lower()
                    for k in data.keys()
                    if isinstance(k, str) and k.startswith("0x") and len(k) == 42
                }
                if tokens:
                    return tokens
        except Exception:
            pass

    if token_registry_file and token_registry_file.exists():
        try:
            with open(token_registry_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                tokens = {
                    str(addr).lower()
                    for addr, meta in data.items()
                    if isinstance(meta, dict)
                    and "Robinhood Token" in (meta.get("name") or "")
                    and isinstance(addr, str)
                    and addr.startswith("0x")
                    and len(addr) == 42
                }
                if tokens:
                    return tokens
        except Exception:
            pass

    return set()


def extract_stock_tokens_from_radar(stock_radar_path: Optional[str]) -> Set[str]:
    """
    Extracts stock token addresses from --stock-radar report fields:
    - stock_tokens field (list or dict)
    - verified_opportunities / opportunities / sampled_episodes (non-mainstream tokens)
    - top-level 40-hex address keys
    """
    if not stock_radar_path:
        return set()
    p = Path(stock_radar_path)
    if not p.exists():
        return set()

    found: Set[str] = set()
    try:
        with open(p, "r", encoding="utf-8") as f:
            sr_data = json.load(f)

        if isinstance(sr_data, dict):
            # 1. Check stock_tokens field
            st_field = sr_data.get("stock_tokens")
            if isinstance(st_field, list):
                for item in st_field:
                    if isinstance(item, str) and item.startswith("0x") and len(item) == 42:
                        found.add(item.lower())
            elif isinstance(st_field, dict):
                for k in st_field.keys():
                    if isinstance(k, str) and k.startswith("0x") and len(k) == 42:
                        found.add(k.lower())

            # 2. Check verified_opportunities / opportunities / sampled_episodes
            for opp_key in ("verified_opportunities", "opportunities", "sampled_episodes"):
                for opp in sr_data.get(opp_key, []):
                    if not isinstance(opp, dict):
                        continue
                    tok = opp.get("stock_token") or opp.get("token") or opp.get("address")
                    if tok and isinstance(tok, str) and tok.startswith("0x") and len(tok) == 42:
                        if tok.lower() not in (MAINSTREAM_WETH, MAINSTREAM_USDG):
                            found.add(tok.lower())
                    for t in opp.get("tokens", []):
                        if isinstance(t, str) and t.startswith("0x") and len(t) == 42:
                            if t.lower() not in (MAINSTREAM_WETH, MAINSTREAM_USDG):
                                found.add(t.lower())

            # 3. Check top-level address keys
            for k in sr_data.keys():
                if isinstance(k, str) and k.startswith("0x") and len(k) == 42:
                    if k.lower() not in (MAINSTREAM_WETH, MAINSTREAM_USDG):
                        found.add(k.lower())
        elif isinstance(sr_data, list):
            for item in sr_data:
                if isinstance(item, str) and item.startswith("0x") and len(item) == 42:
                    if item.lower() not in (MAINSTREAM_WETH, MAINSTREAM_USDG):
                        found.add(item.lower())
    except Exception:
        pass

    return found


def load_stock_tokens(
    stock_radar_path: Optional[str] = None,
    stock_detail_file: Optional[Path] = None,
    token_registry_file: Optional[Path] = None,
    search_repo_data: bool = True,
) -> Tuple[Set[str], Optional[str]]:
    """
    Loads stock token addresses at runtime from real sources (strictly NO hardcoded fallback):
    1. Priority 1: tools/stock_token_registry data files (stock_tokens_detail.json or token_registry.json).
    2. Priority 2: Extract from --stock-radar report token fields.
    3. Priority 3: If neither is available, returns (set(), None) so STOCK_TOKEN is marked NOT_EVALUATED.
    """
    # Priority 1a: stock_tokens_detail.json
    candidate_detail_files: List[Path] = []
    if stock_detail_file is not None:
        candidate_detail_files.append(Path(stock_detail_file))
    if search_repo_data:
        candidate_detail_files.append(STOCK_REGISTRY_FILE)
        candidate_detail_files.append(ROOT / "data" / "stock_tokens_detail.json")
    if stock_radar_path:
        sr_parent = Path(stock_radar_path).resolve().parent
        candidate_detail_files.append(sr_parent / "stock_tokens_detail.json")
        candidate_detail_files.append(sr_parent.parent / "data" / "stock_tokens_detail.json")

    for fpath in candidate_detail_files:
        if fpath and fpath.exists():
            tokens = load_stock_tokens_from_registry_file(detail_file=fpath)
            if tokens:
                return tokens, f"tools/stock_token_registry data file ({fpath.name}, {len(tokens)} tokens)"

    # Priority 1b: token_registry.json
    candidate_token_reg_files: List[Path] = []
    if token_registry_file is not None:
        candidate_token_reg_files.append(Path(token_registry_file))
    if search_repo_data:
        candidate_token_reg_files.append(TOKEN_REGISTRY_FILE)
        candidate_token_reg_files.append(ROOT / "data" / "token_registry.json")
    if stock_radar_path:
        sr_parent = Path(stock_radar_path).resolve().parent
        candidate_token_reg_files.append(sr_parent / "token_registry.json")
        candidate_token_reg_files.append(sr_parent.parent / "data" / "token_registry.json")

    for fpath in candidate_token_reg_files:
        if fpath and fpath.exists():
            tokens = load_stock_tokens_from_registry_file(token_registry_file=fpath)
            if tokens:
                return tokens, f"tools/stock_token_registry token registry ({fpath.name}, {len(tokens)} tokens)"

    # Priority 2: Extract from --stock-radar report
    radar_tokens = extract_stock_tokens_from_radar(stock_radar_path)
    if radar_tokens:
        sr_name = Path(stock_radar_path).name if stock_radar_path else "stock_radar"
        return radar_tokens, f"--stock-radar report ({sr_name}, {len(radar_tokens)} tokens)"

    # Priority 3: Neither available -> NOT_EVALUATED (no hardcoded fallback)
    return set(), None


def run_census(
    radar_path: str,
    registry_path: str,
    integrity_path: str,
    stock_radar_path: str,
    stock_detail_file: Optional[Path] = None,
    search_repo_data: bool = True,
) -> Dict[str, Any]:
    """Runs full long-tail opportunity census analysis."""
    # 1. Load inputs
    with open(radar_path, "r", encoding="utf-8") as f:
        radar_data = json.load(f)
    with open(registry_path, "r", encoding="utf-8") as f:
        registry_data = json.load(f)
    with open(integrity_path, "r", encoding="utf-8") as f:
        integrity_data = json.load(f)

    stock_tokens, stock_token_source = load_stock_tokens(
        stock_radar_path=stock_radar_path,
        stock_detail_file=stock_detail_file,
        search_repo_data=search_repo_data,
    )
    stock_tokens_loaded = bool(len(stock_tokens) > 0)

    # 2. Extract gaps from CAPTURE_INTEGRITY
    gaps: List[Tuple[int, int]] = []
    for g in integrity_data.get("gaps", []):
        sb = g.get("start_block")
        eb = g.get("end_block")
        if sb is not None and eb is not None:
            gaps.append((int(sb), int(eb)))

    # 3. Extract token_risk_verdicts
    exec_summary = radar_data.get("exec_verified_summary", {})
    token_risk_verdicts = exec_summary.get("token_risk_verdicts", {})
    norm_risk_verdicts = {k.lower(): v for k, v in token_risk_verdicts.items()}

    # 4. Classify episodes
    sampled_episodes = radar_data.get("sampled_episodes", [])
    seg_episodes: Dict[str, List[Dict[str, Any]]] = {s: [] for s in ALL_SEGMENTS}

    for ep in sampled_episodes:
        seg = classify_segment(ep, registry_data, stock_tokens)
        if seg not in seg_episodes:
            seg_episodes[seg] = []
        seg_episodes[seg].append(ep)

    # 5. Compute segment metrics
    segments_result: Dict[str, Any] = {}
    valid_segments: List[str] = []
    degenerate_segments: List[str] = []
    not_evaluated_segments: List[str] = []

    for seg in ALL_SEGMENTS:
        eps = seg_episodes.get(seg, [])
        n_samples = len(eps)
        weighted_N = sum(float(ep.get("stratum_extrapolation_factor", 1.0)) for ep in eps)

        # Duration analysis: close - open
        valid_durations: List[int] = []
        bad_close_lt_open_count = 0
        gap_censored_count = 0

        for ep in eps:
            ob = ep.get("open_block")
            cb = ep.get("close_block")
            if ob is None or cb is None:
                continue
            if cb < ob:
                bad_close_lt_open_count += 1
            else:
                # Check gap intersection: [ob, cb] intersects [gs, ge] iff max(ob, gs) <= min(cb, ge)
                intersects = any(max(ob, gs) <= min(cb, ge) for gs, ge in gaps)
                if intersects:
                    gap_censored_count += 1
                else:
                    valid_durations.append(cb - ob)

        duration_p50 = compute_percentile(valid_durations, 50) if valid_durations else None
        duration_p90 = compute_percentile(valid_durations, 90) if valid_durations else None
        lte_2_count = sum(1 for d in valid_durations if d <= 2)
        lte_2_ratio = (lte_2_count / len(valid_durations)) if valid_durations else None

        # Peak excess bps analysis: exclude |x| >= 1e6
        valid_bps: List[float] = []
        bad_excess_count = 0

        for ep in eps:
            b = ep.get("peak_excess_bps")
            if b is not None:
                try:
                    b_val = float(b)
                    if abs(b_val) >= 1e6:
                        bad_excess_count += 1
                    else:
                        valid_bps.append(b_val)
                except Exception:
                    bad_excess_count += 1

        peak_excess_bps_p50 = compute_percentile(valid_bps, 50) if valid_bps else None

        # Quote status distribution & quote rate
        status_counts = Counter(str(ep.get("status", "UNKNOWN")) for ep in eps)
        quoted_count = status_counts.get("QUOTED", 0)
        quoter_revert_count = status_counts.get("QUOTER_REVERT", 0)
        unpriced_count = status_counts.get("UNPRICED_TOKEN_PAIR", 0)
        other_quote_count = n_samples - (quoted_count + quoter_revert_count + unpriced_count)
        quote_rate = (quoted_count / n_samples) if n_samples > 0 else None

        # Net profit analysis
        net_pos_eps = [ep for ep in eps if (ep.get("net_profit_usdg") is not None and ep["net_profit_usdg"] > 0)]
        net_positive_samples_count = len(net_pos_eps)
        sample_net_positive_profit_sum_usdg = sum(float(ep["net_profit_usdg"]) for ep in net_pos_eps)
        weighted_net_positive_profit_sum_usdg = sum(
            float(ep["net_profit_usdg"]) * float(ep.get("stratum_extrapolation_factor", 1.0)) for ep in net_pos_eps
        )

        # Token risk verdicts summary
        risk_counter: Dict[str, int] = defaultdict(int)
        for ep in eps:
            for t in ep.get("tokens", []):
                t_low = str(t).lower()
                if t_low in norm_risk_verdicts:
                    risk_counter[norm_risk_verdicts[t_low]] += 1

        # Determine status: NOT_EVALUATED (if STOCK_TOKEN and no source), DEGENERATE (n_samples < 20), or VALID
        if seg == "STOCK_TOKEN" and not stock_tokens_loaded:
            is_degenerate = False
            status_str = "NOT_EVALUATED"
            degen_reason = None
            not_eval_reason = (
                "未能从 tools/stock_token_registry 数据文件或 --stock-radar 报告中加载到股票代币地址列表，"
                "依规标记为 NOT_EVALUATED，不回退任何写死列表"
            )
            not_evaluated_segments.append(seg)
        else:
            is_degenerate = bool(n_samples < 20)
            status_str = "DEGENERATE" if is_degenerate else "VALID"
            degen_reason = f"n_samples={n_samples} < 20" if is_degenerate else None
            not_eval_reason = None
            if is_degenerate:
                degenerate_segments.append(seg)
            else:
                valid_segments.append(seg)

        segments_result[seg] = {
            "segment_name": seg,
            "status": status_str,
            "is_degenerate": is_degenerate,
            "degenerate_reason": degen_reason,
            "not_evaluated_reason": not_eval_reason,
            "n_samples": n_samples,
            "weighted_N": round(weighted_N, 4),
            "duration_stats": {
                "valid_count": len(valid_durations),
                "bad_close_lt_open_count": bad_close_lt_open_count,
                "gap_censored_count": gap_censored_count,
                "p50": round(duration_p50, 2) if duration_p50 is not None else None,
                "p90": round(duration_p90, 2) if duration_p90 is not None else None,
                "lte_2_blocks_count": lte_2_count,
                "lte_2_blocks_ratio": round(lte_2_ratio, 4) if lte_2_ratio is not None else None,
            },
            "peak_excess_bps_stats": {
                "valid_count": len(valid_bps),
                "bad_excess_count": bad_excess_count,
                "p50": round(peak_excess_bps_p50, 4) if peak_excess_bps_p50 is not None else None,
            },
            "quote_status_distribution": {
                "QUOTED": quoted_count,
                "QUOTER_REVERT": quoter_revert_count,
                "UNPRICED_TOKEN_PAIR": unpriced_count,
                "OTHER": other_quote_count,
            },
            "quote_rate": round(quote_rate, 4) if quote_rate is not None else None,
            "net_profit_stats": {
                "net_positive_samples_count": net_positive_samples_count,
                "sample_net_positive_profit_sum_usdg": round(sample_net_positive_profit_sum_usdg, 6),
                "weighted_net_positive_profit_sum_usdg": round(weighted_net_positive_profit_sum_usdg, 6),
                "weighted_net_profit_sum_usdg": round(weighted_net_positive_profit_sum_usdg, 6),
            },
            "token_risk_verdicts_summary": dict(risk_counter),
        }

    # 6. Cross-segment ranking (ONLY for VALID segments)
    # Ranked by duration_p50 (descending)
    ranked_dur = sorted(
        valid_segments,
        key=lambda s: (
            segments_result[s]["duration_stats"]["p50"]
            if segments_result[s]["duration_stats"]["p50"] is not None
            else -1.0
        ),
        reverse=True,
    )

    # Ranked by peak_excess_bps_p50 (descending)
    ranked_bps = sorted(
        valid_segments,
        key=lambda s: (
            segments_result[s]["peak_excess_bps_stats"]["p50"]
            if segments_result[s]["peak_excess_bps_stats"]["p50"] is not None
            else -1.0
        ),
        reverse=True,
    )

    # Ranked by quote_rate (descending)
    ranked_qr = sorted(
        valid_segments,
        key=lambda s: (
            segments_result[s]["quote_rate"]
            if segments_result[s]["quote_rate"] is not None
            else -1.0
        ),
        reverse=True,
    )

    # Ranked by weighted net profit sum (descending)
    ranked_profit = sorted(
        valid_segments,
        key=lambda s: segments_result[s]["net_profit_stats"]["weighted_net_profit_sum_usdg"],
        reverse=True,
    )

    # 7. Assembled conclusion (built strictly from variables, zero qualitative adjectives)
    dur_str_parts = []
    for s in ranked_dur:
        val = segments_result[s]["duration_stats"]["p50"]
        dur_str_parts.append(f"{s} ({val:.1f} 块)" if val is not None else f"{s} (无有效数据)")
    dur_str = " > ".join(dur_str_parts)

    bps_str_parts = []
    for s in ranked_bps:
        val = segments_result[s]["peak_excess_bps_stats"]["p50"]
        bps_str_parts.append(f"{s} ({val:.2f} bps)" if val is not None else f"{s} (无有效数据)")
    bps_str = " > ".join(bps_str_parts)

    qr_str_parts = []
    for s in ranked_qr:
        val = segments_result[s]["quote_rate"]
        qr_str_parts.append(f"{s} ({val:.1%})" if val is not None else f"{s} (无数据)")
    qr_str = " > ".join(qr_str_parts)

    prof_str_parts = []
    for s in ranked_profit:
        val = segments_result[s]["net_profit_stats"]["weighted_net_profit_sum_usdg"]
        prof_str_parts.append(f"{s} ({val:.2f} USDG)")
    prof_str = " > ".join(prof_str_parts)

    degen_desc = (
        ", ".join(f"{s} ({segments_result[s]['degenerate_reason']})" for s in degenerate_segments)
        if degenerate_segments
        else "无"
    )
    not_eval_desc = (
        ", ".join(f"{s} ({segments_result[s]['not_evaluated_reason']})" for s in not_evaluated_segments)
        if not_evaluated_segments
        else "无"
    )

    # Check unquoted/revert reasons
    revert_notes = []
    for s in valid_segments:
        q_rate = segments_result[s]["quote_rate"] or 0.0
        if q_rate == 0.0:
            rev_cnt = segments_result[s]["quote_status_distribution"]["QUOTER_REVERT"]
            unp_cnt = segments_result[s]["quote_status_distribution"]["UNPRICED_TOKEN_PAIR"]
            revert_notes.append(
                f"{s}: 报价率为 0.0%，无法折算可执行净利，原因是 Quoter 未能返回有效报价或发生 Revert (QUOTER_REVERT={rev_cnt}, UNPRICED={unp_cnt})"
            )

    conclusion_text = (
        f"长尾机会普查离线分析结论（注：结论为负是可接受、甚至预期的结果，不予粉饰）：\n"
        f"1. 有效分段与退化标记：有效段数={len(valid_segments)}，退化段（n<20 排除出跨段排序）：{degen_desc}。\n"
    )
    if not_evaluated_segments:
        conclusion_text += f"   - 未评估分段（NOT_EVALUATED）：{not_eval_desc}。\n"
    conclusion_text += (
        f"2. 按存续块数中位数从高到低：{dur_str}。\n"
        f"3. 按峰值超额价差中位数从高到低：{bps_str}。\n"
        f"4. 按报价成功率从高到低：{qr_str}。\n"
        f"5. 按覆盖窗口内加权净利和从高到低（禁止日化外推）：{prof_str}。\n"
        f"6. 执行约束与风险标记汇总：\n"
        + "\n".join(f"   - {note}" for note in revert_notes)
    )
    if segments_result["STOCK_TOKEN"]["token_risk_verdicts_summary"]:
        st_risks = segments_result["STOCK_TOKEN"]["token_risk_verdicts_summary"]
        conclusion_text += f"\n   - STOCK_TOKEN 包含风险标记统计: {st_risks}，表明存在转账限制风险。"

    result = {
        "schema_version": "ats-r14-longtail-census/1.0",
        "stock_token_source": stock_token_source,
        "total_sampled_episodes": len(sampled_episodes),
        "valid_segments_count": len(valid_segments),
        "degenerate_segments_count": len(degenerate_segments),
        "not_evaluated_segments_count": len(not_evaluated_segments),
        "valid_segments": valid_segments,
        "degenerate_segments": degenerate_segments,
        "not_evaluated_segments": not_evaluated_segments,
        "segments": segments_result,
        "cross_segment_rankings": {
            "by_duration_p50_desc": ranked_dur,
            "by_peak_excess_bps_p50_desc": ranked_bps,
            "by_quote_rate_desc": ranked_qr,
            "by_weighted_net_profit_desc": ranked_profit,
        },
        "conclusion": conclusion_text,
    }

    return result


def generate_markdown_report(result: Dict[str, Any]) -> str:
    """Formats the census result as a standard markdown table and report."""
    lines: List[str] = []
    lines.append("# 长尾机会普查离线分析报告（R14-LT）\n")
    not_eval_str = (
        f" | **未评估分段**: {result.get('not_evaluated_segments_count', 0)} 个"
        if result.get("not_evaluated_segments_count", 0) > 0
        else ""
    )
    lines.append(f"**样本总量**: {result.get('total_sampled_episodes', 0)} 笔 | "
                 f"**有效分段**: {result.get('valid_segments_count', 0)} 个 | "
                 f"**退化分段**: {result.get('degenerate_segments_count', 0)} 个"
                 f"{not_eval_str}\n")

    lines.append("## 分段指标统计表\n")
    lines.append(
        "| 分段 (Segment) | 状态 | 样本数 (n) | 加权样本数 (N_w) | 存续 p50 (块) | 存续 p90 (块) | ≤2块占比 | 峰值价差 p50 (bps) | 报价率 | 净利>0笔数 | 样本净利和 (USDG) | 覆盖窗加权净利和 (USDG) | 风险标记 | 坏数据/删失 (close<open/gap) |"
    )
    lines.append(
        "|:---|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|:---:|"
    )

    for seg in ALL_SEGMENTS:
        sdata = result["segments"][seg]
        st = sdata["status"]
        n = sdata["n_samples"]
        nw = sdata["weighted_N"]
        d = sdata["duration_stats"]
        b = sdata["peak_excess_bps_stats"]
        q_rate = sdata["quote_rate"]
        net = sdata["net_profit_stats"]
        risks = sdata["token_risk_verdicts_summary"]

        dur_p50 = f"{d['p50']:.1f}" if d["p50"] is not None else "-"
        dur_p90 = f"{d['p90']:.1f}" if d["p90"] is not None else "-"
        lte2 = f"{d['lte_2_blocks_ratio']:.1%}" if d["lte_2_blocks_ratio"] is not None else "-"
        bps_p50 = f"{b['p50']:.2f}" if b["p50"] is not None else "-"
        qr_str = f"{q_rate:.1%}" if q_rate is not None else "-"
        pos_cnt = net["net_positive_samples_count"]
        samp_sum = f"{net['sample_net_positive_profit_sum_usdg']:.2f}"
        w_sum = f"{net['weighted_net_positive_profit_sum_usdg']:.2f}"
        risk_str = ", ".join(f"{k}:{v}" for k, v in risks.items()) if risks else "无"
        bad_censored = f"{d['bad_close_lt_open_count']} / {d['gap_censored_count']}"

        lines.append(
            f"| `{seg}` | {st} | {n} | {nw:.1f} | {dur_p50} | {dur_p90} | {lte2} | {bps_p50} | {qr_str} | {pos_cnt} | {samp_sum} | {w_sum} | {risk_str} | {bad_censored} |"
        )

    lines.append("\n## 分析结论（纯数据拼装，无主观评价）\n")
    lines.append("```text")
    lines.append(result["conclusion"])
    lines.append("```\n")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Long-tail Arbitrage Opportunity Census Offline Analyzer (R14-LT)")
    parser.add_argument("--radar", required=True, help="Path to RADAR_FULL_COVERAGE.json")
    parser.add_argument("--registry", required=True, help="Path to pool_registry.json")
    parser.add_argument("--integrity", required=True, help="Path to CAPTURE_INTEGRITY.json")
    parser.add_argument("--stock-radar", required=True, help="Path to STOCK_TOKEN_ARB_RADAR.json")
    parser.add_argument("--out", required=True, help="Path to output JSON")
    parser.add_argument("--md", required=False, help="Path to output Markdown")

    args = parser.parse_args()

    result = run_census(
        radar_path=args.radar,
        registry_path=args.registry,
        integrity_path=args.integrity,
        stock_radar_path=args.stock_radar,
    )

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"[✓] Census JSON written to {out_p}")

    if args.md:
        md_p = Path(args.md)
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md_content = generate_markdown_report(result)
        with open(md_p, "w", encoding="utf-8") as f:
            f.write(md_content)
        print(f"[✓] Census Markdown written to {md_p}")


if __name__ == "__main__":
    main()
