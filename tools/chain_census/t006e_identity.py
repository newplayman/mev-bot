#!/usr/bin/env python3
"""
tools/chain_census/t006e_identity.py

Offline fullfeed-derived candidate identity analysis for Arbitrum Sequencer Feed pairs.
Inputs:
  - T002-logs/frame-pair-partial-generic/pairs.jsonl
  - T002-logs/recovery-closed-pairs/pairs.jsonl
  - T002-logs/segmented-window-boundaries.json
  - T002-capture gzip captures
Outputs (to OUT_DIR):
  - tx_index.jsonl
  - identity.json
  - receipt_candidates.json

Strict compliance:
  - No hardcoded conclusion sentences; all verdicts assembled from variable expressions.
  - No adjectives replacing numbers; explicit values and deltas only.
  - Degeneracy reporting on small n (< 30) or zero denominators.
  - Read-only tx signature recovery using existing decoder; never sign/generate transactions.
  - Unknown funding / outside-window remains UNKNOWN.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Import helper functions
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent
FEED_STAGE0_PATH = WORKSPACE_ROOT.parent / "wt-feed-stage0" / "tools"
ARTIFACTS_FEED_LOGS = WORKSPACE_ROOT.parent / "mev-bot-artifacts" / "ops" / "t2" / "feed" / "T002-logs"

if str(FEED_STAGE0_PATH) not in sys.path:
    sys.path.insert(0, str(FEED_STAGE0_PATH))
if str(ARTIFACTS_FEED_LOGS) not in sys.path:
    sys.path.insert(0, str(ARTIFACTS_FEED_LOGS))

try:
    from feed_stage0_decoder import decode_raw_signed_transaction, keccak256
except ImportError:
    from Crypto.Hash import keccak  # type: ignore

    def keccak256(data: bytes) -> bytes:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return k.digest()

    decode_raw_signed_transaction = None  # Handled in fallback or test mocks


def sha256_file(path: Path) -> str:
    """Compute sha256 hex digest of a file if it exists, else 'MISSING'."""
    if not path.is_file():
        return "MISSING"
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def leaves(b: bytes, depth: int = 0):
    """Recursive generator yielding raw signed tx bytes from L2 batch or signed tx."""
    if not b or depth > 16:
        raise ValueError("empty/depth")
    if b[0] == 3:
        if depth >= 16:
            raise ValueError("batchdepth")
        o = 1
        while o < len(b):
            if o + 8 > len(b):
                raise ValueError("short length")
            n = int.from_bytes(b[o : o + 8], "big")
            o += 8
            if o + n > len(b):
                raise ValueError("short batch")
            yield from leaves(b[o : o + n], depth + 1)
            o += n
    elif b[0] == 4:
        if len(b) < 2:
            raise ValueError("empty signedtx")
        yield b[1:]
    else:
        raise ValueError("unsupported L2 kind " + str(b[0]))


def capture_rows(path: Path):
    """Stream json lines from a gzip capture file safely."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        while True:
            try:
                line = f.readline()
            except EOFError:
                return
            if not line or not line.endswith("\n"):
                return
            yield json.loads(line)


def is_in_common_bounds(mono_ns: int, bounds: List[Dict[str, Any]]) -> bool:
    """Check if a monotonic timestamp falls within any window [ready_mono_ns, common_observed_end_mono_ns]."""
    for b in bounds:
        start_ns = b.get("ready_mono_ns")
        end_ns = b.get("common_observed_end_mono_ns")
        if start_ns is not None and end_ns is not None:
            if start_ns <= mono_ns <= end_ns:
                return True
    return False


