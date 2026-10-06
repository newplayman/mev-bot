#!/usr/bin/env python3
"""
tools/shadow/runner.py -- R16-SHADOW0 requirement 1-3, 6: the LIVE shadow
runner entrypoint. Never signs, never broadcasts -- see tools/shadow/safety.py
(assert_no_signing_source is run at startup, below, against this whole
package) and tools/test_shadow_safety.py, which runs the same assertion in
CI.

Wires together:
  - tools/shadow/provider.py     (pluggable RPC/WS endpoint config)
  - tools/shadow/pool_watchlist.py (1,988+ watched-pool set, from production data files)
  - tools/shadow/ws_feed.py      (WS subscribe + eth_getLogs gap fallback)
  - tools/shadow/pipeline.py     (state update -> judge -> quote -> size -> ShadowOrder,
                                   AND (R16-SHADOW-OHIO) in-process streaming reconciliation)
  - tools/shadow/shadow_order.py (atomic, rotating JSONL output)

Run limits are mandatory, not optional: --max-runtime, a request/CU budget,
and a disk budget, all enforced by this module (not merely documented).

R16-SHADOW-OHIO (2026-09-26): a live deployment found that reconciling shadow
orders after the fact (querying eth_getLogs for a historical block range)
does not work against a free-tier Chainstack endpoint, which only serves
eth_getLogs within roughly the last ~100-140 blocks of the current chain
head. This runner now wires tools/shadow/pipeline.py's in-process closing-
watch reconciliation directly into the SAME WS feed it already consumes (see
pipeline.py's module docstring) -- no separate post-hoc process, no second
eth_getLogs query for history that will not be servable. It also now
subscribes to WS newHeads (ws_feed.py's on_new_head, new in this change)
alongside the existing logs subscription, so the closing-time block-mapping
table stays dense even across blocks with no watched-pool activity.

R17-SHADOW-FEEDCLOCK (2026-09-26): the above newHeads subscription cost
~36,000 Chainstack RU/hour on the free plan (1 RU per WS push, ~9.92
blocks/s 24/7) purely to keep the block-time table dense -- Chainstack's
`logs` subscription (kept, unchanged, this run's detection source) and
free-tier eth_getLogs budget were unaffected either way. --block-clock
(default "feed") now drives that same table from
tools/shadow/seq_feed.py's SeqFeedClient instead, a FREE public Arbitrum
sequencer feed subscription that costs Chainstack nothing and (measured)
arrives at soft-finality before Chainstack's own newHeads push for the same
block. --block-clock newheads restores the pre-R17 Chainstack newHeads
behavior; --block-clock none disables both (block_time_table then only gets
whatever density the logs subscription's own blockNumber field provides, as
before either feature existed).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.hook_policy import EMPTY, load_hook_policy  # noqa: E402
from tools.shadow import safety  # noqa: E402
from tools.shadow.amm_state import V2_SWAP_TOPIC, V2_SYNC_TOPIC, V3_SWAP_TOPICS, V4_SWAP_TOPIC  # noqa: E402
from tools.shadow.local_state import (  # noqa: E402
    RAMSES_FEE_ADJUSTMENT_TOPIC,
    V3_BURN_TOPIC,
    V3_MINT_TOPIC,
    V4_MODIFY_LIQUIDITY_TOPIC,
)
from tools.shadow.pipeline import (  # noqa: E402
    PipelineConfig, QUOTE_MODES, QUOTE_BLOCK_REF_MODES, SignalPipeline, SUBMIT_LATENCY_MS_OHIO_DEFAULT,
    DEFAULT_CLOSING_HORIZON_BLOCKS, DEFAULT_LOG_STALL_SECONDS,
    aggregate_closing_verdicts_by_event, load_default_gas_estimate,
)
from tools.live.governor import add_governor_cli_arguments, build_governor_from_cli_args  # noqa: E402
from tools.shadow.pool_watchlist import (  # noqa: E402
    V4_POOL_MANAGER_ADDRESS, WATCHLIST_MODE_ARB_PAIRS, WATCHLIST_MODES,
    build_runtime_watchlist, watchlist_addresses_for_subscription, watchlist_v4_pool_ids,
)
from tools.shadow.provider import JsonRpcHttpClient, PriorityClient, PRIORITY_SIDE, RpcRateLimiter, load_provider_config, node_provider_config  # noqa: E402
from tools.shadow.ru_meter import DEFAULT_RU_WEIGHTS_TOML_PATH, load_ru_weights  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter  # noqa: E402
from tools.shadow.loop_lag import LoopLagProbe  # noqa: E402
from tools.shadow.seq_feed import FeedFrameRecorder, OffsetChecker, SeqFeedClient  # noqa: E402
from tools.shadow.ws_feed import DEFAULT_MAX_TOPICS_PER_FILTER, WsFeedRunner, build_v4_poolid_filters  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402
from tools.shadow.unsupported_variants import (  # noqa: E402
    DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH, load_unsupported_v3_variants,
)
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402

# R19-RU: split V2/V3 (filtered by pool ADDRESS) from V4 (filtered by the
# PoolManager singleton address + topics[1] pool_id -- see
# tools/shadow/ws_feed.py's build_v4_poolid_filters) -- these two lists are
# no longer combined into one eth_subscribe/getLogs filter (see main()'s
# `feed = WsFeedRunner(...)` wiring below).
SUBSCRIBE_TOPICS_V2V3 = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS]
SUBSCRIBE_TOPICS_V4 = [V4_SWAP_TOPIC]


def _hex_to_int(x):
    """R18-C6 wiring: local copy of the same trivial 0x-hex-or-int coercion
    used throughout tools/shadow/ (see tools/shadow/feed_offset_smoke.py's
    own copy of this exact helper)."""
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


def _ws_feed_diagnostics(feed):
    """R20-S3FIX: WsFeedRunner.diagnostics() for run_summary.json's "ws_feed"
    key; {} for a feed object without it (test doubles), never raises."""
    try:
        fn = getattr(feed, "diagnostics", None)
        return fn() if callable(fn) else {}
    except Exception:
        return {}


def _ws_feed_pushes_by_pool(feed):
    """R20-FEEDOBS: WsFeedRunner.pool_pushes_summary() for run_summary.json's
    "ws_pushes_by_pool" key; {} for a feed object without it (test doubles), never raises."""
    try:
        fn = getattr(feed, "pool_pushes_summary", None)
        return fn() if callable(fn) else {}
    except Exception:
        return {}


def _seq_feed_decode_summary(seq_client):
    """R20-FEEDOBS: SeqFeedClient.decode_summary() for run_summary.json's
    "seq_feed_decode" key; {} for a client without it (test doubles), never raises."""
    try:
        fn = getattr(seq_client, "decode_summary", None)
        return fn() if callable(fn) else {}
    except Exception:
        return {}


# R16-LOCALQUOTE: only subscribed in "local"/"local+verify" mode -- Mint/Burn
# (V3) and ModifyLiquidity (V4) carry no price and were never subscribed to
# before this task; "rpc" mode's subscription list is unchanged. Split the
# same way as SUBSCRIBE_TOPICS_V2V3/V4 above (R19-RU).
LOCALQUOTE_EXTRA_TOPICS_V2V3 = [V3_MINT_TOPIC, V3_BURN_TOPIC]
LOCALQUOTE_EXTRA_TOPICS_V4 = [V4_MODIFY_LIQUIDITY_TOPIC]


def compute_subscription_topics(
    quote_mode: str, local_prescreen: str,
    v3_onchain_fee_venues: Optional[Any] = None,
):
    """R20-LPAUDIT / R20-LPON: (topics_v2v3, topics_v4, extra_subscription_count). The
    Mint/Burn/ModifyLiquidity extras are added ONLY for --quote-mode
    local/local+verify or --local-prescreen audit/on; "rpc" + "off" gets exactly
    the pre-existing topic lists (extra count 0).
    R20-RAMSES-FEE: FeeAdjustment topic0 is added to topics_v2v3 ONLY when
    v3_onchain_fee_venues is configured and non-empty."""
    extra_needed = (quote_mode != "rpc") or (local_prescreen in ("audit", "on"))
    extra_v2v3 = list(LOCALQUOTE_EXTRA_TOPICS_V2V3) if extra_needed else []
    extra_v4 = list(LOCALQUOTE_EXTRA_TOPICS_V4) if extra_needed else []
    if v3_onchain_fee_venues:
        extra_v2v3.append(RAMSES_FEE_ADJUSTMENT_TOPIC)
    return (SUBSCRIBE_TOPICS_V2V3 + extra_v2v3, SUBSCRIBE_TOPICS_V4 + extra_v4, len(extra_v2v3) + len(extra_v4))


def configure_feed_subscriptions(
    ws_v4_subscription: str,
    v4_pool_ids: Sequence[str],
    quote_mode: str,
    local_prescreen: str,
    max_topics_per_filter: int = 10,
    v3_onchain_fee_venues: Optional[Any] = None,
) -> Tuple[Optional[str], List[str], List[Dict[str, Any]], int]:
    """R20-FEEDORDER: builds feed subscription parameters based on ws_v4_subscription mode."""
    topics_v2v3, topics_v4, extra_count = compute_subscription_topics(
        quote_mode, local_prescreen, v3_onchain_fee_venues=v3_onchain_fee_venues
    )
    if ws_v4_subscription == "unified" and not v4_pool_ids:
        return None, list(topics_v2v3), [], 0
    if ws_v4_subscription == "unified":
        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))
        return V4_POOL_MANAGER_ADDRESS, topics_unified, [], 0
    v4_filters = build_v4_poolid_filters(
        v4_pool_ids, V4_POOL_MANAGER_ADDRESS, topics_v4, max_topics_per_filter=max_topics_per_filter,
    )
    return None, topics_v2v3, v4_filters, extra_count


class _Explicit(argparse.Action):
    """Stores the value AND remembers the flag was given (works with abbreviations, no sys.argv probing)."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, self.dest + "_explicit", True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="R16-SHADOW0 live shadow runner (never signs, never broadcasts)")
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--secrets-file", type=Path, default=None)
    p.add_argument("--max-runtime-seconds", type=float, required=True,
                    help="Hard wall-clock stop -- mandatory, this runner never runs unbounded.")
    p.add_argument("--cu-budget", type=int, required=True, help="Hard cap on eth_call quoting requests.")
    p.add_argument("--disk-budget-mb", type=float, default=1024.0)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--min-net-profit-usd", type=float, default=0.0,
                    help="R20-S8: a quote whose est_net is below this writes NO order (it is not a planned execution). "
                         "S5 onward this is a PRE-REGISTERED strategy parameter (0.03); written to run_summary.json "
                         "(top level + local_prescreen.config) and read back by gate_check / daily_report / "
                         "analyze_local_audit as their default threshold. Default 0.0.")
    p.add_argument("--skip-hooked-signals", action="store_true",
                    help="R20-S8: skip (right after judge_pair, before signals_detected) every signal whose pool pair "
                         "includes a hooked V4 pool (bucket contains 'v4h'): no queue, no quote, no order, no "
                         "dropped_signals line; counted in stats.signals_skipped_hooked[_by_type]. Hooked pools stay on "
                         "the watchlist (pricing reference / local state). Implies --s8-observability. Default off.")
    p.add_argument("--eth-price-exclude-hooked", action="store_true",
                    help="R20-S8: never take the ETH/USD price reference from a hooked V4 pool (hooks != 0). Changes "
                         "eth_price_usd whenever a hooked pool would have been the freshest reference, hence opt-in. "
                         "Default off.")
    p.add_argument("--s8-observability", action="store_true",
                    help="R20-S8: write the extra observability fields (order is_hooked_cheap/is_hooked_expensive/"
                         "rate_limit_wait_ms; stats quotes_attempted_by_type / quotes_below_min_net_profit; run_summary "
                         "top-level min_net_profit_usd). Implied by --skip-hooked-signals. Default off (the default "
                         "output shape is byte-identical to pre-S8).")
    p.add_argument("--submit-latency-ms", type=float, default=SUBMIT_LATENCY_MS_OHIO_DEFAULT,
                    help=(
                        "Assumed wall-clock delay between quote completion and our tx's submission, used only to "
                        "compute planned_submit_at_utc / the R16-SHADOW-OHIO in-process WIN/LOSE/TIE judgment. "
                        f"Default {SUBMIT_LATENCY_MS_OHIO_DEFAULT}ms = Ohio-measured official-RPC eth_blockNumber "
                        "round-trip p50 19.1ms (~10ms one-way) + 2ms ASSUMED signing cost (this runner never "
                        "actually signs, so the signing term has no real measurement behind it -- see "
                        "tools/shadow/pipeline.py's SUBMIT_LATENCY_MS_OHIO_DEFAULT docstring). Was 250.0 before "
                        "the R16-SHADOW-OHIO 2026-09-26 review; override freely."
                    ))
    p.add_argument("--closing-horizon-blocks", type=int, default=DEFAULT_CLOSING_HORIZON_BLOCKS,
                    help="R16-SHADOW-OHIO: give up on (mark STILL_OPEN) a shadow order's closing-event watch after "
                         "this many blocks past its target_block with no gap closure observed.")
    p.add_argument("--log-stall-seconds", type=float, default=DEFAULT_LOG_STALL_SECONDS,
                    help="Q1 review fix (H4 follow-up): the horizon sweep's log clock can never advance "
                         "on a genuinely quiet pool pair (no watched-pool log arrives at all), leaving a "
                         "watch open forever even past its horizon. If no log has been processed for "
                         "more than this many wall-clock seconds AND the async quote queue (if any) is "
                         "empty AND the WS logs feed reports healthy (see FeedHealth), the sweep falls "
                         "back to feed_head for that one check. Pass a negative value to disable (sweep "
                         f"then relies solely on the log clock). Default ({DEFAULT_LOG_STALL_SECONDS:.0f}s) "
                         "is derived from, and MUST stay greater than, ws_feed.py's own "
                         "PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS (websockets' ping/pong watchdog, "
                         "how long a SILENT WS death can go undetected -- FeedHealth still reports "
                         "healthy until that watchdog gives up and on_ws_disconnected() finally fires) "
                         "-- lowering it below that sum risks the fallback firing during a silent-death "
                         "window FeedHealth hasn't caught up to yet.")
    p.add_argument("--no-fetch-closing-tx-sender", action="store_true",
                    help="R16-SHADOW-OHIO: skip the best-effort eth_getTransactionByHash lookup for each closing "
                         "event's tx sender (closing_tx_from is left null/UNKNOWN either way it fails).")
    p.add_argument("--eth-price-usd", type=float, default=None)
    p.add_argument(
        "--fastpath",
        choices=["python", "rust"],
        default="python",
        help="Backend for hot calculation loops (python or rust, default: python).",
    )
    p.add_argument("--base-fee-gwei", type=float, default=None)
    p.add_argument("--run-id", type=str, default="live")
    p.add_argument("--quote-mode", choices=QUOTE_MODES, default="rpc",
                    help="R16-LOCALQUOTE: 'rpc' (default, unchanged pre-existing behavior) quotes every "
                         "signal via eth_call. 'local' computes leg outputs/size from in-memory tick "
                         "state with zero eth_call on the hot path, falling back to eth_call only when "
                         "local quoting is untrusted/incomplete for that pool (hooks!=0, uninitialized "
                         "state, tick-range exhaustion, unknown V2 fee, cached transfer tax). "
                         "'local+verify' is 'local' plus a POST-HOC (non-gating) eth_call comparison "
                         "for every successful local quote, for audit purposes.")
    p.add_argument("--quote-block-ref-mode", choices=QUOTE_BLOCK_REF_MODES, default="number",
                    help="R17-SHADOW-403-FIX: eth_call block-reference shape for quote_signal(). "
                         "'number' (default for this LIVE runner) sends {\"blockNumber\": hex(n)} -- "
                         "required on free-tier Chainstack, which rejects any {\"blockHash\": ...} "
                         "eth_call as an archive/debug/trace request (HTTP 403, JSON-RPC -32002), "
                         "confirmed by direct probe (see R17_SHADOW_403_RCA_CN.md). 'hash' restores "
                         "the pre-R17 {\"blockHash\": ...} behavior (byte-for-byte exact-fork pin), for "
                         "use only against an archive-capable provider.")
    p.add_argument("--block-clock", choices=["feed", "newheads", "none"], default="feed",
                    help="R17-SHADOW-FEEDCLOCK: source for tools/shadow/pipeline.py's "
                         "BlockLocalTimeTable (used by estimate_submit_block()). 'feed' (default) "
                         "uses tools/shadow/seq_feed.py's FREE public RH sequencer feed subscription "
                         "-- ~36,000 Chainstack RU/hour cheaper than 'newheads' and empirically "
                         "arrives before Chainstack's own newHeads push for the same block. "
                         "'newheads' restores the pre-R17 behavior (Chainstack WS newHeads "
                         "subscription, billed). 'none' disables both -- the table then only gets "
                         "whatever density the logs subscription's own blockNumber field provides. "
                         "The `logs` subscription (detection source) is unaffected by this flag "
                         "either way.")
    p.add_argument("--block-clock-fallback-newheads", action="store_true", default=False,
                    help="Only meaningful with --block-clock feed: ALSO subscribe Chainstack newHeads "
                         "(billed) as a standing safety net, so the block-time table stays dense even "
                         "if the free sequencer feed is unreachable for this whole run. Off by "
                         "default (that is the entire point of --block-clock feed's RU savings); "
                         "the feed disconnecting for >5s is logged either way (see seq_feed.py).")
    p.add_argument("--local-state-refresh-interval-seconds", type=float, default=300.0,
                    help="R16-LOCALQUOTE: periodic full re-init interval per pool, used when "
                         "incremental Mint/Burn/ModifyLiquidity updates are unavailable/stale.")
    p.add_argument("--local-state-half-width-words", type=int, default=8, action=_Explicit,
                    help="R16-LOCALQUOTE: tickBitmap words scanned each side of the current tick "
                         "when bootstrapping/refreshing a pool's local tick window.")
    p.add_argument("--local-prescreen", choices=["off", "audit", "on"], default="off",
                    help="R20-LPAUDIT / R20-LPON: 'off' (default) leaves RPC quoting path byte-identical. "
                         "'audit' quotes via RPC unchanged, but concurrently estimates both directions "
                         "locally and logs comparisons to local_audit.jsonl. "
                         "'on' pre-screens signals locally, dropping unlikely ones before eth_call. "
                         "R20-LPON-FIX2: the same-block later-swap flags in local_audit.jsonl (and so the clean "
                         "G2 basis of analyze_local_audit) are only trustworthy with async quoting (the default); "
                         "under --no-async-quoting analyze reports the clean G2 as N/A.")
    p.add_argument("--prescreen-m-abs-usd", type=float, default=0.02,
                    help="R20-LPON: additive margin absolute floor in USD. Default 0.02.")
    p.add_argument("--prescreen-m-bps", type=float, default=5.0,
                    help="R20-LPON: additive margin bps on size_usd (5 = 5bps = 0.05%%). Default 5.0.")
    p.add_argument("--prescreen-hooked-v4", choices=["pass", "drop"], default="pass",
                    help="R20-LPON: policy for signals involving hooked V4 pools ('pass' or 'drop'). Default pass.")
    p.add_argument("--prescreen-holdout-pct", type=float, default=2.0,
                    help="R20-LPON: percentage of dropped signals to quote anyway as holdout samples. Default 2.0.")
    p.add_argument("--prescreen-drop-sample-pct", type=float, default=10.0,
                    help="R20-LPON: percentage of dropped signals to record in local_audit.jsonl. Default 10.0.")
    p.add_argument("--prescreen-seed", type=int, default=None,
                    help="R20-LPON: optional random seed for holdout and drop sampling reproducibility.")
    p.add_argument("--unsupported-v3-variants-file", type=Path, default=DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH,
                    help="R20-LQ2 (audit/on only): TOML list of non-standard V3 variants (factories/pools) that get "
                         "reason UNSUPPORTED_V3_VARIANT (a drop candidate) and are never bootstrapped. Default "
                         "config/unsupported_v3_variants.toml. Hand-maintained; never fed by runtime failures.")
    p.add_argument("--prescreen-max-window-age-s", type=float, default=0.0, action=_Explicit,
                    help="R20-LPON-FIX (on only): a local tick window older than this many seconds makes the signal "
                         "untrusted_pass (UNTRUSTED:WINDOW_STALE, never dropped). 0 = no limit. None = 1800.0 under local2, 0.0 otherwise.")
    p.add_argument("--local-prescreen-prune-directions", action="store_true", default=False,
                    help="R20-LQFIX (audit only): skip estimating a direction whose fee-adjusted mid-price round "
                         "trip loses more than 50 bps (at least one direction is always evaluated). Default off: "
                         "both directions are estimated, so audit rows keep their meaning.")
    p.add_argument("--local-audit-path", type=Path, default=None,
                    help="R20-LPAUDIT: path to local_audit.jsonl. Defaults to <--out's directory>/local_audit.jsonl.")
    p.add_argument("--local-audit-max-rows", type=int, default=200000,
                    help="R20-LPAUDIT: maximum rows written to local_audit.jsonl before stopping. Default 200000.")
    p.add_argument("--local-audit-max-per-sec", type=int, default=200, action=_Explicit,
                    help="R20-LPAUDIT (audit/on): max local estimates per wall-clock second; the excess is "
                         "counted (local_prescreen.estimates_skipped_rate_limit) and skipped. None = 2000 under local2, 200 otherwise.")
    p.add_argument("--local-state-refresh-seconds", type=float, default=1800.0,
                    help="R20-LPAUDIT (audit only): a local tick window older than this is re-bootstrapped in "
                         "the background (non-blocking) the next time a signal touches its pool. Default 1800. "
                         "--quote-mode local keeps using --local-state-refresh-interval-seconds (default 300, "
                         "unchanged).")
    p.add_argument("--local-bootstrap-request-cap", type=int, default=60000, action=_Explicit,
                    help="R20-LPAUDIT (audit only): hard cap on cumulative eth_call requests spent on background "
                         "window bootstraps (in-flight requests included; checked at dequeue and before every "
                         "request). None = 6000/hr under local2, 60000 total otherwise.")
    p.add_argument("--local-bootstrap-workers", type=int, default=2,
                    help="R20-LPAUDIT (audit only): background bootstrap worker threads. Default 2.")
    p.add_argument("--local-bootstrap-max-pin-age-blocks", type=int, default=200,
                    help="R20-LPAUDIT (audit only): the snapshot block is pinned to the feed head when a worker "
                         "takes the job; the job aborts (pin_expired, failure cooldown applies) once feed_head - "
                         "pinned exceeds this many blocks. R20-LBATCH: default 80 -> 200 (a batched bootstrap "
                         "needs <= 3 requests, so it finishes long before the pinned block ages out).")
    p.add_argument("--local-bootstrap-mode", choices=["batch", "legacy"], default="batch",
                    help="R20-LBATCH (audit only): 'batch' (default) reads a pool's tick window with <= 3 "
                         "requests (V3: Multicall3.aggregate3 at one pinned block; V4: extsload(bytes32[])). "
                         "'legacy' = the original one eth_call per tickSpacing/slot0/liquidity/word/tick "
                         "(~54 requests per pool), kept for rollback / A-B comparison. Does not affect "
                         "--local-prescreen off or the quote path.")
    p.add_argument("--local-bootstrap-multicall-max-subcalls", type=int, default=256,
                    help="R20-LBATCH (audit only, batch mode): max sub-calls (V3) / storage slots (V4) per "
                         "batched request; a bigger tick set is split into several requests. Default 256.")
    p.add_argument("--local-bootstrap-queue-max", type=int, default=64,
                    help="R20-LPAUDIT (audit only): bootstrap queue bound; excess requests are counted and dropped.")
    p.add_argument("--local-audit-max-cpu-ms-per-sec", type=float, default=100.0, action=_Explicit,
                    help="R20-LPAUDIT (audit/on): CPU-time budget for local estimates per wall-clock second "
                         "(ms); excess is skipped and counted. 0 disables. None = 400.0 under local2, 100.0 otherwise.")
    p.add_argument("--local-bootstrap-cooldown-seconds", type=float, default=60.0,
                    help="R20-LPAUDIT (audit only): a pool whose bootstrap/refresh failed is not retried for "
                         "this long (plus 0-20%% random jitter). R20-LBATCH: default 300 -> 60.")
    p.add_argument("--local-half-width-words", type=int, default=None,
                    help="R20-LOCAL2: tick window half-width in 256-bit words. Default 16 for --quote-mode local2, 8 for other modes.")
    p.add_argument("--local2-verify-sample-pct", type=float, default=2.0,
                    help="R20-LOCAL2: percentage of local2 orders to submit for asynchronous eth_call verification. Default 2.0.")
    p.add_argument("--local2-verify-path", type=Path, default=None,
                    help="R20-LOCAL2: path to local2_verify.jsonl. Defaults to <--out's directory>/local2_verify.jsonl.")
    p.add_argument("--local2-microbatch", choices=("on", "off"), default="on",
                    help="R20-LOCAL2: coalescing per-block per-pool estimates to the latest state within micro-batch. Default on.")
    p.add_argument("--local2-microbatch-ms", type=float, default=3.0,
                    help="R20-LOCAL2: window duration in milliseconds for microbatch coalescing (0-20, default 3.0; 0 means immediate).")
    p.add_argument("--local2-partial-grid-policy", choices=("strict", "interior"), default=None,
                    help="R20-LOCAL2: partial grid policy ('strict' or 'interior'). Default 'interior' for local2, 'strict' otherwise.")
    p.add_argument("--local2-word-boundary-steps", choices=("off", "on"), default="off",
                    help="R20-TICKWORD: split swap steps at tickBitmap word boundaries (matches Uniswap V3/V4 nextInitializedTickWithinOneWord semantics). Default off.")
    p.add_argument("--v3-onchain-fee-venues", type=str, default="",
                    help="R20-RAMSES-FEE: comma-separated list of V3 venues with dynamic on-chain fees (e.g. ramses_v3) for which fee() is read on-chain during bootstrap/refresh.")
    p.add_argument("--v3-onchain-fee-refresh-s", type=float, default=300.0,
                    help="R20-RAMSES-FEE: periodic refresh interval in seconds for pools with on-chain fee (10 <= v <= 3600). Default 300.0.")
    p.add_argument("--v3-onchain-fee-max-age-s", type=float, default=600.0,
                    help="R20-RAMSES-FEE: maximum age in seconds for on-chain fee freshness before marking local2 untrusted (30 <= v <= 3600). Default 600.0.")
    p.add_argument("--v3-onchain-fee-margin-pips", type=int, default=0,
                    help="R20-EFFECTIVE-FEE: conservative margin in pips added to V3 onchain fee() reads. Default 0.")
    p.add_argument("--effective-fee-hurdle", choices=["off", "on"], default="off",
                    help="R20-EFFECTIVE-FEE: use effective fee (V4 protocolFee + lpFee, V3 onchain fee) for hurdle, excess, and guard bands. Default off.")
    p.add_argument("--min-effective-excess-bps", type=float, default=0.0,
                    help="R20-EFFECTIVE-FEE: drop order if excess_bps under effective fee hurdle is below this threshold (0.0 = off). Default 0.0.")
    p.add_argument("--slipstream-dynfee-factories", type=str, default="",
                    help="R20-SLIPSTREAM-FEE: comma-separated list of Aerodrome Slipstream factory addresses with dynamic fees (e.g. 0x5481...,0xaa58...).")
    p.add_argument("--slipstream-dynfee-fallback-getfee", choices=["on", "off"], default="off",
                    help="R20-SLIPSTREAM-FEE: fallback to 1 getFee eth_call on signal when observations are insufficient (default off).")
    p.add_argument(
        "--bytecode-dir", type=Path, default=None,
        help=(
            "R16-SHADOWBC: directory with precompiled UniversalOpportunityQuoter.bin-runtime.hex "
            "and ExecSimArb.bin-runtime.hex. When set, quoting/tax-probe bytecode is read from "
            "these files instead of invoking solc -- for hosts (e.g. an ARM64 VPS) with no "
            "working solc for these contracts. Sets RH_BYTECODE_DIR for the whole process; see "
            "tools/radar_full_scanner.py:_read_precompiled_bytecode and "
            "tools/r13h4_exec_sim.py:_read_precompiled_exec_sim_bytecode."
        ),
    )
    p.add_argument("--async-quoting", dest="async_quoting", action="store_true", default=True,
                    help="R18-C2 (H2): quote via a bounded queue + thread pool instead of inline on "
                         "this process's asyncio loop -- ON by default for the live runner (this is "
                         "the whole point of the fix: a blocking eth_call must never stall WS frame "
                         "processing, which is what fed BlockLocalTimeTable's accuracy). Use "
                         "--no-async-quoting to restore the pre-R18 fully-synchronous behavior. "
                         "(R20-LPON-FIX2: a synchronous audit session makes the audit rows' same-block later-swap "
                         "flags / clean G2 basis meaningless -- keep async quoting for --local-prescreen audit/on.)")
    p.add_argument("--no-async-quoting", dest="async_quoting", action="store_false")
    # R20-KEEPALIVE: persistent per-thread HTTPS connections for every sync JSON-RPC call
    # (eth_call quotes, gasPrice, tx-sender lookups, getLogs backfill, local bootstrap).
    p.add_argument("--rpc-keepalive", choices=("on", "off"), default="on",
                   help="R20-KEEPALIVE: on (default) = each thread reuses one persistent HTTP(S) connection "
                        "to the RPC endpoint (no per-call TCP+TLS handshake); off = legacy urlopen, a new "
                        "connection per call (fallback). Counters in run_summary.json key rpc_http_conn.")
    # R20-RPS: global token-bucket limiter on the shared RPC client (Chainstack free tier ~25 RPS).
    p.add_argument("--rpc-rate-limit", choices=("on", "off"), default="on",
                   help="R20-RPS: on (default) = one global token bucket shared by every thread of the RPC "
                        "client (quote > side > bootstrap priority, auto-backoff on server HTTP 429); off = "
                        "no limiter, identical to the pre-R20-RPS client. Counters: run_summary.json key rpc_rate_limit.")
    p.add_argument("--rpc-max-rps", type=float, default=22.0,
                   help="R20-RPS: total RPC request rate cap (default 22 = free-tier ~25 RPS minus headroom for "
                        "requests outside this client, e.g. WS subscriptions).")
    p.add_argument("--rpc-burst", type=int, default=5,
                   help="R20-RPS: token-bucket burst size (default 5).")
    p.add_argument("--rpc-bootstrap-max-rps", type=float, default=4.0, action=_Explicit,
                   help="R20-RPS: max RPS share for bootstrap-priority requests (default 10.0 under local2, 4.0 otherwise); bootstrap also "
                        "yields whenever the main bucket holds less than burst/2 tokens.")
    p.add_argument("--rpc-limit-max-wait-ms", type=float, default=2000.0,
                   help="R20-RPS: max time a request waits for a token before it is dropped locally with "
                        "error RATE_LIMITED_LOCAL (quote_fail_reasons ETH_CALL_FAILED:RATE_LIMITED_LOCAL); default 2000.")
    p.add_argument("--emit-arbplan", dest="emit_arbplan", action="store_true", default=True,
                    help="R19-PLAN: also build the LIVE ArbExecutorV1.executeArb calldata "
                         "(tools.live.arbplan) for every ShadowOrder -- pure/offline, zero RPC. "
                         "ON by default. Use --no-emit-arbplan to skip it entirely.")
    p.add_argument("--no-emit-arbplan", dest="emit_arbplan", action="store_false")
    p.add_argument("--executor-version", choices=["v1", "v2"], default="v1",
                   help="ArbExecutor version: v1 (default) or v2 (with pool state guards).")

    p.add_argument("--quote-queue-maxsize", type=int, default=256,
                    help="R18-C2: bounded async quote queue capacity; a signal enqueued when full is "
                         "dropped and counted in signals_dropped_queue_full.")
    p.add_argument("--quote-worker-threads", type=int, default=4,
                    help="R18-C2: number of background threads running the blocking eth_call quote "
                         "(ONLY the RPC call itself -- all pipeline-state mutation stays on this "
                         "process's own thread, see pipeline.py's pump_quote_results()).")
    p.add_argument("--quote-scheduler", choices=["fifo", "priority"], default="fifo",
                    help="R20-QSCHED: async quote queue policy. 'fifo' (default) = the pre-existing "
                         "queue, unchanged. 'priority' = coalesce duplicate (pool_cheap, pool_expensive, "
                         "trigger block) signals keeping the larger excess_bps (losers counted in "
                         "signals_coalesced), serve the highest excess_bps first, and when full evict "
                         "the lowest-priority task instead of rejecting the new one (counted in "
                         "signals_dropped_queue_full + queue_evicted_low_priority). Quoting itself "
                         "(eth_call) and RU accounting are unchanged. Needs async quoting.")
    p.add_argument("--quote-result-wakeup", choices=["off", "on"], default="off",
                    help="R20-ENGPREP: immediate wakeup of event loop when quote worker produces a result. "
                         "Default 'off'. When 'on', loop.call_soon_threadsafe triggers pump_quote_results.")
    p.add_argument("--dropped-big-signal-bps", type=float, default=50.0,
                    help="R20-QSCHED: a signal dropped as stale/queue_full/coalesced with gap_bps >= "
                         "this is counted by reason in run_summary stats (dropped_big_signals_by_reason) "
                         "and sampled into <--out's directory>/dropped_big_signals.jsonl (<=1 line per "
                         "(pair, trigger block), <=20000 lines). Local only, both schedulers.")
    p.add_argument("--max-quote-lag-blocks", type=int, default=3,
                    help="R18-C2: at dequeue (or immediately, in --no-async-quoting mode), if "
                         "feed_head - signal.block exceeds this, the signal is dropped rather than "
                         "quoted (counted in signals_dropped_stale, still appended to --signals-jsonl "
                         "if given) -- avoids spending RU on an eth_call that free-tier Chainstack "
                         "would very likely 403 anyway (see quote.py's R17-SHADOW-403-FIX docstring).")
    p.add_argument("--signals-jsonl", type=Path, default=None,
                    help="R18-C2: where dropped-stale signals are recorded (JSONL). Defaults to "
                         "<--out's directory>/dropped_signals.jsonl.")
    p.add_argument("--ru-budget-per-hour", type=int, default=80000,
                    help="R18-C3: hourly Chainstack RU token-bucket budget. On exhaustion, degrades "
                         "in order: (1) disable closing-tx sender lookups, (2) raise the effective "
                         "mispricing threshold to gap_bps >= 1.5x hurdle_bps; the `logs` subscription "
                         "is never disabled. Pass 0 or a negative value to disable budget enforcement "
                         "entirely (RU is still metered/reported either way).")
    p.add_argument("--ru-meter-flush-interval-seconds", type=float, default=60.0,
                    help="R18-C3: how often a line is appended to ru_meter.jsonl in the run's output "
                         "directory (<--out's directory>/ru_meter.jsonl).")
    p.add_argument("--market-refs-refresh-interval-seconds", type=float, default=60.0,
                    help="R18-C4 (M1): how often base_fee_wei/eth_price_usd are refreshed instead of "
                         "staying fixed at their --base-fee-gwei/--eth-price-usd startup value for the "
                         "whole run. base_fee via one eth_gasPrice call (counted in the RU meter); "
                         "eth_price for free from the freshest already-live WETH/stable pool this "
                         "runner is already tracking. Pass <= 0 to disable (pre-R18-C4 behavior).")
    p.add_argument("--ru-weights-file", type=Path, default=None,
                    help="R19-RU: load per-method RU weights from THIS toml file instead of the "
                         f"checked-in default ({DEFAULT_RU_WEIGHTS_TOML_PATH}), which already encodes the "
                         "operator's own accounting convention (1 RU per WS push, 1 RU per standard RPC "
                         "request -- see that file's own docstring). Use this only to test a DIFFERENT "
                         "weights file (e.g. a future confirmed Chainstack rate card) without editing the "
                         "checked-in one.")
    p.add_argument("--watchlist-mode", choices=WATCHLIST_MODES, default=WATCHLIST_MODE_ARB_PAIRS,
                    help="R19-RU: 'arb-pairs' (the default -- CHANGED from the pre-R19-RU implicit 'all') "
                         "drops any pool whose canonical token pair has fewer than 2 pools in the "
                         "watchlist (a lone pool can never itself form a 2-pool arb) or is not priceable "
                         "(no USDG/USDC/WETH leg, the same rule tools.shadow.pipeline.pair_is_priceable "
                         "already applies at signal time) -- see tools/shadow/pool_watchlist.py's "
                         "prune_watchlist_to_arb_pairs. 'all' restores the pre-R19-RU behavior (every "
                         "RESOLVED, liquid-enough pool from --registry-file/--liquidity-state-file, "
                         "unpruned). Before/after counts are printed at startup and written into "
                         "run_summary.json's \"watchlist\" key either way.")
    p.add_argument("--max-topics-per-filter", type=int, default=DEFAULT_MAX_TOPICS_PER_FILTER,
                    help="R19-RU: the V4 PoolManager subscription is filtered on topics[1]=[pool_id, ...] "
                         "(server-side, per-pool -- see tools/shadow/ws_feed.py's build_v4_poolid_filters), "
                         "chunked into multiple eth_subscribe/getLogs filters of at most this many pool_ids "
                         "each. Chainstack does not publish a per-filter topics-list length limit -- this "
                         "is a configurable, conservative default, not a verified vendor number.")
    p.add_argument("--stats-snapshot-interval-seconds", type=float, default=300.0,
                    help="R20: how often an in-memory stats snapshot line is appended to "
                         "<--out's directory>/stats_snapshots.jsonl (default 300s; 0 disables). "
                         "Zero extra RPC, append mode.")
    p.add_argument("--exclude-hooked-v4", action="store_true",
                    help="R20: opt-in (default OFF -- behavior byte-identical when off). Removes V4 "
                         "pools whose registry hooks field is a non-zero address from the watchlist, "
                         "except pricing-reference pools (always kept, see "
                         "tools/shadow/pool_watchlist.py's is_pricing_reference_pool). V4 pools with a "
                         "missing/unknown hooks field are kept and counted separately "
                         "(hooks_unknown_kept_count); see "
                         "tools/shadow/pool_watchlist.py's prune_watchlist_exclude_hooked_v4.")
    p.add_argument("--v4-hook-allowlist", type=Path, default=None,
                    help="R20: optional path to a V4 hook allowlist TOML file (config/v4_hook_allowlist.toml). "
                         "When set, allowlisted hooked V4 pools are retained and quoted. Default None (off).")
    p.add_argument("--v4-hook-models", type=str, default="",
                    help="R20: optional comma-separated list of modeled Class-D V4 hook addresses "
                         "(e.g. 0x64e9ae10...,0xe5e70264...). "
                         "When set, pools with modeled hooks are retained, accurately modeled, and quoted. Default empty (off).")
    p.add_argument("--v4-hook-model-refresh-s", type=float, default=300.0,
                    help="R20: periodic refresh interval in seconds for V4 hook models (30 <= v <= 3600). Default 300.0.")
    p.add_argument("--tax-cache-file", type=Path, default=None,
                    help="R20: path to the persistent transfer-tax probe cache (see "
                         "tools/rh_tax_probe_cache.py). Defaults to that module's own "
                         "DEFAULT_CACHE_FILE, which itself resolves the ATS_TAX_PROBE_CACHE_FILE "
                         "env var if set (else data/rh_tax_probe_cache.json) -- leaving this flag "
                         "unset keeps EXACTLY today's resolution (env var still respected), only "
                         "adding the startup visibility log line/ERROR below.")
    p.add_argument("--require-tax-cache", action="store_true", default=False,
                    help="R20: exit non-zero at startup (before subscribing to anything) if the "
                         "resolved tax cache is missing or has zero tax_results entries. Off by "
                         "default, so current behavior (every order tax_status=UNKNOWN, silently, "
                         "if the cache is missing) is unchanged unless explicitly opted in -- see "
                         "TAX_CACHE_MISSING_OR_EMPTY below either way.")
    p.add_argument("--shutdown-timeout-seconds", type=float, default=60.0,
                    help="R20: hard bound on the shutdown sequence (drain the async quote queue, "
                         "finalize remaining closing watches, final stats snapshot, write "
                         "run_summary.json). If exceeded, a best-effort run_summary.json is "
                         "written and the process force-exits non-zero rather than hanging.")
    p.add_argument("--record-feed-frames", type=Path, default=None,
                    help="R20-FEEDOBS: append raw feed WS text frames to PATH (jsonl). Off by default.")
    p.add_argument("--record-feed-max-mb", type=float, default=2048.0,
                    help="R20-FEEDOBS: maximum MB written by --record-feed-frames before recording "
                         "stops. Default 2048 MB.")
    p.add_argument("--ws-v4-subscription", choices=["split", "unified"], default="split",
                   help="R20-FEEDORDER: split (default): separate V2/V3 and V4 subscriptions; unified: single combined logs subscription.")
    p.add_argument("--late-log-invalidation", choices=["off", "on"], default="off",
                   help="R20-FEEDORDER: off (default): disable late log invalidation; on: invalidate pending orders when an earlier log arrives for a leg.")
    # R20-PERSIST: pair persistence filtering
    p.add_argument("--pair-persistence-file", type=Path, default=None,
                   help="R20-PERSIST: path to pair persistence JSON table generated by tools/persistence_table.py. Off by default (None).")
    p.add_argument("--min-pair-persist-p50-blocks", type=int, default=0,
                   help="R20-PERSIST: minimum median duration (p50) in blocks required for a pair. Default 0 (disabled).")
    p.add_argument("--max-pair-close-le1-frac", type=float, default=1.0,
                   help="R20-PERSIST: maximum fraction of closed episodes in <=1 block allowed for a pair. Default 1.0 (disabled).")
    p.add_argument("--pair-persist-unknown", choices=["allow", "drop"], default="allow",
                   help="R20-PERSIST: strategy for pairs with unknown/insufficient historical data: allow (default) or drop.")
    p.add_argument("--pair-persistence-max-age-hours", type=float, default=0.0,
                   help="R20-PERSIST: maximum age in hours for pair persistence table. Default 0.0 (disabled).")
    add_governor_cli_arguments(p)
    return p


