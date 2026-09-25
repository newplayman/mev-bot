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
  - tools/shadow/pipeline.py     (state update -> judge -> quote -> size -> ShadowOrder)
  - tools/shadow/shadow_order.py (atomic, rotating JSONL output)

Run limits are mandatory, not optional: --max-runtime, a request/CU budget,
and a disk budget, all enforced by this module (not merely documented).
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow import safety  # noqa: E402
from tools.shadow.amm_state import V2_SWAP_TOPIC, V2_SYNC_TOPIC, V3_SWAP_TOPICS, V4_SWAP_TOPIC  # noqa: E402
from tools.shadow.pipeline import PipelineConfig, SignalPipeline  # noqa: E402
from tools.shadow.pool_watchlist import build_watchlist, watchlist_addresses_for_subscription  # noqa: E402
from tools.shadow.provider import JsonRpcHttpClient, load_provider_config  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter  # noqa: E402
from tools.shadow.ws_feed import WsFeedRunner  # noqa: E402

SUBSCRIBE_TOPICS = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS, V4_SWAP_TOPIC]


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
    p.add_argument("--submit-latency-ms", type=float, default=250.0)
    p.add_argument("--eth-price-usd", type=float, default=None)
    p.add_argument("--base-fee-gwei", type=float, default=None)
    p.add_argument("--run-id", type=str, default="live")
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

    watchlist, watchlist_report = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
    print(f"[*] watchlist: {watchlist_report}")
    addrs, needs_v4 = watchlist_addresses_for_subscription(watchlist)
    from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS

    provider_config = load_provider_config(args.secrets_file)
    http_client = JsonRpcHttpClient(provider_config)

    base_fee_wei = int(args.base_fee_gwei * 1e9) if args.base_fee_gwei is not None else None
    config = PipelineConfig(
        min_pool_usd_volume=args.min_pool_usd_volume, min_net_profit_usd=args.min_net_profit_usd,
        submit_latency_ms=args.submit_latency_ms, eth_price_usd=args.eth_price_usd, base_fee_wei=base_fee_wei,
        cu_budget=args.cu_budget, run_mode="live", run_id=args.run_id,
    )
    writer = AtomicRotatingJsonlWriter(args.out)
    pipeline = SignalPipeline(watchlist=watchlist, client=http_client, writer=writer, config=config, governor=governor)

    def on_log(log, received_ns):
        if writer.base_path.exists() and writer.base_path.stat().st_size > args.disk_budget_mb * 1024 * 1024:
            return
        pipeline.handle_log(log, received_ns)

    if provider_config.ws_url is None:
        raise RuntimeError("Live mode requires a WS URL (RH_SHADOW_RPC_WS_URL); HTTP-only is not supported here.")

    feed = WsFeedRunner(
        ws_url=provider_config.ws_url, http_client=http_client, watch_addresses=addrs,
        v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS if needs_v4 else None,
        topics=SUBSCRIBE_TOPICS, on_log=on_log,
    )

    start = time.time()
    try:
        asyncio.run(feed.run_forever(max_runtime_seconds=args.max_runtime_seconds))
    finally:
        writer.close()
        elapsed = time.time() - start
        print(f"[*] runner stopped after {elapsed:.1f}s; stats={pipeline.stats}")
        if governor is not None:
            print(f"[*] Governor stats: allowed={pipeline.stats.governor_allowed}, "
                  f"rejected={pipeline.stats.governor_rejected}, "
                  f"would_allow_if_live={pipeline.stats.governor_would_allow_if_live}, "
                  f"stopped={pipeline.stats.governor_stopped}")


if __name__ == "__main__":
    main()