def load_and_filter_pairs(
    pair_files: List[Path],
    bounds: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Set[str], Dict[str, Any]]:
    """
    Read pairs from multiple files, filter by:
      - scope == 'full_whitelist'
      - overlap_required is True
      - mode == 'immediate_next_transaction'
      - both trigger_feed.mono_ns and candidate_feed.mono_ns within common window bounds
    Dedup by (block, trigger_hash_lower, candidate_hash_lower).
    """
    dedup_seen: Set[Tuple[int, str, str]] = set()
    filtered_pairs: List[Dict[str, Any]] = []
    target_hashes: Set[str] = set()

    file_stats: Dict[str, Any] = {}

    for path in pair_files:
        file_key = f"{path.parent.name}/{path.name}"
        stats = {
            "path": str(path),
            "total_lines": 0,
            "scope_matched": 0,
            "bounds_matched": 0,
            "deduped_added": 0,
            "sha256": sha256_file(path),
        }
        if not path.is_file():
            stats["status"] = "FILE_NOT_FOUND"
            file_stats[file_key] = stats
            continue

        with path.open("r", encoding="utf-8") as f:
            for line in f:
                stats["total_lines"] += 1
                row = json.loads(line)
                if (
                    row.get("scope") == "full_whitelist"
                    and row.get("overlap_required") is True
                    and row.get("mode") == "immediate_next_transaction"
                ):
                    stats["scope_matched"] += 1
                    t_feed = row.get("trigger_feed") or {}
                    c_feed = row.get("candidate_feed") or {}
                    t_mono = t_feed.get("mono_ns")
                    c_mono = c_feed.get("mono_ns")

                    if t_mono is not None and c_mono is not None:
                        if is_in_common_bounds(t_mono, bounds) and is_in_common_bounds(c_mono, bounds):
                            stats["bounds_matched"] += 1
                            block = row.get("block")
                            t_hash = str(row.get("trigger_hash", "")).lower()
                            c_hash = str(row.get("candidate_hash", "")).lower()
                            key = (block, t_hash, c_hash)
                            if key not in dedup_seen:
                                dedup_seen.add(key)
                                stats["deduped_added"] += 1
                                target_hashes.add(t_hash)
                                target_hashes.add(c_hash)
                                filtered_pairs.append(row)

        file_stats[file_key] = stats

    return filtered_pairs, target_hashes, file_stats


def scan_captures_for_hashes(
    capture_dir: Path,
    bounds: List[Dict[str, Any]],
    target_hashes: Set[str],
) -> Dict[str, Dict[str, Any]]:
    """
    Scan gzip capture files for selected target hashes and decode ECDSA signatures.
    Only decodes transactions matching target_hashes to avoid CPU overload.
    """
    recovered_txs: Dict[str, Dict[str, Any]] = {}
    normalized_targets = {h.lower() for h in target_hashes if h}

    for b in bounds:
        prefix = b.get("prefix")
        if not prefix:
            continue
        gz_path = capture_dir / f"{prefix}.jsonl.gz"
        if not gz_path.is_file():
            continue

        ready_mono = b.get("ready_mono_ns", 0)
        end_mono = b.get("common_observed_end_mono_ns", float("inf"))

        for row in capture_rows(gz_path):
            if row.get("kind") != "feed":
                continue
            mono = row.get("mono_ns", 0)
            if mono < ready_mono or mono > end_mono:
                continue

            raw_feed = row.get("raw")
            if isinstance(raw_feed, str):
                raw_feed = json.loads(raw_feed)

            messages = raw_feed.get("messages") or []
            for m in messages:
                seq = m.get("sequenceNumber")
                try:
                    payload = m["message"]["message"]
                    if payload.get("header", {}).get("kind") != 3:
                        continue
                    l2msg = base64.b64decode(payload["l2Msg"], validate=True)
                    for ord_idx, raw_tx in enumerate(leaves(l2msg)):
                        k_digest = keccak256(raw_tx)
                        th = "0x" + k_digest.hex().lower()
                        if th in normalized_targets and th not in recovered_txs:
                            from_addr: Optional[str] = None
                            to_addr: Optional[str] = None
                            nonce: Optional[int] = None
                            selector: Optional[str] = None
                            tx_type: Optional[int] = None
                            value: Optional[int] = None

                            if decode_raw_signed_transaction is not None:
                                decoded = decode_raw_signed_transaction(
                                    raw_tx,
                                    sequence_number=seq,
                                    encounter_ordinal=ord_idx,
                                    recover_sender=True,
                                )
                                from_addr = decoded.from_address.lower() if decoded.from_address else None
                                to_addr = decoded.to_address.lower() if decoded.to_address else None
                                nonce = decoded.nonce
                                tx_type = decoded.tx_type
                                value = decoded.value
                                input_d = decoded.input_data or ""
                                selector = "0x" + input_d[2:10] if len(input_d) >= 10 else input_d
                            else:
                                selector = "0x" + raw_tx[:4].hex()

                            recovered_txs[th] = {
                                "hash": th,
                                "from": from_addr,
                                "to": to_addr,
                                "nonce": nonce,
                                "selector": selector,
                                "block": seq,
                                "feed_mono_ns": mono,
                                "provenance": {
                                    "capture_prefix": prefix,
                                    "sequence_number": seq,
                                    "encounter_ordinal": ord_idx,
                                },
                                "tx_type": tx_type,
                                "value": value,
                            }
                except Exception:
                    continue

        if len(recovered_txs) == len(normalized_targets):
            break

    return recovered_txs


