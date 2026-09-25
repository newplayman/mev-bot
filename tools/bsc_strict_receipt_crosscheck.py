#!/usr/bin/env python3
"""
R15-BSCSTRICT receipt cross-check v2 (one-off verification tool, NOT part of
the zero-RPC pipeline). Pulls real transaction receipts via the audited
tools/bsc_alchemy_client.BSCAlchemyClient (BSC-dedicated key, ATS_ALCHEMY_BSC_KEY /
ATS_ALCHEMY_KEY2, never printed) and compares the analyzer's round-3
net-position net_profit_usd (Sigma(out)-Sigma(in) per token, USD-priced)
against the actor's own real net ERC20 Transfer inflow, summed across EVERY
token the actor touched in that tx (not just start_token), decoded straight
from the receipt's logs and priced the same address-only way the analyzer
prices tokens.

v1 (round 2) only summed start_token's Transfer legs, which is why it showed
a "sign-flip" on tx 0x687823e5... -- that tx's real profit sat in USDT (a
middle token), not start_token=X, so summing only X's transfers compared the
wrong quantity entirely. v2 fixes this by summing ALL of the actor's Transfer
legs, matching what net_profit_usd itself measures.

Usage:
  python3 tools/bsc_strict_receipt_crosscheck.py \
      --report ~/r14_artifacts/bscstrict/BSC_REALIZED_STRICT_R15c.json \
      --pool-meta ~/r14_artifacts/bscmeta2/bsc_pool_meta_v2.json \
      --data-dir ~/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward \
      --quote-tokens config/bsc_quote_tokens.toml \
      --http-whitelist config/bsc_http_whitelist.toml \
      --also-tx <tx_hash> [--also-tx <tx_hash> ...]
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_alchemy_client import BSCAlchemyClient  # noqa: E402
from tools.bsc_forward_analyze import (  # noqa: E402
    collect_segment_files,
    load_pool_meta,
    load_quote_tokens_config,
)
from tools.bsc_realized_arb import compute_realized_arb  # noqa: E402

ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _addr_from_topic(topic: str) -> str:
    return ("0x" + topic[-40:]).lower()


def all_token_net_transfers(receipt: Dict[str, Any], actor: str) -> Dict[str, int]:
    """Sums ERC20 Transfer legs into/out of `actor`, PER TOKEN, across every
    log in a real receipt (not just one token). Returns {token_addr: net_raw}."""
    actor = actor.lower()
    net_by_token: Dict[str, int] = {}
    for log in receipt.get("logs", []) or []:
        topics = log.get("topics") or []
        if not topics or topics[0].lower() != ERC20_TRANSFER_TOPIC or len(topics) < 3:
            continue
        frm = _addr_from_topic(topics[1])
        to = _addr_from_topic(topics[2])
        if actor not in (frm, to):
            continue
        token = (log.get("address") or "").lower()
        data = log.get("data", "0x")
        value = int(data, 16) if data and data != "0x" else 0
        delta = value if to == actor else 0
        delta -= value if frm == actor else 0
        net_by_token[token] = net_by_token.get(token, 0) + delta
    return {t: v for t, v in net_by_token.items() if v != 0}


def build_pricer(quote_tokens_file: Path, pool_meta: Dict[str, Any], wbnb_median_price: Optional[float]):
    """Minimal standalone re-implementation of bsc_realized_arb.py's
    address-only pricing rule (usd_stable_addrs / wbnb_addr are taken ONLY
    from config/bsc_quote_tokens.toml's configured addresses, exactly as the
    analyzer does -- never inferred from an on-chain symbol() string)."""
    import tomllib
    with open(quote_tokens_file, "rb") as f:
        cfg = tomllib.load(f)
    wbnb_addr = None
    usd_stable_addrs = set()
    price_usd_by_addr = {}
    for sym_key, entry in (cfg.get("quote_tokens", {}) or {}).items():
        addr = entry.get("address", "")
        if not (isinstance(addr, str) and addr.startswith("0x") and len(addr) >= 42):
            continue
        clean = addr.lower()
        if (entry.get("symbol") or sym_key).upper() == "WBNB":
            wbnb_addr = clean
        elif entry.get("is_anchor_usd"):
            usd_stable_addrs.add(clean)
            price_usd_by_addr[clean] = float(entry.get("price_usd", 1.0) or 1.0)

    def _decimals_for(token: str) -> int:
        for meta in pool_meta.values():
            if not isinstance(meta, dict):
                continue
            if (meta.get("token0") or "").lower() == token:
                d = meta.get("token0_decimals")
                if d is not None:
                    return d
            if (meta.get("token1") or "").lower() == token:
                d = meta.get("token1_decimals")
                if d is not None:
                    return d
        return 18

    def price(token: str, amount_raw: int) -> Dict[str, Any]:
        dec = _decimals_for(token)
        amount_token = amount_raw / (10 ** dec)
        if token in usd_stable_addrs:
            return {"usd": round(amount_token * price_usd_by_addr[token], 6), "status": "PRICED", "reason": None, "amount_token": amount_token}
        if wbnb_addr and token == wbnb_addr:
            if wbnb_median_price:
                return {"usd": round(amount_token * wbnb_median_price, 6), "status": "PRICED", "reason": None, "amount_token": amount_token}
            return {"usd": None, "status": "UNPRICED", "reason": "WBNB_PRICE_UNAVAILABLE", "amount_token": amount_token}
        return {"usd": None, "status": "UNPRICED", "reason": "TOKEN_NOT_IN_QUOTE_CONFIG", "amount_token": amount_token}

    return price


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True)
    p.add_argument("--pool-meta", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--quote-tokens", required=True)
    p.add_argument("--http-whitelist", required=True)
    p.add_argument("--run-cu-cap", type=int, default=1000)
    p.add_argument("--top-n", type=int, default=5)
    p.add_argument("--also-tx", action="append", default=[], help="Extra tx_hash(es) to include regardless of rank (e.g. round-2's original 10)")
    args = p.parse_args()

    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))

    pool_meta = load_pool_meta(Path(args.pool_meta))
    segment_files = collect_segment_files(data_dir=Path(args.data_dir), explicit_segments=None, include_open=False)
    full = compute_realized_arb(
        segment_files=segment_files,
        pool_meta=pool_meta,
        quote_tokens_file=Path(args.quote_tokens),
        http_whitelist_file=Path(args.http_whitelist),
        min_coverage_hours=0.0,
        min_closed_loops=0,
        min_strict_samples=report["strict_tiers"]["min_strict_samples"],
        continuity_ratio_min=report["loop_integrity"]["continuity_ratio_min"],
        continuity_ratio_max=report["loop_integrity"]["continuity_ratio_max"],
        events_sample_limit=10_000_000,
    )
    all_events = full["closed_loop_arbitrage"]["events_sample"]
    by_tx = {e["tx_hash"]: e for e in all_events}
    strict_priced = [
        e for e in all_events
        if e["strict_verdict"] == "STRICT" and e.get("net_profit_usd") is not None and e.get("strict_actor")
    ]
    strict_priced.sort(key=lambda e: e["net_profit_usd"])
    worst = strict_priced[: args.top_n]
    best = sorted(strict_priced, key=lambda e: -e["net_profit_usd"])[: args.top_n]

    selected: Dict[str, Dict[str, Any]] = {}
    roles: Dict[str, List[str]] = {}
    for e in worst:
        selected[e["tx_hash"]] = e
        roles.setdefault(e["tx_hash"], []).append("worst5_postfix")
    for e in best:
        selected[e["tx_hash"]] = e
        roles.setdefault(e["tx_hash"], []).append("best5_postfix")
    for tx in args.also_tx:
        if tx in by_tx:
            selected[tx] = by_tx[tx]
            roles.setdefault(tx, []).append("round2_original10")
        else:
            roles.setdefault(tx, []).append("round2_original10_NOT_IN_STRICT_ANYMORE")

    wbnb_median_price = full.get("wbnb_usd_pricing", {}).get("median_price_usd")
    price_fn = build_pricer(Path(args.quote_tokens), pool_meta, wbnb_median_price)

    client = BSCAlchemyClient(run_cu_cap=args.run_cu_cap)
    guard = client.check_monthly_guard(planned_additional_cu=20 * len(selected))
    print(f"[*] monthly guard OK: {json.dumps(guard)}", file=sys.stderr)

    rows: List[Dict[str, Any]] = []
    for tx_hash, ev in selected.items():
        actor = ev.get("strict_actor")
        analyzer_net_usd = ev.get("net_profit_usd")

        if not actor:
            resp = None
            receipt = None
        else:
            resp = client.call_raw("eth_getTransactionReceipt", [tx_hash])
            receipt = resp.get("result") if resp else None

        if receipt is None:
            rows.append({
                "tx_hash": tx_hash, "role": roles.get(tx_hash, []),
                "actor": actor, "analyzer_net_profit_usd": analyzer_net_usd,
                "error": f"receipt not found (rpc_error={resp.get('error') if resp else 'no_actor'})",
            })
            continue

        net_by_token = all_token_net_transfers(receipt, actor)
        token_rows = []
        all_priced = True
        receipt_net_usd = 0.0
        for token, raw in net_by_token.items():
            pr = price_fn(token, raw)
            token_rows.append({"token": token, "net_raw": raw, **pr})
            if pr["status"] == "PRICED":
                receipt_net_usd += pr["usd"]
            else:
                all_priced = False

        if not net_by_token:
            # actor touched no non-zero-net token in this receipt: a real exact
            # zero, not "no data".
            receipt_net_usd_final = 0.0
            receipt_pricing_status = "PRICED"
        elif all_priced:
            receipt_net_usd_final = round(receipt_net_usd, 6)
            receipt_pricing_status = "PRICED"
        else:
            receipt_net_usd_final = None
            receipt_pricing_status = "UNPRICED"

        diff = (
            round(receipt_net_usd_final - analyzer_net_usd, 6)
            if (receipt_pricing_status == "PRICED" and analyzer_net_usd is not None)
            else None
        )
        rows.append({
            "tx_hash": tx_hash,
            "role": roles.get(tx_hash, []),
            "actor": actor,
            "tx_status": receipt.get("status"),
            "analyzer_net_profit_usd": analyzer_net_usd,
            "receipt_net_transfer_usd_all_tokens": receipt_net_usd_final if receipt_pricing_status == "PRICED" else None,
            "receipt_pricing_status": receipt_pricing_status,
            "diff_usd": diff,
            "diff_pct_of_analyzer": (
                round(100.0 * diff / abs(analyzer_net_usd), 4)
                if (diff is not None and analyzer_net_usd not in (None, 0))
                else None
            ),
            "token_count": len(net_by_token),
            "token_breakdown": token_rows,
        })

    n_exact = sum(1 for r in rows if r.get("diff_usd") == 0)
    n_close = sum(1 for r in rows if r.get("diff_usd") is not None and r.get("diff_usd") != 0 and abs(r["diff_usd"]) < 0.01)
    n_priced_compared = sum(1 for r in rows if r.get("diff_usd") is not None)
    crosscheck = {
        "version": 2,
        "methodology": (
            "For the post-fix 5 most-negative and 5 most-positive priced STRICT-tier "
            "net_profit_usd events (plus any --also-tx requested for continuity with "
            "round 2's original 10), pulls the real transaction receipt via Alchemy "
            "(BSC-dedicated key, audited/rate-limited/CU-capped) and sums EVERY ERC20 "
            "Transfer log where the STRICT actor is `from` or `to`, grouped by token, "
            "each token priced the same address-only way the analyzer prices tokens "
            "-> receipt_net_transfer_usd_all_tokens. Compared against net_profit_usd "
            "(round-3 net-position accounting, same all-token scope). A small diff "
            "corroborates the fix; a large diff is reported as-is."
        ),
        "run_cu_cap": args.run_cu_cap,
        "receipt_calls_made": sum(1 for r in rows if "error" not in r or "rpc_error" not in r.get("error", "")),
        "monthly_guard": guard,
        "rows": rows,
        "summary": {
            "n_rows": len(rows),
            "n_priced_comparable": n_priced_compared,
            "exact_match_count": n_exact,
            "close_match_lt_0_01usd_count": n_close,
            "other_mismatch_count": n_priced_compared - n_exact - n_close,
        },
    }
    report["receipt_crosscheck_v2"] = crosscheck
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[+] wrote receipt_crosscheck_v2 ({len(rows)} rows) into {report_path}")
    for r in rows:
        print(json.dumps({k: v for k, v in r.items() if k != "token_breakdown"}))


if __name__ == "__main__":
    main()
