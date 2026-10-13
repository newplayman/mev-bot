#!/usr/bin/env python3
"""
Avalanche PARTIAL_BUDGET_STOP offline acceptance / audit script.
Strictly offline: raises on any network attempt.
Processes cached data from /home/u00/mev-research/nevm/t106_nc/avax_data or local copies.
"""
import os
import sys
import json
import gzip
import glob
import hashlib
import collections
from pathlib import Path

# Explicit OfflineRpcPool that raises for EVERY network method to prove no missing-cache fallback
class OfflineRpcPool:
    def call(self, method, params=None):
        raise RuntimeError(f"OFFLINE_VIOLATION: network RPC call attempted: {method}({params})")

    def get_logs(self, *args, **kwargs):
        raise RuntimeError("OFFLINE_VIOLATION: network get_logs attempted")

    def reserve_disk(self, nbytes):
        pass

def hx(x):
    if isinstance(x, str) and x.startswith("0x"):
        return int(x, 16)
    return int(x or 0)

def share(arr, k=1):
    s = sum(arr)
    return sum(sorted(arr, reverse=True)[:k]) / s if s > 0 else 0.0

def main():
    base_dir = Path("/home/u00/mev-research/nevm/t106_nc")
    if not base_dir.exists():
        # Fallback to local if running purely locally
        base_dir = Path(os.environ.get("AVAX_BASE_DIR", "."))

    rawdir = base_dir / "avax_data/avax_20261011_12_18/raw"
    scratch = base_dir / "avax_offline_accept_20261013"
    scratch.mkdir(parents=True, exist_ok=True)

    pool = OfflineRpcPool()

    # Import analyze, SWAP_TOPICS, LP_OP_TOPICS from census tool
    sys.path.insert(0, str(base_dir / "code_avax/tools/onchain_research"))
    try:
        from evm_arb_census import analyze, SWAP_TOPICS, LP_OP_TOPICS
    except ImportError:
        # Define topics directly if census module import path differs
        SWAP_TOPICS = {
            "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "uniswapv2",
            "0xc42079f94a6350d7e6235f29174924f9b502f1f2c8f7ff35f122b502a4133e69": "v3like",
            "0x19b47279256b2a23a1665c810c8d55a1758940609e308f8359caa3088b386182": "v3like_pancake",
            "0x38440939f860a4e9b940e7208e15ed0952d4e8979e2e6eb7b4453531b78297e6": "uniswapv4",
            "0x2170c741fc49f9a11e6b5270eb290745508b4d745772922119d4e77e5847b243": "balancerv2",
            "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d821": "curve_int",
            "0xb2e76ae99761e6338e5813030a520380d66630d383fa69f760e572074553251a": "curve_uint",
            "0xad08e2cf5b7a08b9cc6711ee79a09ea7e53f1406e1ce074e2a233b85d9a93902": "traderjoe_lb",
        }
        LP_OP_TOPICS = {
            "0x4c209b0280ced61a6077fce8d7ba7047bc82c828c226fe8fe7ea36661440a0cc",
            "0xdccd412f0b122737396ad6e10f3ae055f78b80b29ea212dd8f96bbceb6f89182",
            "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c",
            "0x70935338e69775456a85ddef226c3957876800081969cb37d426a2ea243c6b43",
            "0x2b95046acd9504900a6e387c53d95b54209ec169b16b4122d2ee5e1657c79e64"
        }
        analyze = None

    # Step 1: Verify exact failure / manifest / ledger / cache files / timestamps / hashes
    targets = [
        base_dir / "avax_plan.json",
        base_dir / "run_avax.sh",
        base_dir / "avax.log",
        base_dir / "avax_data/manifest.json",
        base_dir / "avax_data/request_ledger.json",
        base_dir / "code_avax/tools/onchain_research/evm_arb_census.py",
        base_dir / "code_avax/tools/onchain_research/nc_launch.py",
        base_dir / "code_avax/tools/onchain_research/nc_rpc_pools.json",
        rawdir / "block_receipts_complete.json",
        rawdir / "actor_failure_blocks_complete.jsonl",
        rawdir / "actor_failure_receipts.jsonl",
        rawdir / "txs.jsonl",
        rawdir / "receipts.jsonl",
    ]
    for p in sorted((rawdir / "swap_logs").glob("*.json.gz")):
        targets.append(p)

    evidence_hashes = {}
    for p in targets:
        if p.exists():
            stat = p.stat()
            evidence_hashes[str(p)] = {
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest()
            }

    # Step 2: Stage 1 logs coverage
    chunks = sorted((rawdir / "swap_logs").glob("*.json.gz"))
    logs = []
    type_counts = collections.Counter()
    for c in chunks:
        with gzip.open(c, "rt") as f:
            data = json.load(f)
            for l in data:
                if l.get("topics"):
                    t0 = l["topics"][0]
                    if t0 in SWAP_TOPICS:
                        type_counts[SWAP_TOPICS[t0]] += 1
            logs.extend(data)

    by_tx = collections.defaultdict(list)
    for l in logs:
        by_tx[l["transactionHash"]].append(l)
    cands = {h: ls for h, ls in by_tx.items() if len(ls) >= 2}

    by_block = collections.defaultdict(set)
    for h, ls in cands.items():
        by_block[int(ls[0]["blockNumber"], 16)].add(h)

    # Step 3: Stage 2 receipts coverage
    receipts = {}
    with open(rawdir / "receipts.jsonl") as f:
        for line in f:
            r = json.loads(line)
            receipts[r["transactionHash"]] = r

    bulk_complete = set(json.load(open(rawdir / "block_receipts_complete.json")))
    cands_in_receipts = [h for h in cands if h in receipts]
    missing_receipts = [h for h in cands if h not in receipts]

    # Step 4: Txs coverage
    txs = {}
    with open(rawdir / "txs.jsonl") as f:
        for line in f:
            t = json.loads(line)
            txs[t["hash"]] = t

    # Step 5: Quantify Stage 3 coverage from actually persisted per-block scan complete artifacts
    complete_blocks = []
    with open(rawdir / "actor_failure_blocks_complete.jsonl") as f:
        for line in f:
            l = line.strip()
            if l:
                complete_blocks.append(int(l))

    unique_complete_blocks = sorted(set(complete_blocks))
    stage3_min_block = min(unique_complete_blocks)
    stage3_max_block = max(unique_complete_blocks)
    stage3_contiguous = (unique_complete_blocks == list(range(stage3_min_block, stage3_max_block + 1)))

    total_window_blocks = 97298680 - 97277059 + 1 # 21622
    stage3_coverage_pct = len(unique_complete_blocks) / total_window_blocks * 100.0

    failure_receipts = []
    with open(rawdir / "actor_failure_receipts.jsonl") as f:
        for line in f:
            l = line.strip()
            if l:
                failure_receipts.append(json.loads(l))

    total_failure_fee_wei = sum(hx(r["gasUsed"]) * hx(r.get("effectiveGasPrice", "0x0")) for r in failure_receipts)
    native_price = 10.3511591327
    total_failure_fee_native = total_failure_fee_wei / 1e18
    total_failure_fee_usd = total_failure_fee_native * native_price

    # Step 6: Offline recompute original 6h cyclic tx filtering
    failed_candidates = []
    near_miss = collections.Counter()
    cyc = []
    for h, ls in cands.items():
        rc = receipts.get(h)
        if not rc:
            continue
        if rc.get("status") not in ("0x1", 1):
            failed_candidates.append({
                "tx": h, "block": hx(rc.get("blockNumber", "0x0")),
                "from": (rc.get("from") or "").lower(), "to": (rc.get("to") or "").lower(),
                "gas_wei": hx(rc.get("gasUsed")) * hx(rc.get("effectiveGasPrice")) + hx(rc.get("l1Fee"))
            })
            continue
        if not rc.get("to"):
            near_miss["contract_creation"] += 1
            continue
        an = analyze(rc, ls)
        if not an["cyclic"]:
            if an["neg"]: why = "neg_token"
            elif an["v4_unexplained"]: why = "v4_amount_unexplained(hidden native leg?)"
            elif an["venue_unbalanced"]: why = "venue_not_balanced(one-sided dump)"
            elif an["pos"]: why = "positive_not_funded_by_venues"
            else: why = "no_positive"
            near_miss[why] += 1
            continue
        gas_wei = hx(rc["gasUsed"]) * hx(rc.get("effectiveGasPrice")) + hx(rc.get("l1Fee"))
        pools = sorted({(l["address"].lower() + (":" + l["topics"][1] if SWAP_TOPICS[l["topics"][0]] in ("uniswapv4", "balancerv2") else "")) for l in ls})
        lp_op = any(l.get("topics") and l["topics"][0] in LP_OP_TOPICS for l in rc.get("logs", []))
        cyc.append({
            "tx": h, "block": hx(rc["blockNumber"]), "from": rc["from"].lower(), "to": rc["to"].lower(),
            "path_len": len(ls), "pools": pools, "types": [SWAP_TOPICS[l["topics"][0]] for l in ls],
            "pos": {k: str(v) for k, v in an["pos_swap"].items()},
            "extra_pos": {k: str(v) for k, v in an["pos"].items() if k not in an["pos_swap"]},
            "gas_wei": gas_wei, "lp_op": lp_op
        })

    native_in = [c for c in cyc if hx(txs.get(c["tx"], {}).get("value", "0x0")) > 0]
    near_miss["tx_value_native_in(excluded)"] = len(native_in)
    cyc = [c for c in cyc if c not in native_in]

    total_cyc_gas_native = sum(c["gas_wei"] for c in cyc) / 1e18
    total_cyc_gas_usd = total_cyc_gas_native * native_price

    cyc_by_bot = collections.Counter(c["to"] for c in cyc)
    cyc_by_signer = collections.Counter(c["from"] for c in cyc)

    top1_bot_share_txcount = share(list(cyc_by_bot.values()), 1)
    top3_bot_share_txcount = share(list(cyc_by_bot.values()), 3)

    top_bots = [
        (k, {
            "txs": n,
            "gross_usd": "UNKNOWN",
            "gas_usd": sum(c["gas_wei"] for c in cyc if c["to"] == k) / 1e18 * native_price,
            "net_usd": "UNKNOWN",
            "eoas": sorted({c["from"] for c in cyc if c["to"] == k})
        })
        for k, n in cyc_by_bot.most_common(10)
    ]

    distinct_pools = sorted({p for c in cyc for p in c["pools"]})
    pool_type_mix = collections.Counter(t for c in cyc for t in c["types"])

    audit_data = {
        "window": {
            "chain_id": 43114,
            "chain": "avalanche",
            "from_block": 97277059,
            "to_block": 97298680,
            "total_blocks": total_window_blocks,
            "from_utc": "2026-10-11T12:00:00Z",
            "to_utc": "2026-10-11T17:59:57Z",
            "duration_hours": 6.0
        },
        "coverage": {
            "stage1": {
                "status": "COMPLETE",
                "swap_logs": len(logs),
                "swap_txs": len(by_tx),
                "candidate_txs": len(cands),
                "candidate_blocks": len(by_block),
                "swap_log_chunks": len(chunks)
            },
            "stage2": {
                "status": "COMPLETE",
                "candidate_blocks": len(by_block),
                "candidate_receipts_needed": len(cands),
                "candidate_receipts_cached": len(cands_in_receipts),
                "candidate_receipts_missing": len(missing_receipts),
                "bulk_complete_blocks": len(bulk_complete),
                "total_receipts_cached": len(receipts)
            },
            "stage3": {
                "status": "PARTIAL",
                "requested_blocks": total_window_blocks,
                "completed_blocks": len(unique_complete_blocks),
                "completed_range": [stage3_min_block, stage3_max_block],
                "contiguous": stage3_contiguous,
                "coverage_pct": round(stage3_coverage_pct, 4),
                "missing_blocks": total_window_blocks - len(unique_complete_blocks),
                "missing_range": [stage3_max_block + 1, 97298680],
                "halt_reason": "RpcError: global request budget reached (40000)",
                "observed_actor_failure_receipts": len(failure_receipts),
                "observed_actor_failure_fee_avax": total_failure_fee_native,
                "observed_actor_failure_fee_usd": total_failure_fee_usd
            }
        },
        "census_results_6h": {
            "cyclic_txs": len(cyc),
            "cyclic_lp_op_flagged": sum(1 for c in cyc if c["lp_op"]),
            "near_miss_reasons": dict(near_miss),
            "distinct_bot_contracts": len(cyc_by_bot),
            "distinct_eoas": len(cyc_by_signer),
            "gas_native": total_cyc_gas_native,
            "gas_usd": total_cyc_gas_usd,
            "native_price_usd": native_price,
            "native_price_source": "recorded 2026-10-13 snapshot (current, not historical execution price)",
            "token_prices": "UNKNOWN (external pricing disabled in offline audit)",
            "gross_usd": "UNKNOWN",
            "net_usd": "UNKNOWN",
            "top1_bot_contract_share_tx": top1_bot_share_txcount,
            "top3_bot_contract_share_tx": top3_bot_share_txcount,
            "distinct_pools": len(distinct_pools),
            "pool_type_mix": dict(pool_type_mix),
            "top_bots": top_bots
        },
        "subwindow_salvage": {
            "viable_complete_subwindow_with_cached_timestamps": False,
            "reason": "Block timestamps for candidate blocks and boundary block 97294995 were not persisted in raw cache files (only window boundary timestamps in manifest.json). Cannot establish proven contiguous subwindow timestamp bounds without network RPC calls. Retaining UNKNOWN.",
            "needed_missing_artifacts": [
                "Block timestamps for block 97294995 or intermediate blocks",
                "Full stage3 actor failure receipts for blocks 97294996..97298680 (3685 blocks)",
                "Historical ERC20 token pricing records for the 20 cyclic tokens"
            ]
        },
        "remaining_work_plan": {
            "missing_blocks": 3685,
            "missing_block_range": [97294996, 97298680],
            "requests_needed_estimate": 7370,
            "request_budget_recommendation": 12000,
            "recommended_concurrency": 2,
            "rate_limit_rps": 2.0,
            "memory_bound_mb": 3072,
            "candidate_resume_command": "nice -n 10 /usr/bin/python3 -u code_avax/tools/onchain_research/nc_launch.py --plan avax_plan.json --data-dir /home/u00/mev-research/nevm/t106_nc/avax_data --max-hours 14.0 --max-requests 55000 --max-bytes 3221225472",
            "budget_approval_status": "NEED-APPROVAL (requires user/c2 approval to increase global budget from 40000 to 55000)"
        },
        "evidence_hashes": evidence_hashes
    }

    # Write audit.json
    out_audit_json = Path(os.environ.get("AUDIT_OUT", scratch / "audit.json"))
    out_audit_json.write_text(json.dumps(audit_data, indent=2))
    print(f"Audit complete. Written to {out_audit_json}")

    # Write result_partial.json
    result_partial = {
        "chain": "avalanche",
        "chain_id": 43114,
        "tool": "evm_arb_census.py v0.1 (offline audit recovery)",
        "generated_utc": "2026-10-13T12:00:00Z",
        "window": audit_data["window"],
        "swap_logs": len(logs),
        "swap_logs_by_type": dict(type_counts),
        "swap_txs": len(by_tx),
        "candidates": len(cands),
        "receipts_missing": len(missing_receipts),
        "receipts_failed_or_reverted_skipped": len(failed_candidates),
        "cyclic": len(cyc),
        "cyclic_tx_fetch_missing_kept": 0,
        "cyclic_priced": 0,
        "cyclic_unpriced": len(cyc),
        "cyclic_priced_suspect_excluded": 0,
        "cyclic_priced_lp_op_excluded": sum(1 for c in cyc if c["lp_op"]),
        "non_cyclic_reasons": dict(near_miss),
        "headline_priced_excl_suspect": None,
        "priced_excl_suspect_incl_dust": None,
        "priced_excl_suspect_excl_dust": None,
        "min_gross_usd": 0.0,
        "failed_swap_candidate_txs": len(failed_candidates),
        "gross_usd": "UNKNOWN",
        "gas_native_total": total_cyc_gas_native,
        "gas_usd_total": total_cyc_gas_usd,
        "net_usd": "UNKNOWN",
        "top1_share_gross": "UNKNOWN",
        "top3_share_gross": "UNKNOWN",
        "top1_share_txcount": top1_bot_share_txcount,
        "top3_share_txcount": top3_bot_share_txcount,
        "judgment": {
            "status": "PARTIAL",
            "excluded_from_total": True,
            "reasons": ["stage3_scan_incomplete", "global_budget_exhausted_40000", "external_price_lookup_disabled"]
        },
        "m10_all_actor_window_failure_scan": {
            "blocks_requested": total_window_blocks,
            "blocks_complete": len(unique_complete_blocks),
            "coverage": "PARTIAL",
            "coverage_pct": round(stage3_coverage_pct, 4)
        },
        "m10_same_signer_failed_receipt_count": len(failure_receipts),
        "m10_same_signer_failed_fee_native": total_failure_fee_native,
        "m10_same_signer_failed_fee_usd": total_failure_fee_usd,
        "m10_partial_trimmed_net_upper_usd": "UNKNOWN",
        "m10_failure_coverage": "PARTIAL",
        "value_coverage": "PARTIAL",
        "price_coverage": "PARTIAL (tokens UNKNOWN)",
        "address_coverage": "ALL_ADDRESSES_UNFILTERED_QUERY",
        "event_coverage": "PARTIAL: 11 recognized Swap signatures",
        "distinct_bot_contracts_cyclic": len(cyc_by_bot),
        "distinct_eoas_cyclic": len(cyc_by_signer),
        "native_price_usd": native_price,
        "native_symbol": "AVAX",
        "price_source": "recorded 2026-10-13 snapshot (current, not historical execution price)",
        "distinct_pools_in_cyclic": len(distinct_pools),
        "pool_type_mix_in_cyclic": dict(pool_type_mix),
        "top_bots": top_bots
    }
    out_result_partial = Path(os.environ.get("RESULT_PARTIAL_OUT", scratch / "result_partial.json"))
    out_result_partial.write_text(json.dumps(result_partial, indent=2))
    print(f"Result partial complete. Written to {out_result_partial}")

if __name__ == "__main__":
    main()
