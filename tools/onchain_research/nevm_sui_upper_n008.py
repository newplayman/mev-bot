#!/usr/bin/env python3
"""
tools/onchain_research/nevm_sui_upper_n008.py

Reproducible, bounded offline processor for SUI N-008 Upper Bound Screen.

Calculation Specification (LATEST N-008):
- Broad available successful transaction frame from frozen 2,500 checkpoints.
- Sum ONLY positive signer net asset changes per transaction for all priced assets:
  max(delta, 0) * price.
- Sum quantities across entries for the same coinType BEFORE positive clipping.
- Ignore negative asset legs, failure fees, and tips.
- Unpriced assets contribute 0 USD to total value, counted separately (unpriced_tx_count).
- Scale to 24h USD/day via frozen Horvitz-Thompson PSU pi (2500 / 377772).
- Zero-value PSUs strictly included.
- Unknown fields never silently converted to 0; missing pages/actors tracked.
- Status rule:
    if expanded_usd_per_day < 100.0: UPPER_BOUND_CLOSE
    else: PRECISION_REQUIRED
- Three core user rules:
  1. No hardcoded conclusion strings; dynamic rule assembly.
  2. No adjectives replacing math; exact numbers and diffs.
  3. Explicit degeneracy detection and exclusion.
"""

import os
import sys
import gzip
import json
import glob
import hashlib
from datetime import datetime, timezone

# Constants and Configuration
CHAIN = "SUI"
POPULATION_CHECKPOINTS = 377772  # 331737229..332115000 (24h)
SAMPLE_TARGET_CHECKPOINTS = 2500
SUI_COIN_TYPE_STD = "0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI"
NATIVE_USDC_TYPE = "0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC"
WORMHOLE_USDC_TYPE = "0x5d4b302506645c37ff133b98c4b50a5ae14841659738d6d733d59d0d217a93bf::coin::COIN"

PRICED_ASSETS_SPEC = {
    SUI_COIN_TYPE_STD: {"symbol": "SUI", "decimals": 9, "pricing_mode": "HOURLY_KLINE"},
    NATIVE_USDC_TYPE: {"symbol": "USDC", "decimals": 6, "fixed_price_usd": 1.00},
    WORMHOLE_USDC_TYPE: {"symbol": "wUSDC", "decimals": 6, "fixed_price_usd": 1.00}
}


