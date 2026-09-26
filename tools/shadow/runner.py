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
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow import safety  # noqa: E402
from tools.shadow.amm_state import V2_SWAP_TOPIC, V2_SYNC_TOPIC, V3_SWAP_TOPICS, V4_SWAP_TOPIC  # noqa: E402
from tools.shadow.local_state import V3_BURN_TOPIC, V3_MINT_TOPIC, V4_MODIFY_LIQUIDITY_TOPIC  # noqa: E402
from tools.shadow.pipeline import (  # noqa: E402
    PipelineConfig, QUOTE_MODES, QUOTE_BLOCK_REF_MODES, SignalPipeline, SUBMIT_LATENCY_MS_OHIO_DEFAULT,
    DEFAULT_CLOSING_HORIZON_BLOCKS,
    aggregate_closing_verdicts_by_event,
)
from tools.shadow.pool_watchlist import (  # noqa: E402
    build_watchlist, load_hook_allowlist, watchlist_addresses_for_subscription,
)
from tools.shadow.provider import DEFAULT_RATE_LIMIT_RPS, JsonRpcHttpClient, load_provider_config  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter  # noqa: E402
from tools.shadow.seq_feed import SeqFeedClient  # noqa: E402
from tools.shadow.ws_feed import WsFeedRunner  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402

SUBSCRIBE_TOPICS = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS, V4_SWAP_TOPIC]
# R16-LOCALQUOTE: only subscribed in "local"/"local+verify" mode -- Mint/Burn
# (V3) and ModifyLiquidity (V4) carry no price and were never subscribed to
# before this task; "rpc" mode's subscription list is unchanged.
LOCALQUOTE_EXTRA_TOPICS = [V3_MINT_TOPIC, V3_BURN_TOPIC, V4_MODIFY_LIQUIDITY_TOPIC]


