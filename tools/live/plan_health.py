#!/usr/bin/env python3
"""
tools/live/plan_health.py -- R20-LIVE (A3): offline health check of a shadow session's ArbPlans.

Zero RPC, zero network. Reads a session's ShadowOrder JSONL (a directory, or a single .jsonl file) and
reports:
  1. decode reconciliation OK-rate (independent decoder vs. the record's own arb_plan);
  2. share of orders whose SHADOW minProfit is below their own gas cost (the old, net-of-gas basis);
  3. share of orders that would yield a LIVE plan under the new gross basis (build_live_plan), plus the
     first-reject reason distribution, and the same share ignoring pool-type/amount refusals (so the
     profit gate can be read on its own);
  4. the maxBlockNumber slack distribution (shadow plan vs. the new live plan).

Offline stand-ins for signing-time inputs: l2_head_block = the order's detected_at_block, now_unix =
planned_submit_at_utc, gas price / ETH price = the order's own gas_price_wei / eth_price_usd_used.

    python3 -m tools.live.plan_health --session-dir <dir-or-jsonl> [--gas-limit-est N ...] [--json-out F]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.governor import USDG_ADDR, WETH_ADDR  # noqa: E402
from tools.live.limits import DEFAULT_LIMITS_PATH, load_live_limits  # noqa: E402
from tools.live.live_plan import (  # noqa: E402
    LivePlanConfig,
    build_live_plan,
    default_token_decimals,
    load_algebra_pools,
)
from tools.live.verify_arbplan_calldata import (  # noqa: E402
    load_session_records,
    verify_decode,
)

UNBOUNDED_CAP = 10**40  # analysis mode: caps must not mask the profit gate


def load_records(path: Path) -> List[Dict[str, Any]]:
    if path.is_file():
        out: List[Dict[str, Any]] = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out
    return load_session_records(path)


def quote_token_usd(order: Dict[str, Any], token_quote: str) -> Optional[float]:
    """USD price of the plan's quote token: USDG is taken at 1.0 (a stablecoin -- an ASSUMPTION the
    caller must keep in mind), WETH at the order's own eth_price_usd_used; anything else is unpriced."""
    token = token_quote.lower()
    if token == USDG_ADDR.lower():
        return 1.0
    if token == WETH_ADDR.lower():
        eth = order.get("eth_price_usd_used")
        return float(eth) if eth else None
    return None


def _dist(values: Iterable[int]) -> Dict[str, int]:
    return {str(k): v for k, v in sorted(Counter(values).items())}