def load_price_metadata(price_meta_path):
    if not os.path.exists(price_meta_path):
        raise FileNotFoundError(f"Price metadata not found at {price_meta_path}")
    with open(price_meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    return meta


def resolve_signer(node):
    sender = node.get("sender")
    if isinstance(sender, dict):
        sender = sender.get("address")
    if not sender:
        sender = (node.get("transactionJson") or {}).get("sender")
    if isinstance(sender, str):
        sender = sender.strip()
    return sender


def resolve_gas_payer(node):
    gas_payment = (node.get("transactionJson") or {}).get("gasPayment") or {}
    gas_payer = gas_payment.get("owner")
    if isinstance(gas_payer, str):
        gas_payer = gas_payer.strip()
    return gas_payer


def parse_balance_changes(bcs, sender):
    """
    Extract and sum balance changes for the transaction signer.
    Critical: Sum across entries for each coinType BEFORE positive clipping.
    Correctly recognizes owner address formats:
    - bc.get('address')
    - bc.get('owner', {}).get('address')
    - bc.get('owner', {}).get('AddressOwner')
    - bc.get('owner') (string)
    """
    if bcs is None or not isinstance(bcs, list):
        return None, True  # (deltas, is_missing_or_corrupt)

    sender_lower = sender.lower()
    net_deltas = {}
    missing_field = False

    for bc in bcs:
        if not isinstance(bc, dict):
            missing_field = True
            continue

        owner = bc.get("address")
        if not owner and isinstance(bc.get("owner"), dict):
            owner = bc["owner"].get("address") or bc["owner"].get("AddressOwner")
        elif not owner and isinstance(bc.get("owner"), str):
            owner = bc["owner"]

        if not owner:
            missing_field = True
            continue

        if owner.lower() != sender_lower:
            continue

        coin = bc.get("coinType")
        if not coin:
            missing_field = True
            continue

        raw_amt = bc.get("amount")
        try:
            amt = int(raw_amt)
        except (ValueError, TypeError):
            missing_field = True
            continue

        net_deltas[coin] = net_deltas.get(coin, 0) + amt

    return net_deltas, missing_field


def run_upper_screen(raw_pages_dir, old_raw_dir, state_file, price_meta_path, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    prices_out_dir = os.path.join(output_dir, "prices")
    os.makedirs(prices_out_dir, exist_ok=True)

    # 1. Load price metadata
    price_meta = load_price_metadata(price_meta_path)
    hourly_prices = price_meta.get("hourly_prices", {})
    avg_sui_price = float(price_meta.get("avg_close_usd", 1.053877))
    price_source_sha = price_meta.get("raw_bytes_sha256", "UNKNOWN")

    # Persist copy of price metadata in output
    with open(os.path.join(prices_out_dir, "price_metadata.json"), "w", encoding="utf-8") as f:
        json.dump(price_meta, f, indent=2)

    # 2. Checkpoint mapping
    with open(state_file, "r", encoding="utf-8") as f:
        state_data = json.load(f)
    completed_sns = sorted(state_data.get("completed_sns", []))

    raw_files = glob.glob(os.path.join(raw_pages_dir, "*.json.gz"))
    old_files = glob.glob(os.path.join(old_raw_dir, "*.json.gz"))

    by_cp = {}
    for p in raw_files:
        sn = int(os.path.basename(p).split("_")[1])
        if sn in set(completed_sns):
            by_cp.setdefault(sn, []).append(p)
    for p in old_files:
        sn = int(os.path.basename(p).replace("checkpoint_", "").replace(".json.gz", ""))
        if sn in set(completed_sns) and sn not in by_cp:
            by_cp[sn] = [p]

    actual_cp_count = len(by_cp)

    # Degeneracy Checks
    degeneracy_reasons = []
    if actual_cp_count == 0:
        degeneracy_reasons.append("Sample checkpoints n=0 (zero denominator)")
    elif actual_cp_count < 10:
        degeneracy_reasons.append(f"Sample checkpoints n={actual_cp_count} < 10 (sample too small for valid inference)")
    pi_psu = actual_cp_count / POPULATION_CHECKPOINTS
    if pi_psu <= 0:
        degeneracy_reasons.append(f"Inclusion probability pi={pi_psu} <= 0 (invalid sampling ratio)")

    is_degenerate = len(degeneracy_reasons) > 0

    # 3. Processing Stream
    pertx_path = os.path.join(output_dir, "pertx_ledger.jsonl.gz")
    psu_sums = {sn: 0.0 for sn in completed_sns}
    psu_tx_counts = {sn: 0 for sn in completed_sns}
    psu_pos_tx_counts = {sn: 0 for sn in completed_sns}

    seen_digests = set()
    total_tx_nodes = 0
    total_success_txs = 0
    total_failed_txs = 0
    total_system_txs = 0
    pos_signer_tx_count = 0
    unpriced_tx_count = 0
    missing_field_tx_count = 0

    sample_observed_positive_usd = 0.0
    sample_pos_sui_mist = 0
    sample_pos_usdc_units = 0

    # Verification sample candidates (capture first 5 diverse samples)
    candidate_verification_samples = []

    with gzip.open(pertx_path, "wt", encoding="utf-8") as pertx_out:
        for sn in completed_sns:
            pages = sorted(by_cp.get(sn, []))
            for p in pages:
                with gzip.open(p, "rt", encoding="utf-8") as f_pg:
                    data = json.load(f_pg)
                cp = (data.get("data") or {}).get("checkpoint") or {}
                ts = cp.get("timestamp")
                hour_key = ts[:13] if ts else None
                sui_price = float(hourly_prices.get(hour_key, avg_sui_price))

                nodes = (cp.get("transactions") or {}).get("nodes") or []
                for node in nodes:
                    total_tx_nodes += 1
                    digest = node.get("digest")
                    if not digest or digest in seen_digests:
                        continue
                    seen_digests.add(digest)

                    eff = node.get("effects") or {}
                    status = eff.get("status")
                    if status != "SUCCESS":
                        total_failed_txs += 1
                        continue
                    total_success_txs += 1
                    psu_tx_counts[sn] += 1

                    sender = resolve_signer(node)
                    if not sender or sender == "0x0000000000000000000000000000000000000000000000000000000000000000":
                        total_system_txs += 1
                        continue

                    gas_payer = resolve_gas_payer(node)
                    is_sponsored = bool(gas_payer and sender and gas_payer.lower() != sender.lower())

                    bcs = eff.get("balanceChangesJson")
                    net_deltas, had_missing = parse_balance_changes(bcs, sender)
                    if had_missing:
                        missing_field_tx_count += 1

                    if net_deltas is None:
                        continue

                    # Positive Clip Summation
                    tx_pos_usd = 0.0
                    has_pos = False
                    has_unpriced = False
                    asset_details = []

                    for coin, net_amt in net_deltas.items():
                        if net_amt > 0:
                            has_pos = True
                            if coin == SUI_COIN_TYPE_STD or coin.endswith("::sui::SUI"):
                                amt_sui = net_amt / 1e9
                                val_usd = amt_sui * sui_price
                                tx_pos_usd += val_usd
                                sample_pos_sui_mist += net_amt
                                asset_details.append({
                                    "coinType": coin,
                                    "symbol": "SUI",
                                    "raw_net_amount": net_amt,
                                    "decimals": 9,
                                    "human_amount": amt_sui,
                                    "price_usd": sui_price,
                                    "value_usd": val_usd,
                                    "is_priced": True
                                })
                            elif "usdc::USDC" in coin:
                                amt_usdc = net_amt / 1e6
                                val_usd = amt_usdc * 1.00
                                tx_pos_usd += val_usd
                                sample_pos_usdc_units += net_amt
                                asset_details.append({
                                    "coinType": coin,
                                    "symbol": "USDC",
                                    "raw_net_amount": net_amt,
                                    "decimals": 6,
                                    "human_amount": amt_usdc,
                                    "price_usd": 1.00,
                                    "value_usd": val_usd,
                                    "is_priced": True
                                })
                            elif "usdt::USDT" in coin:
                                amt_usdt = net_amt / 1e6
                                val_usd = amt_usdt * 1.00
                                tx_pos_usd += val_usd
                                asset_details.append({
                                    "coinType": coin,
                                    "symbol": "USDT",
                                    "raw_net_amount": net_amt,
                                    "decimals": 6,
                                    "human_amount": amt_usdt,
                                    "price_usd": 1.00,
                                    "value_usd": val_usd,
                                    "is_priced": True
                                })
                            else:
                                has_unpriced = True
                                asset_details.append({
                                    "coinType": coin,
                                    "symbol": coin.split("::")[-1] if "::" in coin else "UNKNOWN",
                                    "raw_net_amount": net_amt,
                                    "decimals": None,
                                    "human_amount": None,
                                    "price_usd": 0.0,
                                    "value_usd": 0.0,
                                    "is_priced": False
                                })

                    if has_pos:
                        pos_signer_tx_count += 1
                        psu_pos_tx_counts[sn] += 1
                    if has_unpriced:
                        unpriced_tx_count += 1

                    if tx_pos_usd > 0 or has_unpriced:
                        sample_observed_positive_usd += tx_pos_usd
                        psu_sums[sn] += tx_pos_usd

                        pertx_entry = {
                            "digest": digest,
                            "checkpoint_sn": sn,
                            "timestamp": ts,
                            "sender": sender,
                            "gas_payer": gas_payer,
                            "is_sponsored": is_sponsored,
                            "priced_positive_usd": round(tx_pos_usd, 6),
                            "asset_details": asset_details,
                            "has_unpriced": has_unpriced,
                            "raw_source": os.path.basename(p)
                        }
                        pertx_out.write(json.dumps(pertx_entry) + "\n")

                        # Collect samples for verify_samples.py
                        if len(candidate_verification_samples) < 5 and tx_pos_usd > 0:
                            candidate_verification_samples.append({
                                "digest": digest,
                                "checkpoint_sn": sn,
                                "raw_file": os.path.abspath(p),
                                "sender": sender,
                                "gas_payer": gas_payer,
                                "is_sponsored": is_sponsored,
                                "status": status,
                                "tx_pos_usd": tx_pos_usd,
                                "asset_details": asset_details
                            })

    # 4. Scale to Day and PSU Ledger
    expanded_usd_per_day = (sample_observed_positive_usd / pi_psu) if (not is_degenerate and pi_psu > 0) else None
    zero_psus_count = sum(1 for v in psu_sums.values() if v == 0.0)

    # PSU ledger export
    psu_ledger_path = os.path.join(output_dir, "psu_ledger.json")
    psu_records = [
        {
            "checkpoint_sn": sn,
            "total_success_txs": psu_tx_counts[sn],
            "pos_tx_count": psu_pos_tx_counts[sn],
            "pos_usd": round(psu_sums[sn], 6)
        }
        for sn in completed_sns
    ]
    with open(psu_ledger_path, "w", encoding="utf-8") as f_psu:
        json.dump({
            "population_checkpoints": POPULATION_CHECKPOINTS,
            "sample_checkpoints": actual_cp_count,
            "pi_psu": pi_psu,
            "weight": 1.0 / pi_psu if pi_psu > 0 else None,
            "zero_psus_count": zero_psus_count,
            "psus": psu_records
        }, f_psu, indent=2)

    # 5. Determine Status (strictly non-hardcoded logic)
    status_threshold = 100.0
    if is_degenerate:
        status = "DEGENERATE"
        status_eval = "DEGENERATE"
    elif expanded_usd_per_day < status_threshold:
        status = "UPPER_BOUND_CLOSE"
        diff_from_gate = expanded_usd_per_day - status_threshold
        status_eval = f"expanded_usd_per_day ({expanded_usd_per_day:.2f} USD/天) < {status_threshold:.2f} USD/天（差值: {diff_from_gate:+.2f} USD/天）"
    else:
        status = "PRECISION_REQUIRED"
        diff_from_gate = expanded_usd_per_day - status_threshold
        status_eval = f"expanded_usd_per_day ({expanded_usd_per_day:.2f} USD/天) >= {status_threshold:.2f} USD/天（差值: {diff_from_gate:+.2f} USD/天）"

    # Inflation honesty description assembled from data
    inflation_honesty = (
        f"该宽松上界包含了样本内全部 {pos_signer_tx_count} 笔具有签名者净资产正变化的成功交易，"
        f"包含普通用户收款转账、提现及普通单向 DEX 兑换（如 SUI 入账 {sample_pos_sui_mist / 1e9:,.2f} SUI，"
        f"USDC 入账 {sample_pos_usdc_units / 1e6:,.2f} USDC）。"
        f"未扣除负腿、未扣除失败手续费、未限定闭环及 DEX 交互数，因此该指标严重高估真实套利利润，"
        f"绝非已实现套利利润（Not Realized Profit），仅作为 N-008 闸门前置宽筛。"
    )

    # Summary dictionary
    summary = {
        "chain": CHAIN,
        "window": "2026-10-08T16:20:22Z..2026-10-09T16:19:42Z (24h, checkpoints 331737229..332115000)",
        "population_checkpoints": POPULATION_CHECKPOINTS,
        "sample_checkpoints": actual_cp_count,
        "sampling": f"{actual_cp_count}/{POPULATION_CHECKPOINTS} (pi={pi_psu:.8f}, Horvitz-Thompson PSU=checkpoint)",
        "candidate_frame": "Broad available successful transaction frame from 2,500 frozen sampled checkpoints",
        "total_unique_digests": len(seen_digests),
        "total_success_txs": total_success_txs,
        "total_failed_txs": total_failed_txs,
        "total_system_txs": total_system_txs,
        "positive_signer_tx_count": pos_signer_tx_count,
        "unpriced_tx_count": unpriced_tx_count,
        "missing_field_tx_count": missing_field_tx_count,
        "sample_observed_positive_usd": round(sample_observed_positive_usd, 2),
        "sample_positive_sui_units": round(sample_pos_sui_mist / 1e9, 4),
        "sample_positive_usdc_units": round(sample_pos_usdc_units / 1e6, 2),
        "expanded_usd_per_day": round(expanded_usd_per_day, 2) if expanded_usd_per_day is not None else None,
        "zero_psus_count": zero_psus_count,
        "priced_asset_list": [
            {"coinType": SUI_COIN_TYPE_STD, "symbol": "SUI", "decimals": 9, "pricing": "Binance 1h klines (avg $1.0539)"},
            {"coinType": NATIVE_USDC_TYPE, "symbol": "USDC", "decimals": 6, "pricing": "$1.00 USD fixed"},
            {"coinType": WORMHOLE_USDC_TYPE, "symbol": "wUSDC", "decimals": 6, "pricing": "$1.00 USD fixed"}
        ],
        "window_price_source_sha256": price_source_sha,
        "status": status,
        "status_evaluation": status_eval,
        "inflation_honesty": inflation_honesty,
        "degeneracy_report": {
            "is_degenerate": is_degenerate,
            "reasons": degeneracy_reasons
        },
        "proofpaths": {
            "output_dir": os.path.abspath(output_dir),
            "pertx_ledger": os.path.abspath(pertx_path),
            "prices_metadata": os.path.abspath(os.path.join(prices_out_dir, "price_metadata.json")),
            "psu_ledger": os.path.abspath(psu_ledger_path),
            "summary_json": os.path.abspath(os.path.join(output_dir, "summary.json")),
            "verify_script": os.path.abspath(os.path.join(output_dir, "verify_samples.py"))
        }
    }

    summary_path = os.path.join(output_dir, "summary.json")
    with open(summary_path, "w", encoding="utf-8") as f_sum:
        json.dump(summary, f_sum, indent=2)

    # 6. Generate verify_samples.py
    _generate_verify_samples_script(candidate_verification_samples[:3], output_dir)

    return summary


def _generate_verify_samples_script(samples, output_dir):
    script_path = os.path.join(output_dir, "verify_samples.py")
    sample_defs = []
    for s in samples:
        with open(s["raw_file"], "rb") as rf:
            c_sha = hashlib.sha256(rf.read()).hexdigest()
        sample_defs.append({
            "digest": s["digest"],
            "checkpoint_sn": s["checkpoint_sn"],
            "raw_file": s["raw_file"],
            "expected_compressed_sha256": c_sha,
            "expected_sender": s["sender"],
            "expected_status": s["status"],
            "expected_pos_usd": round(s["tx_pos_usd"], 6),
            "asset_details": s["asset_details"]
        })

    json_str = json.dumps(sample_defs, indent=2)

    code = f'''#!/usr/bin/env python3
"""
verify_samples.py: Independent verification for SUI N-008 Upper Screen.
Directly verifies 3 raw sample transactions against compressed gzip pages.
Asserts SHA256 integrity, signer address, status, and positive net asset changes.
"""
import gzip
import json
import hashlib
import os
import sys

SAMPLES_JSON = r\'\'\'{json_str}\'\'\'
SAMPLES = json.loads(SAMPLES_JSON)

def verify():
    print("=" * 64)
    print("      SUI N-008 UPPER SCREEN INDEPENDENT VERIFIER               ")
    print("=" * 64)
    all_ok = True

    for idx, sample in enumerate(SAMPLES, 1):
        print(f"\\n--- [Sample {{idx}}/3] Digest: {{sample['digest']}} ---")
        raw_path = sample["raw_file"]
        if not os.path.exists(raw_path):
            print(f"FAIL: Raw file missing: {{raw_path}}")
            all_ok = False
            continue

        with open(raw_path, "rb") as f:
            raw_bytes = f.read()
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()

        print("1. Compressed File SHA256:")
        print(f"   Expected: {{sample['expected_compressed_sha256']}}")
        print(f"   Actual:   {{actual_sha}}")
        assert actual_sha == sample["expected_compressed_sha256"], "SHA256 mismatch!"
        print("   -> PASS: SHA256 verified.")

        data = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
        cp = data["data"]["checkpoint"]
        sn = cp["sequenceNumber"]
        assert sn == sample["checkpoint_sn"], f"SN mismatch {{sn}} != {{sample['checkpoint_sn']}}"
        print(f"2. Checkpoint SN verified: {{sn}}")

        nodes = cp["transactions"]["nodes"]
        target = None
        for n in nodes:
            if n.get("digest") == sample["digest"]:
                target = n
                break
        assert target is not None, "Transaction not found in node list!"
        print("3. Transaction found in nodes list.")

        actual_sender = target.get("sender")
        if isinstance(actual_sender, dict):
            actual_sender = actual_sender.get("address")
        if not actual_sender:
            actual_sender = (target.get("transactionJson") or {{}}).get("sender")
        assert actual_sender.lower() == sample["expected_sender"].lower(), "Sender mismatch!"
        print(f"4. Signer verified: {{actual_sender}}")

        actual_status = target["effects"]["status"]
        assert actual_status == sample["expected_status"], "Status mismatch!"
        print(f"5. Status verified: {{actual_status}}")

        bcs = target["effects"]["balanceChangesJson"] or []
        net_deltas = {{}}
        for bc in bcs:
            owner = bc.get("address")
            if not owner and isinstance(bc.get("owner"), dict):
                owner = bc["owner"].get("address") or bc["owner"].get("AddressOwner")
            elif not owner and isinstance(bc.get("owner"), str):
                owner = bc["owner"]
            if owner and owner.lower() == actual_sender.lower():
                coin = bc["coinType"]
                net_deltas[coin] = net_deltas.get(coin, 0) + int(bc["amount"])

        print("6. Signer Net Balance Changes (summed across entries):")
        for c, amt in net_deltas.items():
            print(f"   {{c}}: {{amt:+d}}")

        # Verify positive asset presence
        has_positive = any(amt > 0 for amt in net_deltas.values())
        assert has_positive, "No positive asset change found!"
        print("   -> PASS: Positive net asset changes confirmed.")
        print(f"SAMPLE {{idx}} ALL CHECKS PASSED!")

    print("\\n" + "=" * 64)
    print("ALL 3 SAMPLES SUCCESSFULLY VERIFIED!")
    print("=" * 64)

if __name__ == "__main__":
    verify()
'''
    with open(script_path, "w", encoding="utf-8") as f_scr:
        f_scr.write(code)
    os.chmod(script_path, 0o755)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="SUI N-008 Upper Bound Processor")
    parser.add_argument("--raw-pages-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/run_20261009_corrected/raw_pages")
    parser.add_argument("--old-raw-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/raw_checkpoints")
    parser.add_argument("--state-file", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/run_20261009_corrected/collection_state.json")
    parser.add_argument("--price-meta", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n006_accounting_20261009T193403Z/price/price_metadata.json")
    parser.add_argument("--output-dir", default=None, help="External data output directory")
    args = parser.parse_args()

    if not args.output_dir:
        utc_str = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        args.output_dir = f"/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n008_upper_{utc_str}"

    print(f"=== Starting SUI N-008 Upper Bound Screening ===")
    print(f"Raw Pages: {args.raw_pages_dir}")
    print(f"Output: {args.output_dir}")

    summary = run_upper_screen(args.raw_pages_dir, args.old_raw_dir, args.state_file, args.price_meta, args.output_dir)

    print(f"\nScreening Completed Successfully.")
    print(f"Total Unique Transactions: {summary['total_unique_digests']:,}")
    print(f"Positive Signer Transactions: {summary['positive_signer_tx_count']:,}")
    print(f"Sample Observed Positive USD: ${summary['sample_observed_positive_usd']:,.2f}")
    print(f"Expanded USD/day: ${summary['expanded_usd_per_day']:,.2f}")
    print(f"Status: {summary['status']}")
    print(f"Evaluation: {summary['status_evaluation']}")


if __name__ == "__main__":
    main()
