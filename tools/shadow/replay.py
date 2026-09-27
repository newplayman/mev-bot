#!/usr/bin/env python3
"""
tools/shadow/replay.py -- R16-SHADOW0 requirement 5: replay mode.

Sources logs from data/raw_capture/<run>/segment_*.jsonl (each line one
captured JSON-RPC request/response; only "eth_getLogs" responses with
parse_status=="SUCCESS" are read, in their captured order) and feeds them,
one log at a time, into tools.shadow.pipeline.SignalPipeline -- the EXACT
SAME pipeline object tools/shadow/runner.py (live mode) drives from a WS
feed. Because both modes call the identical SignalPipeline.handle_log(), a
replay run and a live run are directly comparable by construction, not by
two hand-synced implementations.

Quoting during replay is real, not offline: requirement 5 directs replay-mode
quoting at Alchemy key1 via tools.alchemy_audit_client.AlchemyAuditClient
(loads ATS_ALCHEMY_KEY1 from ~/.config/ats/secrets.env or the environment,
never logs it) under a hard LOCAL CU budget (default 20,000, --cu-budget),
enforced by SignalPipeline's own cu_used counter -- independent of
AlchemyAuditClient's shared monthly-CU bookkeeping.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient  # noqa: E402
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR, normalize_token_addr  # noqa: E402
from tools.shadow.amm_state import PoolStateStore  # noqa: E402
from tools.shadow.pipeline import PipelineConfig, QUOTE_MODES, SignalPipeline, load_default_gas_estimate  # noqa: E402
from tools.shadow.pool_watchlist import build_watchlist  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402


def iter_get_logs_responses(raw_dir: Path) -> Iterator[Tuple[Optional[str], int, list]]:
    """Yields (received_utc, received_monotonic_ns, logs_list) in captured file order."""
    manifest_path = raw_dir / "MANIFEST.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        segment_files = [raw_dir / seg["file_name"] for seg in manifest if seg.get("sealed")]
    else:
        segment_files = sorted(raw_dir.glob("segment_*.jsonl"))

    for seg_path in segment_files:
        if not seg_path.exists():
            continue
        with open(seg_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("payload_type") != "eth_getLogs" or rec.get("parse_status") != "SUCCESS":
                    continue
                result = (rec.get("payload_json") or {}).get("result")
                if not result:
                    continue
                yield rec.get("received_utc"), rec.get("received_monotonic_ns", 0), result


def discover_eth_price_usd_from_capture(
    raw_dirs: Any, watchlist: Dict[str, Dict[str, Any]]
) -> Optional[float]:
    """
    Derives an eth_price_usd for the replay window ENTIRELY from the
    captured data being replayed (zero extra RPC/CU cost): finds the
    watchlist's most-liquid WETH/USDG pool, replays only that one pool's own
    logs through a throwaway PoolStateStore, and returns its last observed
    price (USDG is a stablecoin, so this price IS the ETH/USD rate implied
    by the capture window). Returns None if no WETH/USDG pool is on the
    watchlist or it never logs a price in the given window -- callers must
    not substitute a guessed constant when this returns None.

    tools.radar_full_scanner.parse_pool_price_from_log returns a RAW
    token1-per-token0 ratio (no decimals adjustment -- correct for the
    radar's own use, comparing two pools of the SAME pair, where the
    decimals cancel out identically on both sides). Converting that into an
    absolute USD price requires decimal-adjusting by each token's own
    decimals: WETH=18, USDG=6, matching the *10**18 / *10**6 conventions
    tools.radar_full_scanner.py itself uses for these two addresses
    (AMOUNT_GRID_USDG's WETH branch: `int((s / eth_price) * 10**18)`; its
    USDG branch: `s * 10**6`).
    """
    WETH_DECIMALS, USDG_DECIMALS = 18, 6
    dirs = [raw_dirs] if isinstance(raw_dirs, Path) else list(raw_dirs)
    candidates = []
    for key, meta in watchlist.items():
        t0, t1 = normalize_token_addr(meta["token0"]), normalize_token_addr(meta["token1"])
        if {t0, t1} == {WETH_ADDR, USDG_ADDR}:
            candidates.append(key)
    if not candidates:
        return None
    pool_key = max(candidates, key=lambda k: watchlist[k]["usd_volume"])

    # The throwaway store's watchlist contains ONLY pool_key, so
    # update_from_log's own unknown-pool filtering already restricts this
    # pass to that pool's logs -- no separate pre-filter needed here.
    store = PoolStateStore({pool_key: watchlist[pool_key]})
    for raw_dir in dirs:
        for _received_utc, received_ns, logs in iter_get_logs_responses(raw_dir):
            for log in logs:
                store.update_from_log(log, received_monotonic_ns=received_ns)
    state = store.states.get(pool_key)
    if state is None or state.price is None or state.price <= 0:
        return None
    token0, token1 = state.pair  # normalize_token_addr'd (token0, token1) of the pool, price == token1-per-token0 raw
    if token0 == WETH_ADDR and token1 == USDG_ADDR:
        return state.price * (10 ** (WETH_DECIMALS - USDG_DECIMALS))
    if token0 == USDG_ADDR and token1 == WETH_ADDR:
        human_weth_per_usdg = state.price * (10 ** (USDG_DECIMALS - WETH_DECIMALS))
        return (1.0 / human_weth_per_usdg) if human_weth_per_usdg > 0 else None
    return None


def fetch_current_base_fee_wei(client: AlchemyAuditClient) -> Optional[int]:
    """
    One real eth_getBlockByNumber("latest") call (20 CU, see CU_WEIGHTS) to
    get a CURRENT base fee as the gas-cost proxy for this replay run. This is
    the base fee AT REPLAY TIME, not the historical base fee of the blocks
    being replayed (raw_capture's eth_getLogs responses do not carry block
    headers) -- every shadow order this replay writes records run_mode=
    "replay" precisely so this approximation is never confused with a live
    run's own live base fee.
    """
    res = client.call_raw("eth_getBlockByNumber", ["latest", False])
    if not res.get("ok"):
        return None
    block = res.get("result") or {}
    base_fee_hex = block.get("baseFeePerGas")
    if not base_fee_hex:
        return None
    try:
        return int(base_fee_hex, 16)
    except (TypeError, ValueError):
        return None


def run_replay(
    raw_dirs: Any,
    registry_file: Path,
    liquidity_state_file: Path,
    out_path: Path,
    config: PipelineConfig,
    disk_budget_mb: float = 512.0,
    signals_out_path: Optional[Path] = None,
    governor: Optional[Any] = None,
    closing_out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    raw_dirs: one Path, or a list of Paths processed IN ORDER (e.g. several
    consecutive data/raw_capture/overnight-wNNNN/ windows concatenated to
    reach a >= 1 hour replay span -- each window is a fixed-size capture
    rotation, not an independent run, per data/raw_capture/overnight-w0001..
    /'s contiguous received_utc timestamps).
    """
    dirs = [raw_dirs] if isinstance(raw_dirs, Path) else list(raw_dirs)
    watchlist, watchlist_report = build_watchlist(registry_file, liquidity_state_file, config.min_pool_usd_volume)
    client = AlchemyAuditClient()
    writer = AtomicRotatingJsonlWriter(out_path)

    signals_fh = None
    on_signal = None
    if signals_out_path is not None:
        signals_out_path.parent.mkdir(parents=True, exist_ok=True)
        signals_fh = open(signals_out_path, "w", encoding="utf-8")

        def on_signal(signal):  # noqa: F811 -- intentional shadow, see below
            rec = {
                "pool_cheap": signal.pool_cheap, "pool_expensive": signal.pool_expensive,
                "block_number": signal.block_number, "gap_bps": signal.gap_bps,
                "hurdle_bps": signal.hurdle_bps, "excess_bps": signal.excess_bps,
            }
            signals_fh.write(json.dumps(rec) + "\n")

    # R18-C5: without this, replay mode never produced a closing-verdict
    # record at all (no in-process reconciliation output), leaving a
    # replay-produced run dir with none of the WIN/LOSE/TIE evidence
    # tools/shadow/sensitivity.py needs -- runner.py (live) has always
    # wired this; replay gets the exact same treatment now.
    pipeline = SignalPipeline(
        watchlist=watchlist, client=client, writer=writer, config=config,
        on_signal=on_signal, governor=governor, closing_out_path=closing_out_path,
    )

    responses_read = 0
    first_received_utc = last_received_utc = None
    segments_processed = 0
    try:
        for raw_dir in dirs:
            segments_processed += len(list(raw_dir.glob("segment_*.jsonl")))
            for received_utc, received_ns, logs in iter_get_logs_responses(raw_dir):
                responses_read += 1
                if first_received_utc is None:
                    first_received_utc = received_utc
                last_received_utc = received_utc
                if writer.base_path.exists() and writer.base_path.stat().st_size > disk_budget_mb * 1024 * 1024:
                    break
                for log in logs:
                    pipeline.handle_log(log, received_ns)
    finally:
        # R18-C2: drain any in-flight async quote jobs (a no-op when
        # config.async_quoting is False, replay's own default) BEFORE
        # closing the writer, so a late-completing order is not lost.
        pipeline.shutdown_quote_workers()
        # R18-C5: mirror runner.py's live shutdown sequence -- any closing
        # watch still open when this replay's captured window ends is real
        # information (see finalize_all_remaining's own docstring), not
        # something to silently drop.
        pipeline.finalize_all_remaining(reason="replay window ended (raw_dirs exhausted) before this order's "
                                                "closing-horizon check")
        # R18-C5: see runner.py's identical write -- lets daily_report.py
        # read a replay run's full stats without re-running the replay.
        run_summary_path = out_path.parent / "run_summary.json"
        run_summary_path.write_text(
            json.dumps(pipeline.stats_summary(), indent=2, sort_keys=True, default=str), encoding="utf-8"
        )
        writer.close()
        if signals_fh is not None:
            signals_fh.close()
        pipeline.close()

    return {
        "watchlist_report": watchlist_report,
        "raw_dirs": [str(d) for d in dirs],
        "get_logs_responses_read": responses_read,
        "first_received_utc": first_received_utc,
        "last_received_utc": last_received_utc,
        "segments_processed": segments_processed,
        **pipeline.stats.__dict__,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="R16-SHADOW0 replay driver")
    p.add_argument("--raw-dir", type=Path, required=True, action="append",
                    help="May be given multiple times; processed in the given order.")
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cu-budget", type=int, default=20_000)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--min-net-profit-usd", type=float, default=0.0)
    p.add_argument("--submit-latency-ms", type=float, default=250.0)
    p.add_argument("--eth-price-usd", type=float, default=None)
    p.add_argument("--base-fee-gwei", type=float, default=None)
    p.add_argument("--disk-budget-mb", type=float, default=512.0)
    p.add_argument("--run-id", type=str, default="replay")
    p.add_argument("--signals-out", type=Path, default=None,
                    help="Optional: write every detected pre-quote MispriceSignal here (JSONL), "
                         "for comparison against the resident radar's own candidate ranking.")
    p.add_argument("--quote-mode", choices=QUOTE_MODES, default="rpc",
                    help="R16-LOCALQUOTE, see tools/shadow/runner.py's --quote-mode help. In replay "
                         "mode, incremental Mint/Burn/ModifyLiquidity updates only apply if the "
                         "replayed capture happened to include those topics (older captures, taken "
                         "before this task, did not subscribe to them) -- local quoting in replay "
                         "therefore leans more on the lazy-bootstrap eth_call path than a live run "
                         "would; this is a real, documented limitation of replaying old captures, not "
                         "a local-math correctness gap.")
    p.add_argument("--async-quoting", action="store_true", default=False,
                    help="R18-C2 (H2): quote via a bounded queue + thread pool instead of inline. "
                         "OFF by default in replay (single-pass, deterministic by design) -- opt in "
                         "for the C2 validation scenario (a slow quote must not skew block-time "
                         "recording) or to compare replay's own RU-savings behavior against live.")
    p.add_argument("--quote-queue-maxsize", type=int, default=256)
    p.add_argument("--quote-worker-threads", type=int, default=4)
    p.add_argument("--max-quote-lag-blocks", type=int, default=3,
                    help="R18-C2: see tools/shadow/runner.py's flag of the same name. In replay this "
                         "compares against the log-processing clock unless a real block-clock source "
                         "was wired (replay has none by default).")
    p.add_argument("--signals-jsonl", type=Path, default=None,
                    help="R18-C2: where dropped-stale signals are recorded (JSONL); distinct from "
                         "--signals-out above (which records EVERY detected signal, not just dropped "
                         "ones).")
    p.add_argument("--ru-budget-per-hour", type=int, default=80000,
                    help="R18-C3: see tools/shadow/runner.py's flag of the same name. Pass 0 or "
                         "negative to disable budget enforcement.")
    p.add_argument("--ru-meter-out", type=Path, default=None,
                    help="R18-C3: where ru_meter.jsonl is written; omit to disable (replay's default "
                         "-- a bounded single-pass run has little use for a periodic RU ticker, but "
                         "the flag exists for parity/testing against live).")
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

    eth_price_usd = args.eth_price_usd
    eth_price_source = "cli"
    if eth_price_usd is None:
        watchlist_probe, _ = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
        eth_price_usd = discover_eth_price_usd_from_capture(args.raw_dir, watchlist_probe)
        eth_price_source = "discovered_from_capture_weth_usdg_pool" if eth_price_usd is not None else "unavailable"

    if args.base_fee_gwei is not None:
        base_fee_wei = int(args.base_fee_gwei * 1e9)
        base_fee_source = "cli"
    else:
        base_fee_wei = fetch_current_base_fee_wei(AlchemyAuditClient())
        base_fee_source = "fetched_current_at_replay_time" if base_fee_wei is not None else "unavailable"

    print(f"[*] eth_price_usd={eth_price_usd} (source={eth_price_source}); "
          f"base_fee_wei={base_fee_wei} (source={base_fee_source})")

    # R18-C4 (M1): loaded UNCONDITIONALLY now -- pipeline.fee_bps_for()/
    # quote.lookup_cached_tax_status() consult them in "rpc" mode too (both
    # are zero-RPC local file reads).
    v2_fee_table = load_v2_fee_table()
    tax_probe_cache = tax_cache_mod.load_cache()
    median_gas_used, gas_source = load_default_gas_estimate()
    print(f"[*] gas_source={gas_source}")

    config = PipelineConfig(
        min_pool_usd_volume=args.min_pool_usd_volume, min_net_profit_usd=args.min_net_profit_usd,
        submit_latency_ms=args.submit_latency_ms, eth_price_usd=eth_price_usd, base_fee_wei=base_fee_wei,
        cu_budget=args.cu_budget, run_mode="replay", run_id=args.run_id,
        quote_mode=args.quote_mode, v2_fee_table=v2_fee_table, tax_probe_cache=tax_probe_cache,
        async_quoting=args.async_quoting, quote_queue_maxsize=args.quote_queue_maxsize,
        quote_worker_threads=args.quote_worker_threads, max_quote_lag_blocks=args.max_quote_lag_blocks,
        signals_jsonl_path=args.signals_jsonl,
        ru_meter_out_path=args.ru_meter_out,
        ru_budget_per_hour=args.ru_budget_per_hour if args.ru_budget_per_hour > 0 else None,
        median_gas_used=median_gas_used, gas_source=gas_source,
        # R18-C4: replay's eth_price_usd/base_fee_wei are already resolved
        # ONCE above (discovered from the capture / fetched at replay start)
        # for byte-exact historical-fork determinism -- the periodic 60s
        # live-refresh (Chainstack-budget-motivated) is OFF by default here,
        # preserving replay's pre-existing "fixed for the whole replay"
        # semantics exactly.
        market_refs_refresh_interval_seconds=0.0,
        block_arrivals_jsonl_path=args.out.parent / "block_arrivals.jsonl",
    )
    closing_out_path = args.out.with_name(args.out.stem + ".live_reconcile.jsonl")
    result = run_replay(
        raw_dirs=args.raw_dir, registry_file=args.registry_file, liquidity_state_file=args.liquidity_state_file,
        out_path=args.out, config=config, disk_budget_mb=args.disk_budget_mb,
        signals_out_path=args.signals_out, governor=governor, closing_out_path=closing_out_path,
    )
    result["closing_out_path"] = str(closing_out_path)
    result["eth_price_usd"] = eth_price_usd
    result["eth_price_source"] = eth_price_source
    result["base_fee_wei"] = base_fee_wei
    result["base_fee_source"] = base_fee_source
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