def analyze(
    records: List[Dict[str, Any]],
    *,
    gas_limit_ests: List[int],
    cfg_base: LivePlanConfig,
    unbounded_caps: bool,
    tax_now_unix: Optional[float] = None,
) -> Dict[str, Any]:
    decimals = default_token_decimals()
    eligible = [r for r in records if r.get("arb_executor_v1_calldata") and r.get("arb_plan")]

    decode_status = Counter(verify_decode(r)["decode_status"] for r in eligible)

    below_gas = unpriced = 0
    shadow_slack: List[int] = []
    for r in eligible:
        plan = r["arb_plan"]
        usd = quote_token_usd(r, plan["tokenQuote"])
        dec = decimals.get(plan["tokenQuote"].lower())
        if usd is None or dec is None:
            unpriced += 1
        else:
            min_profit_usd = int(plan["minProfit"]) / 10**dec * usd
            if min_profit_usd < float(r.get("gas_cost_usd") or 0.0):
                below_gas += 1
        if r.get("detected_at_block") is not None:
            shadow_slack.append(int(plan["maxBlockNumber"]) - int(r["detected_at_block"]))

    caps = {t: UNBOUNDED_CAP for t in decimals} if unbounded_caps else dict(cfg_base.max_amount_in_by_asset)
    per_gas: Dict[str, Any] = {}
    for gas_limit in gas_limit_ests:
        def run(allow_special: bool) -> List[Any]:
            # analysis-only: the lenient pass also drops the base-token tax gate and allows hooked V4 /
            # Algebra, so the profit gate can be read in isolation.
            cfg = LivePlanConfig(
                max_amount_in_by_asset=caps,
                quote_tokens=cfg_base.quote_tokens,
                tax_cache=cfg_base.tax_cache,
                tax_ttl_seconds=cfg_base.tax_ttl_seconds,
                tax_tolerance_bps=cfg_base.tax_tolerance_bps,
                require_base_tax_clear=not allow_special,
                gas_limit_est=gas_limit,
                gas_buffer=cfg_base.gas_buffer,
                target_net_usd=cfg_base.target_net_usd,
                slack_blocks=cfg_base.slack_blocks,
                slack_seconds=cfg_base.slack_seconds,
                algebra_pools=cfg_base.algebra_pools,
                allow_hooked_v4=allow_special,
                allow_algebra=allow_special,
                allowed_v4_hooks=cfg_base.allowed_v4_hooks,
            )
            results = []
            for r in eligible:
                plan = r["arb_plan"]
                usd = quote_token_usd(r, plan["tokenQuote"])
                if usd is None or not r.get("gas_price_wei") or not r.get("eth_price_usd_used"):
                    results.append((r, None))
                    continue
                results.append((r, build_live_plan(
                    r,
                    l2_head_block=int(r["detected_at_block"]),
                    now_unix=int(r["planned_submit_at_utc"]),
                    gas_price_wei=int(r["gas_price_wei"]),
                    eth_usd=float(r["eth_price_usd_used"]),
                    quote_token_usd=usd,
                    cfg=cfg,
                    tax_now_unix=tax_now_unix,
                )))
            return results

        strict = run(False)
        lenient = run(True)  # hooked-V4 / Algebra allowed: isolates the profit gate
        n_ok = sum(1 for _, res in strict if res is not None and res.ok)
        reasons = Counter((res.reject_code if res is not None else "UNPRICED") for _, res in strict if res is None or not res.ok)
        n_profit_ok = sum(1 for _, res in lenient if res is not None and res.ok)
        reasons_profit_only = Counter(
            (res.reject_code if res is not None else "UNPRICED") for _, res in lenient if res is None or not res.ok
        )
        new_slack = [res.plan.max_block_number - int(r["detected_at_block"]) for r, res in strict if res is not None and res.ok]
        per_gas[str(gas_limit)] = {
            "plannable": n_ok,
            "plannable_share": (n_ok / len(eligible)) if eligible else None,
            "reject_reasons_first_failure": dict(reasons.most_common()),
            "plannable_ignoring_pool_type": n_profit_ok,
            "plannable_ignoring_pool_type_share": (n_profit_ok / len(eligible)) if eligible else None,
            "reject_reasons_ignoring_pool_type": dict(reasons_profit_only.most_common()),
            "new_plan_maxblock_slack_dist": _dist(new_slack),
        }

    return {
        "n_orders": len(records),
        "n_eligible_with_plan": len(eligible),
        "decode": {
            "status_counts": dict(decode_status),
            "ok": decode_status.get("OK", 0),
            "ok_rate": (decode_status.get("OK", 0) / len(eligible)) if eligible else None,
        },
        "old_basis": {
            "min_profit_below_gas_cost": below_gas,
            "share": (below_gas / (len(eligible) - unpriced)) if len(eligible) - unpriced else None,
            "unpriced": unpriced,
            "note": "shadow arb_plan.minProfit (USD, quote token at 1.0 for USDG) < order.gas_cost_usd",
        },
        "shadow_maxblock_slack_dist": _dist(shadow_slack),
        "caps": "unbounded (analysis mode)" if unbounded_caps else {k: v for k, v in caps.items()},
        "cfg": {
            "gas_buffer": cfg_base.gas_buffer, "target_net_usd": cfg_base.target_net_usd,
            "slack_blocks": cfg_base.slack_blocks, "slack_seconds": cfg_base.slack_seconds,
            "algebra_pools_known": len(cfg_base.algebra_pools),
            "tax_cache_entries": len((cfg_base.tax_cache or {}).get("tax_results") or {}),
            "tax_ttl_seconds": cfg_base.tax_ttl_seconds,
            "tax_now": ("per-order planned_submit_at_utc" if tax_now_unix is None
                        else datetime.fromtimestamp(tax_now_unix, tz=timezone.utc).isoformat()),
        },
        "new_basis_by_gas_limit_est": per_gas,
    }


