#!/usr/bin/env python3
"""
Extracts candidate transactions with >= 2 swap events from archived segments in data/raw_capture/.
Saves candidates to data/observation/multi_swap_txs.json.
"""

import os
import sys
import json
from glob import glob
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.segment_io import iter_segment_files, open_segment_text

SWAP_TOPICS = {
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",  # univ3
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",  # univ4
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",  # pancake_v3
    "0x37e7f0db430edc9dd31bc66f25f8449353aa0818f503b906747dd8f286cd3802",  # pancake_infinity
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",  # univ2
}

def main():
    print("[+] Scanning data/raw_capture/ for multi-swap transactions...")
    raw_dir = ROOT / "data" / "raw_capture"
    segment_files = []
    if raw_dir.is_dir():
        for d in sorted(raw_dir.iterdir()):
            if d.is_dir():
                segment_files.extend(iter_segment_files(d))
    print(f"[+] Found {len(segment_files)} raw capture segment files.")

    tx_swaps = Counter()
    tx_meta = {}  # tx_hash -> {"block_number": b_num, "date": date_str, "swap_count": c}

    for idx, sf in enumerate(segment_files):
        with open_segment_text(sf) as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("method") != "eth_getLogs":
                        continue
                    payload = rec.get("payload_json", {})
                    logs = payload.get("result", [])
                    if not isinstance(logs, list):
                        continue
                    date_fallback = rec.get("received_utc", "")[:10] or "2026-09-23"
                    for l in logs:
                        topics = l.get("topics", [])
                        if topics and topics[0].lower() in SWAP_TOPICS:
                            tx_h = l.get("transactionHash", "").lower()
                            if tx_h:
                                tx_swaps[tx_h] += 1
                                if tx_h not in tx_meta:
                                    b_num = int(l.get("blockNumber", "0x0"), 16)
                                    tx_meta[tx_h] = {
                                        "block_number": b_num,
                                        "date": date_fallback
                                    }
                except Exception:
                    pass

        if (idx + 1) % 50 == 0 or (idx + 1) == len(segment_files):
            print(f"[+] Processed {idx + 1}/{len(segment_files)} segment files...")

    # Filter transactions with >= 2 swaps
    candidates_by_date = defaultdict(list)
    total_multi_swap = 0
    for tx_h, count in tx_swaps.items():
        if count >= 2:
            total_multi_swap += 1
            meta = tx_meta.get(tx_h, {"block_number": 0, "date": "2026-09-23"})
            meta["tx_hash"] = tx_h
            meta["swap_count"] = count
            candidates_by_date[meta["date"]].append(meta)

    print(f"[+] Total unique swap transactions: {len(tx_swaps)}")
    print(f"[+] Total multi-swap transactions (swaps >= 2): {total_multi_swap}")
    for d, items in sorted(candidates_by_date.items()):
        print(f"    {d}: {len(items)} transactions")

    out_file = ROOT / "data" / "observation" / "multi_swap_txs.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "total_multi_swap_count": total_multi_swap,
            "dates_breakdown": {d: len(items) for d, items in candidates_by_date.items()},
            "candidates_by_date": candidates_by_date,
        }, f)

    print(f"[✓] Saved candidate multi-swap transactions to {out_file}")

if __name__ == "__main__":
    main()
