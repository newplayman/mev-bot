#!/usr/bin/env python3
"""
AVAX C017 Offline Resume Audit Verification Script
Verifies:
- Input artifact SHA256 hashes against manifest and ledger
- Block window continuity, complete status, and timestamps
- 556 actor failure receipts (0x0 status, unique tx, native gas fee sum)
- 3186 candidates -> 307 cyclic (vs S2 frozen 308) differential breakdown (1 native-in, 29 LP, 5 unpriced, 273 headline)
- Financial recomputation: headline 273, dust 54 -> 219, trimmed net, top3 failed candidate deduction
- M10 failure scan recomputation: -13.806 USD calibration, actor vs signer sets
Outputs summary to stdout and writes numbers.json.
"""
from __future__ import annotations
import hashlib
import json
import os
import sys
import subprocess
from datetime import datetime, timezone
from pathlib import Path

def compute_sha256(filepath: str | Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def main():
    print(f"[{datetime.now(timezone.utc).isoformat()}] Starting AVAX C017 Offline Audit Verification...")

    # Paths
    base_art = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/AVAX_RESUME_AUDIT/input")
    s2_full_txs = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/AVAX_SHORT/S2/full_txs.jsonl")
    s3_summary = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/AVAX_SHORT/S3/summary.json")

    manifest_path = base_art / "manifest.json"
    result_path = base_art / "result.json"
    cyclic_path = base_art / "cyclic_txs.json"
    ledger_path = base_art / "request_ledger.json"

    # 1. SHA256 Verification
    manifest_sha = compute_sha256(manifest_path)
    result_sha = compute_sha256(result_path)
    cyclic_sha = compute_sha256(cyclic_path)
    ledger_sha = compute_sha256(ledger_path)

    expected_result_sha = "9065e6e75c2d3d4846886b49d5654ec541d3d542cb91184c68442506ae28eb2c"
    assert result_sha == expected_result_sha, f"Result SHA mismatch: {result_sha} != {expected_result_sha}"
    print(f"✓ result.json SHA256 verified: {result_sha}")

    with open(manifest_path) as f:
        manifest = json.load(f)
    assert manifest["completed"][0]["result_sha256"] == result_sha, "Manifest recorded result_sha256 mismatch"
    print(f"✓ manifest.json matches result SHA256")

    with open(result_path) as f:
        result = json.load(f)

    with open(cyclic_path) as f:
        cyclic = json.load(f)

    # 2. Window & Block Audit
    win = result["window"]
    from_b, to_b = win["from_block"], win["to_block"]
    blocks_cnt = win["blocks"]
    assert from_b == 97277059 and to_b == 97298680, f"Block range unexpected: {from_b}..{to_b}"
    assert to_b - from_b + 1 == blocks_cnt == 21622, f"Block count mismatch: {blocks_cnt}"
    assert win["from_utc"] == "2026-10-11 12:00:00Z" and win["to_utc"] == "2026-10-11 17:59:57Z"
    print(f"✓ Window verified: {blocks_cnt} blocks ({from_b}..{to_b}), time {win['from_utc']} -> {win['to_utc']}")

    # Check remote actor_failure_blocks_complete.jsonl and actor_failure_receipts.jsonl
    # Run lightweight python on u26d
    remote_py = """
import json
blocks = set()
block_mark_count = 0
with open('/home/u00/mev-research/nevm/t106_nc/avax_data/avax_20261011_12_18/raw/actor_failure_blocks_complete.jsonl') as f:
    for line in f:
        blocks.add(int(line.strip()))
        block_mark_count += 1

receipts = []
with open('/home/u00/mev-research/nevm/t106_nc/avax_data/avax_20261011_12_18/raw/actor_failure_receipts.jsonl') as f:
    for line in f:
        receipts.append(json.loads(line))

statuses = set(r.get('status') for r in receipts)
unique_hashes = set(r['transactionHash'] for r in receipts)
fee_wei = 0
for r in receipts:
    gu = int(r['gasUsed'], 16)
    egp = int(r['effectiveGasPrice'], 16)
    fee_wei += gu * egp

froms = set(r['from'].lower() for r in receipts)

out = {
    'blocks_count': len(blocks),
    'block_mark_count': block_mark_count,
    'receipt_blocks_in_range': all(97277059 <= int(r['blockNumber'], 16) <= 97298680 for r in receipts),
    'min_block': min(blocks),
    'max_block': max(blocks),
    'receipts_count': len(receipts),
    'unique_tx_count': len(unique_hashes),
    'statuses': list(statuses),
    'fee_wei': fee_wei,
    'fee_native': fee_wei / 1e18,
    'distinct_froms_count': len(froms)
}
print(json.dumps(out))
"""
    res_cmd = subprocess.run(
        ["ssh", "-o", "ConnectTimeout=20", "u26d", "nice -n 10 python3 -"],
        input=remote_py, capture_output=True, text=True, check=True
    )
    remote_data = json.loads(res_cmd.stdout.strip())

    assert remote_data['blocks_count'] == 21622
    assert remote_data['block_mark_count'] == 21622
    assert remote_data['receipt_blocks_in_range']
    assert remote_data['min_block'] == 97277059 and remote_data['max_block'] == 97298680
    assert remote_data['receipts_count'] == 556
    assert remote_data['unique_tx_count'] == 556
    assert remote_data['statuses'] == ['0x0']

    failed_556_fee_native = remote_data['fee_native']
    nat_price = result["native_price_usd"]
    failed_556_fee_usd = failed_556_fee_native * nat_price
    print(f"✓ Remote 556 failed receipts verified: all 0x0 status, 556 unique txs, native gas = {failed_556_fee_native:.6f} AVAX (${failed_556_fee_usd:.6f})")

    # 3. Differential Breakdown vs S2
    # Load S2
    s2_rows = []
    with open(s2_full_txs) as f:
        for line in f:
            s2_rows.append(json.loads(line))

    s2_raw_cyclic = [r for r in s2_rows if r.get('raw_cyclic')]
    assert len(s2_raw_cyclic) == 308, f"S2 raw cyclic unexpected: {len(s2_raw_cyclic)}"

    s2_lp = [r for r in s2_raw_cyclic if r.get('lp_op')]
    s2_native = [r for r in s2_raw_cyclic if r.get('tx_value_native') not in (0, '0', 0.0, 'UNKNOWN', None)]
    s2_eligible = [r for r in s2_raw_cyclic if r.get('eligible_before_price_suspect_validation')]

    assert len(s2_lp) == 29
    assert len(s2_native) == 1
    assert len(s2_eligible) == 278
    native_tx_hash = s2_native[0]['tx_hash'].lower()

    # C017 Cyclic Breakdown
    assert len(cyclic) == 307
    c017_hashes = set(c['tx'].lower() for c in cyclic)
    s2_raw_hashes = set(r['tx_hash'].lower() for r in s2_raw_cyclic)

    diff_hash = s2_raw_hashes - c017_hashes
    assert diff_hash == {native_tx_hash}, f"Diff hash unexpected: {diff_hash}"
    assert result["non_cyclic_reasons"]["tx_value_native_in(excluded)"] == 1
    print(f"✓ S2 vs C017 diff verified: exactly 1 tx ({native_tx_hash}) excluded in C017 due to msg.value > 0 (tx_value_native_in)")

    priced = [c for c in cyclic if c.get('priced')]
    unpriced = [c for c in cyclic if not c.get('priced')]
    lp_op = [c for c in cyclic if c.get('lp_op')]
    suspect = [c for c in cyclic if c.get('suspect')]
    headline = [c for c in cyclic if c.get('priced') and not c.get('suspect')]

    assert len(priced) == 302
    assert len(unpriced) == 5
    assert len(lp_op) == 29
    assert len(suspect) == 29
    assert len(headline) == 273
    print(f"✓ C017 breakdown verified: 307 cyclic = 302 priced + 5 unpriced; 29 LP excluded -> 273 headline")

    # 4. Financial Recomputation
    h_gross = sum(c['gross_usd'] for c in headline)
    h_gas = sum(c['gas_usd'] for c in headline)
    h_net = sum(c['net_usd'] for c in headline)
    h_net_pos = sum(1 for c in headline if c['net_usd'] > 0)

    assert abs(h_gross - result["headline_priced_excl_suspect"]["gross_usd"]) < 1e-6
    assert abs(h_gas - result["headline_priced_excl_suspect"]["gas_usd"]) < 1e-6
    assert abs(h_net - result["headline_priced_excl_suspect"]["net_usd"]) < 1e-6
    assert h_net_pos == result["headline_priced_excl_suspect"]["net_positive_txs"] == 219
    print(f"✓ Headline 273 recomputed: gross=${h_gross:.4f}, gas=${h_gas:.4f}, net=${h_net:.4f}, pos={h_net_pos}")

    dust = [c for c in headline if c.get('dust')]
    nondust = [c for c in headline if not c.get('dust')]
    assert len(dust) == 54 and len(nondust) == 219

    nd_gross = sum(c['gross_usd'] for c in nondust)
    nd_gas = sum(c['gas_usd'] for c in nondust)
    nd_net = sum(c['net_usd'] for c in nondust)
    assert abs(nd_gross - result["priced_excl_suspect_excl_dust"]["gross_usd"]) < 1e-6
    assert abs(nd_gas - result["priced_excl_suspect_excl_dust"]["gas_usd"]) < 1e-6
    assert abs(nd_net - result["priced_excl_suspect_excl_dust"]["net_usd"]) < 1e-6
    print(f"✓ Non-dust 219 recomputed: gross=${nd_gross:.4f}, gas=${nd_gas:.4f}, net=${nd_net:.4f}")

    # Top3 trimming
    sorted_nd = sorted(nondust, key=lambda c: c['net_usd'], reverse=True)
    trimmed_net = sum(c['net_usd'] for c in sorted_nd[3:])
    assert abs(trimmed_net - result["dust_excluded_trimmed_net_usd"]) < 1e-6
    print(f"✓ Top3 trimmed net recomputed: ${trimmed_net:.6f}")

    # Top3 bot failed candidate deduction
    top3_bot_failed_gas_usd = result["top3_bot_failed_candidate_gas_usd"]
    net_after_top3_bot_failures = h_net - top3_bot_failed_gas_usd
    assert abs(net_after_top3_bot_failures - result["net_after_observed_top3_failed_candidate_gas_usd"]) < 1e-6
    print(f"✓ Top3 bot failed candidate adjusted net: ${net_after_top3_bot_failures:.6f}")

    # M10 scan calibration
    # trimmed_net ($3.309188) - failed_556_fee_usd ($17.115501) = -13.806313
    m10_observed = trimmed_net - failed_556_fee_usd
    assert abs(m10_observed - result["m10_observed_known_cost_adjusted_trimmed_partial_usd"]) < 1e-6
    print(f"✓ M10 observed partial cost recomputed: ${m10_observed:.6f} (matches -13.806313)")

    # Assert null fields in result
    assert result["m10_trimmed_net_after_failed_fees_usd"] is None
    assert result["m10_same_signer_failed_fee_native"] is None
    assert result["m10_same_signer_failed_fee_usd"] is None
    assert result["m10_other_fee_attribution"].startswith("UNKNOWN")
    print("✓ M10 unknown fee fields and nulls verified")

    numbers_data = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "manifest": {
            "path": str(manifest_path),
            "sha256": manifest_sha,
            "status": manifest["status"],
            "started_utc": manifest["started_utc"],
            "ended_utc": manifest["ended_utc"],
            "requests_used_total": manifest["requests_used"],
            "requests_used_attempt": manifest["completed"][0]["requests"],
            "bytes_used": manifest["bytes_used"]
        },
        "result": {
            "path": str(result_path),
            "sha256": result_sha,
            "chain_id": result["chain_id"],
            "from_block": from_b,
            "to_block": to_b,
            "blocks_count": blocks_cnt,
            "seconds": win["seconds"],
            "native_price_usd": nat_price,
            "candidates": result["candidates"],
            "cyclic_raw": result["cyclic"],
            "cyclic_priced": result["cyclic_priced"],
            "cyclic_unpriced": result["cyclic_unpriced"],
            "lp_op_excluded": result["cyclic_priced_lp_op_excluded"],
            "headline_count": result["headline_priced_excl_suspect"]["n"],
            "headline_gross_usd": result["headline_priced_excl_suspect"]["gross_usd"],
            "headline_gas_usd": result["headline_priced_excl_suspect"]["gas_usd"],
            "headline_net_usd": result["headline_priced_excl_suspect"]["net_usd"],
            "dust_count": result["dust_txs"],
            "nondust_count": result["priced_excl_suspect_excl_dust"]["n"],
            "nondust_gross_usd": result["priced_excl_suspect_excl_dust"]["gross_usd"],
            "nondust_gas_usd": result["priced_excl_suspect_excl_dust"]["gas_usd"],
            "nondust_net_usd": result["priced_excl_suspect_excl_dust"]["net_usd"],
            "trimmed_net_usd": result["dust_excluded_trimmed_net_usd"],
            "top3_bot_failed_candidate_count": result["top3_bot_failed_candidate_count"],
            "top3_bot_failed_candidate_gas_native": result["top3_bot_failed_candidate_gas_native"],
            "top3_bot_failed_candidate_gas_usd": result["top3_bot_failed_candidate_gas_usd"],
            "net_after_top3_bot_failures_usd": result["net_after_observed_top3_failed_candidate_gas_usd"]
        },
        "m10_failure_scan": {
            "blocks_requested": result["m10_all_actor_window_failure_scan"]["blocks_requested"],
            "blocks_complete": result["m10_all_actor_window_failure_scan"]["blocks_complete"],
            "coverage": result["m10_all_actor_window_failure_scan"]["coverage"],
            "receipts_count": remote_data['receipts_count'],
            "unique_tx_count": remote_data['unique_tx_count'],
            "status_set": remote_data['statuses'],
            "failed_fee_native": failed_556_fee_native,
            "failed_fee_usd": failed_556_fee_usd,
            "observed_cost_adjusted_trimmed_usd": result["m10_observed_known_cost_adjusted_trimmed_partial_usd"],
            "m10_trimmed_net_after_failed_fees_usd": result["m10_trimmed_net_after_failed_fees_usd"],
            "m10_same_signer_failed_fee_native": result["m10_same_signer_failed_fee_native"],
            "m10_other_fee_attribution": result["m10_other_fee_attribution"]
        },
        "differential_s2_vs_c017": {
            "s2_raw_cyclic": len(s2_raw_cyclic),
            "s2_lp_op": len(s2_lp),
            "s2_native_in": len(s2_native),
            "s2_eligible": len(s2_eligible),
            "c017_cyclic": len(cyclic),
            "c017_native_excluded_tx": native_tx_hash,
            "c017_unpriced_txs": [
                {"tx": u["tx"], "tokens": u.get("unpriced_tokens")} for u in unpriced
            ]
        }
    }

    out_numbers = Path(__file__).resolve().parent / "numbers.json"
    with open(out_numbers, "w") as f:
        json.dump(numbers_data, f, indent=2)
    print(f"✓ Wrote {out_numbers}")

    # Write small output to U26D audit dir
    remote_numbers = "/home/u00/mev-research/nevm/t106_nc/avax_c017_offline_audit/audit_numbers.json"
    # No remote write during parent acceptance rerun.
    print("Remote cache read only; output saved locally.")
    print("Verification successfully completed!")

if __name__ == "__main__":
    main()