def validate_prescreen_args(p: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """R20-LPON-FIX: reject nonsensical prescreen settings up front (parser.error -> exit status 2)."""
    for name in ("prescreen_holdout_pct", "prescreen_drop_sample_pct"):
        v = getattr(args, name)
        if not (0.0 <= v <= 100.0):  # also rejects NaN
            p.error(f"--{name.replace('_', '-')} must be within [0, 100], got {v}")
    for name in ("prescreen_m_abs_usd", "prescreen_m_bps", "prescreen_max_window_age_s"):
        v = getattr(args, name)
        if v is not None and not (v >= 0.0):
            p.error(f"--{name.replace('_', '-')} must be >= 0, got {v}")
    if args.local_prescreen == "on" and args.quote_mode != "rpc":
        p.error("--local-prescreen on requires --quote-mode rpc (on-mode prescreens the eth_call path; combined with "
                f"--quote-mode {args.quote_mode} it would silently do nothing useful)")
    if not (0.0 <= args.local2_verify_sample_pct <= 100.0):
        p.error(f"--local2-verify-sample-pct must be within [0, 100], got {args.local2_verify_sample_pct}")
    if args.quote_mode == "local2" and args.local_prescreen == "on":
        p.error("--quote-mode local2 is mutually exclusive with --local-prescreen on (local2 quotes directly from local state)")
    v3_fee_refresh = getattr(args, "v3_onchain_fee_refresh_s", None)
    if v3_fee_refresh is not None and not (10.0 <= float(v3_fee_refresh) <= 3600.0):
        p.error(f"--v3-onchain-fee-refresh-s must be between 10 and 3600, got {v3_fee_refresh}")
    v3_fee_max_age = getattr(args, "v3_onchain_fee_max_age_s", None)
    if v3_fee_max_age is not None and not (30.0 <= float(v3_fee_max_age) <= 3600.0):
        p.error(f"--v3-onchain-fee-max-age-s must be between 30 and 3600, got {v3_fee_max_age}")
    ref_val = float(v3_fee_refresh) if v3_fee_refresh is not None else 300.0
    max_age_val = float(v3_fee_max_age) if v3_fee_max_age is not None else 600.0
    if max_age_val < 1.5 * ref_val:
        p.error(f"--v3-onchain-fee-max-age-s ({max_age_val}) must be >= 1.5 * --v3-onchain-fee-refresh-s ({ref_val})")
    v3_venues_raw = getattr(args, "v3_onchain_fee_venues", None)
    if v3_venues_raw:
        venues_list = [v.strip() for v in str(v3_venues_raw).split(",") if v.strip()]
        if venues_list and getattr(args, "quote_mode", None) != "local2":
            p.error(f"--v3-onchain-fee-venues requires --quote-mode local2 (got --quote-mode {getattr(args, 'quote_mode', None)})")
    v4_refresh = getattr(args, "v4_hook_model_refresh_s", None)
    if v4_refresh is not None and not (30.0 <= float(v4_refresh) <= 3600.0):
        p.error(f"--v4-hook-model-refresh-s must be between 30 and 3600, got {v4_refresh}")
    if str(getattr(args, "slipstream_dynfee_fallback_getfee", "off")).lower() in ("on", "true", "1"):
        p.error("--slipstream-dynfee-fallback-getfee is not permitted in live execution because synchronous RPC on the signal hot path is prohibited; keep off")
    slip_factories = getattr(args, "slipstream_dynfee_factories", None)
    if slip_factories:
        fac_list = [f.strip() for f in str(slip_factories).split(",") if f.strip()]
        if fac_list:
            bootstrap_mode = getattr(args, "local_bootstrap_mode", None)
            if bootstrap_mode == "legacy":
                p.error("--slipstream-dynfee-factories is incompatible with --local-bootstrap-mode legacy (requires batch bootstrap)")
    v3_margin = getattr(args, "v3_onchain_fee_margin_pips", None)
    if v3_margin is not None and int(v3_margin) < 0:
        p.error(f"--v3-onchain-fee-margin-pips must be >= 0, got {v3_margin}")
    min_excess = getattr(args, "min_effective_excess_bps", None)
    if min_excess is not None and float(min_excess) < 0.0:
        p.error(f"--min-effective-excess-bps must be >= 0.0, got {min_excess}")


def validate_persistence_args(p: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """R20-PERSIST: validate pair persistence CLI arguments."""
    p50 = getattr(args, "min_pair_persist_p50_blocks", 0)
    if p50 is not None and int(p50) < 0:
        p.error(f"--min-pair-persist-p50-blocks must be >= 0, got {p50}")
    le1 = getattr(args, "max_pair_close_le1_frac", 1.0)
    if le1 is not None and not (0.0 <= float(le1) <= 1.0):
        p.error(f"--max-pair-close-le1-frac must be between 0.0 and 1.0, got {le1}")
    unknown = getattr(args, "pair_persist_unknown", "allow")
    f = getattr(args, "pair_persistence_file", None)
    max_age = getattr(args, "pair_persistence_max_age_hours", 0.0)
    if max_age is not None and float(max_age) < 0.0:
        p.error(f"--pair-persistence-max-age-hours must be >= 0.0, got {max_age}")

    # MAJOR-2: Any non-default threshold or unknown=drop requires --pair-persistence-file
    is_non_default = (
        (p50 is not None and int(p50) > 0)
        or (le1 is not None and float(le1) < 1.0)
        or (unknown is not None and unknown == "drop")
    )
    if is_non_default and f is None:
        p.error("Pair persistence thresholds / drop policy configured without --pair-persistence-file")

    # MINOR-B: Providing --pair-persistence-file without active threshold must error
    if f is not None and not is_non_default:
        p.error("--pair-persistence-file provided without active threshold; requires --max-pair-close-le1-frac or --min-pair-persist-p50-blocks")

    if f is not None and not Path(f).is_file():
        p.error(f"--pair-persistence-file not found: {f}")

    if f is not None and max_age is not None and float(max_age) > 0.0:
        from tools.persistence_table import load_persistence_table
        try:
            tbl, _ = load_persistence_table(f)
            gen_utc = tbl.meta.get("generated_at_utc")
            if gen_utc:
                from datetime import datetime, timezone
                gen_dt = datetime.fromisoformat(gen_utc.replace("Z", "+00:00"))
                age_h = (datetime.now(timezone.utc) - gen_dt).total_seconds() / 3600.0
                if age_h > float(max_age):
                    p.error(f"--pair-persistence-file is older than {max_age} hours (age: {age_h:.1f}h)")
        except SystemExit:
            raise
        except Exception as e:
            p.error(f"Failed to validate table age for --pair-persistence-file: {e}")


@dataclass
class SessionHooks:
    on_order: Optional[Callable[[Any, Dict[str, Any]], None]] = None
    on_started: Optional[Callable[[Any, asyncio.AbstractEventLoop], None]] = None
    on_shutdown_begin: Optional[Callable[[], None]] = None
    extra_summary: Optional[Callable[[], Dict[str, Any]]] = None


async def _periodic_hook_model_refresh(
    hook_model_registry: Any,
    watchlist: Dict[str, Dict[str, Any]],
    client: Any,
    refresh_interval_s: float,
    stop_event: asyncio.Event,
    pipeline: Optional[Any] = None,
    now_fn: Optional[Callable[[], int]] = None,
    sleep_fn: Optional[Callable[[float], Any]] = None,
) -> None:
    """R20-HOOK-MODELS: background off-loop periodic refresh for Class-D V4 hook models."""
    priority_client = PriorityClient(client, PRIORITY_SIDE)
    loop = asyncio.get_running_loop()
    while not stop_event.is_set():
        try:
            if sleep_fn is not None:
                await sleep_fn(refresh_interval_s)
            else:
                await asyncio.wait_for(stop_event.wait(), timeout=refresh_interval_s)
                break
        except asyncio.TimeoutError:
            pass
        if stop_event.is_set():
            break
        try:
            now_ns = now_fn() if now_fn is not None else None
            failures = await loop.run_in_executor(
                None,
                lambda: hook_model_registry.refresh(watchlist, priority_client, now_ns=now_ns),
            )
            if failures and pipeline is not None:
                for pid, cnt in failures.items():
                    pipeline.stats.hook_model_untrusted_reasons["HOOK_REFRESH_FAILED"] = (
                        pipeline.stats.hook_model_untrusted_reasons.get("HOOK_REFRESH_FAILED", 0) + cnt
                    )
        except Exception:
            if pipeline is not None:
                pipeline.stats.hook_model_untrusted_reasons["HOOK_REFRESH_EXCEPTION"] = (
                    pipeline.stats.hook_model_untrusted_reasons.get("HOOK_REFRESH_EXCEPTION", 0) + 1
                )


def run_session(args: argparse.Namespace, hooks: Optional[SessionHooks] = None) -> int:
    # Hard safety gate: refuses to start at all if a future edit ever
    # introduces a signing/broadcast path anywhere under tools/shadow/.
    safety.assert_no_signing_source(Path(__file__).resolve().parent)

    p = build_parser()
    validate_prescreen_args(p, args)  # R20-LPON-FIX
    validate_persistence_args(p, args)  # R20-PERSIST

    fastpath_backend = getattr(args, "fastpath", "python")
    from tools.shadow.fastpath import enable_fastpath
    try:
        enable_fastpath(fastpath_backend)
    except Exception as exc:
        print(f"[!] FATAL: fastpath startup failed ({fastpath_backend}): {exc}", file=sys.stderr)
        return 1

    if args.bytecode_dir is not None:
        os.environ["RH_BYTECODE_DIR"] = str(args.bytecode_dir)

    governor = build_governor_from_cli_args(p, args)

    # R19-RU (Q1 review of PR #65, nit): build_runtime_watchlist is the
    # single entry point (build_watchlist + mode-dependent
    # prune_watchlist_to_arb_pairs, which ALWAYS retains pricing-reference
    # pools -- see that function's own docstring) that
    # tools/shadow/estimate_subscription.py also uses, so the counts a
    # startup log line prints, the counts written into run_summary.json's
    # "watchlist" key, and the counts the offline estimator prints can never
    # drift apart from what this runner actually subscribes to.
    v4_hook_models_raw = getattr(args, "v4_hook_models", "") or ""
    try:
        from tools.shadow.v4_hook_models import parse_v4_hook_models, V4HookModelRegistry, bootstrap_hook_models
        enabled_hook_models = parse_v4_hook_models(v4_hook_models_raw)
    except ValueError as e:
        print(f"[!] FATAL: invalid --v4-hook-models: {e}", file=sys.stderr)
        sys.exit(1)
    hook_model_registry = V4HookModelRegistry(enabled_hook_models) if enabled_hook_models else None
    hook_policy = load_hook_policy(args.v4_hook_allowlist) if args.v4_hook_allowlist is not None else EMPTY
    if args.v4_hook_allowlist is not None and not args.exclude_hooked_v4:
        print("[!] WARNING: --v4-hook-allowlist provided without --exclude-hooked-v4; hook allowlist has no pruning effect on watchlist", file=sys.stderr)
    watchlist, watchlist_report = build_runtime_watchlist(
        args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume, watchlist_mode=args.watchlist_mode,
        exclude_hooked_v4=args.exclude_hooked_v4, policy=hook_policy, hook_models=enabled_hook_models,
    )
    addrs, _needs_v4 = watchlist_addresses_for_subscription(watchlist)
    v4_pool_ids = watchlist_v4_pool_ids(watchlist)
    print(f"[*] watchlist: {watchlist_report}")
    v3_venues_raw = getattr(args, "v3_onchain_fee_venues", "") or ""
    v3_venues = frozenset(v.strip().lower() for v in str(v3_venues_raw).split(",") if v.strip())
    if v3_venues:
        matched_venues = {
            str(meta.get("venue", "")).strip().lower()
            for meta in watchlist.values()
            if meta.get("is_v3")
        }
        unmatched = set(v3_venues) - matched_venues
        if unmatched:
            print(f"[!] FATAL: --v3-onchain-fee-venues contains venue(s) with no matching V3 pools in watchlist: {sorted(unmatched)}", file=sys.stderr)
            sys.exit(1)
    # R20: .get(..., 0) tolerates pre-R20 test doubles/mocks of
    # build_runtime_watchlist (several existing tests monkeypatch it with a
    # hand-built report dict) that don't carry these R20-added keys -- the
    # real build_runtime_watchlist always sets them (see its own docstring).
    hook_kept_msg = f" hook_allowlist_kept={watchlist_report.get('hook_allowlist_kept_count', 0)}" if args.v4_hook_allowlist is not None else ""
    print(f"[*] exclude_hooked_v4={args.exclude_hooked_v4} "
          f"hooked_v4_removed={watchlist_report.get('hooked_v4_removed_count', 0)} "
          f"hooks_unknown_kept={watchlist_report.get('hooks_unknown_kept_count', 0)} "
          f"pricing_ref_hooked_kept={watchlist_report.get('pricing_ref_hooked_kept_count', 0)}"
          f"{hook_kept_msg}")

    # R19-RU (Q1 review of PR #65): FAIL LOUD at startup, before opening any
    # connection, rather than silently running a whole session that can
    # never price anything -- see pool_watchlist.is_pricing_reference_pool's
    # own docstring for exactly which pool SignalPipeline reads
    # eth_price_usd from for free (WETH<->USDG / WETH<->USDC, incl. V4
    # native-ETH variants). Without either a pricing-reference pool OR an
    # explicit --eth-price-usd, eth_price_usd can NEVER be set, and every
    # net-profit/tax-USD calculation this session makes would silently fail
    # (MISSING_ETH_PRICE) for its entire duration -- previously discovered
    # only after the fact, if at all.
    pricing_ref_pools = watchlist_report["after_prune"]["pricing_ref_pools"]
    if pricing_ref_pools == 0 and args.eth_price_usd is None:
        print(
            "[!] FATAL: no WETH/USDG or WETH/USDC pricing-reference pool in the final watchlist "
            f"(--watchlist-mode={args.watchlist_mode}), and --eth-price-usd was not given -- this "
            "session could NEVER set eth_price_usd, and every net-profit/tax-USD calculation would "
            "silently fail (MISSING_ETH_PRICE) for its entire duration. Refusing to start. Pass "
            "--eth-price-usd explicitly, or check whether --watchlist-mode arb-pairs is pruning the "
            "pricing-reference pool unexpectedly (it should not -- see "
            "pool_watchlist.prune_watchlist_to_arb_pairs).",
            file=sys.stderr,
        )
        sys.exit(1)

    # R19-RU: None (the default) keeps ru_meter.py's module-level weights
    # (loaded from config/chainstack_ru_weights.toml, the operator's
    # accounting convention -- see that file's docstring); --ru-weights-file
    # loads a DIFFERENT file explicitly (raises loudly if it cannot be
    # read/parsed, rather than silently falling back).
    ru_weights: Optional[dict] = None
    ru_weights_default: Optional[int] = None
    if args.ru_weights_file is not None:
        ru_weights, ru_weights_default = load_ru_weights(args.ru_weights_file)
        print(f"[*] loaded RU weights from {args.ru_weights_file}: weights={ru_weights} default={ru_weights_default}")

    # R20: live-incident follow-up (2026-09-28 Ohio S1, code 4ced66b) -- ALL
    # 860 orders that session had tax_status=UNKNOWN because the resolved
    # cache file was missing and load_cache() silently returned an empty
    # skeleton, with zero visibility at startup. inspect_cache() is
    # read-only (never mutates/writes) and gives the operator resolved
    # path/existence/entry_count/rule_version/entry-age BEFORE this session
    # opens any provider/network connection or writes a single order --
    # loaded/checked here, BEFORE load_provider_config below, so
    # --require-tax-cache can refuse to start without needing RH_SHADOW_RPC_*
    # to be configured at all (same "fail loud before touching anything
    # else" precedent as the pricing-reference-pool gate above).
    tax_cache_file = args.tax_cache_file if args.tax_cache_file is not None else tax_cache_mod.DEFAULT_CACHE_FILE
    tax_probe_cache = tax_cache_mod.load_cache(tax_cache_file)
    tax_cache_info = tax_cache_mod.inspect_cache(tax_cache_file, cache=tax_probe_cache)
    print(
        f"[*] tax_cache_file={tax_cache_info['resolved_path']} exists={tax_cache_info['exists']} "
        f"entry_count={tax_cache_info['entry_count']} rule_version={tax_cache_info['rule_version']} "
        f"newest_entry_age_s={tax_cache_info['newest_entry_age_s']} "
        f"oldest_entry_age_s={tax_cache_info['oldest_entry_age_s']}"
    )
    tax_cache_missing_or_empty = bool(tax_cache_info["missing_or_empty"])
    if tax_cache_missing_or_empty:
        print(
            f"[!] ERROR: TAX_CACHE_MISSING_OR_EMPTY -- {tax_cache_info['resolved_path']} is missing "
            "or has zero tax_results entries. Every order this session writes will have "
            "tax_status=UNKNOWN and be excluded from net-positive stats (dispatch §4) until the "
            "cache is populated. Run tools/shadow/preflight_tax_cache.py before a live session to "
            "catch this ahead of time.",
            file=sys.stderr,
        )
        if args.require_tax_cache:
            print(
                "[!] FATAL: --require-tax-cache is set -- refusing to start with a missing/empty tax "
                "cache.",
                file=sys.stderr,
            )
            sys.exit(1)

    # NODE PROVIDER (engine only; every flag default off => the else branch below is byte-for-byte the old line): the node's own http + ws.
    node_read_http = getattr(args, "node_read_http", None)
    node_read_ws = getattr(args, "node_read_ws", None)
    node_read_allow_host = getattr(args, "node_read_allow_host", None)
    node_mode = node_read_http is not None or node_read_ws is not None or node_read_allow_host is not None
    ru_limit_off = getattr(args, "ru_limit_mode", "chainstack") == "off"
    if ru_limit_off and not node_mode:
        print("[!] FATAL: --ru-limit-mode off requires the node read endpoints (on Chainstack it would bill without a limit)", file=sys.stderr)
        sys.exit(1)
    if node_mode:
        try:
            provider_config = node_provider_config(node_read_http, node_read_ws, node_read_allow_host)
        except RuntimeError as exc:
            print(f"[!] FATAL: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"[*] NODE PROVIDER: reads http={provider_config.http_url} ws={provider_config.ws_url} "
              f"(Chainstack is NOT used: env RH_SHADOW_RPC_* / --secrets-file are ignored) ru_limit_mode={getattr(args, 'ru_limit_mode', 'chainstack')}")
    else:
        provider_config = load_provider_config(args.secrets_file)
    # R20-KEEPALIVE: --rpc-keepalive off restores the legacy urlopen-per-call path.
    # R20-RPS: --rpc-rate-limit off passes no limiter -> exactly the pre-R20-RPS client.
    rpc_bootstrap_max_rps = args.rpc_bootstrap_max_rps
    if not getattr(args, "rpc_bootstrap_max_rps_explicit", False) and args.quote_mode == "local2":
        rpc_bootstrap_max_rps = 10.0

    rpc_rate_limiter = None
    if args.rpc_rate_limit == "on":
        rpc_rate_limiter = RpcRateLimiter(
            max_rps=args.rpc_max_rps, burst=args.rpc_burst,
            bootstrap_max_rps=rpc_bootstrap_max_rps, max_wait_ms=args.rpc_limit_max_wait_ms,
        )
    http_client = JsonRpcHttpClient(
        provider_config, keepalive=(args.rpc_keepalive == "on"), rate_limiter=rpc_rate_limiter,
    )

    base_fee_wei = int(args.base_fee_gwei * 1e9) if args.base_fee_gwei is not None else None

    # R18-C4 (M1): v2_fee_table is loaded UNCONDITIONALLY -- pipeline.fee_bps_for()
    # consults it in "rpc" mode too (the mode this live runner actually
    # runs), not just "local"/"local+verify" as before this task. Zero-RPC,
    # local file read.
    v2_fee_table = load_v2_fee_table()
    # R20-LQ2: static V3-variant drop list (audit/on/local2; off mode never reads it).
    unsupported_v3_variants = (
        load_unsupported_v3_variants(args.unsupported_v3_variants_file)
        if args.local_prescreen in ("audit", "on") or args.quote_mode == "local2" else None
    )
    median_gas_used, gas_source = load_default_gas_estimate()
    print(f"[*] gas_source={gas_source}")

    local_half_width_words = args.local_half_width_words
    local_audit_max_per_sec = args.local_audit_max_per_sec
    local_audit_max_cpu_ms_per_sec = args.local_audit_max_cpu_ms_per_sec
    prescreen_max_window_age_s = args.prescreen_max_window_age_s

    if args.quote_mode == "local2":
        if not getattr(args, "local_audit_max_per_sec_explicit", False):
            local_audit_max_per_sec = 2000
        if not getattr(args, "local_audit_max_cpu_ms_per_sec_explicit", False):
            local_audit_max_cpu_ms_per_sec = 400.0
        if not getattr(args, "prescreen_max_window_age_s_explicit", False):
            prescreen_max_window_age_s = 1800.0

    local_state_half_width_words = args.local_state_half_width_words
    if (args.quote_mode == "local2" and args.local_half_width_words is None
            and not getattr(args, "local_state_half_width_words_explicit", False)):
        local_state_half_width_words = 16
    local_bootstrap_request_cap = args.local_bootstrap_request_cap
    if args.quote_mode == "local2":
        if not getattr(args, "local_bootstrap_request_cap_explicit", False):
            local_bootstrap_request_cap = 6000

    signals_jsonl_path = args.signals_jsonl or (args.out.parent / "dropped_signals.jsonl")
    ru_meter_out_path = args.out.parent / "ru_meter.jsonl"
    block_arrivals_jsonl_path = args.out.parent / "block_arrivals.jsonl"
    stats_snapshot_path = (args.out.parent / "stats_snapshots.jsonl") if args.stats_snapshot_interval_seconds > 0 else None
    config = PipelineConfig(
        min_pool_usd_volume=args.min_pool_usd_volume, min_net_profit_usd=args.min_net_profit_usd,
        skip_hooked_signals=args.skip_hooked_signals, eth_price_exclude_hooked=args.eth_price_exclude_hooked,
        observability_s8=args.s8_observability,  # R20-S8
        hook_policy=hook_policy,
        v4_hook_models=enabled_hook_models,
        hook_model_registry=hook_model_registry,
        v4_hook_model_refresh_s=float(getattr(args, "v4_hook_model_refresh_s", 300.0) or 300.0),
        submit_latency_ms=args.submit_latency_ms, eth_price_usd=args.eth_price_usd, base_fee_wei=base_fee_wei,
        cu_budget=args.cu_budget, run_mode="live", run_id=args.run_id,
        closing_horizon_blocks=args.closing_horizon_blocks,
        log_stall_seconds=args.log_stall_seconds if args.log_stall_seconds >= 0 else None,
        fetch_closing_tx_sender=not args.no_fetch_closing_tx_sender,
        quote_mode=args.quote_mode,
        quote_block_ref_mode=args.quote_block_ref_mode,
        local_state_refresh_interval_seconds=args.local_state_refresh_interval_seconds,
        local_state_half_width_words=local_state_half_width_words,
        v2_fee_table=v2_fee_table, tax_probe_cache=tax_probe_cache,
        # R20-LPAUDIT / R20-LPON: local prescreen config
        local_prescreen=args.local_prescreen,
        local_audit_path=(args.local_audit_path or (args.out.parent / "local_audit.jsonl")) if args.local_prescreen in ("audit", "on") else None,
        local_audit_max_rows=args.local_audit_max_rows,
        local_audit_max_per_sec=local_audit_max_per_sec,
        local_state_refresh_seconds=args.local_state_refresh_seconds,
        local_bootstrap_request_cap=local_bootstrap_request_cap,
        local_bootstrap_workers=args.local_bootstrap_workers,
        local_bootstrap_cooldown_seconds=args.local_bootstrap_cooldown_seconds,
        local_bootstrap_max_pin_age_blocks=args.local_bootstrap_max_pin_age_blocks,
        local_bootstrap_mode=args.local_bootstrap_mode,
        local_bootstrap_multicall_max_subcalls=args.local_bootstrap_multicall_max_subcalls,
        local_bootstrap_queue_max=args.local_bootstrap_queue_max,
        local_audit_max_cpu_ms_per_sec=local_audit_max_cpu_ms_per_sec,
        local_half_width_words=local_half_width_words,
        local2_verify_sample_pct=args.local2_verify_sample_pct,
        local2_verify_path=args.local2_verify_path or (args.out.parent / "local2_verify.jsonl"),
        local2_microbatch=(args.local2_microbatch == "on"),
        local2_microbatch_ms=max(0.0, min(20.0, float(args.local2_microbatch_ms))),
        local2_partial_grid_policy=(args.local2_partial_grid_policy or ("interior" if args.quote_mode == "local2" else "strict")),
        local2_word_boundary_steps=getattr(args, "local2_word_boundary_steps", "off") or "off",
        local_prescreen_prune_directions=args.local_prescreen_prune_directions,
        prescreen_m_abs_usd=args.prescreen_m_abs_usd,
        prescreen_m_bps=args.prescreen_m_bps,
        prescreen_hooked_v4=args.prescreen_hooked_v4,
        prescreen_holdout_pct=args.prescreen_holdout_pct,
        prescreen_drop_sample_pct=args.prescreen_drop_sample_pct,
        prescreen_seed=args.prescreen_seed,
        unsupported_v3_variants=unsupported_v3_variants,
        prescreen_max_window_age_s=prescreen_max_window_age_s,
        local2_budget_defaults_applied=True,
        v3_onchain_fee_venues=frozenset(v.strip().lower() for v in (getattr(args, "v3_onchain_fee_venues", "") or "").split(",") if v.strip()),
        v3_onchain_fee_refresh_s=float(getattr(args, "v3_onchain_fee_refresh_s", 300.0) or 300.0),
        v3_onchain_fee_max_age_s=float(getattr(args, "v3_onchain_fee_max_age_s", 600.0) or 600.0),
        v3_onchain_fee_margin_pips=int(getattr(args, "v3_onchain_fee_margin_pips", 0) or 0),
        effective_fee_hurdle=getattr(args, "effective_fee_hurdle", "off") or "off",
        min_effective_excess_bps=float(getattr(args, "min_effective_excess_bps", 0.0) or 0.0),
        slipstream_dynfee_factories=frozenset(v.strip().lower() for v in (getattr(args, "slipstream_dynfee_factories", "") or "").split(",") if v.strip()),
        slipstream_dynfee_fallback_getfee=(getattr(args, "slipstream_dynfee_fallback_getfee", "off") == "on"),
        async_quoting=args.async_quoting, quote_queue_maxsize=args.quote_queue_maxsize,
        quote_worker_threads=args.quote_worker_threads, max_quote_lag_blocks=args.max_quote_lag_blocks,
        quote_scheduler=args.quote_scheduler,
        quote_result_wakeup=args.quote_result_wakeup,
        dropped_big_signal_bps=args.dropped_big_signal_bps,
        dropped_big_signals_path=args.out.parent / "dropped_big_signals.jsonl",
        # R20-LOOPSTALL: tx-sender lookup + eth_gasPrice refresh off the event loop
        # (see PipelineConfig.async_side_http). No CLI flag: live-only, same requests/RU.
        async_side_http=True,
        signals_jsonl_path=signals_jsonl_path,
        ru_meter_out_path=ru_meter_out_path, ru_meter_flush_interval_seconds=args.ru_meter_flush_interval_seconds,
        ru_budget_per_hour=None if ru_limit_off else (args.ru_budget_per_hour if args.ru_budget_per_hour > 0 else None),
        ru_weights=ru_weights, ru_weights_default=ru_weights_default,
        median_gas_used=median_gas_used, gas_source=gas_source,
        market_refs_refresh_interval_seconds=args.market_refs_refresh_interval_seconds,
        block_arrivals_jsonl_path=block_arrivals_jsonl_path,
        emit_arbplan=args.emit_arbplan,
        stats_snapshot_path=stats_snapshot_path,
        stats_snapshot_interval_seconds=args.stats_snapshot_interval_seconds,
        tax_cache_missing_or_empty=tax_cache_missing_or_empty,
        executor_version=args.executor_version,
        late_log_invalidation=getattr(args, "late_log_invalidation", "off"),
        pair_persistence_file=args.pair_persistence_file,
        min_pair_persist_p50_blocks=args.min_pair_persist_p50_blocks,
        max_pair_close_le1_frac=args.max_pair_close_le1_frac,
        pair_persist_unknown=args.pair_persist_unknown,
        pair_persistence_max_age_hours=getattr(args, "pair_persistence_max_age_hours", 0.0),
    )

    writer = AtomicRotatingJsonlWriter(args.out)
    closing_out_path = args.out.with_name(args.out.stem + ".live_reconcile.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=http_client, writer=writer, config=config,
                               closing_out_path=closing_out_path, governor=governor,
                               on_order=(hooks.on_order if hooks is not None else None))
    print(f"[*] R16-SHADOW-OHIO in-process reconciliation output: {closing_out_path}")
    print(f"[*] async_quoting={args.async_quoting} quote_worker_threads={args.quote_worker_threads} "
          f"quote_queue_maxsize={args.quote_queue_maxsize} max_quote_lag_blocks={args.max_quote_lag_blocks} "
          f"signals_jsonl={signals_jsonl_path} quote_scheduler={args.quote_scheduler} "
          f"dropped_big_signal_bps={args.dropped_big_signal_bps}")
    print(f"[*] ru_budget_per_hour={config.ru_budget_per_hour} ru_meter_out={ru_meter_out_path}")

    # R18-C6 wiring: OffsetChecker cross-checks the free RH sequencer feed's
    # l2Msg-decoded tx hashes against Chainstack `logs` (blockNumber,
    # transactionHash) per-TRANSACTION, closing audit M4 (see
    # tools/shadow/seq_feed.py's OffsetChecker docstring and
    # tools/shadow/feed_offset_smoke.py, the standalone tool this mirrors).
    # Only meaningful when the free feed is actually running (--block-clock
    # feed) -- it is the only source that decodes l2Msg tx hashes at all.
    offset_checker: Optional[OffsetChecker] = None
    if args.block_clock == "feed":
        offset_checker = OffsetChecker(jsonl_path=args.out.parent / "feed_offset_check.jsonl")

    def on_log(log, received_ns):
        if writer.base_path.exists() and writer.base_path.stat().st_size > args.disk_budget_mb * 1024 * 1024:
            return
        if offset_checker is not None:
            block_number = _hex_to_int(log.get("blockNumber"))
            tx_hash = log.get("transactionHash")
            if block_number is not None and isinstance(tx_hash, str):
                offset_checker.record_log(block_number=block_number, tx_hash=tx_hash)
        pipeline.handle_log(log, received_ns)

    def on_new_head(block_number, received_ns, header_timestamp=None):
        pipeline.on_new_head(block_number, received_ns, header_timestamp=header_timestamp)

    if provider_config.ws_url is None:
        raise RuntimeError("Live mode requires a WS URL (RH_SHADOW_RPC_WS_URL); HTTP-only is not supported here.")

    # R17-SHADOW-FEEDCLOCK: which source(s) feed pipeline.on_new_head (and
    # therefore BlockLocalTimeTable) is controlled by --block-clock, NOT
    # hardcoded -- see runner.py module docstring and each flag's own help.
    wire_newheads_on_chainstack = args.block_clock == "newheads" or (
        args.block_clock == "feed" and args.block_clock_fallback_newheads
    )
    feed_frame_recorder: Optional[FeedFrameRecorder] = None
    if args.record_feed_frames is not None:
        feed_frame_recorder = FeedFrameRecorder(
            path=args.record_feed_frames,
            max_mb=args.record_feed_max_mb,
        )
        print(f"[*] R20-FEEDOBS: recording raw feed frames to {args.record_feed_frames} "
              f"(max_mb={args.record_feed_max_mb})")

    seq_client = (
        SeqFeedClient(
            on_block=on_new_head,
            on_tx_hashes=offset_checker.record_feed if offset_checker is not None else None,
            frame_recorder=feed_frame_recorder,
            # R20-FEEDOBS: feed 模式下 offset_checker 一定会创建，解码在改动前就已默认进行，这里只是防御性的显式声明。
            enable_l2_decode=True,
        )
        if args.block_clock == "feed" else None
    )

    # R19-RU: V2/V3 (address-filtered) and V4 (PoolManager address +
    # topics[1]=pool_id, server-side-filtered -- see build_v4_poolid_filters)
    # are now two SEPARATE eth_subscribe filters multiplexed on the same WS
    # connection (WsFeedRunner's extra_filters), instead of one filter that
    # subscribed the whole V4 PoolManager wholesale and filtered
    # logs_skipped_unknown_pool client-side (R19-RU field evidence: 40% of a
    # 90s Ohio capture's ws_log_push volume was exactly that waste).
    # R20-LPAUDIT: enable Mint/Burn/ModifyLiquidity extra topics if quote_mode != rpc OR local_prescreen == audit
    feed_v4_manager, feed_topics, v4_filters, extra_subscriptions_count = configure_feed_subscriptions(
        getattr(args, "ws_v4_subscription", "split"),
        v4_pool_ids,
        args.quote_mode,
        args.local_prescreen,
        args.max_topics_per_filter,
        v3_onchain_fee_venues=v3_venues,
    )
    print(f"[*] v4_pool_ids={len(v4_pool_ids)} v4_subscription_filters={len(v4_filters)} "
          f"(max_topics_per_filter={args.max_topics_per_filter} -- Chainstack's real per-filter topics-list "
          f"limit is unpublished/unknown, this is a configurable safety margin)")
    feed = WsFeedRunner(
        ws_url=provider_config.ws_url, http_client=http_client, watch_addresses=addrs,
        v4_pool_manager_address=feed_v4_manager,
        topics=feed_topics, on_log=on_log, on_new_head=on_new_head if wire_newheads_on_chainstack else None,
        ru_meter=pipeline.ru_meter, extra_filters=v4_filters,
        pipeline=pipeline,
    )
    # Q1 re-verify fix: wires the small, explicit health interface
    # (FeedController.health() via WsFeedRunner.health()) into the
    # pipeline's horizon-sweep log-clock-stall fallback -- see
    # PipelineConfig.log_stall_seconds / SignalPipeline.set_feed_health_check
    # for why this must never trust feed_head as a "no backlog" proxy while
    # Chainstack's own logs WS is disconnected/reconnecting/backfilling,
    # even though --block-clock feed's feed_head is driven by an
    # INDEPENDENT, still-healthy public seq_feed clock in that scenario.
    pipeline.set_feed_health_check(feed.health)
    # R20-LOOPSTALL: event-loop latency probe (pure local) + seq_feed frame-gap
    # stats, surfaced in every stats snapshot and run_summary.json.
    loop_lag_probe = LoopLagProbe()
    pipeline.set_summary_provider("event_loop_lag", loop_lag_probe.summary)
    # R20-ENGPREP: quote result pickup latency (enqueued -> pumped) provider
    pipeline.set_summary_provider("quote_result_pickup_ms", pipeline.quote_result_pickup_summary)
    # R20-KEEPALIVE: per-thread new/reused/retry connection counters (run_summary + every stats snapshot).
    if callable(getattr(http_client, "stats", None)):
        pipeline.set_summary_provider("rpc_http_conn", http_client.stats)
    # R20-RPS: limiter counters (per-priority requests / wait ms / p99 / local drops / server 429 / effective RPS).
    if rpc_rate_limiter is not None and callable(getattr(http_client, "rate_limit_stats", None)):
        pipeline.set_summary_provider("rpc_rate_limit", http_client.rate_limit_stats)
    if seq_client is not None:
        pipeline.set_summary_provider("seq_feed_frame_gap", lambda: {
            "frame_gap_max_s": round(seq_client.stats.frame_gap_max_s, 6),
            "frame_gap_gt_1s": seq_client.stats.frame_gap_gt_1s,
        })
        # R20-FEEDOBS: seq_feed decode statistics provider
        pipeline.set_summary_provider("seq_feed_decode", lambda: _seq_feed_decode_summary(seq_client))

    # R20-FEEDOBS: ws pushes by pool summary provider
    pipeline.set_summary_provider("ws_pushes_by_pool", lambda: _ws_feed_pushes_by_pool(feed))
    if feed_frame_recorder is not None:
        pipeline.set_summary_provider("feed_recording", feed_frame_recorder.stats)
    print(f"[*] block_clock={args.block_clock} block_clock_fallback_newheads={args.block_clock_fallback_newheads} "
          f"(chainstack_newheads_subscribed={wire_newheads_on_chainstack}, "
          f"seq_feed_active={seq_client is not None})")
    if hook_model_registry is not None:
        untrusted_reasons = bootstrap_hook_models(
            hook_model_registry,
            watchlist,
            http_client,
            refresh_interval_s=float(getattr(args, "v4_hook_model_refresh_s", 300.0) or 300.0),
        )
        for r, cnt in untrusted_reasons.items():
            pipeline.stats.hook_model_untrusted_reasons[r] = (
                pipeline.stats.hook_model_untrusted_reasons.get(r, 0) + cnt
            )

    # R20: live-incident follow-up (2026-09-28 Ohio S1) -- the operator
    # stopped this runner with a plain SIGTERM and, because nothing here
    # installed a signal handler, the process died immediately: the
    # finally-block below never ran, run_summary.json was never written, and
    # 406 pending closing watches were never finalized/flushed. SIGTERM,
    # SIGINT, and SIGHUP now all request the SAME clean stop that a normal
    # --max-runtime-seconds deadline already produces (this reuses the
    # existing finally-block shutdown path unchanged, below -- it does not
    # duplicate it), by cancelling the running feed/seq_client tasks so
    # asyncio.run() returns normally instead of the process dying. A SECOND
    # signal (of any of the three) during shutdown force-exits immediately
    # (os._exit) rather than waiting -- an operator who sends a second
    # SIGTERM/SIGINT/SIGHUP is explicitly asking not to wait any longer.
    shutdown_state = {
        "signal_count": 0,
        "reason": None,   # e.g. "signal:SIGTERM" -- None means "not signal-triggered"
        "loop": None,
        "stop_event": None,
    }
    shutdown_begin_called = [False]

    def _handle_shutdown_signal(signum, _frame):
        try:
            name = signal.Signals(signum).name
        except ValueError:
            name = str(signum)
        shutdown_state["signal_count"] += 1
        if shutdown_state["signal_count"] == 1:
            shutdown_state["reason"] = f"signal:{name}"
            if not shutdown_begin_called[0] and hooks is not None and hooks.on_shutdown_begin is not None:
                shutdown_begin_called[0] = True
                try:
                    hooks.on_shutdown_begin()
                except Exception as hook_exc:
                    sys.stderr.write(f"[!] hooks.on_shutdown_begin error: {hook_exc}\n")
                    sys.stderr.flush()
            sys.stderr.write(
                f"[!] received {name} -- initiating graceful shutdown (finalize pending closing "
                f"watches, flush writers, write run_summary.json; bounded by "
                f"--shutdown-timeout-seconds={args.shutdown_timeout_seconds}s). A second "
                f"SIGTERM/SIGINT/SIGHUP forces an immediate, non-graceful exit.\n"
            )
            sys.stderr.flush()
            loop = shutdown_state["loop"]
            stop_event = shutdown_state["stop_event"]
            if loop is not None and stop_event is not None:
                try:
                    loop.call_soon_threadsafe(stop_event.set)
                except RuntimeError:
                    pass  # loop already closed/closing -- nothing left to wake up
        else:
            sys.stderr.write(f"[!] received second signal ({name}) -- forcing immediate exit\n")
            sys.stderr.flush()
            os._exit(1)

    for _sig_name in ("SIGTERM", "SIGINT", "SIGHUP"):
        _signum = getattr(signal, _sig_name, None)
        if _signum is not None:
            signal.signal(_signum, _handle_shutdown_signal)

    async def _run_clocks(stop_event: asyncio.Event) -> None:
        tasks = [asyncio.ensure_future(feed.run_forever(max_runtime_seconds=args.max_runtime_seconds))]
        if seq_client is not None:
            tasks.append(asyncio.ensure_future(seq_client.run_forever(max_runtime_seconds=args.max_runtime_seconds)))
        stop_waiter = asyncio.ensure_future(stop_event.wait())
        # R20-LOOPSTALL: NOT part of the FIRST_COMPLETED wait set -- it only observes.
        probe_task = asyncio.ensure_future(loop_lag_probe.run())
        hook_refresh_task = None
        if hook_model_registry is not None:
            hook_refresh_task = asyncio.ensure_future(
                _periodic_hook_model_refresh(
                    hook_model_registry=hook_model_registry,
                    watchlist=watchlist,
                    client=http_client,
                    refresh_interval_s=float(getattr(args, "v4_hook_model_refresh_s", 300.0) or 300.0),
                    stop_event=stop_event,
                    pipeline=pipeline,
                )
            )
        await asyncio.wait([*tasks, stop_waiter], return_when=asyncio.FIRST_COMPLETED)
        probe_task.cancel()
        if hook_refresh_task is not None:
            hook_refresh_task.cancel()
        if not stop_waiter.done():
            stop_waiter.cancel()
        for t in tasks:
            if not t.done():
                t.cancel()
        # Awaiting each task individually (rather than a plain
        # asyncio.gather(*tasks)) still lets every task finish
        # cancelling/cleaning up, while surfacing the first REAL exception
        # (if any) so a genuine crash (e.g. an unhandled feed error, not a
        # signal-requested stop) still propagates out of asyncio.run() below
        # exactly like the pre-R20 single asyncio.gather(*tasks) call did --
        # shutdown_state["reason"] then records "exception:<type>".
        for t in tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        try:
            await probe_task
        except asyncio.CancelledError:
            pass
        if hook_refresh_task is not None:
            try:
                await hook_refresh_task
            except asyncio.CancelledError:
                pass

    async def _run_with_shutdown_wiring() -> None:
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()
        shutdown_state["loop"] = loop
        shutdown_state["stop_event"] = stop_event
        # R20-ENGPREP: wire event loop to pipeline for immediate quote result wakeup
        pipeline.set_event_loop(loop)
        if hooks is not None and hooks.on_started is not None:
            try:
                hooks.on_started(pipeline, loop)
            except Exception as hook_exc:
                sys.stderr.write(f"[!] hooks.on_started error: {hook_exc}\n")
                sys.stderr.flush()
        if shutdown_state["signal_count"] > 0:
            # A signal arrived in the tiny window between process start and
            # this coroutine actually running -- honor it immediately rather
            # than starting the feed/seq_client connections at all.
            stop_event.set()
        await _run_clocks(stop_event)

    start = time.time()
    try:
        asyncio.run(_run_with_shutdown_wiring())
    except Exception as exc:
        if shutdown_state["reason"] is None:
            shutdown_state["reason"] = f"exception:{type(exc).__name__}"
        raise
    finally:
        if not shutdown_begin_called[0] and hooks is not None and hooks.on_shutdown_begin is not None:
            shutdown_begin_called[0] = True
            try:
                hooks.on_shutdown_begin()
            except Exception:
                pass
        if shutdown_state["reason"] is None:
            shutdown_state["reason"] = "max_runtime"
        run_summary_path = args.out.parent / "run_summary.json"

        # R20: bound the shutdown sequence itself -- drain the async quote
        # queue, finalize remaining closing watches, final stats snapshot,
        # write run_summary.json. If it does not complete within
        # --shutdown-timeout-seconds, a background watchdog writes whatever
        # summary is possible and force-exits non-zero rather than hanging
        # (e.g. on a stuck writer flush) with nothing ever written to disk.
        #
        # R20 fix (adversarial review of PR #81): the watchdog runs on its
        # own thread and, before this fix, raced the normal path's own
        # run_summary_path.write_text() + writer.close()/pipeline.close()
        # with NO synchronization -- threading.Timer.cancel() only prevents
        # a timer that has not yet FIRED from firing; if the normal path
        # finishes within a few ms of the deadline (a slow disk flush, a
        # finalize_all_remaining() that is merely slow rather than hung),
        # cancel() does nothing and both threads can write run_summary.json
        # concurrently -- or the watchdog's unconditional os._exit(1) can
        # kill the process mid writer.close()/pipeline.close(), losing the
        # last buffered order. shutdown_write_lock + normal_shutdown_done
        # make the two paths mutually exclusive: whichever one gets there
        # first "wins" cleanly, and the other becomes a no-op. If the
        # watchdog wins the lock, it still os._exit()s inside the lock,
        # which is safe -- the whole process (including whatever the main
        # thread was doing while blocked on the lock) terminates atomically
        # with it, so there is no deadlock.
        watchdog_fired = threading.Event()
        shutdown_write_lock = threading.Lock()
        normal_shutdown_done = threading.Event()

        def _shutdown_watchdog() -> None:
            if watchdog_fired.is_set():
                return
            watchdog_fired.set()
            if normal_shutdown_done.is_set():
                return  # normal path already finished; nothing left to force
            sys.stderr.write(
                f"[!] ERROR: shutdown exceeded --shutdown-timeout-seconds={args.shutdown_timeout_seconds}s "
                "-- writing a best-effort run_summary.json and forcing exit\n"
            )
            sys.stderr.flush()
            with shutdown_write_lock:
                if normal_shutdown_done.is_set():
                    return  # normal path finished while we waited for the lock
                try:
                    # R20-LOOPSTALL: last chance for closing records still waiting on
                    # an off-loop tx-sender lookup (written as LOOKUP_INCOMPLETE_AT_SHUTDOWN).
                    pipeline.flush_incomplete_side_http()
                except Exception:
                    pass
                try:
                    best_effort_summary = pipeline.stats_summary()
                    best_effort_summary["watchlist"] = watchlist_report
                    best_effort_summary["ws_feed"] = _ws_feed_diagnostics(feed)
                    if extra_subscriptions_count:
                        best_effort_summary["extra_subscriptions_count"] = extra_subscriptions_count
                        best_effort_summary["extra_subscription_pushes"] = pipeline.prescreen_stats.liquidity_logs_received
                    best_effort_summary["shutdown_reason"] = shutdown_state["reason"]
                    best_effort_summary["shutdown_timeout_exceeded"] = True
                    if enabled_hook_models:
                        best_effort_summary["hook_pools_enabled"] = pipeline.stats.hook_pools_enabled
                        best_effort_summary["hook_model_untrusted_reasons"] = dict(pipeline.stats.hook_model_untrusted_reasons)
                    if feed_frame_recorder is not None and "feed_recording" not in best_effort_summary:
                        best_effort_summary["feed_recording"] = feed_frame_recorder.stats()
                    if hooks is not None and hooks.extra_summary is not None:
                        try:
                            best_effort_summary["engine"] = hooks.extra_summary()
                        except Exception:
                            pass
                    run_summary_path.write_text(
                        json.dumps(best_effort_summary, indent=2, sort_keys=True, default=str), encoding="utf-8",
                    )
                except Exception as summary_exc:
                    sys.stderr.write(f"[!] ERROR: best-effort run_summary.json write also failed: {summary_exc}\n")
                    sys.stderr.flush()
                os._exit(1)

        watchdog_timer = threading.Timer(args.shutdown_timeout_seconds, _shutdown_watchdog)
        watchdog_timer.daemon = True
        watchdog_timer.start()
        try:
            pipeline.flush_pending()
            # R18-C2: drain the async quote queue BEFORE finalize_all_remaining --
            # any order still in flight when shutdown was requested gets its
            # closing watch registered in time to be flushed as STILL_OPEN below,
            # rather than silently lost after shutdown.
            pipeline.shutdown_quote_workers()
            pipeline.finalize_all_remaining(
                reason=f"runner stopped (shutdown_reason={shutdown_state['reason']}) "
                       "before this order's closing-horizon check",
            )
            # R20: write one final snapshot line at shutdown before run_summary.json
            pipeline.write_stats_snapshot()
            # R18-C5: persisted BEFORE writer.close()/pipeline.close() (neither
            # of which touches pipeline.stats), so tools/shadow/daily_report.py
            # can read a session's full stats (quote_fail_reasons,
            # ru_degradations, signals_skipped_*, ...) without re-running
            # anything -- none of that is otherwise recoverable from the JSONL
            # artifacts alone.
            run_summary = pipeline.stats_summary()
            # R19-RU: before/after-prune watchlist counts (V2/V3 addresses, V4
            # pool_ids, watchlist size) -- see the startup log line above for
            # the same numbers.
            run_summary["watchlist"] = watchlist_report
            if args.v4_hook_allowlist is not None:
                ha_dict: Dict[str, Any] = {
                    "sha256": hook_policy.sha256,
                    "entries": len(hook_policy.hooks),
                    "kept": watchlist_report.get("hook_allowlist_kept_count", 0),
                }
                if not args.exclude_hooked_v4:
                    ha_dict["warning"] = "exclude_hooked_v4_disabled"
                run_summary["hook_allowlist"] = ha_dict
            if enabled_hook_models:
                run_summary["hook_pools_enabled"] = pipeline.stats.hook_pools_enabled
                run_summary["hook_model_untrusted_reasons"] = dict(pipeline.stats.hook_model_untrusted_reasons)
            # R20-S3FIX: WS subscribe-ack / per-sub-id push / unknown-sub_id-drop
            # diagnostics (see WsFeedRunner.diagnostics).
            run_summary["ws_feed"] = _ws_feed_diagnostics(feed)
            # R20-LPAUDIT: extra subscription metrics in run_summary
            if extra_subscriptions_count:
                run_summary["extra_subscriptions_count"] = extra_subscriptions_count
                run_summary["extra_subscription_pushes"] = pipeline.prescreen_stats.liquidity_logs_received
            # R20: "max_runtime" | "signal:SIGTERM" | "signal:SIGINT" |
            # "signal:SIGHUP" | "exception:<type>" -- see shutdown_state above.
            run_summary["shutdown_reason"] = shutdown_state["reason"]
            # R20 fix, take 2 (adversarial review of PR #81): the FIRST version of
            # this fix guarded this write with `if not watchdog_fired.is_set():` --
            # that is itself racy and WRONG: watchdog_fired only means "the
            # watchdog's timer callback has STARTED running", not "the watchdog
            # has finished (or even started) writing anything". If the timer fired
            # a moment before this thread reached the lock, this branch used to
            # skip its own write entirely and trust the watchdog (a daemon
            # thread, watchdog_timer.daemon = True) to finish the job -- but if
            # THIS (main) thread then goes on to fall out of runner.main() and
            # the interpreter starts a normal exit before the daemon thread
            # finishes its write_text()/os._exit(1), CPython kills daemon threads
            # outright, leaving a truncated/empty run_summary.json and no
            # os._exit ever happening (reproduced: ~3-5% of runs at the exact
            # boundary). The fix is to never skip: THIS thread always writes
            # once it holds the lock -- the only actual danger (the watchdog
            # winning the lock first and calling os._exit(1) INSIDE it) safely
            # kills the whole process, main thread included, before this code
            # can run at all, so there is no scenario where both writers'
            # output can appear, and no scenario where neither does.
            with shutdown_write_lock:
                if "ws_pushes_by_pool" not in run_summary:
                    run_summary["ws_pushes_by_pool"] = _ws_feed_pushes_by_pool(feed)
                if seq_client is not None and "seq_feed_decode" not in run_summary:
                    run_summary["seq_feed_decode"] = _seq_feed_decode_summary(seq_client)
                if feed_frame_recorder is not None and "feed_recording" not in run_summary:
                    run_summary["feed_recording"] = feed_frame_recorder.stats()
                if getattr(args, "ws_v4_subscription", "split") != "split":
                    run_summary["ws_v4_subscription"] = args.ws_v4_subscription
                    run_summary["logs_skipped_unknown_pool"] = pipeline.stats.logs_skipped_unknown_pool
                if getattr(args, "late_log_invalidation", "off") != "off":
                    run_summary["late_log_invalidation"] = args.late_log_invalidation
                    if hasattr(pipeline, "late_log_tracker"):
                        run_summary["late_log_seen_same_block"] = pipeline.late_log_tracker.late_log_seen_same_block
                if getattr(pipeline, "pair_persistence_enabled", False):
                    pers_summary = {
                        "sha256": pipeline.pair_persistence_sha256,
                        "signals_dropped": pipeline.stats.signals_dropped_pair_persistence,
                        "signals_dropped_low": pipeline.stats.signals_dropped_pair_persistence_low,
                        "signals_dropped_unknown": pipeline.stats.signals_dropped_pair_persistence_unknown,
                        "lookups": pipeline.stats.pair_persistence_lookups,
                        "hits": pipeline.stats.pair_persistence_hits,
                        "unknown_allowed": pipeline.stats.pair_persistence_unknown_allowed,
                        "unknown_dropped": pipeline.stats.pair_persistence_unknown_dropped,
                        "insufficient_allowed": pipeline.stats.pair_persistence_insufficient_allowed,
                        "persistence_key_mismatch_suspected": pipeline.stats.persistence_key_mismatch_suspected,
                    }
                    if getattr(pipeline, "pair_persistence_meta", None):
                        for mk in ("generated_at_utc", "source_max_block"):
                            if mk in pipeline.pair_persistence_meta:
                                pers_summary[mk] = pipeline.pair_persistence_meta[mk]
                    run_summary["pair_persistence"] = pers_summary
                if hooks is not None and hooks.extra_summary is not None:
                    try:
                        run_summary["engine"] = hooks.extra_summary()
                    except Exception:
                        pass
                run_summary_path.write_text(
                    json.dumps(run_summary, indent=2, sort_keys=True, default=str), encoding="utf-8",
                )
                writer.close()
                pipeline.close()
                normal_shutdown_done.set()
        finally:
            watchdog_timer.cancel()
            if feed_frame_recorder is not None:
                feed_frame_recorder.close()
        elapsed = time.time() - start
        print(f"[*] runner stopped after {elapsed:.1f}s (shutdown_reason={shutdown_state['reason']}); "
              f"stats={pipeline.stats}")
        print(f"[*] run_summary written to {run_summary_path}")
        print(f"[*] http_client.request_count={http_client.request_count}")
        if config.async_quoting:
            depths = pipeline.stats.quote_queue_depth_samples
            if depths:
                sorted_depths = sorted(depths)
                p50 = sorted_depths[len(sorted_depths) // 2]
                p99 = sorted_depths[min(len(sorted_depths) - 1, int(len(sorted_depths) * 0.99))]
            else:
                p50 = p99 = 0
            print(f"[*] quote_queue_depth_p50={p50} quote_queue_depth_p99={p99} "
                  f"signals_dropped_stale={pipeline.stats.signals_dropped_stale} "
                  f"signals_dropped_queue_full={pipeline.stats.signals_dropped_queue_full}")
        print(f"[*] ru_degradations={json.dumps(pipeline.stats.ru_degradations, sort_keys=True)}")
        print(f"[*] still_open reasons: NO_CLOSE_WITHIN_HORIZON={pipeline.stats.still_open_no_close_within_horizon} "
              f"PENDING_ANCHOR_AT_SHUTDOWN={pipeline.stats.still_open_pending_anchor_at_shutdown} "
              f"PAIR_NOT_WATCHED={pipeline.stats.still_open_pair_not_watched}")
        print(f"[*] block_time_table entries={len(pipeline.block_time_table)} "
              f"open_closing_watches_at_exit={len(pipeline.closing_watches)}")
        # R17-SHADOW-FEEDCLOCK: measurable-RU-usage requirement -- per-
        # subscription WS push counts for the Chainstack connection (1 RU
        # each on the free plan), plus the free sequencer feed's own stats
        # when it was the active clock, so a run's Chainstack RU spend and
        # which block clock produced block_time_table's entries are both
        # visible from this summary instead of only inferable.
        print(f"[*] block_clock={args.block_clock} chainstack_ws_message_counts={json.dumps(feed.message_counts)}")
        print(f"[*] ws_feed diagnostics={json.dumps(_ws_feed_diagnostics(feed), sort_keys=True, default=str)}")
        if seq_client is not None:
            print(f"[*] seq_feed stats={json.dumps(seq_client.stats.as_dict())}")
        if offset_checker is not None:
            offset_summary = offset_checker.summary()
            print(f"[*] feed_offset_check summary={json.dumps(offset_summary, sort_keys=True)}")
            if offset_summary["alert"]:
                print(
                    f"[!] WARNING: feed_offset_check mismatch_rate={offset_summary['mismatch_rate']:.4f} "
                    f"exceeds alert threshold -- SEQUENCE_TO_BLOCK_OFFSET may no longer be correct, see "
                    f"{args.out.parent / 'feed_offset_check.jsonl'}",
                    file=sys.stderr,
                )
        # R16-OHIO-DIAG (coordinator follow-up, 2026-09-26): the Ohio 2h
        # window's quotes_failed=60,273/65,808 (91.6%) had no reason
        # breakdown at all -- print it explicitly every run from here on.
        print(f"[*] signals_skipped_unpriced={pipeline.stats.signals_skipped_unpriced} "
              f"(never reached eth_call -- not counted in quotes_failed)")
        print(f"[*] quote_fail_reasons={json.dumps(pipeline.stats.quote_fail_reasons, sort_keys=True)}")
        # R19-RU (Q1 review of PR #65): signals_warmup / eth_price_never_set
        # -- see PipelineStats' own docstrings. Both are also in
        # run_summary.json's "stats" key either way.
        print(f"[*] signals_warmup={pipeline.stats.signals_warmup} eth_price_never_set={pipeline.stats.eth_price_never_set}")
        if pipeline.stats.eth_price_never_set:
            print(
                "[!] WARNING: eth_price_usd was never established during this run -- every net-profit/"
                "tax-USD calculation silently failed (MISSING_ETH_PRICE) for the affected window. "
                "See run_summary.json's stats.eth_price_never_set.",
                file=sys.stderr,
            )
        if closing_out_path.exists():
            closing_records = [json.loads(line) for line in closing_out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            event_agg = aggregate_closing_verdicts_by_event(closing_records)
            print(f"[*] closing verdicts per-order={event_agg['per_order_counts']} "
                  f"per-independent-event={event_agg['per_event_counts']} "
                  f"(total_orders={event_agg['total_orders']}, "
                  f"total_independent_events={event_agg['total_independent_events']}, "
                  f"mixed_verdict_events={event_agg['mixed_verdict_events']})")
        if governor is not None:
            print(f"[*] Governor stats: allowed={pipeline.stats.governor_allowed}, "
                  f"rejected={pipeline.stats.governor_rejected}, "
                  f"would_allow_if_live={pipeline.stats.governor_would_allow_if_live}, "
                  f"stopped={pipeline.stats.governor_stopped}")
            print(f"[*] Governor simulated-outcome trace (WHAT THE GOVERNOR WOULD HAVE DONE this "
                  f"session, from shadow closing verdicts -- never a real execution): "
                  f"sim_wins={pipeline.stats.governor_sim_wins}, "
                  f"sim_losses={pipeline.stats.governor_sim_losses}, "
                  f"sim_outcomes_recorded={pipeline.stats.governor_sim_outcomes_recorded} | "
                  f"final state: daily_gas_wei_used={governor.state.daily_gas_wei_used}, "
                  f"daily_gas_wei_reserved={governor.state.daily_gas_wei_reserved}, "
                  f"daily_loss_usd={governor.state.daily_loss_usd:.2f}, "
                  f"consecutive_failures={governor.state.consecutive_failures}, "
                  f"cumulative_loss_from_baseline_usd={governor.state.cumulative_loss_from_baseline_usd:.2f}")

    return 0


def main() -> None:
    p = build_parser()
    args = p.parse_args()
    code = run_session(args, None)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
