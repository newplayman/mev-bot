#!/usr/bin/env python3
"""
tools/chain_census/episodes.py: builds opportunity episodes from the engine's record-all decisions.jsonl.

Episode key = (pool_cheap, pool_expensive) (direction is encoded in the order).
- A block contributes to key K when some signal has K, estimate.ok and expected_net_profit_usd > 0.
  That opens the episode (or continues it).
- After the first block in which an APPLIED log's `pool` is in {pool_cheap, pool_expensive} but the block
  has no positive signal for K, the episode is closed AT THAT BLOCK (duration = close - open).
- Episodes still open at the end of the window are RIGHT_CENSORED.
- If the decisions carry no `pool` field at all (non record-all engine output) closing cannot be decided:
  a WARNING is printed and every episode is marked UNKNOWN_CLOSE.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_float(v: Any) -> Optional[float]:
    """Engine floats are hex strings (float.hex()); plain numbers / decimal strings are tolerated."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip()
    try:
        low = s.lower().lstrip("+-")
        if low.startswith("0x") and "p" in low:   # float.hex() format; bare hex like "abc" is NOT a float
            x = float.fromhex(s)
        else:
            x = float(s)
        return x if math.isfinite(x) else None   # nan / inf are rejected
    except (ValueError, OverflowError):
        return None


def iter_decisions(path: Path) -> Iterable[Dict[str, Any]]:
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def signal_net(sig: Dict[str, Any]) -> Optional[float]:
    est = sig.get("estimate")
    if not isinstance(est, dict) or est.get("ok") is not True:
        return None
    return parse_float(est.get("expected_net_profit_usd"))


def _topic(sig_text: str) -> str:
    from Crypto.Hash import keccak
    k = keccak.new(digest_bits=256)
    k.update(sig_text.encode("utf-8"))
    return "0x" + k.hexdigest()


# Only these logs change a pool's price / reserves and so "touch" it for close decisions.
# Mint/Burn/ModifyLiquidity/Initialize/FeeAdjustment (engine returns applied=true, signals=[]) do NOT.
TOUCH_TOPICS = frozenset(_topic(t) for t in (
    "Sync(uint112,uint112)",
    "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Swap(address,address,int256,int256,uint160,uint128,int24)",
    "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
    "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"))


def _hexint(v: Any) -> Optional[int]:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    try:
        return int(v, 16)
    except (TypeError, ValueError):
        return None


def build_topic_index(shards_dir: Path) -> Tuple[Dict[Tuple[int, int], str], List[Tuple[int, int]]]:
    """(block, logIndex) -> topic0 from collected shards, plus the covered block ranges (from shard file names)."""
    import re
    from tools.chain_census.universe import iter_logs_from_shards
    idx: Dict[Tuple[int, int], str] = {}
    for log in iter_logs_from_shards(shards_dir):
        b, li = _hexint(log.get("blockNumber")), _hexint(log.get("logIndex"))
        t = log.get("topics") or []
        if b is not None and li is not None and t:
            idx[(b, li)] = t[0].lower()
    ranges = []
    for f in Path(shards_dir).glob("logs_*_*.jsonl*"):
        m = re.match(r"logs_(\d+)_(\d+)\.jsonl", f.name)
        if m:
            ranges.append((int(m.group(1)), int(m.group(2))))
    return idx, sorted(ranges)


def coverage_gaps(ranges: List[Tuple[int, int]], lo: Optional[int], hi: Optional[int]) -> List[Tuple[int, int]]:
    """Sub-ranges of [lo, hi] not covered by the union of inclusive `ranges`."""
    if lo is None or hi is None:
        return []
    gaps, cur = [], lo
    for a, b in sorted(ranges):
        if b < cur:
            continue
        if a > cur:
            gaps.append((cur, min(a - 1, hi)))
        cur = max(cur, b + 1)
        if cur > hi:
            break
    if cur <= hi:
        gaps.append((cur, hi))
    return [g for g in gaps if g[0] <= g[1]]


def effective_would_block(sig: Dict[str, Any]) -> List[str]:
    """would_block of a signal; gate_outcome=="order" without an order field is the engine's
    min-effective-excess drop and is reported as MIN_EFFECTIVE_EXCESS."""
    wb = list(sig.get("would_block") or [])
    if sig.get("gate_outcome") == "order" and sig.get("order") is None and "MIN_EFFECTIVE_EXCESS" not in wb:
        wb.append("MIN_EFFECTIVE_EXCESS")
    return wb


