#!/usr/bin/env python3
"""
tools/shadow/estimate_subscription.py -- R19-RU: offline (ZERO network)
estimator for how many WS subscriptions / addresses / V4 pool_ids
tools/shadow/runner.py would actually subscribe to for a given
--registry-file/--liquidity-state-file/--watchlist-mode/--max-topics-per-filter
combination, WITHOUT starting a live run.

Reads ONLY the two local files tools/shadow/pool_watchlist.py itself reads
(never fetches anything, never opens a socket) and prints:

  - #addresses (V2/V3 pools, filtered by their own contract address)
  - #V4 pool_ids (filtered server-side via topics[1] -- see
    tools/shadow/ws_feed.py's build_v4_poolid_filters)
  - #subscriptions this would actually open on the WS connection (1 for the
    V2/V3 filter, plus ceil(#V4 pool_ids / max_topics_per_filter) for the
    chunked V4 filter(s) -- 0 if there are no V4 pools at all)
  - before/after --watchlist-mode pruning counts, so the RU saving from
    --watchlist-mode arb-pairs is visible without a live run

This is a SIZING estimate only -- it says nothing about actual per-hour RU
consumption (that depends on how often each subscribed pool actually emits
an event, which this tool has no way to know offline). See "Measuring
pushes/min on Ohio" in main()'s --help epilog for how to get that number
from a short live capture instead.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.hook_policy import EMPTY, HookPolicy, load_hook_policy  # noqa: E402
from tools.shadow.pool_watchlist import (  # noqa: E402
    WATCHLIST_MODE_ARB_PAIRS, WATCHLIST_MODES, build_runtime_watchlist,
)
from tools.shadow.ws_feed import DEFAULT_MAX_TOPICS_PER_FILTER, build_v4_poolid_filters  # noqa: E402

_MEASURE_PUSHES_NOTE = """
Measuring pushes/min on a live Ohio session (this tool cannot do this --
it never opens a network connection):

  1. Run tools/shadow/runner.py as normal (--ru-meter-flush-interval-seconds
     controls how often ru_meter.jsonl gets a line, default 60s).
  2. tail -f <--out's directory>/ru_meter.jsonl -- each line's
     window_counts["ws_log_push"] is the number of logs pushes received in
     the PRECEDING window_seconds; divide by (window_seconds / 60) for a
     pushes/min figure, or sum consecutive windows for a longer average.
  3. Alternatively, for a short ad-hoc capture (e.g. the R19-RU task's own
     90s field-evidence capture), count `"eth_subscription"` frames with a
     `logs`-subscription result in a raw WS capture directly, divide by
     (capture_seconds / 60).

