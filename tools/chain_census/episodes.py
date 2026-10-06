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
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_float(v: Any) -> Optional[float]:
    """Engine floats are hex strings (float.hex()); plain numbers / decimal strings are tolerated."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    try:
        low = s.lower().lstrip("+-")
        if low.startswith("0x") and "p" in low:   # float.hex() format; bare hex like "abc" is NOT a float
            return float.fromhex(s)
        return float(s)
    except ValueError:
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


def build_episodes(records: Iterable[Dict[str, Any]], warn=print) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Returns (episodes, coverage).  Records must be in chain order."""
    episodes: List[Dict[str, Any]] = []
    open_eps: Dict[Tuple[str, str], Dict[str, Any]] = {}
    cov: Dict[str, Any] = {"lines": 0, "applied_lines": 0, "skip_reasons": Counter(), "estimate_not_ok_reasons": Counter(),
                           "signals": 0, "from_block": None, "to_block": None, "first_recv_ns": None, "last_recv_ns": None,
                           "any_pool_field": False,
                           "window_attribution": Counter(), "gate_signals": {},
                           "unknown_pool_pools": Counter(), "unknown_pool_no_pool_field": 0}
    cur_block: Optional[int] = None
    block_pos: Dict[Tuple[str, str], Dict[str, Any]] = {}
    block_pools: set = set()
    block_cls: Dict[Tuple[str, str], List[Tuple[str, Optional[str]]]] = {}

    def flush_block(b: int) -> None:
        for key, info in block_pos.items():
            ep = open_eps.get(key)
            if ep is None:
                ep = {"episode_id": f"{key[0]}|{key[1]}|{b}", "pool_cheap": key[0], "pool_expensive": key[1],
                      "open_block": b, "close_block": None, "status": "OPEN", "duration_blocks": None,
                      "peak_net_usd": None, "peak_block": None, "peak_signal": None, "positive_blocks": 0,
                      "would_order": False, "record_all_capped": False, "hook_unmodeled": False,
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
                if key[0] in block_pools or key[1] in block_pools:
                    cls = block_cls.get(key, [])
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
        if not isinstance(b, int):
            continue
        if cur_block is not None and b != cur_block:
            flush_block(cur_block)
            block_pos, block_pools, block_cls = {}, set(), {}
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
                block_pools.add(rec["pool"].lower())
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
                block_pos[(ck, ek)] = {"net": net, "sig": sig, "order": order, "capped": capped, "hook": hook,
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


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Build episodes from engine record-all decisions")
    p.add_argument("--decisions", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="episodes JSON")
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    eps, cov = build_episodes(iter_decisions(a.decisions))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"episodes": eps, "window_end_block": cov["to_block"], "from_block": cov["from_block"]}, f)
    print(f"episodes={len(eps)} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
