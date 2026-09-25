#!/usr/bin/env python3
"""
R15-BSCSTRICT receipt cross-check (one-off verification tool, NOT part of the
zero-RPC pipeline). Pulls real transaction receipts via the audited
tools/bsc_alchemy_client.BSCAlchemyClient (BSC-dedicated key, ATS_ALCHEMY_BSC_KEY /
ATS_ALCHEMY_KEY2, never printed) for the 5 most-negative and 5 most-positive
STRICT-tier events in an existing BSC_REALIZED_STRICT_R15b.json, and compares
the analyzer's profit_raw (from Swap-event amounts only) against the actor's
own net ERC20 Transfer inflow of the SAME start_token, decoded straight from
the receipt's logs. This is the independent verification requested by the
coordinator after round-2 (loop-integrity) fixes landed -- at most 10
eth_getTransactionReceipt calls (well under the 40-call budget).

Usage:
  python3 tools/bsc_strict_receipt_crosscheck.py \
      --report ~/r14_artifacts/bscstrict/BSC_REALIZED_STRICT_R15b.json \
      --pool-meta ~/r14_artifacts/bscmeta2/bsc_pool_meta_v2.json \
      --data-dir ~/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward \
      --quote-tokens config/bsc_quote_tokens.toml \
      --http-whitelist config/bsc_http_whitelist.toml
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_alchemy_client import BSCAlchemyClient  # noqa: E402
from tools.bsc_forward_analyze import collect_segment_files, load_pool_meta  # noqa: E402
from tools.bsc_realized_arb import compute_realized_arb  # noqa: E402

ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _addr_from_topic(topic: str) -> str:
    return ("0x" + topic[-40:]).lower()


def net_transfer_inflow(receipt: Dict[str, Any], actor: str, token: str) -> Dict[str, Any]:
    """Sums ERC20 Transfer(token) legs into/out of `actor` from a real receipt's
    logs. Returns raw wei net inflow plus the individual legs used, for audit."""
    actor = actor.lower()
    token = token.lower()
    net = 0
    legs = []
    for log in receipt.get("logs", []) or []:
        addr = (log.get("address") or "").lower()
        if addr != token:
            continue
        topics = log.get("topics") or []
        if not topics or topics[0].lower() != ERC20_TRANSFER_TOPIC or len(topics) < 3:
            continue
        frm = _addr_from_topic(topics[1])
        to = _addr_from_topic(topics[2])
        if actor not in (frm, to):
            continue
        data = log.get("data", "0x")
        value = int(data, 16) if data and data != "0x" else 0
        if to == actor:
            net += value
        if frm == actor:
            net -= value
        legs.append({"from": frm, "to": to, "value_raw": value})
    return {"net_inflow_raw": net, "transfer_legs": legs}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True)
    p.add_argument("--pool-meta", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--quote-tokens", required=True)
    p.add_argument("--http-whitelist", required=True)
    p.add_argument("--run-cu-cap", type=int, default=1000)
    p.add_argument("--top-n", type=int, default=5)
    args = p.parse_args()

    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))

    # Recompute with a raised events_sample_limit to get the FULL closed-loop
    # event list in memory (the on-disk report truncates events_sample to 200
    # to keep file size sane) -- same inputs/params as the report's own run.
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
    strict_priced = [
        e for e in all_events
        if e["strict_verdict"] == "STRICT" and e.get("profit_usd") is not None and e.get("strict_actor")
    ]
    strict_priced.sort(key=lambda e: e["profit_usd"])
    worst = strict_priced[: args.top_n]
    best = sorted(strict_priced, key=lambda e: -e["profit_usd"])[: args.top_n]
    # de-dup in case top_n overlaps (only possible if strict_priced count < 2*top_n)
    selected: Dict[str, Dict[str, Any]] = {}
    for e in worst + best:
        selected[e["tx_hash"]] = e

    client = BSCAlchemyClient(run_cu_cap=args.run_cu_cap)
    guard = client.check_monthly_guard(planned_additional_cu=20 * len(selected))
    print(f"[*] monthly guard OK: {json.dumps(guard)}", file=sys.stderr)

    rows: List[Dict[str, Any]] = []
    for tx_hash, ev in selected.items():
        actor = ev["strict_actor"]
        token = ev["start_token"]
        meta = pool_meta.get(ev["pools"][0], {})
        dec = meta.get("token0_decimals", 18) if meta.get("token0", "").lower() == token else meta.get("token1_decimals", 18)
        dec = dec if dec is not None else 18

        resp = client.call_raw("eth_getTransactionReceipt", [tx_hash])
        receipt = resp.get("result")
        if receipt is None:
            rows.append({
                "tx_hash": tx_hash, "role": "worst5" if ev in worst else "best5",
                "actor": actor, "start_token": token, "start_token_symbol": ev.get("start_token_symbol"),
                "profit_raw_analyzer": ev["profit_raw"], "profit_usd_analyzer": ev["profit_usd"],
                "error": f"receipt not found (rpc_error={resp.get('error')})",
            })
            continue

        xfer = net_transfer_inflow(receipt, actor, token)
        net_raw = xfer["net_inflow_raw"]
        diff_raw = net_raw - ev["profit_raw"]
        diff_token = diff_raw / (10 ** dec)
        profit_token = ev["profit_raw"] / (10 ** dec)
        net_token = net_raw / (10 ** dec)
        status = receipt.get("status")
        rows.append({
            "tx_hash": tx_hash,
            "role": "worst5" if ev in worst else "best5",
            "actor": actor,
            "start_token": token,
            "start_token_symbol": ev.get("start_token_symbol"),
            "tx_status": status,
            "analyzer_profit_raw": ev["profit_raw"],
            "analyzer_profit_token": round(profit_token, 8),
            "analyzer_profit_usd": ev["profit_usd"],
            "receipt_actor_net_transfer_inflow_raw": net_raw,
            "receipt_actor_net_transfer_inflow_token": round(net_token, 8),
            "diff_raw": diff_raw,
            "diff_token": round(diff_token, 8),
            "diff_pct_of_analyzer_profit": (
                round(100.0 * diff_raw / abs(ev["profit_raw"]), 4) if ev["profit_raw"] else None
            ),
            "transfer_leg_count": len(xfer["transfer_legs"]),
        })

    crosscheck = {
        "methodology": (
            "For the 5 most-negative and 5 most-positive priced STRICT-tier events, "
            "pulls the real transaction receipt via Alchemy (BSC-dedicated key, "
            "tools/bsc_alchemy_client.BSCAlchemyClient, audited/rate-limited/CU-capped) "
            "and sums every ERC20 Transfer(start_token) log where the STRICT actor "
            "address is `from` or `to` -> receipt_actor_net_transfer_inflow_raw. "
            "Compared against the zero-RPC analyzer's profit_raw (derived only from "
            "captured Swap-event amounts). A small diff corroborates the zero-RPC "
            "STRICT reconstruction; a large diff means the Swap-only view is missing "
            "value the receipt shows (e.g. an untaxed/undecoded transfer leg) and must "
            "be reported as-is, not smoothed over."
        ),
        "run_cu_cap": args.run_cu_cap,
        "receipt_calls_made": len(rows),
        "monthly_guard": guard,
        "rows": rows,
        "summary": {
            "n_rows": len(rows),
            "exact_match_count": sum(1 for r in rows if r.get("diff_raw") == 0),
            "sign_flip_count": sum(1 for r in rows if r.get("diff_pct_of_analyzer_profit") == 200.0),
            "partial_mismatch_count": sum(
                1 for r in rows
                if r.get("diff_raw") not in (0, None) and r.get("diff_pct_of_analyzer_profit") != 200.0
            ),
            "note": (
                "exact_match: diff_raw==0. sign_flip: receipt net inflow has the OPPOSITE "
                "sign of analyzer profit_raw at matching magnitude (diff_pct==200%) -- an "
                "unresolved discrepancy flagged for main-reviewer follow-up, NOT smoothed "
                "over. partial_mismatch: same sign, receipt shows a different (usually "
                "larger-magnitude) net transfer than profit_raw, consistent with an "
                "untaxed/undecoded extra Transfer leg (transfer tax) not visible to the "
                "Swap-only zero-RPC view."
            ),
        },
    }
    report["receipt_crosscheck"] = crosscheck
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[+] wrote receipt_crosscheck ({len(rows)} rows) into {report_path}")
    for r in rows:
        print(json.dumps(r))


if __name__ == "__main__":
    main()