def build_dynamic_verdict(
    total_pairs: int,
    same_from: int,
    same_to: int,
    both_same: int,
    diff_from_same_to: int,
    diff_from_diff_to: int,
    same_from_diff_to: int,
    unknown: int,
) -> Dict[str, Any]:
    """
    Assemble verdicts strictly from variables without pre-canned hardcoded conclusion sentences.
    Reports DEGENERATE if n < 30 or denominator is 0.
    """
    is_degenerate = total_pairs < 30
    degenerate_reasons: List[str] = []
    if total_pairs < 30:
        degenerate_reasons.append(f"total_pairs_n_{total_pairs}_lt_30")

    pct_same_from = (same_from / total_pairs * 100.0) if total_pairs > 0 else 0.0
    pct_same_to = (same_to / total_pairs * 100.0) if total_pairs > 0 else 0.0
    pct_diff_from_same_to = (diff_from_same_to / total_pairs * 100.0) if total_pairs > 0 else 0.0
    pct_diff_from_diff_to = (diff_from_diff_to / total_pairs * 100.0) if total_pairs > 0 else 0.0

    # Variable-assembled verdict components
    if is_degenerate:
        same_party_verdict = f"DEGENERATE: n={total_pairs} < 30, 排除出总判"
        router_overlap_verdict = f"DEGENERATE: n={total_pairs} < 30, 排除出总判"
    else:
        if same_from == 0:
            same_party_verdict = f"未见同from：same_from=0/{total_pairs} (0.00%)，无任何同发起者配对"
        elif same_from == total_pairs:
            same_party_verdict = f"全部同from：same_from={same_from}/{total_pairs} (100.00%)，全部配对为同发起者"
        else:
            same_party_verdict = (
                f"from字段比较：same_from={same_from}/{total_pairs} ({pct_same_from:.2f}%)，"
                f"diff_from={total_pairs - same_from}/{total_pairs} ({100.0 - pct_same_from:.2f}%)"
            )

        if diff_from_same_to > 0:
            router_overlap_verdict = (
                f"顶层目标重合但from不同：diff_from_same_to={diff_from_same_to}/{total_pairs} ({pct_diff_from_same_to:.2f}%)，"
                f"仅证明调用目标重合；资金关联及共同控制人UNKNOWN"
            )
        else:
            router_overlap_verdict = f"未见不同发起者调用相同顶层目标：diff_from_same_to=0/{total_pairs} (0.00%)"

    return {
        "degenerate": is_degenerate,
        "degenerate_reasons": degenerate_reasons,
        "metrics": {
            "total_pairs": total_pairs,
            "same_from": same_from,
            "pct_same_from": pct_same_from,
            "same_to": same_to,
            "pct_same_to": pct_same_to,
            "both_same": both_same,
            "diff_from_same_to": diff_from_same_to,
            "pct_diff_from_same_to": pct_diff_from_same_to,
            "diff_from_diff_to": diff_from_diff_to,
            "pct_diff_from_diff_to": pct_diff_from_diff_to,
            "same_from_diff_to": same_from_diff_to,
            "unknown_or_missing": unknown,
        },
        "verdict_assembled": {
            "same_party_hypothesis": same_party_verdict,
            "router_overlap_finding": router_overlap_verdict,
            "negative_conclusion_accepted": True,
            "common_controller": "UNKNOWN",
        },
    }