def main() -> None:
    # Hard safety gate: refuses to start at all if a future edit ever
    # introduces a signing/broadcast path anywhere under tools/shadow/.
    safety.assert_no_signing_source(Path(__file__).resolve().parent)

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
    p.add_argument("--min-net-profit-usd", type=float, default=0.0)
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
    p.add_argument("--no-fetch-closing-tx-sender", action="store_true",
                    help="R16-SHADOW-OHIO: skip the best-effort eth_getTransactionByHash lookup for each closing "
                         "event's tx sender (closing_tx_from is left null/UNKNOWN either way it fails).")
    p.add_argument("--eth-price-usd", type=float, default=None)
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
    p.add_argument("--local-state-half-width-words", type=int, default=8,
                    help="R16-LOCALQUOTE: tickBitmap words scanned each side of the current tick "
                         "when bootstrapping/refreshing a pool's local tick window.")
    p.add_argument("--local-state-eager-bootstrap-top-n", type=int, default=250,
                    help="R17-LOCALQUOTE-BOOTSTRAP: at startup (before consuming the WS feed), "
                         "proactively bootstrap the local tick window for the top-N non-hooked "
                         "V3/V4 watchlist pools by usd_volume, instead of waiting for each pool's "
                         "first signal to trigger the reactive lazy bootstrap in pipeline.py's "
                         "_try_signal. Only takes effect for --quote-mode local/local+verify. "
                         "0 disables eager bootstrap entirely (pure lazy/reactive, pre-R17 behavior).")
    p.add_argument("--local-state-max-ticks-per-window", type=int, default=150,
                    help="R17-LOCALQUOTE-BOOTSTRAP: fail a pool's local tick window closed (fall back to "
                         "eth_call for it) if its tickBitmap scan alone shows more than this many "
                         "initialized ticks in range -- BEFORE spending a ticks()/extsload eth_call on any "
                         "of them. Without this cap, a single heavily-concentrated-liquidity pool (a live "
                         "trace found 500+ such calls for the single highest-usd_volume watchlist pool) can "
                         "exhaust the whole run's --cu-budget and starve bootstrap for every other pool.")
    p.add_argument("--local-state-eager-bootstrap-rps", type=float, default=15.0,
                    help="R17-LOCALQUOTE-BOOTSTRAP: hard cap on eth_call requests/sec during the "
                         "eager bootstrap pass, kept well under Chainstack free-plan's 25 RPS ceiling "
                         "to leave headroom for the live per-signal quote/verify path.")
    p.add_argument("--quote-worker-concurrency", type=int, default=2,
                    help="R17-FLOWCONTROL: number of worker threads pulling quote work off the bounded "
                         "signal queue (see --queue-maxsize) and calling the (blocking) eth_call quote "
                         "path off the asyncio event loop. Default 2 -- see R17_FLOWCONTROL_CN.md for "
                         "why this alone (moving eth_call off the loop) fixes the 403 avalanche "
                         "R17_SHADOW_403_RCA_CN.md/R17_ORDERS_FORENSICS_CN.md found.")
    p.add_argument("--queue-maxsize", type=int, default=500,
                    help="R17-FLOWCONTROL: bounded signal-queue depth between signal-intake (event-loop "
                         "thread) and the quote worker pool. A NEW (pool_cheap, pool_expensive) key past "
                         "this depth is dropped (counted as queue_dropped_full), never blocks intake.")
    p.add_argument("--rpc-rate-limit-rps", type=float, default=DEFAULT_RATE_LIMIT_RPS,
                    help="R17-FLOWCONTROL: hard cap on eth_call/eth_getLogs/etc. requests/sec across the "
                         "WHOLE process (every thread shares one token bucket in provider.py's "
                         "JsonRpcHttpClient) -- kept under Chainstack free-plan's ~25 RPS ceiling.")
    p.add_argument("--max-signal-lag-blocks", type=int, default=30,
                    help="R17-FLOWCONTROL: drop a signal BEFORE any eth_call if the current known chain "
                         "head is more than this many blocks past signal.block_number -- prevents "
                         "quoting against a block old enough to hit Chainstack free-plan's ~100-150 "
                         "block eth_call window (403) or to be economically stale either way.")
    p.add_argument("--hook-allowlist", type=Path, default=None,
                    help="R17-FLOWCONTROL: file of vetted V4 hook addresses (one per line, lowercase), "
                         "exempting them from the UNVERIFIED_HOOK risky-pool class. Default: empty -- "
                         "every non-zero V4 hook is UNVERIFIED_HOOK until a human explicitly vets it.")
    p.add_argument("--max-pool-fee-bps", type=float, default=100.0,
                    help="R17-FLOWCONTROL: a pool whose own fee (v3/v4) exceeds this is classified "
                         "HIGH_FEE and routed to suspect_orders.jsonl instead of shadow_orders.jsonl.")
    p.add_argument("--low-activity-min-swaps", type=int, default=50,
                    help="R17-FLOWCONTROL: a pool whose registry swap_events_count is below this is "
                         "classified LOW_ACTIVITY. Pass -1 to disable this check (some registry "
                         "snapshots lack the field entirely, in which case it is already a no-op).")
    p.add_argument("--persistent-gap-min-blocks", type=int, default=20,
                    help="R17-FLOWCONTROL: a (pool_cheap, pool_expensive) pair whose gap_bps stays "
                         "within --persistent-gap-tolerance-bps of its own recent value for more than "
                         "this many CONSECUTIVE distinct blocks is flagged PERSISTENT_GAP (see "
                         "R17_ORDERS_FORENSICS_CN.md's artefact-pool finding) and routed to suspect "
                         "output from then on.")
    p.add_argument("--persistent-gap-tolerance-bps", type=float, default=5.0,
                    help="R17-FLOWCONTROL: tolerance band (bps) for the persistent-gap streak check above.")
    p.add_argument("--disable-risk-filtering", action="store_true", default=False,
                    help="R17-FLOWCONTROL: turn OFF risky-pool + persistent-gap suspect routing entirely "
                         "(staleness drop and queue coalescing/bounding stay on either way) -- restores "
                         "byte-for-byte pre-R17 shadow_orders.jsonl population. Off by default: this LIVE "
                         "runner opts IN to risk filtering (unlike tools/shadow/replay.py, which never "
                         "sets PipelineConfig.enable_risk_filtering at all).")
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
    p.add_argument("--governor-audit-log", type=Path, default=None,
                    help="Path to governor audit log JSONL file (enables Governor if specified).")
    p.add_argument("--governor-kill-switch-file", type=Path, default=None,
                    help="Path to kill switch file (required if governor enabled).")
    p.add_argument("--governor-max-borrow-wei-per-trade", type=int, default=None,
                    help="Max borrow in wei per trade (required if governor enabled).")
    p.add_argument("--governor-max-gas-wei-per-trade", type=int, default=None,
                    help="Max gas in wei per trade (required if governor enabled).")
    p.add_argument("--governor-max-gas-wei-per-day", type=int, default=None,
                    help="Max gas in wei per day (required if governor enabled).")
    p.add_argument("--governor-max-loss-usd-per-day", type=float, default=None,
                    help="Max loss in USD per day (required if governor enabled).")
    p.add_argument("--governor-max-consecutive-failures", type=int, default=None,
                    help="Max consecutive failures before stopping (required if governor enabled).")
    p.add_argument("--governor-total-stop-loss-usd", type=float, default=None,
                    help="Total stop loss in USD (required if governor enabled).")
    p.add_argument("--governor-stop-loss-baseline-usd", type=float, default=None,
                    help="Stop loss baseline in USD (required if governor enabled).")
    p.add_argument("--governor-live-trading-config-flag", action="store_true", default=False,
                    help="Config-side half of LIVE_TRADING gate (default False).")
    args = p.parse_args()

    if args.bytecode_dir is not None:
        os.environ["RH_BYTECODE_DIR"] = str(args.bytecode_dir)

    if args.governor_audit_log is not None:
        required_gov_args = [
            ("--governor-kill-switch-file", args.governor_kill_switch_file),
            ("--governor-max-borrow-wei-per-trade", args.governor_max_borrow_wei_per_trade),
            ("--governor-max-gas-wei-per-trade", args.governor_max_gas_wei_per_trade),
            ("--governor-max-gas-wei-per-day", args.governor_max_gas_wei_per_day),
            ("--governor-max-loss-usd-per-day", args.governor_max_loss_usd_per_day),
            ("--governor-max-consecutive-failures", args.governor_max_consecutive_failures),
            ("--governor-total-stop-loss-usd", args.governor_total_stop_loss_usd),
            ("--governor-stop-loss-baseline-usd", args.governor_stop_loss_baseline_usd),
        ]
        missing = [flag for flag, val in required_gov_args if val is None]
        if missing:
            p.error(f"--governor-audit-log was provided, but the following required governor options are missing: {', '.join(missing)}")

        from tools.live.governor import Governor, GovernorConfig, read_live_trading_env_flag
        live_env = read_live_trading_env_flag()
        governor_config = GovernorConfig(
            live_trading_env_flag=live_env,
            live_trading_config_flag=args.governor_live_trading_config_flag,
            max_borrow_wei_per_trade=args.governor_max_borrow_wei_per_trade,
            max_gas_wei_per_trade=args.governor_max_gas_wei_per_trade,
            max_gas_wei_per_day=args.governor_max_gas_wei_per_day,
            max_loss_usd_per_day=args.governor_max_loss_usd_per_day,
            max_consecutive_failures=args.governor_max_consecutive_failures,
            total_stop_loss_usd=args.governor_total_stop_loss_usd,
            stop_loss_baseline_usd=args.governor_stop_loss_baseline_usd,
            kill_switch_file=args.governor_kill_switch_file,
            audit_log_path=args.governor_audit_log,
        )
        governor = Governor(governor_config)
        print(f"[*] Governor enabled: LIVE_TRADING env={live_env} config={args.governor_live_trading_config_flag} "
              f"-> effective={live_env and args.governor_live_trading_config_flag} (both must be True to ever allow a real trade)")
    else:
        governor = None
        print("[*] Governor disabled (no --governor-audit-log given); no risk-layer statistics will be produced this run.")

    watchlist, watchlist_report = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
    print(f"[*] watchlist: {watchlist_report}")
    addrs, needs_v4 = watchlist_addresses_for_subscription(watchlist)
    from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS

    provider_config = load_provider_config(args.secrets_file)
    http_client = JsonRpcHttpClient(provider_config, rate_limit_rps=args.rpc_rate_limit_rps)

    base_fee_wei = int(args.base_fee_gwei * 1e9) if args.base_fee_gwei is not None else None

    v2_fee_table = load_v2_fee_table() if args.quote_mode != "rpc" else None
    tax_probe_cache = tax_cache_mod.load_cache() if args.quote_mode != "rpc" else None

    config = PipelineConfig(
        min_pool_usd_volume=args.min_pool_usd_volume, min_net_profit_usd=args.min_net_profit_usd,
        submit_latency_ms=args.submit_latency_ms, eth_price_usd=args.eth_price_usd, base_fee_wei=base_fee_wei,
        cu_budget=args.cu_budget, run_mode="live", run_id=args.run_id,
        closing_horizon_blocks=args.closing_horizon_blocks,
        fetch_closing_tx_sender=not args.no_fetch_closing_tx_sender,
        quote_mode=args.quote_mode,
        quote_block_ref_mode=args.quote_block_ref_mode,
        local_state_refresh_interval_seconds=args.local_state_refresh_interval_seconds,
        local_state_half_width_words=args.local_state_half_width_words,
        local_state_max_initialized_ticks_per_window=args.local_state_max_ticks_per_window,
        v2_fee_table=v2_fee_table, tax_probe_cache=tax_probe_cache,
        max_signal_lag_blocks=args.max_signal_lag_blocks,
        queue_maxsize=args.queue_maxsize,
        quote_worker_concurrency=args.quote_worker_concurrency,
        hook_allowlist=load_hook_allowlist(args.hook_allowlist),
        max_pool_fee_bps=args.max_pool_fee_bps,
        low_activity_min_swaps=(None if args.low_activity_min_swaps < 0 else args.low_activity_min_swaps),
        persistent_gap_min_consecutive_blocks=args.persistent_gap_min_blocks,
        persistent_gap_tolerance_bps=args.persistent_gap_tolerance_bps,
        enable_risk_filtering=not args.disable_risk_filtering,
    )
    writer = AtomicRotatingJsonlWriter(args.out)
    closing_out_path = args.out.with_name(args.out.stem + ".live_reconcile.jsonl")
    suspect_out_path = args.out.with_name(args.out.stem + ".suspect_orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=http_client, writer=writer, config=config,
                               closing_out_path=closing_out_path, governor=governor,
                               suspect_out_path=suspect_out_path)
    print(f"[*] R16-SHADOW-OHIO in-process reconciliation output: {closing_out_path}")
    print(f"[*] R17-FLOWCONTROL suspect-order output: {suspect_out_path} "
          f"(risk_filtering={'ON' if config.enable_risk_filtering else 'OFF'}, "
          f"hook_allowlist_size={len(config.hook_allowlist)}, max_pool_fee_bps={config.max_pool_fee_bps}, "
          f"low_activity_min_swaps={config.low_activity_min_swaps})")

    if args.quote_mode != "rpc" and args.local_state_eager_bootstrap_top_n > 0:
        eager_start = time.time()
        eager_counters = pipeline.eager_bootstrap_local_state(
            top_n=args.local_state_eager_bootstrap_top_n,
            rps_limit=args.local_state_eager_bootstrap_rps,
        )
        print(f"[*] R17-LOCALQUOTE-BOOTSTRAP eager bootstrap: {eager_counters} "
              f"in {time.time() - eager_start:.1f}s, cu_used_so_far={pipeline.stats.cu_used}, "
              f"http_requests_so_far={http_client.request_count}")

    def on_log(log, received_ns):
        if writer.base_path.exists() and writer.base_path.stat().st_size > args.disk_budget_mb * 1024 * 1024:
            return
        pipeline.handle_log(log, received_ns)

    def on_new_head(block_number, received_ns):
        pipeline.on_new_head(block_number, received_ns)

    # R17-FLOWCONTROL: start the quote worker pool BEFORE consuming any WS
    # log -- once this runs, handle_log's per-signal quoting happens off
    # the asyncio event loop (see pipeline.py's SignalPipeline docstring /
    # start_workers()/_dispatch_signal). Never started for replay.py, which
    # relies on the exact synchronous fallback path instead.
    pipeline.start_workers()
    print(f"[*] R17-FLOWCONTROL quote worker pool started: concurrency={args.quote_worker_concurrency} "
          f"queue_maxsize={args.queue_maxsize} rpc_rate_limit_rps={args.rpc_rate_limit_rps} "
          f"max_signal_lag_blocks={args.max_signal_lag_blocks}")

    if provider_config.ws_url is None:
        raise RuntimeError("Live mode requires a WS URL (RH_SHADOW_RPC_WS_URL); HTTP-only is not supported here.")

    # R17-SHADOW-FEEDCLOCK: which source(s) feed pipeline.on_new_head (and
    # therefore BlockLocalTimeTable) is controlled by --block-clock, NOT
    # hardcoded -- see runner.py module docstring and each flag's own help.
    wire_newheads_on_chainstack = args.block_clock == "newheads" or (
        args.block_clock == "feed" and args.block_clock_fallback_newheads
    )
    seq_client = SeqFeedClient(on_block=on_new_head) if args.block_clock == "feed" else None

    topics = SUBSCRIBE_TOPICS + LOCALQUOTE_EXTRA_TOPICS if args.quote_mode != "rpc" else SUBSCRIBE_TOPICS
    feed = WsFeedRunner(
        ws_url=provider_config.ws_url, http_client=http_client, watch_addresses=addrs,
        v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS if needs_v4 else None,
        topics=topics, on_log=on_log, on_new_head=on_new_head if wire_newheads_on_chainstack else None,
    )
    print(f"[*] block_clock={args.block_clock} block_clock_fallback_newheads={args.block_clock_fallback_newheads} "
          f"(chainstack_newheads_subscribed={wire_newheads_on_chainstack}, "
          f"seq_feed_active={seq_client is not None})")

    async def _run_clocks() -> None:
        tasks = [feed.run_forever(max_runtime_seconds=args.max_runtime_seconds)]
        if seq_client is not None:
            tasks.append(seq_client.run_forever(max_runtime_seconds=args.max_runtime_seconds))
        await asyncio.gather(*tasks)

    start = time.time()
    try:
        asyncio.run(_run_clocks())
    finally:
        # R17-FLOWCONTROL: drain + stop the quote worker pool BEFORE
        # finalizing remaining closing watches -- otherwise a worker thread
        # could still be mid-registration of a new watch (or writing an
        # order whose watch hasn't been registered yet) while
        # finalize_all_remaining is walking self.closing_watches.
        pipeline.stop_workers(timeout=30.0)
        pipeline.finalize_all_remaining(reason="runner stopped (--max-runtime-seconds reached or interrupted) "
                                                "before this order's closing-horizon check")
        writer.close()
        pipeline.close()
        elapsed = time.time() - start
        print(f"[*] runner stopped after {elapsed:.1f}s; stats={pipeline.stats}")
        print(f"[*] http_client.request_count={http_client.request_count}")
        print(f"[*] R17-FLOWCONTROL requests_by_method={json.dumps(http_client.request_count_by_method, sort_keys=True)} "
              f"status_counts={json.dumps(http_client.status_counts, sort_keys=True)} "
              f"retries_429={http_client.retries_429} "
              f"rate_limit_waited_s_total={http_client.rate_limit_waited_s_total:.2f}")
        peak_rps = (http_client.request_count / elapsed) if elapsed > 0 else 0.0
        print(f"[*] R17-FLOWCONTROL queue_max_depth={pipeline.stats.queue_max_depth} "
              f"signals_dropped_stale={pipeline.stats.signals_dropped_stale} "
              f"signals_coalesced={pipeline.stats.signals_coalesced} "
              f"queue_dropped_full={pipeline.stats.queue_dropped_full} "
              f"worker_latency_p50_ms={pipeline.stats.worker_latency_p50_ms} "
              f"worker_latency_p90_ms={pipeline.stats.worker_latency_p90_ms} "
              f"worker_latency_samples={pipeline.stats.worker_latency_samples} "
              f"mean_rps_over_run={peak_rps:.2f}")
        print(f"[*] R17-FLOWCONTROL risky_pool_counts={json.dumps(pipeline.stats.risky_pool_counts, sort_keys=True)} "
              f"persistent_gap_pairs_flagged={pipeline.stats.persistent_gap_pairs_flagged} "
              f"shadow_orders_written={pipeline.stats.shadow_orders_written} "
              f"shadow_orders_suspect_written={pipeline.stats.shadow_orders_suspect_written}")
        print(f"[*] block_time_table entries={len(pipeline.block_time_table)} "
              f"open_closing_watches_at_exit={len(pipeline.closing_watches)}")
        # R17-SHADOW-FEEDCLOCK: measurable-RU-usage requirement -- per-
        # subscription WS push counts for the Chainstack connection (1 RU
        # each on the free plan), plus the free sequencer feed's own stats
        # when it was the active clock, so a run's Chainstack RU spend and
        # which block clock produced block_time_table's entries are both
        # visible from this summary instead of only inferable.
        print(f"[*] block_clock={args.block_clock} chainstack_ws_message_counts={json.dumps(feed.message_counts)}")
        if seq_client is not None:
            print(f"[*] seq_feed stats={json.dumps(seq_client.stats.as_dict())}")
        # R16-OHIO-DIAG (coordinator follow-up, 2026-09-26): the Ohio 2h
        # window's quotes_failed=60,273/65,808 (91.6%) had no reason
        # breakdown at all -- print it explicitly every run from here on.
        print(f"[*] signals_skipped_unpriced={pipeline.stats.signals_skipped_unpriced} "
              f"(never reached eth_call -- not counted in quotes_failed)")
        print(f"[*] quote_fail_reasons={json.dumps(pipeline.stats.quote_fail_reasons, sort_keys=True)}")
        if pipeline.local_state_store is not None:
            windows = pipeline.local_state_store.windows
            n_init = sum(1 for w in windows.values() if w.initialized)
            print(f"[*] R17-LOCALQUOTE-BOOTSTRAP local_state_store: windows_tracked={len(windows)} "
                  f"initialized={n_init} bootstrap_calls={pipeline.local_state_store.bootstrap_calls} "
                  f"mint_burn_applied={pipeline.local_state_store.mint_burn_applied} "
                  f"phantom_ticks_excluded={pipeline.local_state_store.phantom_ticks_excluded} "
                  f"too_many_ticks_excluded={pipeline.local_state_store.too_many_ticks_excluded}")
            print(f"[*] quotes_local_ok={pipeline.stats.quotes_local_ok} "
                  f"quotes_local_fallback_to_rpc={pipeline.stats.quotes_local_fallback_to_rpc} "
                  f"local_fallback_reasons={json.dumps(pipeline.stats.local_fallback_reasons, sort_keys=True)}")
            if args.quote_mode == "local+verify":
                print(f"[*] quotes_local_verify_attempted={pipeline.stats.quotes_local_verify_attempted} "
                      f"match={pipeline.stats.quotes_local_verify_match} "
                      f"mismatch={pipeline.stats.quotes_local_verify_mismatch}")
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


if __name__ == "__main__":
    main()
