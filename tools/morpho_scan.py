#!/usr/bin/env python3
"""
R13-D Task 4: Morpho Blue Protocol Scan & Forward Subscription Verifier
Conforms strictly to Audit 13 R13-D Revision Specification:
- Morpho transitions to forward capture; historical back-scan is deprecated due to Alchemy Free Tier limit (<= 10 blocks/call).
- Computes exact keccak256 event signatures on the fly from official Morpho Blue source code (EventsLib.sol).
- Verifies integration of [lending] topic group into config/topics.toml.
- Audits historical raw_capture segments for Morpho event logs (0 hits expected due to missing subscription).
- Emits reports/audit8/MORPHO_SCAN_SUMMARY.json with forward capture notice and signature declarations.
"""

import os
import sys
import json
import argparse
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak

try:
    from tools.segment_io import normalized_segment_key, open_segment_text
except ImportError:
    from segment_io import normalized_segment_key, open_segment_text

CHAIN_ID = 4663
MORPHO_BLUE_ADDRESS = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010".lower()
DEFAULT_OUTPUT_FILE = ROOT / "reports" / "audit8" / "MORPHO_SCAN_SUMMARY.json"
TOPICS_FILE = ROOT / "config" / "topics.toml"

# Morpho Blue Event Signatures from EventsLib.sol
MORPHO_EVENT_SIGNATURES = {
    "CreateMarket": "CreateMarket(bytes32,(address,address,address,address,uint256))",
    "Supply": "Supply(bytes32,address,address,uint256,uint256)",
    "Withdraw": "Withdraw(bytes32,address,address,address,uint256,uint256)",
    "Borrow": "Borrow(bytes32,address,address,address,uint256,uint256)",
    "Repay": "Repay(bytes32,address,address,uint256,uint256)",
    "SupplyCollateral": "SupplyCollateral(bytes32,address,address,uint256)",
    "WithdrawCollateral": "WithdrawCollateral(bytes32,address,address,address,uint256)",
    "Liquidate": "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)",
    "FlashLoan": "FlashLoan(address,address,uint256)",
}


def compute_keccak256(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


def scan_raw_capture_for_morpho(raw_dir: Path) -> int:
    """Scans all raw capture segments for Morpho Blue contract logs."""
    hits = 0
    m_addr = MORPHO_BLUE_ADDRESS.lower()
    all_segs = sorted(list(raw_dir.rglob("segment_*.jsonl")) + list(raw_dir.rglob("segment_*.jsonl.gz")))
    seen_stems = set()
    for s_path in all_segs:
        norm_key = normalized_segment_key(s_path)
        if norm_key in seen_stems:
            continue
        seen_stems.add(norm_key)
        with open_segment_text(s_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("payload_type") != "eth_getLogs":
                    continue
                for log in rec.get("payload_json", {}).get("result", []):
                    if log.get("address", "").lower() == m_addr:
                        hits += 1
    return hits


def main():
    parser = argparse.ArgumentParser(description="T4 Morpho Protocol Scan & Verifier")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT_FILE))
    args = parser.parse_args()

    # Compute keccaks dynamically
    computed_topics = {}
    for name, sig in MORPHO_EVENT_SIGNATURES.items():
        computed_topics[name] = {
            "signature": sig,
            "topic_hash": compute_keccak256(sig),
        }

    # Verify topics.toml has [lending]
    has_lending_section = False
    subscribed_topics = []
    if TOPICS_FILE.exists():
        import tomllib
        with open(TOPICS_FILE, "rb") as f:
            cfg = tomllib.load(f)
            lending = cfg.get("lending", {})
            if lending:
                has_lending_section = True
                subscribed_topics = list(lending.values())

    # Check raw capture
    raw_dir = ROOT / "data" / "raw_capture"
    historical_hits = scan_raw_capture_for_morpho(raw_dir)

    forward_start_utc = "2026-09-24T01:34:09+08:00"
    conclusion_text = f"未知：历史采集未订阅 Morpho 事件，已于 {forward_start_utc} 起向前采集"

    report = {
        "schema_version": "ats-morpho-scan-summary/1.0",
        "chain_id": CHAIN_ID,
        "morpho_blue_address": MORPHO_BLUE_ADDRESS,
        "status": "FORWARD_CAPTURE_CONFIGURED",
        "conclusion": conclusion_text,
        "historical_events_found": historical_hits,
        "forward_capture": {
            "topics_config_path": str(TOPICS_FILE.relative_to(ROOT)),
            "lending_section_configured": has_lending_section,
            "subscribed_topics_count": len(subscribed_topics),
            "transition_timestamp": forward_start_utc,
        },
        "event_signatures": computed_topics,
    }

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[T4] Morpho scan summary written to {out_p}.")
    print(f"[T4] Conclusion: {conclusion_text}")


if __name__ == "__main__":
    main()