Either way, pushes/min x 60 minutes is the WS-push component of the hourly
RU estimate (at the operator's "1 RU per WS push" convention -- see
config/chainstack_ru_weights.toml) -- add the RPC-request component
(eth_call/eth_getLogs/etc, also 1 RU each under that convention) from the
SAME ru_meter.jsonl window to get a full hourly estimate.
""".strip()


def build_estimate(
    registry_file: Path,
    liquidity_state_file: Path,
    min_pool_usd_volume: float,
    watchlist_mode: str,
    max_topics_per_filter: int,
    exclude_hooked_v4: bool = False,
    hook_policy: HookPolicy = EMPTY,
    hook_models: FrozenSet[str] = frozenset(),
) -> Dict[str, Any]:
    watchlist, report = build_runtime_watchlist(
        registry_file, liquidity_state_file, min_pool_usd_volume, watchlist_mode=watchlist_mode,
        exclude_hooked_v4=exclude_hooked_v4, policy=hook_policy, hook_models=hook_models,
    )
    v4_pool_ids = [k for k, m in watchlist.items() if m.get("is_v4")]
    v4_filters = build_v4_poolid_filters(
        v4_pool_ids, pool_manager_address="0xplaceholder", topics0=["0xplaceholder"],
        max_topics_per_filter=max_topics_per_filter,
    )
    v2v3_addresses = report["after_prune"]["v2v3_addresses"]
    # 1 V2/V3 subscription always opens (even with 0 addresses, the runner
    # still opens the filter -- it just never matches anything); the V4
    # side opens 0 subscriptions when there are no V4 pools at all (see
    # build_v4_poolid_filters's own docstring on why that returns [] rather
    # than a wildcard filter).
    subscriptions_v2v3 = 1
    subscriptions_v4 = len(v4_filters)
    return {
        "schema_version": "r19-ru-estimate-subscription/1.0",
        "registry_file": str(registry_file),
        "liquidity_state_file": str(liquidity_state_file),
        "min_pool_usd_volume": min_pool_usd_volume,
        "max_topics_per_filter": max_topics_per_filter,
        "watchlist_mode": watchlist_mode,
        "before_prune": report["before_prune"],
        "after_prune": report["after_prune"],
        "prune": report["prune"],
        "subscriptions": {
            "v2v3": subscriptions_v2v3,
            "v4": subscriptions_v4,
            "total": subscriptions_v2v3 + subscriptions_v4,
        },
        "v2v3_addresses": v2v3_addresses,
        "v4_pool_ids": len(v4_pool_ids),
    }


def render_text(estimate: Dict[str, Any]) -> str:
    b, a = estimate["before_prune"], estimate["after_prune"]
    lines = [
        f"registry_file:          {estimate['registry_file']}",
        f"liquidity_state_file:   {estimate['liquidity_state_file']}",
        f"watchlist_mode:         {estimate['watchlist_mode']}",
        f"max_topics_per_filter:  {estimate['max_topics_per_filter']}",
        "",
        "before pruning (build_watchlist only):",
        f"  watchlist_size:  {b['watchlist_size']}",
        f"  v2v3_addresses:  {b['v2v3_addresses']}",
        f"  v4_pool_ids:     {b['v4_pool_ids']}",
        "",
        "after pruning (this --watchlist-mode):",
        f"  watchlist_size:  {a['watchlist_size']}",
        f"  v2v3_addresses:  {a['v2v3_addresses']}",
        f"  v4_pool_ids:     {a['v4_pool_ids']}",
        "",
        f"prune report: {json.dumps(estimate['prune'], sort_keys=True)}",
        "",
        "WS subscriptions this run would open:",
        f"  v2v3: {estimate['subscriptions']['v2v3']}",
        f"  v4:   {estimate['subscriptions']['v4']}",
        f"  total: {estimate['subscriptions']['total']}",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(
        description="R19-RU: offline (zero network) subscription-size estimator.",
        epilog=_MEASURE_PUSHES_NOTE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--watchlist-mode", choices=WATCHLIST_MODES, default=WATCHLIST_MODE_ARB_PAIRS)
    p.add_argument("--max-topics-per-filter", type=int, default=DEFAULT_MAX_TOPICS_PER_FILTER)
    p.add_argument("--exclude-hooked-v4", action="store_true", default=False)
    p.add_argument("--v4-hook-allowlist", type=Path, default=None)
    p.add_argument("--v4-hook-models", type=str, default="",
                   help="R20: optional comma-separated list of modeled Class-D V4 hook addresses.")
    p.add_argument("--json", action="store_true", help="Print the estimate as JSON instead of text.")
    args = p.parse_args()

    from tools.shadow.v4_hook_models import parse_v4_hook_models
    enabled_hook_models = parse_v4_hook_models(args.v4_hook_models)

    hook_policy = load_hook_policy(args.v4_hook_allowlist) if args.v4_hook_allowlist is not None else EMPTY
    estimate = build_estimate(
        args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume,
        args.watchlist_mode, args.max_topics_per_filter,
        exclude_hooked_v4=args.exclude_hooked_v4, hook_policy=hook_policy,
        hook_models=enabled_hook_models,
    )
    if args.json:
        print(json.dumps(estimate, indent=2, sort_keys=True))
    else:
        print(render_text(estimate))


if __name__ == "__main__":
    main()