def render_text(report: Dict[str, Any]) -> str:
    n = report["n_eligible_with_plan"]
    lines = [
        f"orders={report['n_orders']} eligible(with arb_plan)={n}",
        f"decode reconciliation: OK {report['decode']['ok']}/{n} ({_pct(report['decode']['ok_rate'])}) "
        f"status={report['decode']['status_counts']}",
        f"old basis: minProfit < gas_cost in {report['old_basis']['min_profit_below_gas_cost']}/{n - report['old_basis']['unpriced']} "
        f"({_pct(report['old_basis']['share'])})",
        f"shadow maxBlock - trigger block distribution: {report['shadow_maxblock_slack_dist']}",
        f"caps: {report['caps']} cfg: {report['cfg']}",
    ]
    for gas, body in report["new_basis_by_gas_limit_est"].items():
        lines += [
            f"-- new gross basis, gas_limit_est={gas}",
            f"   plannable {body['plannable']}/{n} ({_pct(body['plannable_share'])}); first-reject reasons: "
            f"{body['reject_reasons_first_failure']}",
            f"   ignoring pool type + tax gate (hooked V4 / Algebra / any base-token tax allowed): {body['plannable_ignoring_pool_type']}/{n} "
            f"({_pct(body['plannable_ignoring_pool_type_share'])}); reasons: {body['reject_reasons_ignoring_pool_type']}",
            f"   new plan maxBlock - trigger block: {body['new_plan_maxblock_slack_dist']}",
        ]
    return "\n".join(lines)


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{100.0 * x:.1f}%"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--session-dir", type=Path, required=True, help="session directory or a shadow_orders .jsonl file")
    p.add_argument("--gas-limit-est", type=int, action="append", default=None,
                   help="gas limit estimate(s) for the new-basis minProfit (repeatable; default: the limits file's value)")
    p.add_argument("--limits-file", type=Path, default=DEFAULT_LIMITS_PATH, help="UNAPPROVED placeholder limits (analysis only)")
    p.add_argument("--apply-caps", action="store_true", help="apply the limits file's per-asset amount caps (default: unbounded)")
    p.add_argument("--tax-cache", type=Path, default=None, help="rh_tax_probe_cache.json (default: none -> every base token is PLAN_TAX_UNKNOWN)")
    p.add_argument("--tax-now", default="order",
                   help="'order' (each order's own planned_submit time: strict staleness), 'cache-newest' (the newest "
                        "entry's probe time: staleness-neutral view of KNOWN/zero/non-zero), or an ISO timestamp")
    p.add_argument("--tax-ttl", type=float, default=None, help="tax TTL seconds (default: the cache's own 24h rule)")
    p.add_argument("--stage", default=None, help="stage name for a limits file that defines [stages]")
    p.add_argument("--eth-usd", type=float, default=None, help="needed when the limits file states the borrow cap in USD")
    p.add_argument("--json-out", type=Path, default=None)
    args = p.parse_args(argv)

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        limits = load_live_limits(
            args.limits_file, state_dir=Path(tmp), allow_unapproved=True, stage=args.stage, eth_usd=args.eth_usd
        )
    import tools.rh_tax_probe_cache as tax_cache_mod
    tax_cache = tax_cache_mod.load_cache(args.tax_cache) if args.tax_cache else None
    tax_now_unix: Optional[float] = None
    if args.tax_now == "cache-newest":
        stamps = [datetime.fromisoformat(v["probed_at_utc"]) for v in (tax_cache or {}).get("tax_results", {}).values()
                  if v.get("probed_at_utc")]
        tax_now_unix = max(stamps).timestamp() if stamps else None
    elif args.tax_now != "order":
        tax_now_unix = datetime.fromisoformat(args.tax_now).replace(tzinfo=timezone.utc).timestamp()
    base = LivePlanConfig(
        tax_cache=tax_cache,
        tax_ttl_seconds=args.tax_ttl if args.tax_ttl is not None else tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
        max_amount_in_by_asset=limits.plan.max_amount_in_by_asset,
        gas_limit_est=limits.plan.gas_limit_est,
        gas_buffer=limits.plan.gas_buffer,
        target_net_usd=limits.plan.target_net_usd,
        slack_blocks=limits.plan.slack_blocks,
        slack_seconds=limits.plan.slack_seconds,
        algebra_pools=load_algebra_pools(),
    )
    records = load_records(args.session_dir)
    report = analyze(
        records,
        gas_limit_ests=args.gas_limit_est or [base.gas_limit_est],
        cfg_base=base,
        unbounded_caps=not args.apply_caps,
        tax_now_unix=tax_now_unix,
    )
    print(render_text(report))
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