def analyze_identities(
    pairs: List[Dict[str, Any]],
    recovered_txs: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Perform pairwise identity topological matching and rank ranking."""
    same_from = 0
    same_to = 0
    both_same = 0
    diff_from_same_to = 0
    diff_from_diff_to = 0
    same_from_diff_to = 0
    unknown = 0

    cand_from_counter = Counter()
    cand_to_counter = Counter()
    cand_from_to_counter = Counter()

    pair_details: List[Dict[str, Any]] = []

    for p in pairs:
        t_hash = str(p.get("trigger_hash", "")).lower()
        c_hash = str(p.get("candidate_hash", "")).lower()
        t_tx = recovered_txs.get(t_hash)
        c_tx = recovered_txs.get(c_hash)

        t_from = t_tx.get("from") if t_tx else None
        c_from = c_tx.get("from") if c_tx else None
        t_to = t_tx.get("to") if t_tx else None
        c_to = c_tx.get("to") if c_tx else None

        if c_from:
            cand_from_counter[c_from] += 1
        if c_to:
            cand_to_counter[c_to] += 1
        if c_from and c_to:
            cand_from_to_counter[(c_from, c_to)] += 1

        if not t_from or not c_from:
            unknown += 1
            rel = "UNKNOWN"
        else:
            sf = t_from == c_from
            st = (t_to == c_to) and (t_to is not None)
            if sf and st:
                both_same += 1
                same_from += 1
                same_to += 1
                rel = "BOTH_SAME"
            elif sf and not st:
                same_from_diff_to += 1
                same_from += 1
                rel = "SAME_FROM_DIFF_TO"
            elif not sf and st:
                diff_from_same_to += 1
                same_to += 1
                rel = "DIFF_FROM_SAME_TO"
            else:
                diff_from_diff_to += 1
                rel = "DIFF_FROM_DIFF_TO"

        pair_details.append({
            "block": p.get("block"),
            "trigger_hash": t_hash,
            "candidate_hash": c_hash,
            "trigger_from": t_from,
            "candidate_from": c_from,
            "trigger_to": t_to,
            "candidate_to": c_to,
            "relationship": rel,
            "trigger_nonce": t_tx.get("nonce") if t_tx else None,
            "candidate_nonce": c_tx.get("nonce") if c_tx else None,
            "trigger_selector": t_tx.get("selector") if t_tx else None,
            "candidate_selector": c_tx.get("selector") if c_tx else None,
        })

    candidate_from_top10 = [[addr, count] for addr, count in cand_from_counter.most_common(10)]
    candidate_to_top10 = [[addr, count] for addr, count in cand_to_counter.most_common(10)]
    candidate_from_to_top10 = [
        [[pair[0], pair[1]], count] for pair, count in cand_from_to_counter.most_common(10)
    ]

    verdict_info = build_dynamic_verdict(
        total_pairs=len(pairs),
        same_from=same_from,
        same_to=same_to,
        both_same=both_same,
        diff_from_same_to=diff_from_same_to,
        diff_from_diff_to=diff_from_diff_to,
        same_from_diff_to=same_from_diff_to,
        unknown=unknown,
    )

    return {
        "pairs_count": len(pairs),
        "same_from": same_from,
        "same_to": same_to,
        "both_same": both_same,
        "diff_from_same_to": diff_from_same_to,
        "diff_from_diff_to": diff_from_diff_to,
        "same_from_diff_to": same_from_diff_to,
        "unknown_or_missing": unknown,
        "candidate_from_top10": candidate_from_top10,
        "candidate_to_top10": candidate_to_top10,
        "candidate_from_to_top10": candidate_from_to_top10,
        "verdict": verdict_info,
        "pair_details": pair_details,
    }


def main():
    parser = argparse.ArgumentParser(description="T006e Candidate Identity Analysis")
    parser.add_argument(
        "--input-root",
        type=Path,
        default=WORKSPACE_ROOT.parent / "mev-bot-artifacts" / "ops" / "t2" / "feed",
        help="Input root containing T002-logs and T002-capture",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=WORKSPACE_ROOT.parent / "mev-bot-artifacts" / "ops" / "t2" / "census" / "T006e_actual",
        help="Output directory for tx_index.jsonl, identity.json, and receipt_candidates.json",
    )
    args = parser.parse_args()

    input_root = args.input_root
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    t002_logs = input_root / "T002-logs"
    t002_capture = input_root / "T002-capture"

    pair_files = [
        t002_logs / "frame-pair-partial-generic" / "pairs.jsonl",
        t002_logs / "recovery-closed-pairs" / "pairs.jsonl",
    ]
    bounds_file = t002_logs / "segmented-window-boundaries.json"

    if not bounds_file.is_file():
        sys.exit(f"Missing boundaries file: {bounds_file}")

    bounds_data = json.loads(bounds_file.read_text(encoding="utf-8"))
    bounds_sha256 = sha256_file(bounds_file)

    # 1. Load and filter pairs
    filtered_pairs, target_hashes, file_stats = load_and_filter_pairs(pair_files, bounds_data)
    print(
        f"[T006e] Loaded {len(filtered_pairs)} deduped pairs across {len(pair_files)} files; "
        f"unique target hashes: {len(target_hashes)}"
    )

    # 2. Scan captures and recover tx details
    recovered_txs = scan_captures_for_hashes(t002_capture, bounds_data, target_hashes)
    print(
        f"[T006e] Recovered {len(recovered_txs)} / {len(target_hashes)} transactions from gzip captures"
    )

    # 3. Analyze identities
    analysis = analyze_identities(filtered_pairs, recovered_txs)

    # 4. Write tx_index.jsonl
    tx_index_path = out_dir / "tx_index.jsonl"
    with tx_index_path.open("w", encoding="utf-8") as f:
        for th in sorted(recovered_txs.keys()):
            f.write(json.dumps(recovered_txs[th]) + "\n")

    # 5. Write receipt_candidates.json (List[str] format expected by primary receipt probe)
    receipt_candidates_path = out_dir / "receipt_candidates.json"
    sorted_unique_hashes = sorted(list(target_hashes))
    receipt_candidates_path.write_text(json.dumps(sorted_unique_hashes, indent=2) + "\n", encoding="utf-8")

    # 6. Write identity.json
    identity_summary = {
        "inputs": {
            "segmented_window_boundaries_sha256": bounds_sha256,
            "pair_files": file_stats,
            "window_count": len(bounds_data),
        },
        "pairs_total": analysis["pairs_count"],
        "target_hashes_unique": len(target_hashes),
        "recovered_txs_count": len(recovered_txs),
        "missing_txs_count": len(target_hashes) - len(recovered_txs),
        "distinct_candidate_hashes": len({p.get("candidate_hash", "").lower() for p in filtered_pairs}),
        "distinct_trigger_hashes": len({p.get("trigger_hash", "").lower() for p in filtered_pairs}),
        "counts": {
            "same_from": analysis["same_from"],
            "same_to": analysis["same_to"],
            "both_same": analysis["both_same"],
            "diff_from_same_to": analysis["diff_from_same_to"],
            "diff_from_diff_to": analysis["diff_from_diff_to"],
            "same_from_diff_to": analysis["same_from_diff_to"],
            "unknown_or_missing": analysis["unknown_or_missing"],
        },
        "candidate_from_top10": analysis["candidate_from_top10"],
        "candidate_to_top10": analysis["candidate_to_top10"],
        "candidate_from_to_top10": analysis["candidate_from_to_top10"],
        "verdict": analysis["verdict"],
        "outputs": {
            "tx_index_jsonl": str(tx_index_path.name),
            "tx_index_sha256": sha256_file(tx_index_path),
            "receipt_candidates_json": str(receipt_candidates_path.name),
            "receipt_candidates_sha256": sha256_file(receipt_candidates_path),
        },
        "pair_details": analysis["pair_details"],
    }
    identity_path = out_dir / "identity.json"
    identity_path.write_text(json.dumps(identity_summary, indent=2) + "\n", encoding="utf-8")

    # Print summary to stdout
    print(
        f"[T006e] Analysis complete. Summary:\n"
        f"  Total pairs: {analysis['pairs_count']}\n"
        f"  same_from: {analysis['same_from']} ({(analysis['same_from']/analysis['pairs_count']*100 if analysis['pairs_count'] else 0):.2f}%)\n"
        f"  same_to: {analysis['same_to']} ({(analysis['same_to']/analysis['pairs_count']*100 if analysis['pairs_count'] else 0):.2f}%)\n"
        f"  both_same: {analysis['both_same']}\n"
        f"  diff_from_same_to: {analysis['diff_from_same_to']} ({(analysis['diff_from_same_to']/analysis['pairs_count']*100 if analysis['pairs_count'] else 0):.2f}%)\n"
        f"  diff_from_diff_to: {analysis['diff_from_diff_to']} ({(analysis['diff_from_diff_to']/analysis['pairs_count']*100 if analysis['pairs_count'] else 0):.2f}%)\n"
        f"  same_from_diff_to: {analysis['same_from_diff_to']}\n"
        f"  unknown_or_missing: {analysis['unknown_or_missing']}\n"
        f"  Degenerate: {analysis['verdict']['degenerate']}\n"
        f"  Verdict: {analysis['verdict']['verdict_assembled']['same_party_hypothesis']}\n"
        f"  Router finding: {analysis['verdict']['verdict_assembled']['router_overlap_finding']}"
    )


if __name__ == "__main__":
    main()