def classify_signal(sig: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """('pos'|'nonpos'|'unusable', reason).  unusable = capped, estimate missing/ok:false, or unparsable net."""
    est = sig.get("estimate")
    if not isinstance(est, dict):
        return "unusable", "record_all_capped" if sig.get("record_all_capped") else "no_estimate"
    if est.get("ok") is not True:
        return "unusable", "est_not_ok:" + str(est.get("reason"))
    net = parse_float(est.get("expected_net_profit_usd"))
    if net is None:
        return "unusable", "unparsable_net"
    return ("pos" if net > 0 else "nonpos"), None


WINDOW_CAUSES = ("NEVER_REQUESTED", "BOOTSTRAP_FAILED", "REFRESH_SUPPRESSED", "IN_FLIGHT")
LIVE_PATH_WINDOW_MISSING = "LIVE_PATH_WINDOW_MISSING"
NO_CAUSE = "NO_CAUSE"


def _is_window_reason(reason: str) -> bool:
    r = reason.lower()
    return "window_missing" in r or "local_state_not_initialized" in r


def record_signal_coverage(cov: Dict[str, Any], sig: Dict[str, Any], cls: str) -> None:
    """(1) window_missing attribution of estimate-not-ok signals; (2) per-blocker priced/unpriced signal counts."""
    cause = sig.get("ra_window_cause")
    est = sig.get("estimate")
    not_ok = isinstance(est, dict) and est.get("ok") is False
    if not_ok:
        if cause:
            cov["window_attribution"][str(cause)] += 1
        elif _is_window_reason(str(est.get("reason"))):
            cov["window_attribution"][LIVE_PATH_WINDOW_MISSING] += 1
        else:
            cov["window_attribution"]["OTHER_NOT_OK"] += 1
    for g in set(effective_would_block(sig)):
        r = cov["gate_signals"].setdefault(g, {"blocked_signals": 0, "priced_signals": 0, "priced_positive_signals": 0,
                                               "priced_positive_net_usd": 0.0, "unpriced_signals": 0,
                                               "unpriced_by_cause": {}})
        r["blocked_signals"] += 1
        if cls in ("pos", "nonpos"):
            r["priced_signals"] += 1
            if cls == "pos":
                r["priced_positive_signals"] += 1
                r["priced_positive_net_usd"] += signal_net(sig)
        else:
            r["unpriced_signals"] += 1
            k = str(cause) if cause else NO_CAUSE
            r["unpriced_by_cause"][k] = r["unpriced_by_cause"].get(k, 0) + 1


def build_episodes(records: Iterable[Dict[str, Any]], warn=print,
                   topic_lookup: Optional[Callable[[int, int], Optional[str]]] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Returns (episodes, coverage).  Records must be in chain order."""
    episodes: List[Dict[str, Any]] = []
    open_eps: Dict[Tuple[str, str], Dict[str, Any]] = {}
    cov: Dict[str, Any] = {"lines": 0, "applied_lines": 0, "skip_reasons": Counter(), "estimate_not_ok_reasons": Counter(),
                           "signals": 0, "from_block": None, "to_block": None, "first_recv_ns": None, "last_recv_ns": None,
                           "any_pool_field": False,
                           "window_attribution": Counter(), "gate_signals": {},
                           "unknown_pool_pools": Counter(), "unknown_pool_no_pool_field": 0,
                           "schema_missing_block": 0, "join_misses": 0, "touch_filter_active": topic_lookup is not None,
                           "ignored_non_touch_lines": 0}
    cur_block: Optional[int] = None
    block_pos: Dict[Tuple[str, str], Dict[str, Any]] = {}
    block_pools: set = set()
    block_miss_pools: set = set()
    block_cls: Dict[Tuple[str, str], List[Tuple[str, Optional[str]]]] = {}

    def flush_block(b: int) -> None:
        for key, info in block_pos.items():
            ep = open_eps.get(key)
            if ep is None:
                ep = {"episode_id": f"{key[0]}|{key[1]}|{b}", "pool_cheap": key[0], "pool_expensive": key[1],
                      "open_block": b, "close_block": None, "status": "OPEN", "duration_blocks": None,
                      "peak_net_usd": None, "peak_block": None, "peak_signal": None, "positive_blocks": 0,
                      "open_tx_index": info.get("tx_index"), "would_order": False, "record_all_capped": False, "hook_unmodeled": False,
                      "would_block_union": [], "uncertain_blocks": 0, "uncertain_reasons": {}, "close_uncertain": False}
                open_eps[key] = ep
                episodes.append(ep)
            ep["positive_blocks"] += 1
            if ep["peak_net_usd"] is None or info["net"] > ep["peak_net_usd"]:
                ep["peak_net_usd"] = info["net"]
                ep["peak_block"] = b
                wb = effective_would_block(info["sig"])
                ep["peak_signal"] = {"gate_outcome": info["sig"].get("gate_outcome"),
                                     "would_block": wb,
                                     "estimate": info["sig"].get("estimate")}
            ep["would_block_union"] = sorted(set(ep["would_block_union"]) | info["wb_union"])
            ep["would_order"] = ep["would_order"] or info["order"]
            ep["record_all_capped"] = ep["record_all_capped"] or info["capped"]
            ep["hook_unmodeled"] = ep["hook_unmodeled"] or info["hook"]
        if cov["any_pool_field"]:
            for key in list(open_eps):
                if key in block_pos:
                    continue
                touched = key[0] in block_pools or key[1] in block_pools
                miss = key[0] in block_miss_pools or key[1] in block_miss_pools
                if touched or miss:
                    cls = block_cls.get(key, [])
                    if not touched:
                        # only touched by logs that could not be joined to a topic: cannot tell swap from liquidity
                        ep = open_eps[key]
                        ep["uncertain_blocks"] += 1
                        ep["uncertain_reasons"]["JOIN_MISS"] = ep["uncertain_reasons"].get("JOIN_MISS", 0) + 1
                        continue
                    if cls and not any(c == "nonpos" for c, _ in cls):
                        # signal(s) for K present but no usable estimate: cannot decide -> stay open
                        ep = open_eps[key]
                        ep["uncertain_blocks"] += 1
                        for _, r in cls:
                            ep["uncertain_reasons"][r] = ep["uncertain_reasons"].get(r, 0) + 1
                        continue
                    ep = open_eps.pop(key)
                    ep["close_block"] = b
                    ep["status"] = "CLOSED"
                    ep["duration_blocks"] = b - ep["open_block"]

    for rec in records:
        cov["lines"] += 1
        b = rec.get("block")
        if not isinstance(b, int) or isinstance(b, bool):
            cov["schema_missing_block"] += 1
            continue
        if cur_block is not None and b != cur_block:
            flush_block(cur_block)
            block_pos, block_pools, block_cls = {}, set(), {}
            block_miss_pools = set()
        cur_block = b
        if cov["from_block"] is None or b < cov["from_block"]:
            cov["from_block"] = b
        if cov["to_block"] is None or b > cov["to_block"]:
            cov["to_block"] = b
        rn = rec.get("recv_ns")
        if isinstance(rn, int):
            cov["first_recv_ns"] = rn if cov["first_recv_ns"] is None else min(cov["first_recv_ns"], rn)
            cov["last_recv_ns"] = rn if cov["last_recv_ns"] is None else max(cov["last_recv_ns"], rn)
        if rec.get("skip_reason"):
            cov["skip_reasons"][rec["skip_reason"]] += 1
            if rec["skip_reason"] == "unknown_pool":
                if rec.get("pool"):
                    cov["unknown_pool_pools"][str(rec["pool"]).lower()] += 1
                else:
                    cov["unknown_pool_no_pool_field"] += 1
        if rec.get("pool"):
            cov["any_pool_field"] = True
        if rec.get("applied"):
            cov["applied_lines"] += 1
            if rec.get("pool"):
                pl = rec["pool"].lower()
                if topic_lookup is None:
                    block_pools.add(pl)
                else:
                    li = rec.get("logIndex")
                    t0 = topic_lookup(b, li) if isinstance(li, int) else None
                    if t0 is None:
                        cov["join_misses"] += 1
                        block_miss_pools.add(pl)
                    elif t0 in TOUCH_TOPICS:
                        block_pools.add(pl)
                    else:
                        cov["ignored_non_touch_lines"] += 1
        for sig in rec.get("signals") or []:
            cov["signals"] += 1
            est = sig.get("estimate")
            if isinstance(est, dict) and est.get("ok") is False:
                cov["estimate_not_ok_reasons"][str(est.get("reason"))] += 1
            cls, reason = classify_signal(sig)
            record_signal_coverage(cov, sig, cls)
            ck, ek = (sig.get("pool_cheap") or "").lower(), (sig.get("pool_expensive") or "").lower()
            if ck and ek:
                block_cls.setdefault((ck, ek), []).append((cls, reason))
            if cls != "pos":
                continue
            net = signal_net(sig)
            if not ck or not ek:
                continue
            info = block_pos.get((ck, ek))
            order = sig.get("order") is not None   # gate_outcome=="order" alone is ambiguous (also min-effective-excess drop)
            capped = bool(sig.get("record_all_capped"))
            hook = bool(sig.get("hook_unmodeled"))
            if info is None:
                block_pos[(ck, ek)] = {"tx_index": rec.get("tx_index"), "net": net, "sig": sig, "order": order, "capped": capped, "hook": hook,
                                        "wb_union": set(effective_would_block(sig))}
            else:
                if net > info["net"]:
                    info["net"], info["sig"] = net, sig
                info["wb_union"] |= set(effective_would_block(sig))
                info["order"] |= order
                info["capped"] |= capped
                info["hook"] |= hook
    if cur_block is not None:
        flush_block(cur_block)

    if not cov["any_pool_field"]:
        warn("WARNING: decisions carry no `pool` field (not a record-all output): episode close cannot be "
             "determined; all episodes are marked UNKNOWN_CLOSE")
        for ep in episodes:
            ep["status"] = "UNKNOWN_CLOSE"
    else:
        for ep in episodes:
            if ep["status"] == "OPEN":
                ep["status"] = "RIGHT_CENSORED"
    for ep in episodes:
        ep["close_uncertain"] = ep["uncertain_blocks"] > 0
    cov["window_attribution"] = dict(cov["window_attribution"])
    cov["unknown_pool_pools"] = dict(cov["unknown_pool_pools"])
    cov["skip_reasons"] = dict(cov["skip_reasons"])
    cov["estimate_not_ok_reasons"] = dict(cov["estimate_not_ok_reasons"])
    return episodes, cov


def load_episodes(decisions: Path, shards_dir: Optional[Path], warn=print):
    """The ONE place episodes are built for both the episodes CLI and report.py (they must agree).
    Returns (episodes, cov, flags, shard_ranges, gaps)."""
    flags: List[str] = []
    lookup = None
    ranges: List[Tuple[int, int]] = []
    if shards_dir:
        idx, ranges = build_topic_index(Path(shards_dir))
        lookup = lambda b, li: idx.get((b, li))
    else:
        flags.append("SHARDS_NOT_GIVEN")
        warn("WARNING: no --shards-dir: logs cannot be joined to topics; every applied log counts as touching "
             "(liquidity/fee logs may close episodes falsely)")
    eps, cov = build_episodes(iter_decisions(decisions), warn=warn, topic_lookup=lookup)
    gaps = coverage_gaps(ranges, cov["from_block"], cov["to_block"]) if shards_dir else []
    if gaps:
        flags.append("SHARDS_COVERAGE_GAP")
    return eps, cov, flags, ranges, gaps


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Build episodes from engine record-all decisions")
    p.add_argument("--decisions", type=Path, required=True)
    p.add_argument("--shards-dir", type=Path, default=None, help="window log shards (topic0 join; required unless --no-touch-filter)")
    p.add_argument("--no-touch-filter", action="store_true",
                   help="run without shards: every applied log counts as touching (output flagged SHARDS_NOT_GIVEN)")
    p.add_argument("--out", type=Path, required=True, help="episodes JSON")
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    if a.shards_dir is None and not a.no_touch_filter:
        print("REFUSED: --shards-dir is required (Mint/Burn/Fee logs must not close episodes); "
              "pass --no-touch-filter to accept the unfiltered, flagged output", file=sys.stderr)
        return 2
    eps, cov, flags, _ranges, gaps = load_episodes(a.decisions, a.shards_dir)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"episodes": eps, "window_end_block": cov["to_block"], "from_block": cov["from_block"],
                   "flags": flags, "touch_filter": a.shards_dir is not None, "shards_gaps": gaps,
                   "join_misses": cov["join_misses"]}, f)
    print(f"episodes={len(eps)} flags={flags} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
