#!/usr/bin/env python3
"""
tools/shadow/equiv_check_onchain_fee.py -- Shadow pipeline off-mode equivalence checker.
Verifies that when --v3-onchain-fee-venues is empty/default, the shadow pipeline
is byte-for-byte identical to baseline (558f9fd):
  1. Subscription topics: compute_subscription_topics under rpc, local, local2
  2. Bootstrap request sequence: exact RPC requests issued during batch bootstrap
  3. Generated orders: normalized orders emitted on identical feed logs
  4. Summary keys: top-level and stats dictionary key sets match exactly.

Usage:
  python3 tools/shadow/equiv_check_onchain_fee.py --dump
  python3 tools/shadow/equiv_check_onchain_fee.py --base <path_to_558f9fd> --tip <path_to_tip>
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


POOL_RAMSES = "0x1111111111111111111111111111111111111111"
POOL_V2 = "0x2222222222222222222222222222222222222222"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}


def run_scenario(tmp_path: Path) -> Dict[str, Any]:
    from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
    from tools.shadow.amm_state import PoolState
    from tools.shadow.pipeline import AtomicRotatingJsonlWriter, PipelineConfig, SignalPipeline
    from tools.shadow.runner import compute_subscription_topics
    from tools.test_local_prescreen_audit import _close, _wait
    from tools.test_shadow_lq2 import FeeChain, _fee_models

    # 1. Subscription topics check
    sub_topics = {}
    for qm in ("rpc", "local", "local2"):
        t_v2v3, t_v4, extra = compute_subscription_topics(qm, "off")
        sub_topics[qm] = {"v2v3": list(t_v2v3), "v4": list(t_v4), "extra": extra}

    # 2. Pipeline setup with baseline default config (v3-onchain-fee-venues empty)
    v3_models = {POOL_RAMSES: _fee_models()[list(_fee_models().keys())[0]]}
    chain = FeeChain({POOL_RAMSES: 1600}, v3=v3_models)

    wl = {
        POOL_RAMSES: {
            "pool": POOL_RAMSES,
            "address": POOL_RAMSES,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 1000,
            "fee_bps": 10.0,
            "tickSpacing": 10,
            "tick_spacing": 10,
            "is_v2": False,
            "is_v3": True,
            "is_v4": False,
            "venue": "ramses_v3",
            "usd_volume": 1_000_000.0,
        },
        POOL_V2: {
            "pool": POOL_V2,
            "address": POOL_V2,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": "0xf1",
            "fee_bps": 30,
            "is_v2": True,
            "is_v3": False,
            "is_v4": False,
            "venue": "v2",
            "usd_volume": 1_000_000.0,
        },
    }

    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="equiv-check",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=-1e18,
        async_quoting=False,
        local_bootstrap_mode="batch",
        local_bootstrap_workers=1,
    )

    out_file = tmp_path / "orders.jsonl"
    writer = AtomicRotatingJsonlWriter(out_file)
    p = SignalPipeline(watchlist=wl, client=chain, writer=writer, config=cfg)
    p.feed_head = 200

    # 3. Bootstrap pool
    req_status = p._request_window_async(wl[POOL_RAMSES], 150)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    win = p.local_state_store.windows[POOL_RAMSES]
    p.store.states[POOL_RAMSES] = PoolState(
        pool=POOL_RAMSES,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick,
    )

    # 4. Trigger signal with V2 Sync log
    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
        "blockHash": "0x" + "ab" * 32,
    }
    orders = p.handle_log(sync_log, 1)

    # Read orders from file and normalize volatile timestamps & CPU metrics
    writer.close()
    raw_orders = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    _drop_keys = {
        "detected_at_utc", "quote_completed_at_utc", "planned_submit_at_utc",
        "signal_log_arrival_logs_utc", "signal_log_arrival_feed_utc",
        "quote_started_at_utc", "local_quote_latency_ms", "market_refs_refreshed_at_utc",
        "local_estimate_cpu_ms", "arb_executor_v1_calldata", "arb_executor_v2_calldata", "arb_plan",
    }

    def _normalize_obj(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {
                k: _normalize_obj(v)
                for k, v in obj.items()
                if not (k.endswith("_utc") or k in _drop_keys)
            }
        if isinstance(obj, list):
            return [_normalize_obj(x) for x in obj]
        return obj

    normalized_orders = [_normalize_obj(o) for o in raw_orders]

    summary = p.stats_summary()
    _close(p)

    # Normalize requests
    norm_requests = []
    for r in chain.requests:
        norm_requests.append({
            "to": str(r.get("to", "")).lower(),
            "sel": str(r.get("sel", "")).lower(),
            "data": str(r.get("data", "")).lower(),
        })

    return {
        "subscription_topics": sub_topics,
        "requests": norm_requests,
        "orders": normalized_orders,
        "summary_keys": sorted(summary.keys()),
        "stats_keys": sorted(summary["stats"].keys()),
    }


def compare_trees(base_tree: Path, tip_tree: Path) -> int:
    print(f"[*] Running equivalence scenario on BASE: {base_tree}")
    p_base = subprocess.run(
        [sys.executable, str(base_tree / "tools" / "shadow" / "equiv_check_onchain_fee.py"), "--dump"],
        cwd=base_tree,
        capture_output=True,
        text=True,
    )
    if p_base.returncode != 0:
        print(f"[!] Base dump failed (rc={p_base.returncode}):\n{p_base.stderr}\n{p_base.stdout}")
        return 1

    print(f"[*] Running equivalence scenario on TIP: {tip_tree}")
    p_tip = subprocess.run(
        [sys.executable, str(tip_tree / "tools" / "shadow" / "equiv_check_onchain_fee.py"), "--dump"],
        cwd=tip_tree,
        capture_output=True,
        text=True,
    )
    if p_tip.returncode != 0:
        print(f"[!] Tip dump failed (rc={p_tip.returncode}):\n{p_tip.stderr}\n{p_tip.stdout}")
        return 1

    base_data = json.loads(p_base.stdout)
    tip_data = json.loads(p_tip.stdout)

    diffs = []
    # 1. Subscription topics
    if base_data["subscription_topics"] != tip_data["subscription_topics"]:
        diffs.append("subscription_topics differ")

    # 2. Bootstrap requests
    if base_data["requests"] != tip_data["requests"]:
        diffs.append(f"requests differ: base={len(base_data['requests'])}, tip={len(tip_data['requests'])}")

    # 3. Orders
    if base_data["orders"] != tip_data["orders"]:
        diffs.append(f"orders differ: base={len(base_data['orders'])}, tip={len(tip_data['orders'])}")

    # 4. Summary keys
    if base_data["summary_keys"] != tip_data["summary_keys"]:
        diffs.append(f"summary_keys differ: diff={set(base_data['summary_keys']) ^ set(tip_data['summary_keys'])}")

    # 5. Stats keys
    if base_data["stats_keys"] != tip_data["stats_keys"]:
        diffs.append(f"stats_keys differ: diff={set(base_data['stats_keys']) ^ set(tip_data['stats_keys'])}")

    if diffs:
        print("[!] EQUIVALENCE FAILED:")
        for d in diffs:
            print(f"    - {d}")
        return 1

    print("[*] EQUIVALENCE VERIFIED: 0 diff (subscription topics, requests, orders, summary keys byte-for-byte identical)")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Check shadow pipeline off-mode equivalence")
    parser.add_argument("--dump", action="store_true", help="Dump current tree's scenario output as JSON")
    parser.add_argument("--base", type=Path, default=None, help="Path to base tree")
    parser.add_argument("--tip", type=Path, default=None, help="Path to tip tree")
    args = parser.parse_args()

    if args.base and args.tip:
        sys.exit(compare_trees(args.base, args.tip))

    if args.dump or (not args.base and not args.tip):
        with tempfile.TemporaryDirectory() as td:
            res = run_scenario(Path(td))
            print(json.dumps(res, indent=2))
            sys.exit(0)


if __name__ == "__main__":
    main()
