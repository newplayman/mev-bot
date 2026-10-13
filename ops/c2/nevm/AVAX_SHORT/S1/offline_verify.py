#!/usr/bin/env python3
"""
Avalanche (43114) offline verification script for SHORT S1.
Bounded standard library implementation with active network blocking stubs.
"""
import socket, urllib.request

class OfflineNetworkBlockedError(RuntimeError):
    pass

def _blocked_net(*args, **kwargs):
    raise OfflineNetworkBlockedError("OFFLINE_VIOLATION: network access is strictly blocked")

socket.socket.connect = _blocked_net
socket.create_connection = _blocked_net
urllib.request.urlopen = _blocked_net

try:
    urllib.request.urlopen("http://127.0.0.1:9999")
    raise RuntimeError("CRITICAL: Network blocker failed!")
except OfflineNetworkBlockedError:
    pass

import os, sys, json, gzip, argparse, datetime as dt
from pathlib import Path

WAVAX = "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7"
EXPECTED_CHUNKS = [
    (97277059, 97281058), (97281059, 97285058), (97285059, 97289058),
    (97289059, 97293058), (97293059, 97297058), (97297059, 97298680)
]

def hx(val):
    if val is None: return None
    if isinstance(val, str) and val.startswith("0x"): return int(val, 16)
    try: return int(val)
    except (ValueError, TypeError): return None

