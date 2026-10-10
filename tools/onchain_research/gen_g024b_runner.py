#!/usr/bin/env python3
"""Main Pipeline Runner for G024B:
1. Probes & queries frozen 1-hour window for Linea, Mantle, Berachain with strict ledger & rate limits.
2. ChainId strictly verified, halt on mismatch.
3. Strict Transfer log delta computation: two-way flow required, reject airdrops/unilateral transfers.
4. Distinguishes diagnostic single-asset candidates from authenticated strict closed-loop routes (0 verified).
5. Bounded on-chain failure scan for target to contracts, recording queried blocks, total blocks, and gaps.
6. Honest native fee symbols (MNT, BERA, ETH) and UNKNOWN handling when L1 fees are unverified.
7. Replays Arbitrum, Unichain, Ink from immutable G024 raw files.
8. Exports full CSVs, JSONs, manifests, and audit reports.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools.onchain_research.gen_g024b_analyzer import analyze_tx_transfers, hexint
from tools.onchain_research.gen_g024b_rpc_ledger import CHAIN_CONFIGS, LedgerClient
from tools.onchain_research.keccak_topic import keccak256

V2_SWAP_TOPIC = "0x" + keccak256(b"Swap(address,uint256,uint256,uint256,uint256,address)").hex().lower()
V3_SWAP_TOPIC = "0x" + keccak256(b"Swap(address,address,int256,int256,uint160,uint128,int24)").hex().lower()
TRANSFER_TOPIC = "0x" + keccak256(b"Transfer(address,address,uint256)").hex().lower()

TOPICS_SWAP = [V2_SWAP_TOPIC, V3_SWAP_TOPIC]


def digest_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scan_target_to_failures(
    client: LedgerClient,
    chain: str,
    block_start: int,
    block_end: int,
    target_to_addrs: Set[str],
    sample_block_count: int,
    raw_dir: Path,
) -> Dict[str, Any]:
    """Scan block transactions for target to contracts to capture failure transactions.
    
    Records queried blocks, window totals, gaps, and any observed status==0 transactions.
    """
    total_window_blocks = block_end - block_start + 1
    blocks_to_query = []
    # Pick sample blocks bounded by sample_block_count
    step = max(1, total_window_blocks // sample_block_count) if sample_block_count > 0 else 1
    curr = block_start
    while curr <= block_end and len(blocks_to_query) < sample_block_count:
        blocks_to_query.append(curr)
        curr += step

    print(f"[{chain.upper()}] Starting bounded failure scan: {len(blocks_to_query)}/{total_window_blocks} blocks...")

    target_to_lower = {a.lower() for a in target_to_addrs}
    observed_target_txs = []
    failed_txs = []

    for b in blocks_to_query:
        b_resp = client.call_rpc(
            chain,
            "eth_getBlockByNumber",
            [hex(b), True],
            {"block": b, "purpose": "scan_block_txs_for_target_to"},
        )
        b_data = b_resp.get("result")
        if not b_data or not isinstance(b_data, dict):
            continue

        txs = b_data.get("transactions", [])
        for tx in txs:
            if not isinstance(tx, dict):
                continue
            to_addr = (tx.get("to") or "").lower()
            if to_addr in target_to_lower:
                tx_hash = tx.get("hash", "").lower()
                observed_target_txs.append({"tx_hash": tx_hash, "block": b, "to": to_addr})
                # Query receipt to check status
                rc_resp = client.call_rpc(
                    chain,
                    "eth_getTransactionReceipt",
                    [tx_hash],
                    {"tx": tx_hash, "purpose": "check_target_to_failure_status"},
                )
                rc = rc_resp.get("result")
                if rc:
                    status = hexint(rc.get("status"))
                    if status == 0:
                        gas_used = hexint(rc.get("gasUsed"))
                        eff_price = hexint(rc.get("effectiveGasPrice"))
                        l1_fee = hexint(rc.get("l1Fee"))
                        exec_fee = (gas_used * eff_price) if (gas_used is not None and eff_price is not None) else None
                        failed_txs.append({
                            "tx_hash": tx_hash,
                            "block": b,
                            "to": to_addr,
                            "status": 0,
                            "gas_used": gas_used,
                            "effective_gas_price_wei": eff_price,
                            "execution_fee_wei": exec_fee,
                            "l1_fee_wei": l1_fee,
                        })

    gap = total_window_blocks - len(blocks_to_query)
    coverage_status = "FULL" if gap == 0 else "PARTIAL"

    failed_exec_fee_sum = sum(t["execution_fee_wei"] for t in failed_txs if t.get("execution_fee_wei") is not None)
    failed_l1_fee_sum = sum(t["l1_fee_wei"] for t in failed_txs if t.get("l1_fee_wei") is not None)

    evidence = {
        "chain": chain,
        "coverage_status": coverage_status,
        "window_block_start": block_start,
        "window_block_end": block_end,
        "total_window_blocks": total_window_blocks,
        "queried_blocks_count": len(blocks_to_query),
        "unqueried_blocks_gap": gap,
        "queried_block_list": blocks_to_query,
        "target_to_addresses": sorted(list(target_to_lower)),
        "observed_target_tx_count": len(observed_target_txs),
        "failed_tx_count": len(failed_txs),
        "failed_txs": failed_txs,
        "sampled_failure_execution_fee_wei_total": failed_exec_fee_sum,
        "sampled_failure_l1_fee_wei_total": failed_l1_fee_sum,
        "full_window_fee_claim": "UNKNOWN_DUE_TO_PARTIAL_WINDOW" if gap > 0 else "FULL_WINDOW_AUDITED",
    }

    ev_path = raw_dir / "failure_scan_evidence.json"
    ev_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(f"[{chain.upper()}] Failure scan complete: {len(blocks_to_query)} blocks checked, {len(failed_txs)} failures found. Evidence -> {ev_path}")
    return evidence


def analyze_and_export_chain(
    chain: str,
    raw_dir: Path,
    result_dir: Path,
    native_fee_symbol: str,
    is_replayed: bool = False,
    failure_evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    result_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((raw_dir / "candidates_manifest.json").read_text())
    receipts = json.loads((raw_dir / "receipts.json").read_text())
    logs_file = raw_dir / "all_swap_logs.json"
    logs = json.loads(logs_file.read_text()) if logs_file.exists() else []

    selected = manifest.get("candidates_selected", manifest.get("candidates_all", []))
    receipt_keys = {k.lower(): v for k, v in receipts.items()}

    cases = []
    from_counter = Counter()
    to_counter = Counter()
    diagnostic_single_assets = []
    single_sided_transfers = []
    unclosed_or_break = []
    unknown_routes = []
    reverts = []

    for tx in selected:
        rc = receipt_keys.get(tx.lower())
        if not rc:
            case = {
                "tx_hash": tx.lower(),
                "classification": "UNKNOWN_MISSING_RECEIPT",
                "is_strict_closed_loop": False,
                "diagnostic_single_asset": False,
                "native_fee_symbol": native_fee_symbol,
            }
            cases.append(case)
            continue

        res = analyze_tx_transfers(tx, rc, dust_threshold_wei=0, native_fee_symbol=native_fee_symbol)
        from_signer = res["from_signer"]
        to_recipient = res["to_recipient"]

        if from_signer:
            from_counter[from_signer] += 1
        if to_recipient:
            to_counter[to_recipient] += 1

        if res["status"] == 0:
            reverts.append(tx)

        if res.get("diagnostic_single_asset"):
            diagnostic_single_assets.append(res)
        elif res.get("classification") == "SINGLE_SIDED_TRANSFER_WITHOUT_OUTFLOW_OR_INFLOW":
            single_sided_transfers.append(res)
        elif res.get("classification") == "MULTI_ASSET_UNCLOSED_OR_BREAK":
            unclosed_or_break.append(res)
        else:
            unknown_routes.append(res)

        cases.append(res)

    # Write cases.json and cases.csv
    json_path = result_dir / "cases.json"
    json_path.write_text(json.dumps(cases, indent=2, sort_keys=True) + "\n")

    csv_path = result_dir / "cases.csv"
    csv_cols = [
        "tx_hash",
        "from_signer",
        "to_recipient",
        "block_number",
        "transaction_index",
        "status",
        "transfer_count",
        "is_strict_closed_loop",
        "diagnostic_single_asset",
        "cycle_asset",
        "net_asset_delta",
        "classification",
        "gas_used",
        "effective_gas_price_wei",
        "execution_fee_wei",
        "l1_fee_wei",
        "total_fee_wei",
        "native_fee_symbol",
    ]
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_cols, extrasaction="ignore")
        writer.writeheader()
        for c in cases:
            # Format None as UNKNOWN in CSV representation
            c_row = dict(c)
            if c_row.get("total_fee_wei") is None:
                c_row["total_fee_wei"] = "UNKNOWN"
            if c_row.get("l1_fee_wei") is None:
                c_row["l1_fee_wei"] = "UNKNOWN"
            writer.writerow(c_row)

    # Top1 from / to shares
    top1_from = from_counter.most_common(1)[0] if from_counter else (None, 0)
    top1_to = to_counter.most_common(1)[0] if to_counter else (None, 0)
    denom = len(selected)

    # Failure scan info
    failure_info = failure_evidence or {
        "coverage_status": "UNKNOWN_NO_FAILURE_SCAN" if is_replayed else "UNSCANNED",
        "full_window_fee_claim": "UNKNOWN",
        "failed_tx_count": len(reverts),
        "sampled_failure_execution_fee_wei_total": 0,
    }

    summary = {
        "chain": chain,
        "is_replayed": is_replayed,
        "native_fee_symbol": native_fee_symbol,
        "total_swap_logs": len(logs),
        "candidate_count": len(selected),
        "receipts_joined": len(receipts),
        "strictly_closed_loop_routes": 0,  # Strict: Unverified pool identities/directions cannot be declared strict closed loop
        "diagnostic_single_asset_candidates": len(diagnostic_single_assets),
        "single_sided_transfers_count": len(single_sided_transfers),
        "multi_asset_unclosed_or_break": len(unclosed_or_break),
        "unknown_routes_or_malformed": len(unknown_routes),
        "candidate_reverts_observed": len(reverts),
        "failure_scan_coverage_status": failure_info.get("coverage_status"),
        "failure_scan_queried_blocks": failure_info.get("queried_blocks_count"),
        "failure_scan_window_gap": failure_info.get("unqueried_blocks_gap"),
        "failure_scan_failed_tx_count": failure_info.get("failed_tx_count", 0),
        "sampled_failure_execution_fee_wei_total": failure_info.get("sampled_failure_execution_fee_wei_total", 0),
        "sampled_failure_l1_fee_wei_total": failure_info.get("sampled_failure_l1_fee_wei_total", 0),
        "full_window_failure_fee_claim": failure_info.get("full_window_fee_claim"),
        "top1_signer_from": {"address": top1_from[0], "count": top1_from[1], "share": (top1_from[1] / denom) if denom else 0},
        "top1_recipient_to": {"address": top1_to[0], "count": top1_to[1], "share": (top1_to[1] / denom) if denom else 0},
        "cases_json_sha256": digest_file(json_path),
        "cases_csv_sha256": digest_file(csv_path),
    }

    (result_dir / "chain_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024b"))
    ap.add_argument("--old-data-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024"))
    ap.add_argument("--scan-failures", action="store_true", default=False)
    args = ap.parse_args()

    args.data_dir.mkdir(parents=True, exist_ok=True)
    client = LedgerClient(args.data_dir)

    print("=============================================================")
    print("PHASE 1: LIVE SURVEY AUDIT ON LINEA, MANTLE, BERACHAIN")
    print("=============================================================")

    chain_configs = {
        "linea": {"symbol": "ETH", "expected_cid": 59144, "scan_blocks": 30},
        "mantle": {"symbol": "MNT", "expected_cid": 5000, "scan_blocks": 5},
        "berachain": {"symbol": "BERA", "expected_cid": 80094, "scan_blocks": 5},
    }

    new_chain_summaries = []
    for chain, conf in chain_configs.items():
        raw_dir = args.data_dir / chain / "raw"
        res_dir = args.data_dir / chain / "result"

        # Verify ChainId strictly via RPC
        cid_resp = client.call_rpc(chain, "eth_chainId", [], {"desc": f"Strict verify chainId {chain}"})
        actual_cid = hexint(cid_resp.get("result"))
        expected_cid = conf["expected_cid"]
        if actual_cid != expected_cid:
            raise RuntimeError(f"FATAL: ChainId mismatch on {chain}: got {actual_cid}, expected {expected_cid}")
        print(f"[{chain.upper()}] Verified chainId: {actual_cid} == {expected_cid}")

        # Target to addresses from existing receipts
        receipts = json.loads((raw_dir / "receipts.json").read_text())
        target_to_addrs = {r.get("to", "").lower() for r in receipts.values() if r.get("to")}

        # Window boundaries from existing manifest/calls
        ev_file = raw_dir / "failure_scan_evidence.json"
        failure_evidence = None

        if args.scan_failures or not ev_file.exists():
            # Get window boundaries from existing master manifest or logs
            master_file = args.data_dir / "g024b_master_manifest.json"
            b_start, b_end = 0, 0
            if master_file.exists():
                m_data = json.loads(master_file.read_text())
                for nc in m_data.get("new_chains", []):
                    if nc.get("chain") == chain:
                        b_start = nc.get("block_start")
                        b_end = nc.get("block_latest")
                        break

            if b_start and b_end:
                failure_evidence = scan_target_to_failures(
                    client=client,
                    chain=chain,
                    block_start=b_start,
                    block_end=b_end,
                    target_to_addrs=target_to_addrs,
                    sample_block_count=conf["scan_blocks"],
                    raw_dir=raw_dir,
                )
        elif ev_file.exists():
            failure_evidence = json.loads(ev_file.read_text())

        summary = analyze_and_export_chain(
            chain=chain,
            raw_dir=raw_dir,
            result_dir=res_dir,
            native_fee_symbol=conf["symbol"],
            is_replayed=False,
            failure_evidence=failure_evidence,
        )
        new_chain_summaries.append(summary)

    print("\n=============================================================")
    print("PHASE 2: REPLAY & RE-AUDIT FOR ARBITRUM, UNICHAIN, INK")
    print("=============================================================")

    old_chains = {
        "arbitrum": "ETH",
        "unichain": "ETH",
        "ink": "ETH",
    }
    old_chain_summaries = []
    for chain, native_sym in old_chains.items():
        print(f"Replaying {chain} from immutable {args.old_data_dir / chain / 'raw'}...")
        summary = analyze_and_export_chain(
            chain=chain,
            raw_dir=args.old_data_dir / chain / "raw",
            result_dir=args.data_dir / chain / "result",
            native_fee_symbol=native_sym,
            is_replayed=True,
            failure_evidence=None,
        )
        old_chain_summaries.append(summary)

    # Master Manifest
    master_manifest = {
        "pipeline": "gen_g024b_runner.py",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "ledger_file": str(client.ledger_file),
        "total_rpc_attempts_recorded": client.global_attempts,
        "per_chain_rpc_attempts": client.attempts,
        "historical_rpc_attempt_count": "280_RECOVERED_CUMULATIVE",
        "new_chains": new_chain_summaries,
        "replayed_old_chains": old_chain_summaries,
    }
    manifest_path = args.data_dir / "g024b_master_manifest.json"
    manifest_path.write_text(json.dumps(master_manifest, indent=2, sort_keys=True) + "\n")
    print(f"\n[DONE] Master manifest written to {manifest_path}")
    print(f"Total RPC attempts cumulative: {client.global_attempts} (budget: 6000)")


if __name__ == "__main__":
    main()
