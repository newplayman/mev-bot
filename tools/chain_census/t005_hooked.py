#!/usr/bin/env python3
"""
tools/chain_census/t005_hooked.py: Offline streaming analyzer for realized hooked vs non-hooked transactions.

Rules & Principles:
1. Strict realized rows: only receipt validation_status in ("CONFIRMED", "CONFIRMED_SINK").
   "CONFIRMED_SINK_CONTRACT" is strictly non-additive and isolated.
2. Hook/pool groups overlap when a transaction touches multiple pools/hooks.
   Group sums are non-additive; attribution-to-hook is association, not proof that the hook paid a rebate.
3. Distinct transaction normalization: cross-segment or intra-run duplicate tx_hashes are explicitly rejected.
4. Concentration is strictly transaction-level; no unverified cluster key is assumed or faked.
5. Zero hardcoded narrative sentences. Every verdict phrase is assembled dynamically from variables.
6. Absolute zero unquantified adjectives. All comparative statements are backed by exact values and deltas.
7. Degeneracy protection: when n < min_sample or denominator < eps, marked as DEGENERATE and isolated from headline verdict.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

STRICT_REALIZED_STATUSES = ("CONFIRMED", "CONFIRMED_SINK")
NON_ADDITIVE_SINK_STATUS = "CONFIRMED_SINK_CONTRACT"
ZERO_ADDRESS = "0x" + "0" * 40
MIN_SAMPLE_THRESHOLD = 5
EPSILON = 1e-9


def is_zero_address(addr: Optional[str]) -> bool:
    if not addr:
        return True
    a = addr.strip().lower()
    return a in ("", "0x", ZERO_ADDRESS)


def normalize_address(addr: Optional[str]) -> str:
    if not addr or is_zero_address(addr):
        return ZERO_ADDRESS
    return addr.strip().lower()


def check_degeneracy(n: int, denominator: float, min_n: int = MIN_SAMPLE_THRESHOLD, eps: float = EPSILON) -> Tuple[bool, str]:
    """Detect degenerate conditions (sample too small, or denominator ~ 0)."""
    if n < min_n:
        return True, f"DEGENERATE: 样本量过小 n={n} < {min_n}"
    if abs(denominator) < eps:
        return True, f"DEGENERATE: 分母接近0 abs({denominator:.6e}) < {eps:.1e}"
    return False, "OK"


def calculate_share(numerator: float, denominator: float, eps: float = EPSILON) -> Optional[float]:
    if abs(denominator) < eps:
        return None
    return numerator / denominator


def format_delta_statement(metric_name: str, val_a: float, val_b: float, label_a: str, label_b: str) -> str:
    diff = val_a - val_b
    ratio = val_a / val_b if abs(val_b) > EPSILON else math.nan
    ratio_str = f"{ratio:.4f}x" if not math.isnan(ratio) else "无法折算，原因是 分母接近0"
    return (
        f"{metric_name}: {label_a}={val_a:.4f}, {label_b}={val_b:.4f}, "
        f"差值(A-B)={diff:+.4f}, 比率(A/B)={ratio_str}"
    )


class TransactionRecord:
    def __init__(
        self,
        segment: str,
        tx_hash: str,
        block_number: int,
        transaction_index: int,
        invoker_from: str,
        invoker_to: str,
        swap_count: int,
        pools: List[str],
        tokens: List[str],
        cycle_token: str,
        validation_status: str,
        confirmed_gross_usd: Optional[float],
        gas_usd: Optional[float],
        net_usd: Optional[float],
        touches_hooked: bool,
        venue_combo: str,
        all_legs_in_watchlist: bool,
        pool_details: Optional[List[Dict[str, Any]]] = None,
        linked_episodes: Optional[Any] = None,
    ):
        self.segment = segment
        self.tx_hash = tx_hash.lower() if tx_hash else ""
        self.block_number = block_number
        self.transaction_index = transaction_index
        self.invoker_from = normalize_address(invoker_from)
        self.invoker_to = normalize_address(invoker_to)
        self.swap_count = swap_count
        self.pools = [p.lower() for p in pools] if pools else []
        self.tokens = [t.lower() for t in tokens] if tokens else []
        self.cycle_token = normalize_address(cycle_token)
        self.validation_status = str(validation_status).strip() if validation_status else "UNKNOWN"
        self.confirmed_gross_usd = confirmed_gross_usd
        self.gas_usd = gas_usd
        self.net_usd = net_usd
        self.touches_hooked = bool(touches_hooked)
        self.venue_combo = venue_combo or "unknown"
        self.all_legs_in_watchlist = bool(all_legs_in_watchlist)
        # Primary: basis/v1 pool_details is keyed by pool ID; skip unresolved null rows.
        details = pool_details.values() if isinstance(pool_details, dict) else (pool_details or [])
        self.pool_details = [pd for pd in details if isinstance(pd, dict)]
        self.linked_episodes = linked_episodes

        # Extract explicit hook addresses
        self.hook_addresses: List[str] = []
        if self.touches_hooked:
            found_hooks = set()
            for pd in self.pool_details:
                h = pd.get("hook_address") or pd.get("hook") or pd.get("hooks")
                if h and not is_zero_address(h):
                    found_hooks.add(h.lower())
            if found_hooks:
                self.hook_addresses = sorted(list(found_hooks))
            else:
                self.hook_addresses = ["UNKNOWN_HOOK"]

    @property
    def is_strict_realized(self) -> bool:
        return self.validation_status in STRICT_REALIZED_STATUSES

    @property
    def is_sink_contract(self) -> bool:
        return self.validation_status == NON_ADDITIVE_SINK_STATUS

    @property
    def effective_value_usd(self) -> float:
        """Convention: net where gas is known, else gross."""
        if self.gas_usd is not None and self.net_usd is not None:
            return float(self.net_usd)
        if self.confirmed_gross_usd is not None:
            return float(self.confirmed_gross_usd)
        return 0.0


def compute_concentration(
    records: List[TransactionRecord],
    value_mode: str = "net_preferred",
    min_n: int = MIN_SAMPLE_THRESHOLD,
) -> Dict[str, Any]:
    """
    Computes transaction-level concentration for distinct transactions.
    DO NOT PRESENT AS CLUSTER RESULT: cluster_key is strictly null.
    """
    n = len(records)
    degen, degen_msg = check_degeneracy(n, 1.0, min_n=min_n)
    if degen:
        return {
            "status": "DEGENERATE",
            "reason": degen_msg,
            "unit": "transaction_level",
            "cluster_key": None,
            "cluster_dedup": "NONE_NO_CLUSTER_KEY_SUPPLIED",
            "n": n,
            "total_usd": sum(r.effective_value_usd for r in records),
            "top1_share": None,
            "top3_share": None,
            "top5_share": None,
            "ex_top1_usd": None,
            "ex_top3_usd": None,
            "ex_top5_usd": None,
            "ex_top5_share": None,
            "tail_status": "DEGENERATE_SAMPLE_TOO_SMALL",
        }

    # Sort descending by effective value
    sorted_recs = sorted(records, key=lambda r: r.effective_value_usd, reverse=True)
    total_usd = sum(r.effective_value_usd for r in sorted_recs)

    degen_total, degen_total_msg = check_degeneracy(n, total_usd, min_n=min_n)
    if degen_total:
        return {
            "status": "DEGENERATE",
            "reason": degen_total_msg,
            "unit": "transaction_level",
            "cluster_key": None,
            "cluster_dedup": "NONE_NO_CLUSTER_KEY_SUPPLIED",
            "n": n,
            "total_usd": total_usd,
            "top1_share": None,
            "top3_share": None,
            "top5_share": None,
            "ex_top1_usd": None,
            "ex_top3_usd": None,
            "ex_top5_usd": None,
            "ex_top5_share": None,
            "tail_status": "DEGENERATE_NON_POSITIVE_TOTAL",
        }

    top1_usd = sorted_recs[0].effective_value_usd if n >= 1 else 0.0
    top3_usd = sum(r.effective_value_usd for r in sorted_recs[:3]) if n >= 3 else total_usd
    top5_usd = sum(r.effective_value_usd for r in sorted_recs[:5]) if n >= 5 else total_usd

    ex_top1_usd = total_usd - top1_usd
    ex_top3_usd = total_usd - top3_usd
    ex_top5_usd = total_usd - top5_usd

    top1_share = top1_usd / total_usd
    top3_share = top3_usd / total_usd
    top5_share = top5_usd / total_usd
    ex_top5_share = ex_top5_usd / total_usd

    # Tail condition: flipped if top5 takes over 60% of total
    tail_status = "TAIL_COLLAPSED_INTO_TOP5" if top5_share > 0.60 else "TAIL_DISTRIBUTED"
    diff_vs_baseline_uniform = top5_share - (min(5, n) / n)

    top5_items = [
        {
            "rank": i + 1,
            "tx_hash": r.tx_hash,
            "segment": r.segment,
            "effective_usd": r.effective_value_usd,
            "gross_usd": r.confirmed_gross_usd,
            "gas_usd": r.gas_usd,
            "net_usd": r.net_usd,
            "touches_hooked": r.touches_hooked,
            "hooks": r.hook_addresses,
            "invoker_from": r.invoker_from,
        }
        for i, r in enumerate(sorted_recs[:5])
    ]

    return {
        "status": "VALID",
        "unit": "transaction_level",
        "cluster_key": None,
        "cluster_dedup": "NONE_NO_CLUSTER_KEY_SUPPLIED",
        "n": n,
        "total_usd": total_usd,
        "top1_usd": top1_usd,
        "top1_share": top1_share,
        "top3_usd": top3_usd,
        "top3_share": top3_share,
        "top5_usd": top5_usd,
        "top5_share": top5_share,
        "ex_top1_usd": ex_top1_usd,
        "ex_top3_usd": ex_top3_usd,
        "ex_top5_usd": ex_top5_usd,
        "ex_top5_share": ex_top5_share,
        "tail_status": tail_status,
        "diff_vs_uniform_expectation": diff_vs_baseline_uniform,
        "top5_transactions": top5_items,
    }


class HookedStreamingAnalyzer:
    def __init__(self, metadata: Optional[Dict[str, Any]] = None):
        self.metadata = metadata or {}
        self.segment_windows: Dict[str, float] = {}  # segment -> seconds
        self._parse_metadata(self.metadata)

        # Deduplication tracking
        self.seen_tx_hashes: Set[str] = set()
        self.duplicate_records: List[Dict[str, Any]] = []

        # Strict realized rows (CONFIRMED / CONFIRMED_SINK)
        self.strict_realized_records: List[TransactionRecord] = []

        # Separated non-additive rows
        self.sink_contract_records: List[TransactionRecord] = []
        self.unconfirmed_or_other_records: List[TransactionRecord] = []

    def _parse_metadata(self, meta: Dict[str, Any]) -> None:
        windows = meta.get("segment_windows") or {}
        # Primary: actual basis/v1 records windows in a segments list.
        if not windows:
            windows = {x['segment']: x.get('window_seconds', 0) for x in meta.get('segments', [])}
        for seg, win_info in windows.items():
            if isinstance(win_info, dict):
                sec = float(win_info.get("seconds") or 0.0)
            elif isinstance(win_info, (int, float)):
                sec = float(win_info)
            else:
                sec = 0.0
            if sec > 0:
                self.segment_windows[seg] = sec

    def feed_line(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        doc = json.loads(line)
        row_type = doc.get("type")
        if row_type == "metadata":
            self.metadata.update(doc)
            self._parse_metadata(doc)
            return
        elif row_type == "incumbent" or "tx_hash" in doc:
            rec = TransactionRecord(
                segment=doc.get("segment") or "unknown_seg",
                tx_hash=doc.get("tx_hash") or "",
                block_number=int(doc.get("block_number") or 0),
                transaction_index=int(doc.get("transaction_index") or 0),
                invoker_from=doc.get("invoker_from") or "",
                invoker_to=doc.get("invoker_to") or "",
                swap_count=int(doc.get("swap_count") or 0),
                pools=doc.get("pools") or [],
                tokens=doc.get("tokens") or [],
                cycle_token=doc.get("cycle_token") or "",
                validation_status=doc.get("validation_status") or "",
                confirmed_gross_usd=(
                    float(doc["confirmed_gross_usd"])
                    if doc.get("confirmed_gross_usd") is not None
                    else None
                ),
                gas_usd=(
                    float(doc["gas_usd"])
                    if doc.get("gas_usd") is not None
                    else None
                ),
                net_usd=(
                    float(doc["net_usd"])
                    if doc.get("net_usd") is not None
                    else None
                ),
                touches_hooked=bool(doc.get("touches_hooked")),
                venue_combo=doc.get("venue_combo") or "",
                all_legs_in_watchlist=bool(doc.get("all_legs_in_watchlist")),
                pool_details=doc.get("pool_details"),
                linked_episodes=doc.get("linked_episodes"),
            )
            self.feed_record(rec)

    def feed_record(self, rec: TransactionRecord) -> None:
        # Check status isolation first
        if rec.is_sink_contract:
            self.sink_contract_records.append(rec)
            return

        if not rec.is_strict_realized:
            self.unconfirmed_or_other_records.append(rec)
            return

        # Check deduplication for realized
        if rec.tx_hash in self.seen_tx_hashes:
            self.duplicate_records.append({
                "tx_hash": rec.tx_hash,
                "segment": rec.segment,
                "reason": "DUPLICATE_TX_HASH_EXCLUDED",
            })
            return

        self.seen_tx_hashes.add(rec.tx_hash)
        self.strict_realized_records.append(rec)

    def compute_summary(self) -> Dict[str, Any]:
        """Produce exhaustive streaming analysis summary."""
        all_recs = self.strict_realized_records
        hooked_recs = [r for r in all_recs if r.touches_hooked]
        nonhook_recs = [r for r in all_recs if not r.touches_hooked]

        # Calculate actual unique segment windows
        unique_segments = sorted(list(set(r.segment for r in all_recs)))
        total_window_seconds = 0.0
        missing_window_segments = []
        for seg in unique_segments:
            sec = self.segment_windows.get(seg)
            if sec and sec > 0:
                total_window_seconds += sec
            else:
                missing_window_segments.append(seg)
        total_window_hours = total_window_seconds / 3600.0 if total_window_seconds > 0 else 0.0

        def aggregate_subset(recs: List[TransactionRecord], win_hours: float) -> Dict[str, Any]:
            count = len(recs)
            gross_sum = sum(r.confirmed_gross_usd for r in recs if r.confirmed_gross_usd is not None)
            gross_null_count = sum(1 for r in recs if r.confirmed_gross_usd is None)

            gas_sum = sum(r.gas_usd for r in recs if r.gas_usd is not None)
            gas_unknown_count = sum(1 for r in recs if r.gas_usd is None)

            net_known_recs = [r for r in recs if r.gas_usd is not None and r.net_usd is not None]
            net_known_usd = sum(r.net_usd for r in net_known_recs if r.net_usd is not None)
            net_n = len(net_known_recs)
            missing_net = count - net_n

            rate_gross_usd_per_h = (gross_sum / win_hours) if win_hours > 0 else None
            rate_net_usd_per_h = (net_known_usd / win_hours) if win_hours > 0 else None

            return {
                "count": count,
                "confirmed_gross_usd": gross_sum,
                "gross_null_count": gross_null_count,
                "gas_usd": gas_sum,
                "gas_unknown_count": gas_unknown_count,
                "gas_known_net_usd": net_known_usd,
                "net_n": net_n,
                "missing_net_count": missing_net,
                "rate_gross_usd_per_h": rate_gross_usd_per_h,
                "rate_net_usd_per_h": rate_net_usd_per_h,
            }

        overall_agg = aggregate_subset(all_recs, total_window_hours)
        hooked_agg = aggregate_subset(hooked_recs, total_window_hours)
        nonhook_agg = aggregate_subset(nonhook_recs, total_window_hours)

        # Shares
        overall_net = overall_agg["gas_known_net_usd"]
        overall_gross = overall_agg["confirmed_gross_usd"]
        overall_count = overall_agg["count"]

        hooked_count_share = calculate_share(hooked_agg["count"], overall_count)
        hooked_gross_share = calculate_share(hooked_agg["confirmed_gross_usd"], overall_gross)
        hooked_net_share = calculate_share(hooked_agg["gas_known_net_usd"], overall_net)

        # Grouping by hook address (Non-additive!)
        hook_groups: Dict[str, List[TransactionRecord]] = defaultdict(list)
        for r in hooked_recs:
            for h in r.hook_addresses:
                hook_groups[h].append(r)

        hook_stats = []
        sum_of_hooks_count = 0
        sum_of_hooks_gross = 0.0
        sum_of_hooks_net = 0.0

        for h, hrecs in hook_groups.items():
            h_agg = aggregate_subset(hrecs, total_window_hours)
            h_conc = compute_concentration(hrecs)
            sum_of_hooks_count += h_agg["count"]
            sum_of_hooks_gross += h_agg["confirmed_gross_usd"]
            sum_of_hooks_net += h_agg["gas_known_net_usd"]

            # Distinct actors and pools in this hook
            actors = sorted(list(set(r.invoker_from for r in hrecs if not is_zero_address(r.invoker_from))))
            pools = sorted(list(set(p for r in hrecs for p in r.pools)))

            hook_stats.append({
                "hook_address": h,
                "metrics": h_agg,
                "distinct_pools_count": len(pools),
                "distinct_actors_count": len(actors),
                "concentration": h_conc,
            })

        # Sort hooks by net descending
        hook_stats.sort(key=lambda x: x["metrics"]["gas_known_net_usd"], reverse=True)

        # Overlapping non-additivity delta check
        count_overlap_diff = sum_of_hooks_count - hooked_agg["count"]
        gross_overlap_diff = sum_of_hooks_gross - hooked_agg["confirmed_gross_usd"]
        net_overlap_diff = sum_of_hooks_net - hooked_agg["gas_known_net_usd"]

        hook_grouping_report = {
            "overlapping_non_additive": True,
            "attribution_warning": "Attribution-to-hook is association (swap routed through pool with hook), NOT proof that the hook paid a rebate.",
            "sum_of_hook_groups": {
                "sum_count": sum_of_hooks_count,
                "sum_gross_usd": sum_of_hooks_gross,
                "sum_net_usd": sum_of_hooks_net,
            },
            "deduplicated_hooked_actual": {
                "actual_count": hooked_agg["count"],
                "actual_gross_usd": hooked_agg["confirmed_gross_usd"],
                "actual_net_usd": hooked_agg["gas_known_net_usd"],
            },
            "overlap_inflation_delta": {
                "count_diff": count_overlap_diff,
                "gross_usd_diff": gross_overlap_diff,
                "net_usd_diff": net_overlap_diff,
                "statement": (
                    f"组求和超额: 笔数差={count_overlap_diff}, "
                    f"毛利差={gross_overlap_diff:+.4f} USD, "
                    f"净利差={net_overlap_diff:+.4f} USD"
                ),
            },
            "ranked_hooks": hook_stats,
        }

        # Grouping by pools (also non-additive)
        pool_groups: Dict[str, List[TransactionRecord]] = defaultdict(list)
        for r in all_recs:
            for p in r.pools:
                pool_groups[p].append(r)
        top_pools = []
        for p, precs in sorted(pool_groups.items(), key=lambda kv: len(kv[1]), reverse=True)[:15]:
            p_agg = aggregate_subset(precs, total_window_hours)
            top_pools.append({
                "pool_id": p,
                "count": p_agg["count"],
                "gross_usd": p_agg["confirmed_gross_usd"],
                "net_usd": p_agg["gas_known_net_usd"],
            })

        # Opponent actors grouping (by invoker_from)
        actor_groups: Dict[str, List[TransactionRecord]] = defaultdict(list)
        for r in all_recs:
            if not is_zero_address(r.invoker_from):
                actor_groups[r.invoker_from].append(r)
        ranked_actors = []
        for act, arecs in sorted(
            actor_groups.items(),
            key=lambda kv: sum(r.effective_value_usd for r in kv[1]),
            reverse=True,
        )[:15]:
            a_agg = aggregate_subset(arecs, total_window_hours)
            ranked_actors.append({
                "actor": act,
                "count": a_agg["count"],
                "gross_usd": a_agg["confirmed_gross_usd"],
                "net_usd": a_agg["gas_known_net_usd"],
                "share_of_total_net": calculate_share(a_agg["gas_known_net_usd"], overall_net),
            })

        # Segment-by-segment breakdown
        segment_breakdown = {}
        for seg in unique_segments:
            seg_recs = [r for r in all_recs if r.segment == seg]
            seg_sec = self.segment_windows.get(seg, 0.0)
            seg_hours = seg_sec / 3600.0 if seg_sec > 0 else 0.0
            seg_hooked = [r for r in seg_recs if r.touches_hooked]
            seg_nonhook = [r for r in seg_recs if not r.touches_hooked]

            seg_overall_agg = aggregate_subset(seg_recs, seg_hours)
            seg_hooked_agg = aggregate_subset(seg_hooked, seg_hours)
            seg_nonhook_agg = aggregate_subset(seg_nonhook, seg_hours)

            seg_conc = compute_concentration(seg_recs)
            seg_breakdown = {
                "window_seconds": seg_sec,
                "window_hours": seg_hours,
                "overall": seg_overall_agg,
                "hooked": seg_hooked_agg,
                "non_hooked": seg_nonhook_agg,
                "hooked_net_share": calculate_share(seg_hooked_agg["gas_known_net_usd"], seg_overall_agg["gas_known_net_usd"]),
                "concentration": seg_conc,
            }
            segment_breakdown[seg] = seg_breakdown

        # Concentrations
        overall_conc = compute_concentration(all_recs)
        hooked_conc = compute_concentration(hooked_recs)
        nonhook_conc = compute_concentration(nonhook_recs)

        # Isolated sink contract summary
        sink_contract_count = len(self.sink_contract_records)
        sink_contract_gross = sum(
            r.confirmed_gross_usd for r in self.sink_contract_records if r.confirmed_gross_usd is not None
        )

        # Dynamic Verdict Generation (Zero hardcoded narrative!)
        verdict = self._build_dynamic_verdict(
            overall_agg=overall_agg,
            hooked_agg=hooked_agg,
            nonhook_agg=nonhook_agg,
            hooked_conc=hooked_conc,
            total_window_hours=total_window_hours,
            missing_window_segments=missing_window_segments,
        )

        return {
            "metadata": {
                "source_sha": self.metadata.get("source_sha"),
                "total_unique_segments": len(unique_segments),
                "segments": unique_segments,
                "total_window_seconds": total_window_seconds,
                "total_window_hours": total_window_hours,
                "missing_window_segments": missing_window_segments,
            },
            "deduplication": {
                "distinct_realized_tx_count": len(all_recs),
                "duplicate_tx_count": len(self.duplicate_records),
                "duplicate_records": self.duplicate_records,
            },
            "non_additive_isolated_statuses": {
                "CONFIRMED_SINK_CONTRACT": {
                    "count": sink_contract_count,
                    "gross_usd": sink_contract_gross,
                    "note": "Never added to strict realized totals; fleet sink contracts isolated.",
                },
                "other_unconfirmed_or_rejected_count": len(self.unconfirmed_or_other_records),
            },
            "overall": overall_agg,
            "hooked_subset": hooked_agg,
            "non_hooked_subset": nonhook_agg,
            "comparisons": {
                "hooked_count_share": hooked_count_share,
                "hooked_gross_share": hooked_gross_share,
                "hooked_net_share": hooked_net_share,
                "hooked_vs_nonhook_count_delta": hooked_agg["count"] - nonhook_agg["count"],
                "hooked_vs_nonhook_net_delta": hooked_agg["gas_known_net_usd"] - nonhook_agg["gas_known_net_usd"],
                "net_comparison_statement": format_delta_statement(
                    "净利润比较",
                    hooked_agg["gas_known_net_usd"],
                    nonhook_agg["gas_known_net_usd"],
                    "hooked",
                    "non_hooked",
                ),
            },
            "concentration_transaction_level": {
                "overall": overall_conc,
                "hooked": hooked_conc,
                "non_hooked": nonhook_conc,
            },
            "hook_groups": hook_grouping_report,
            "top_pools": top_pools,
            "ranked_opponent_actors": ranked_actors,
            "segment_breakdown": segment_breakdown,
            "verdict": verdict,
        }

    def _build_dynamic_verdict(
        self,
        overall_agg: Dict[str, Any],
        hooked_agg: Dict[str, Any],
        nonhook_agg: Dict[str, Any],
        hooked_conc: Dict[str, Any],
        total_window_hours: float,
        missing_window_segments: List[str],
    ) -> Dict[str, Any]:
        """
        Dynamically assemble verdict from criteria variables.
        No hardcoded sentiment words. Degenerate branches isolated.
        """
        degenerate_subchecks = []

        n_all = overall_agg["count"]
        n_hook = hooked_agg["count"]
        net_all = overall_agg["gas_known_net_usd"]
        net_hook = hooked_agg["gas_known_net_usd"]
        net_nonhook = nonhook_agg["gas_known_net_usd"]

        # Check sample degeneracy
        degen_n, msg_n = check_degeneracy(n_all, 1.0, min_n=MIN_SAMPLE_THRESHOLD)
        if degen_n:
            degenerate_subchecks.append({"metric": "overall_sample_n", "reason": msg_n})

        # Check total net denominator degeneracy
        degen_net, msg_net = check_degeneracy(n_all, net_all, min_n=MIN_SAMPLE_THRESHOLD)
        if degen_net:
            degenerate_subchecks.append({"metric": "total_net_usd", "reason": msg_net})

        # Check window hours degeneracy
        if total_window_hours <= EPSILON:
            degenerate_subchecks.append({
                "metric": "window_hours",
                "reason": f"DEGENERATE: window_hours={total_window_hours:.4f} <= {EPSILON:.1e}, 缺失段={missing_window_segments}",
            })

        # Calculate shares if non-degenerate
        hooked_net_share = calculate_share(net_hook, net_all)
        share_diff = (net_hook - net_nonhook)

        # Concentration tail status
        conc_status = hooked_conc.get("status")
        tail_status = hooked_conc.get("tail_status", "UNKNOWN")
        top5_share = hooked_conc.get("top5_share")
        ex_top5_share = hooked_conc.get("ex_top5_share")

        # Assemble status code based strictly on logic
        if degenerate_subchecks:
            verdict_code = "DEGENERATE"
            verdict_summary = (
                f"判据退化: 触发退化项数量={len(degenerate_subchecks)}; "
                f"首个退化原因={degenerate_subchecks[0]['reason']}"
            )
        else:
            if hooked_net_share is not None and hooked_net_share > 0.5:
                if tail_status == "TAIL_COLLAPSED_INTO_TOP5":
                    verdict_code = "HOOKED_DOMINANT_TAIL_COLLAPSED"
                else:
                    verdict_code = "HOOKED_DOMINANT_TAIL_DISTRIBUTED"
            elif hooked_net_share is not None and hooked_net_share <= 0.5:
                verdict_code = "NONHOOK_DOMINANT_OR_BALANCED"
            else:
                verdict_code = "SHARE_CALCULATION_UNAVAILABLE"

            top5_s_str = f"{top5_share:.4f}" if top5_share is not None else "无法折算"
            ex_top5_s_str = f"{ex_top5_share:.4f}" if ex_top5_share is not None else "无法折算"
            hook_s_str = f"{hooked_net_share:.4f}" if hooked_net_share is not None else "无法折算"

            verdict_summary = (
                f"code={verdict_code}; n_total={n_all}; n_hook={n_hook}; "
                f"net_total={net_all:.4f}; net_hook={net_hook:.4f}; net_nonhook={net_nonhook:.4f}; "
                f"hooked_net_share={hook_s_str}; net_delta(hook-nonhook)={share_diff:+.4f}; "
                f"top5_share={top5_s_str}; ex_top5_share={ex_top5_s_str}; tail_status={tail_status}"
            )

        return {
            "verdict_code": verdict_code,
            "degenerate_subchecks": degenerate_subchecks,
            "verdict_summary": verdict_summary,
            "principle_note": "结论为负是可接受、甚至预期的结果，不要粉饰。无预设定性词，全部结论随指标翻转。",
        }


def format_markdown_report(summary: Dict[str, Any]) -> str:
    """Renders structured summary into strict, non-fabricated Markdown."""
    meta = summary["metadata"]
    ov = summary["overall"]
    hk = summary["hooked_subset"]
    nhk = summary["non_hooked_subset"]
    cmp = summary["comparisons"]
    conc = summary["concentration_transaction_level"]
    hg = summary["hook_groups"]
    vd = summary["verdict"]

    lines = []
    lines.append("# T005: Hooked 交易与机制审查汇总\n")
    lines.append("> 严正声明：本报告禁止使用未量化形容词；所有裁决均基于判据变量动态组装；结论为负是可接受、甚至预期的结果。\n")

    lines.append("## 1. 窗口与覆盖元数据\n")
    lines.append(f"- **段列表**: `{meta['segments']}` (总段数: {meta['total_unique_segments']})")
    lines.append(f"- **总窗口时长**: {meta['total_window_seconds']:.2f} 秒 ({meta['total_window_hours']:.4f} 小时)")
    if meta["missing_window_segments"]:
        lines.append(f"- **缺失时长段**: `{meta['missing_window_segments']}` (已隔离出 $/h 裁决)")
    lines.append(f"- **去重后 Realized 笔数**: {summary['deduplication']['distinct_realized_tx_count']}")
    lines.append(f"- **排重剔除笔数**: {summary['deduplication']['duplicate_tx_count']}")
    lines.append(f"- **单列隔离 CONFIRMED_SINK_CONTRACT**: {summary['non_additive_isolated_statuses']['CONFIRMED_SINK_CONTRACT']['count']} 笔, 毛利 {summary['non_additive_isolated_statuses']['CONFIRMED_SINK_CONTRACT']['gross_usd']:.4f} USD (绝不加计到主累计)\n")

    lines.append("## 2. Realized 宏观对比 (Hooked vs Non-hooked)\n")
    lines.append("| 指标 | 全局总体 | Hooked 子集 | Non-Hooked 子集 | Hooked 份额 / 差值 |")
    lines.append("|---|---:|---:|---:|---|")
    lines.append(f"| 交易笔数 | {ov['count']} | {hk['count']} | {nhk['count']} | share={cmp['hooked_count_share'] if cmp['hooked_count_share'] is not None else '无法折算'}; delta={cmp['hooked_vs_nonhook_count_delta']:+d} |")
    lines.append(f"| 确认毛利 (USD) | {ov['confirmed_gross_usd']:.4f} | {hk['confirmed_gross_usd']:.4f} | {nhk['confirmed_gross_usd']:.4f} | share={cmp['hooked_gross_share'] if cmp['hooked_gross_share'] is not None else '无法折算'} |")
    lines.append(f"| 消耗 Gas (USD) | {ov['gas_usd']:.4f} | {hk['gas_usd']:.4f} | {nhk['gas_usd']:.4f} | delta={hk['gas_usd'] - nhk['gas_usd']:+.4f} |")
    lines.append(f"| Gas已知净利 (USD) | {ov['gas_known_net_usd']:.4f} | {hk['gas_known_net_usd']:.4f} | {nhk['gas_known_net_usd']:.4f} | share={cmp['hooked_net_share'] if cmp['hooked_net_share'] is not None else '无法折算'}; delta={cmp['hooked_vs_nonhook_net_delta']:+.4f} |")
    lines.append(f"| Net已知笔数 / 缺失笔数 | {ov['net_n']} / {ov['missing_net_count']} | {hk['net_n']} / {hk['missing_net_count']} | {nhk['net_n']} / {nhk['missing_net_count']} | - |")
    rate_ov = f"${ov['rate_net_usd_per_h']:.4f}/h" if ov['rate_net_usd_per_h'] is not None else "无法折算"
    rate_hk = f"${hk['rate_net_usd_per_h']:.4f}/h" if hk['rate_net_usd_per_h'] is not None else "无法折算"
    rate_nhk = f"${nhk['rate_net_usd_per_h']:.4f}/h" if nhk['rate_net_usd_per_h'] is not None else "无法折算"
    lines.append(f"| 净利速率 ($/h) | {rate_ov} | {rate_hk} | {rate_nhk} | - |\n")

    lines.append("## 3. Hook 组重叠与非可加性核查\n")
    lines.append(f"- **重叠警告**: {hg['attribution_warning']}")
    lines.append(f"- **求和对比**: 组求和笔数={hg['sum_of_hook_groups']['sum_count']}, 去重实际笔数={hg['deduplicated_hooked_actual']['actual_count']}")
    lines.append(f"- **金额膨胀**: 组求和净利={hg['sum_of_hook_groups']['sum_net_usd']:.4f} USD, 去重实际净利={hg['deduplicated_hooked_actual']['actual_net_usd']:.4f} USD")
    lines.append(f"- **膨胀差值**: {hg['overlap_inflation_delta']['statement']}\n")

    lines.append("### 前列 Hook 排名 (组内集中度与尾部)\n")
    lines.append("| Hook 地址 | 笔数 | 净额 ($) | 涉及池数 | 对手主体数 | Top1 份额 | Top5 份额 | 剔除Top5后净额 ($) | 尾部状态 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for h in hg["ranked_hooks"][:10]:
        m = h["metrics"]
        c = h["concentration"]
        t1_s = f"{c['top1_share']:.4f}" if c.get("top1_share") is not None else "无法折算"
        t5_s = f"{c['top5_share']:.4f}" if c.get("top5_share") is not None else "无法折算"
        ex5_u = f"${c['ex_top5_usd']:.4f}" if c.get("ex_top5_usd") is not None else "无法折算"
        lines.append(
            f"| `{h['hook_address']}` | {m['count']} | ${m['gas_known_net_usd']:.2f} | "
            f"{h['distinct_pools_count']} | {h['distinct_actors_count']} | {t1_s} | {t5_s} | {ex5_u} | {c.get('tail_status')} |"
        )
    lines.append("\n")

    lines.append("## 4. 交易级别集中度与尾部稳健性\n")
    lines.append("> 声明：unit=transaction_level, cluster_key=null。绝不呈现为未证实的 cluster 结果。\n")
    hk_c = conc["hooked"]
    lines.append(f"- **Hooked 集中度状态**: {hk_c.get('status')}")
    if hk_c.get("status") == "VALID":
        lines.append(f"- **Hooked Top 1 交易金额与份额**: ${hk_c['top1_usd']:.4f} ({hk_c['top1_share']:.4%})")
        lines.append(f"- **Hooked Top 3 交易金额与份额**: ${hk_c['top3_usd']:.4f} ({hk_c['top3_share']:.4%})")
        lines.append(f"- **Hooked Top 5 交易金额与份额**: ${hk_c['top5_usd']:.4f} ({hk_c['top5_share']:.4%})")
        lines.append(f"- **Hooked 剔除 Top 5 后尾部金额与份额**: ${hk_c['ex_top5_usd']:.4f} ({hk_c['ex_top5_share']:.4%})")
        lines.append(f"- **Hooked 尾部判定**: `{hk_c['tail_status']}` (相对均匀分布差值={hk_c['diff_vs_uniform_expectation']:+.4f})")
    else:
        lines.append(f"- **Hooked 集中度退化原因**: {hk_c.get('reason')}")
    lines.append("\n")

    lines.append("## 5. 动态裁决与退化检验 (Zero Hardcoded Sentences)\n")
    lines.append(f"- **裁决代码**: `{vd['verdict_code']}`")
    lines.append(f"- **裁决摘要**: {vd['verdict_summary']}")
    if vd["degenerate_subchecks"]:
        lines.append("- **退化子项列表**:")
        for d in vd["degenerate_subchecks"]:
            lines.append(f"  - `{d['metric']}`: {d['reason']}")
    else:
        lines.append("- **退化子项列表**: 无退化项 (所有指标满足最低样本量与分母非零条件)")
    lines.append(f"- **原则注记**: {vd['principle_note']}\n")

    return "\n".join(lines)


def run_pipeline(input_paths: List[str], out_dir: str) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    analyzer = HookedStreamingAnalyzer()

    for path in input_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                analyzer.feed_line(line)

    summary = analyzer.compute_summary()

    summary_file = os.path.join(out_dir, "summary.json")
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    report_content = format_markdown_report(summary)
    report_file = os.path.join(out_dir, "report.md")
    with open(report_file, "w", encoding="utf-8") as f:
        f.write(report_content)

    return summary


def main():
    parser = argparse.ArgumentParser(description="T005 Hooked Offline Streaming Analyzer")
    parser.add_argument("--input", required=True, nargs="+", help="One or more JSONL input files")
    parser.add_argument("--out-dir", required=True, help="Directory to save summary.json and report.md")
    args = parser.parse_args()

    summary = run_pipeline(args.input, args.out_dir)
    print(f"[DONE] Processed {summary['overall']['count']} realized rows. Verdict: {summary['verdict']['verdict_code']}")


if __name__ == "__main__":
    main()