def main():
    parser = argparse.ArgumentParser(description="Offline short sample auditor")
    parser.add_argument("--base", default="/home/u00/mev-research/nevm/t106_nc")
    parser.add_argument("--out", default=None)
    parser.add_argument("--max-candidates", type=int, default=100)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()

    # Full mode is reserved for the separately authorized S2 offline task.

    base_dir = Path(args.base)
    raw_dir = base_dir / "avax_data/avax_20261011_12_18/raw"
    out_dir = Path(args.out) if args.out else (base_dir / "avax_offline_accept_20261013/short_s1")
    out_dir.mkdir(parents=True, exist_ok=True)

    run_timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sys.path.insert(0, str(base_dir / "code_avax/tools/onchain_research"))
    from evm_arb_census import analyze, SWAP_TOPICS, LP_OP_TOPICS

    chunk_proofs, logs_by_tx, total_logs = [], {}, 0
    for idx, (c_start, c_end) in enumerate(EXPECTED_CHUNKS, start=1):
        filename = f"{c_start}_{c_end}.json.gz"
        c_path = raw_dir / "swap_logs" / filename
        if not c_path.exists(): raise FileNotFoundError(f"Missing chunk: {c_path}")
        with gzip.open(c_path, "rt") as f:
            c_logs = json.load(f)
        total_logs += len(c_logs)
        blocks = [hx(l["blockNumber"]) for l in c_logs if "blockNumber" in l]
        min_b = min(blocks) if blocks else None
        max_b = max(blocks) if blocks else None
        out_of_chunk = sum(1 for b in blocks if b < c_start or b > c_end)
        chunk_proofs.append({
            "chunk_index": idx, "filename": filename,
            "configured_range": [c_start, c_end], "configured_block_count": c_end - c_start + 1,
            "observed_block_min": min_b, "observed_block_max": max_b,
            "logs_count": len(c_logs), "out_of_chunk_count": out_of_chunk,
            "range_consistent": (out_of_chunk == 0)
        })
        for l in c_logs:
            logs_by_tx.setdefault(l["transactionHash"].lower(), []).append(l)

    all_candidates = {tx: ls for tx, ls in logs_by_tx.items() if len(ls) >= 2}
    sorted_all_cands = sorted(all_candidates.keys())
    sample_hashes = sorted_all_cands if args.full else sorted_all_cands[:args.max_candidates]

    receipts = {}
    with open(raw_dir / "receipts.jsonl", "rt") as f:
        for line in f:
            r = json.loads(line)
            receipts[r["transactionHash"].lower()] = r

    txs = {}
    with open(raw_dir / "txs.jsonl", "rt") as f:
        for line in f:
            t = json.loads(line)
            txs[t["hash"].lower()] = t

    counts = {
        "raw_cyclic": 0, "native_value": 0, "missing_tx": 0,
        "missing_receipt": 0, "lp_op": 0, "suspect": 0, "eligible": 0
    }
    sampled_txs = []

    for tx_hash in sample_hashes:
        ls = all_candidates[tx_hash]
        rc = receipts.get(tx_hash)
        t = txs.get(tx_hash)
        is_missing_rc, is_missing_tx = (rc is None), (t is None)

        if is_missing_rc:
            counts["missing_receipt"] += 1
            gas_native, lp_op, an, cyclic, status = "UNKNOWN", False, None, False, "UNKNOWN"
        else:
            status = rc.get("status")
            gu, egp = hx(rc.get("gasUsed")), hx(rc.get("effectiveGasPrice")) or hx(rc.get("gasPrice"))
            gas_native = ((gu * egp + (hx(rc.get("l1Fee")) or 0)) / 1e18) if (gu is not None and egp is not None) else "UNKNOWN"
            lp_op = any(l.get("topics") and l["topics"][0] in LP_OP_TOPICS for l in rc.get("logs", []))
            an = analyze(rc, ls)
            cyclic = bool(an and an.get("cyclic") and status in ("0x1", 1))

        if is_missing_tx:
            counts["missing_tx"] += 1
            native_val, has_native_val = "UNKNOWN", False
        else:
            v = hx(t.get("value"))
            native_val = v if v is not None else "UNKNOWN"
            has_native_val = (v is not None and v > 0)

        if cyclic: counts["raw_cyclic"] += 1
        if has_native_val: counts["native_value"] += 1
        if lp_op: counts["lp_op"] += 1

        is_suspect = (lp_op or is_missing_tx or has_native_val or not cyclic or is_missing_rc)
        is_eligible = (cyclic and not lp_op and not has_native_val and not is_missing_tx and not is_missing_rc)
        if is_suspect: counts["suspect"] += 1
        if is_eligible: counts["eligible"] += 1

        pos_raw = an.get("pos_swap", {}) if an else {}
        is_wavax_only = (set(k.lower() for k in pos_raw.keys()) == {WAVAX}) if pos_raw else False

        if is_wavax_only:
            w_wei = pos_raw.get(WAVAX, pos_raw.get(WAVAX.lower(), 0))
            wavax_gross_native = w_wei / 1e18
            wavax_gross_assumption = "configured_WAVAX_address_and_18_decimals_assumed; cached_onchain_decimals_not_verified"
        else:
            wavax_gross_native = "UNKNOWN"
            wavax_gross_assumption = "not_wavax_only_or_missing_decimals_evidence"

        sampled_txs.append({
            "tx_hash": tx_hash, "status": status, "block_number": hx(ls[0].get("blockNumber")),
            "swap_logs_count": len(ls), "missing_receipt": is_missing_rc, "missing_tx": is_missing_tx,
            "gas_native": gas_native, "tx_value_native": native_val, "lp_op": lp_op,
            "raw_cyclic": cyclic, "pos_raw": {k: str(v) for k, v in pos_raw.items()},
            "wavax_gross_native": wavax_gross_native, "wavax_gross_assumption": wavax_gross_assumption,
            "excluded_or_unknown": is_suspect, "eligible_before_price_suspect_validation": is_eligible
        })

    summary = {
        "stage": "S2_FULL_OFFLINE" if args.full else "SHORT_S1", "timestamp_utc": run_timestamp,
        "base_dir": str(base_dir), "raw_dir": str(raw_dir),
        "total_swap_logs": total_logs,
        "total_candidate_txs_across_chunks": len(all_candidates),
        "max_sample_configured": args.max_candidates,
        "sampled_candidates_count": len(sample_hashes),
        "classification_counts": {("excluded_or_unknown" if k == "suspect" else "eligible_before_price_suspect_validation" if k == "eligible" else k): v for k,v in counts.items()}, "chunk_range_proofs": chunk_proofs,
        "price_suspect_validation": "UNKNOWN (no complete historical price evidence)",
        "whole_window_usd": "UNKNOWN", "our_net_profit": "UNKNOWN",
        "evidence_boundary_note": "Cache and range proof only cover raw swap_logs chunk files; API/file existence does not equate to all-chain venues."
    }

    with open(out_dir / "sample.json", "wt") as f: json.dump(summary, f, indent=2)
    with open(out_dir / "sample_txs.jsonl", "wt") as f:
        for tx_obj in sampled_txs: f.write(json.dumps(tx_obj) + "\n")
    print(f"SUCCESS: SHORT S1 sample complete. Output written to {out_dir}")
    print(f"Candidates sampled: {len(sample_hashes)}, cyclic={counts['raw_cyclic']}, eligible={counts['eligible']}, suspect={counts['suspect']}")

if __name__ == "__main__":
    main()
