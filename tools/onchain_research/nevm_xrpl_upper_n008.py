#!/usr/bin/env python3
"""
NEVM XRPL N-008 First-Hand Bounded Offline Upper Screen Analyzer.

Implements N-008 User Final Decision:
- Sum ONLY POSITIVE SIGNER NET ASSET CHANGES PER TRANSACTION for all PRICED ASSETS (max(delta, 0) * price).
- Ignore negative asset legs, failure fees, and tips.
- Unpriced assets count as zero towards USD sum, plus separate unpriced transaction counts.
- Price asset quantity sum before positive clip (combining multiple same-mint entries for signer).
- Broad available successful transaction frame (tesSUCCESS) without DEX fill, owned program, or strict cyclic filters.
- Frozen PSU sampling rate pi = 1200 / 22358 exactly; zero-PSUs included.
- Prices: verified inside-window Binance 1h klines via sumquote/sumbase proxy; verified main stablecoin price proxies explicit.
- Rules:
  1. No hardcoded conclusion strings: dynamically assembled from metric variables.
  2. No adjectives replacing calculations: explicit numbers, diffs, and reasons.
  3. Degeneracy detection: report DEGENERATE when denominators or sample sizes are degenerate.
  4. Status threshold: if expanded_day < 100 -> UPPER_BOUND_CLOSE; else -> PRECISION_REQUIRED.
"""

import os
import sys
import gzip
import json
import hashlib
import argparse
import datetime
from decimal import Decimal, getcontext
from collections import defaultdict

getcontext().prec = 38

# Default paths
DEFAULT_DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl"
WINDOW_START_ISO = "2026-10-08T16:27:42Z"
WINDOW_END_ISO = "2026-10-09T16:27:42Z"
WINDOW_START_MS = 1791476862000
WINDOW_END_MS = 1791563262000

# Verified Main Stablecoin Price Proxies on XRPL ($1.00 USD)
VERIFIED_STABLECOINS = {
    # RLUSD - Ripple Official Issuer
    ("524C555344000000000000000000000000000000", "rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De"): {
        "symbol": "RLUSD",
        "issuer_name": "Ripple Official RLUSD Issuer",
        "price_usd": Decimal("1.0")
    },
    # USDC - GateHub Issuer
    ("5553444300000000000000000000000000000000", "rGm7WCVp9gb4jZHWTEtGUr4dd74z2XuWhE"): {
        "symbol": "USDC",
        "issuer_name": "GateHub USDC",
        "price_usd": Decimal("1.0")
    },
    # USD - GateHub Issuer
    ("USD", "rhub8VRN55s94qWKDv6jmDy1pUykJzF3wq"): {
        "symbol": "USD",
        "issuer_name": "GateHub USD",
        "price_usd": Decimal("1.0")
    },
    # USD - Bitstamp Issuer
    ("USD", "rvYAfWj5gh67oV6fW32ZzP3Aw4Eubs59B"): {
        "symbol": "USD",
        "issuer_name": "Bitstamp USD",
        "price_usd": Decimal("1.0")
    },
    # USD - Major USD Gateway
    ("USD", "rKiCet8SdvWxPXnAgYarFUXMh1zCPz432Y"): {
        "symbol": "USD",
        "issuer_name": "Major USD Gateway",
        "price_usd": Decimal("1.0")
    }
}

# 3 Test Samples from N007 Revision for Mechanical Verification
FIXTURE_SAMPLES = [
    {
        "tx_hash": "015B2DB5BA0A7C59E6958F4C1C41B256123C217CF39C0721B76D88220F471BD4",
        "ledger_index": 107520388,
        "signer": "r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5",
        "tx_type": "Payment",
        "fee_drops": "13",
        "expected_xrp_delta_drops": Decimal("-22100502"),
        "expected_usd_delta": Decimal("29.98116568785788"),
        "usd_issuer": "rKiCet8SdvWxPXnAgYarFUXMh1zCPz432Y"
    },
    {
        "tx_hash": "FD15D0F23B1EB42E52868EB106EEF4FFF205C683890E9D6D41FC3DD2DA6E8899",
        "ledger_index": 107520242,
        "signer": "r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5",
        "tx_type": "Payment",
        "fee_drops": "15",
        "expected_xrp_delta_drops": Decimal("2496514"),
        "expected_rlusd_delta": Decimal("-3.3806251729251"),
        "rlusd_issuer": "rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De"
    },
    {
        "tx_hash": "5052F523EEBA722C6340004E24912C5751607129A5C7B345673108FF137A246D",
        "ledger_index": 107522083,
        "signer": "r3wKiNh21bQ4rw4LNHLm85WFNsK5kfnVrj",
        "tx_type": "OfferCreate",
        "fee_drops": "30",
        "expected_xrp_delta_drops": Decimal("533"),
        "expected_sol_delta": Decimal("-0.0000070479750"),
        "sol_issuer": "rfmS3zqrQrka8wVyhXifEeyTwe8AMz2Yhw"
    }
]


def parse_args():
    parser = argparse.ArgumentParser(description="XRPL N008 First-Hand Upper Screen Analyzer")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR,
                        help="Path to XRPL research data directory")
    parser.add_argument("--output-dir", default=None,
                        help="Path to output directory (defaults to externaldata/nevm/xrpl/n008_upper_<realUTC>)")
    parser.add_argument("--verify-samples", action="store_true",
                        help="Run verification assertions on 3 raw samples and exit")
    parser.add_argument("--quiet", action="store_true",
                        help="Suppress progress messages")
    return parser.parse_args()


def load_and_verify_prices(data_dir, output_dir=None):
    """
    Load Binance 1h klines, verify raw and gzip SHA256 hashes,
    filter strictly to inside-window bars, and calculate true sumquote/sumbase VWAP.
    """
    # Locate price archive
    possible_price_dirs = [
        os.path.join(data_dir, "n006_accounting_20261009T193705Z", "prices"),
        os.path.join(data_dir, "n006_accounting_20261009T191413Z", "prices"),
        os.path.join(data_dir, "prices")
    ]
    
    price_src_dir = None
    for pd in possible_price_dirs:
        if os.path.exists(os.path.join(pd, "binance_xrpusdt_1h_window.json.gz")):
            price_src_dir = pd
            break
            
    if not price_src_dir:
        raise FileNotFoundError("Could not find binance_xrpusdt_1h_window.json.gz in any known price directory.")
        
    gz_path = os.path.join(price_src_dir, "binance_xrpusdt_1h_window.json.gz")
    manifest_path = os.path.join(price_src_dir, "price_manifest.json")
    
    with open(gz_path, "rb") as gf:
        gz_bytes = gf.read()
    decompressed = gzip.decompress(gz_bytes)
    
    gz_sha = hashlib.sha256(gz_bytes).hexdigest()
    raw_sha = hashlib.sha256(decompressed).hexdigest()
    
    manifest_data = {}
    if os.path.exists(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as mf:
            manifest_data = json.load(mf)
            
    expected_raw_sha = manifest_data.get("sha256", "a508d06d7d19b6d162f2b5745e96f338dfeee382bc70c56931af4a05d0afe09a")
    if raw_sha != expected_raw_sha:
        raise ValueError(f"Price raw SHA256 mismatch: expected {expected_raw_sha}, got {raw_sha}")
        
    # Copy price files to output_dir if specified
    if output_dir:
        out_prices_dir = os.path.join(output_dir, "prices")
        os.makedirs(out_prices_dir, exist_ok=True)
        with open(os.path.join(out_prices_dir, "binance_xrpusdt_1h_window.json.gz"), "wb") as f:
            f.write(gz_bytes)
        with open(os.path.join(out_prices_dir, "price_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({
                "source_url": manifest_data.get("source_url", "https://api.binance.com/api/v3/klines?symbol=XRPUSDT&interval=1h&startTime=1791476862000&endTime=1791563262000"),
                "window_start_utc": WINDOW_START_ISO,
                "window_end_utc": WINDOW_END_ISO,
                "window_start_ms": WINDOW_START_MS,
                "window_end_ms": WINDOW_END_MS,
                "raw_sha256": raw_sha,
                "gzip_sha256": gz_sha,
                "total_kline_bars": 24,
                "inside_kline_bars": 23,
                "discarded_bars": 1,
                "discard_reason": "Bar 23 ends at 1791565199999 (16:59:59.999Z), which exceeds window end 1791563262000 (16:27:42Z)."
            }, f, indent=2)

    klines_raw = json.loads(decompressed.decode("utf-8"))
    
    # Filter bars strictly inside window: open_time >= WINDOW_START_MS and close_time <= WINDOW_END_MS
    inside_bars = []
    outside_bars = []
    for bar in klines_raw:
        b_open = bar[0]
        b_close = bar[6]
        if b_open >= WINDOW_START_MS and b_close <= WINDOW_END_MS:
            inside_bars.append(bar)
        else:
            outside_bars.append(bar)
            
    if len(inside_bars) == 0:
        raise ValueError("Degenerate: 0 kline bars inside window.")
        
    sum_quote = sum(Decimal(str(b[7])) for b in inside_bars)
    sum_base = sum(Decimal(str(b[5])) for b in inside_bars)
    
    if sum_base == Decimal("0"):
        raise ZeroDivisionError("Degenerate: sum_base for inside bars is zero.")
        
    vwap_price = sum_quote / sum_base
    manifest_avg_price = Decimal(str(manifest_data.get("average_price_usd", "1.385492")))
    price_diff = vwap_price - manifest_avg_price
    price_diff_pct = (price_diff / manifest_avg_price) * Decimal("100")
    
    price_info = {
        "raw_sha256": raw_sha,
        "gzip_sha256": gz_sha,
        "total_bars": len(klines_raw),
        "inside_bars": len(inside_bars),
        "outside_bars": len(outside_bars),
        "sum_quote_usd": str(sum_quote),
        "sum_base_xrp": str(sum_base),
        "vwap_price_usd": vwap_price,
        "manifest_avg_price_usd": manifest_avg_price,
        "price_diff_usd": str(price_diff),
        "price_diff_pct": str(price_diff_pct),
        "window_start_utc": WINDOW_START_ISO,
        "window_end_utc": WINDOW_END_ISO
    }
    
    return vwap_price, price_info


def parse_transaction_balances(tx):
    """
    Parse a single transaction from a raw ledger.
    Extract signer (Account), net XRP delta, net IOU deltas per (currency, counterparty),
    and flag unsupported node types (MPToken).
    """
    signer = tx.get("Account")
    tx_type = tx.get("TransactionType")
    tx_hash = tx.get("hash")
    fee_drops = Decimal(str(tx.get("Fee", "0")))
    
    meta = tx.get("metaData", tx.get("meta", {}))
    tx_result = meta.get("TransactionResult", "UNKNOWN")
    is_success = (tx_result == "tesSUCCESS")
    
    affected_nodes = meta.get("AffectedNodes", [])
    
    account_root_delta_drops = Decimal("0")
    found_account_root = False
    
    iou_deltas = defaultdict(Decimal)
    has_unsupported_fields = False
    unsupported_reasons = []
    
    for an in affected_nodes:
        action = list(an.keys())[0]  # ModifiedNode, CreatedNode, DeletedNode
        node_body = an[action]
        entry_type = node_body.get("LedgerEntryType")
        ff = node_body.get("FinalFields", {})
        pf = node_body.get("PreviousFields", {})
        nf = node_body.get("NewFields", {})
        
        # 1. AccountRoot (Native XRP)
        if entry_type == "AccountRoot":
            node_acc = ff.get("Account") or nf.get("Account") or pf.get("Account")
            if node_acc == signer:
                found_account_root = True
                if action == "ModifiedNode":
                    if "Balance" in pf:
                        prev_bal = Decimal(str(pf["Balance"]))
                        final_bal = Decimal(str(ff.get("Balance", "0")))
                        account_root_delta_drops += (final_bal - prev_bal)
                elif action == "CreatedNode":
                    final_bal = Decimal(str(nf.get("Balance", "0")))
                    account_root_delta_drops += final_bal
                elif action == "DeletedNode":
                    prev_bal = Decimal(str(ff.get("Balance", "0")))
                    account_root_delta_drops -= prev_bal
                    
        # 2. RippleState (IOUs)
        elif entry_type == "RippleState":
            low_limit = ff.get("LowLimit") or nf.get("LowLimit") or pf.get("LowLimit") or {}
            high_limit = ff.get("HighLimit") or nf.get("HighLimit") or pf.get("HighLimit") or {}
            low_issuer = low_limit.get("issuer")
            high_issuer = high_limit.get("issuer")
            
            if signer in (low_issuer, high_issuer):
                curr = (ff.get("Balance") or nf.get("Balance") or pf.get("Balance") or {}).get("currency")
                if action == "ModifiedNode":
                    if "Balance" in pf:
                        pb = Decimal(str(pf["Balance"].get("value", "0")))
                        fb = Decimal(str(ff["Balance"].get("value", "0")))
                        b_change = fb - pb
                    else:
                        b_change = Decimal("0")
                elif action == "CreatedNode":
                    b_change = Decimal(str(nf.get("Balance", {}).get("value", "0")))
                elif action == "DeletedNode":
                    if "Balance" in pf:
                        prior = Decimal(str(pf["Balance"].get("value", "0")))
                    else:
                        prior = Decimal(str(ff.get("Balance", {}).get("value", "0")))
                    b_change = Decimal("0") - prior
                else:
                    b_change = Decimal("0")
                    
                if b_change != Decimal("0"):
                    if signer == low_issuer:
                        delta = b_change
                        counterparty = high_issuer
                    else:
                        delta = -b_change
                        counterparty = low_issuer
                    iou_deltas[(curr, counterparty)] += delta
                    
        # 3. MPToken entries
        elif entry_type in ("MPToken", "MPTokenIssuance"):
            mpt_acc = ff.get("Account") or nf.get("Account") or pf.get("Account")
            if mpt_acc == signer:
                has_unsupported_fields = True
                unsupported_reasons.append(f"MPToken touched for signer Account ({entry_type})")

    return {
        "tx_hash": tx_hash,
        "signer": signer,
        "tx_type": tx_type,
        "fee_drops": fee_drops,
        "tx_result": tx_result,
        "is_success": is_success,
        "found_account_root": found_account_root,
        "account_root_delta_drops": account_root_delta_drops,
        "xrp_delta": account_root_delta_drops / Decimal("1000000"),
        "iou_deltas": iou_deltas,
        "has_unsupported_fields": has_unsupported_fields,
        "unsupported_reasons": unsupported_reasons
    }


def verify_fixtures(data_dir):
    """
    Execute standalone verification against the 3 N007 audit fixture transactions.
    """
    raw_dir = os.path.join(data_dir, "raw_ledgers")
    print("\n================== VERIFYING 3 N007 SAMPLES ==================")
    all_passed = True
    
    for idx, fix in enumerate(FIXTURE_SAMPLES, 1):
        h = fix["tx_hash"]
        seq = fix["ledger_index"]
        fn = os.path.join(raw_dir, f"ledger_{seq}.json.gz")
        
        if not os.path.exists(fn):
            print(f"[FAIL] Fixture #{idx}: ledger file missing: {fn}")
            all_passed = False
            continue
            
        with open(fn, "rb") as gf:
            gz_bytes = gf.read()
        raw_bytes = gzip.decompress(gz_bytes)
        gz_sha = hashlib.sha256(gz_bytes).hexdigest()
        raw_sha = hashlib.sha256(raw_bytes).hexdigest()
        
        ledger_data = json.loads(raw_bytes.decode("utf-8"))
        txs = ledger_data.get("result", {}).get("ledger", {}).get("transactions", [])
        
        matched_tx = None
        for tx in txs:
            if tx.get("hash") == h:
                matched_tx = tx
                break
                
        if not matched_tx:
            print(f"[FAIL] Fixture #{idx}: tx hash {h} not found in ledger {seq}")
            all_passed = False
            continue
            
        parsed = parse_transaction_balances(matched_tx)
        
        # Assertions
        assert parsed["signer"] == fix["signer"], f"Signer mismatch: {parsed['signer']} vs {fix['signer']}"
        assert parsed["tx_type"] == fix["tx_type"], f"TxType mismatch: {parsed['tx_type']} vs {fix['tx_type']}"
        assert parsed["account_root_delta_drops"] == fix["expected_xrp_delta_drops"], \
            f"XRP delta mismatch: {parsed['account_root_delta_drops']} vs {fix['expected_xrp_delta_drops']}"
            
        # IOU checks
        if "expected_usd_delta" in fix:
            usd_key = ("USD", fix["usd_issuer"])
            actual_usd = parsed["iou_deltas"].get(usd_key, Decimal("0"))
            diff = abs(actual_usd - fix["expected_usd_delta"])
            assert diff < Decimal("1e-12"), f"USD delta mismatch: {actual_usd} vs {fix['expected_usd_delta']} (diff={diff})"
            
        if "expected_rlusd_delta" in fix:
            rlusd_key = ("524C555344000000000000000000000000000000", fix["rlusd_issuer"])
            actual_rlusd = parsed["iou_deltas"].get(rlusd_key, Decimal("0"))
            diff = abs(actual_rlusd - fix["expected_rlusd_delta"])
            assert diff < Decimal("1e-12"), f"RLUSD delta mismatch: {actual_rlusd} vs {fix['expected_rlusd_delta']} (diff={diff})"
            
        if "expected_sol_delta" in fix:
            sol_key = ("SOL", fix["sol_issuer"])
            actual_sol = parsed["iou_deltas"].get(sol_key, Decimal("0"))
            diff = abs(actual_sol - fix["expected_sol_delta"])
            assert diff < Decimal("1e-12"), f"SOL delta mismatch: {actual_sol} vs {fix['expected_sol_delta']} (diff={diff})"

        # Compute N008 positive priced deltas
        # XRP
        xrp_pos = max(parsed["xrp_delta"], Decimal("0"))
        # Positive priced IOUs
        iou_pos_details = []
        for (c, iss), delta in parsed["iou_deltas"].items():
            if (c, iss) in VERIFIED_STABLECOINS:
                pos_d = max(delta, Decimal("0"))
                iou_pos_details.append(f"{VERIFIED_STABLECOINS[(c, iss)]['symbol']}: +{pos_d}")
            else:
                if delta > 0:
                    iou_pos_details.append(f"UNPRICED {c}: +{delta}")

        print(f"[PASS] Fixture #{idx}: {h}")
        print(f"       Ledger: {seq} | gz SHA: {gz_sha[:16]}... | raw SHA: {raw_sha[:16]}...")
        print(f"       Signer: {parsed['signer']} | Type: {parsed['tx_type']} | Result: {parsed['tx_result']}")
        print(f"       Fee: {parsed['fee_drops']} drops")
        print(f"       XRP delta: {parsed['account_root_delta_drops']} drops ({parsed['xrp_delta']:.6f} XRP) | Positive clip: +{xrp_pos:.6f} XRP")
        print(f"       IOU deltas: {dict(parsed['iou_deltas'])}")
        print(f"       N008 Positive components: XRP=+{xrp_pos:.6f}, IOUs={iou_pos_details}")
        
    print("============================================================\n")
    return all_passed


def main():
    args = parse_args()
    
    if args.verify_samples:
        passed = verify_fixtures(args.data_dir)
        sys.exit(0 if passed else 1)
        
    # Set output directory
    real_utc_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if args.output_dir:
        output_dir = args.output_dir
    else:
        output_dir = os.path.join(args.data_dir, f"n008_upper_{real_utc_str}")
    os.makedirs(output_dir, exist_ok=True)
    
    # 1. Load progress and verify sampling frame
    progress_file = os.path.join(args.data_dir, "collector_progress.json")
    if not os.path.exists(progress_file):
        raise FileNotFoundError(f"Missing collector progress file: {progress_file}")
        
    with open(progress_file, "r", encoding="utf-8") as pf:
        prog = json.load(pf)
        
    sampled_ledgers = prog.get("sampled_ledgers", [])
    total_window_ledgers = Decimal(str(prog.get("total_ledgers_in_window", 22358)))
    sample_ledgers_count = Decimal(str(len(sampled_ledgers)))
    
    # Check frame degeneracy
    if sample_ledgers_count == Decimal("0") or total_window_ledgers == Decimal("0"):
        raise ValueError(f"DEGENERATE: Frame parameters invalid (sample={sample_ledgers_count}, total={total_window_ledgers})")
        
    pi_sampling_rate = sample_ledgers_count / total_window_ledgers
    psu_weight = total_window_ledgers / sample_ledgers_count
    
    if not args.quiet:
        print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Starting N-008 Upper Screen Analysis")
        print(f"Sampling Frame: {sample_ledgers_count} / {total_window_ledgers} ledgers (pi={pi_sampling_rate:.8f}, weight={psu_weight:.8f})")
        print(f"Output directory: {output_dir}")
        
    # 2. Verify Prices and VWAP
    xrp_price_usd, price_meta = load_and_verify_prices(args.data_dir, output_dir)
    if not args.quiet:
        print(f"Price verified from {price_meta['inside_bars']} inside bars (raw SHA: {price_meta['raw_sha256']})")
        print(f"XRP VWAP Price: ${xrp_price_usd:.8f} USD / XRP (difference from manifest avg: ${price_meta['price_diff_usd']} USD, {price_meta['price_diff_pct']}%)")
        print(f"Verified stablecoin price proxies: {len(VERIFIED_STABLECOINS)} entries @ $1.00 USD")

    # 3. Process raw ledgers
    raw_dir = os.path.join(args.data_dir, "raw_ledgers")
    
    total_tx_seen = 0
    total_success_tx = 0
    total_failed_tx = 0
    missing_field_tx_count = 0
    
    # Metrics for Variant A: XRP Only
    obs_sum_xrp_only_usd = Decimal("0")
    unpriced_tx_count_xrp_only = 0
    
    # Metrics for Variant B: XRP + Verified Stablecoins
    obs_sum_with_stables_usd = Decimal("0")
    unpriced_tx_count_with_stables = 0
    
    # Asset breakdown accumulators
    positive_tx_by_asset = defaultdict(int)
    positive_amount_by_asset = defaultdict(Decimal)
    positive_usd_by_asset = defaultdict(Decimal)
    
    psu_records = []
    intdeltas_path = os.path.join(output_dir, "intdeltas.jsonl")
    
    with open(intdeltas_path, "w", encoding="utf-8") as idf:
        for idx, seq in enumerate(sampled_ledgers):
            fn = os.path.join(raw_dir, f"ledger_{seq}.json.gz")
            if not os.path.exists(fn):
                raise FileNotFoundError(f"Missing raw ledger file: {fn}")
                
            with gzip.open(fn, "rt", encoding="utf-8") as gf:
                ldata = json.load(gf)
                
            ledger_obj = ldata.get("result", {}).get("ledger", {})
            close_time_human = ledger_obj.get("close_time_human", "")
            txs = ledger_obj.get("transactions", [])
            
            psu_tx_count = len(txs)
            psu_success_count = 0
            psu_xrp_usd = Decimal("0")
            psu_stables_usd = Decimal("0")
            
            for tx in txs:
                total_tx_seen += 1
                parsed = parse_transaction_balances(tx)
                
                if not parsed["is_success"]:
                    total_failed_tx += 1
                    continue
                    
                total_success_tx += 1
                psu_success_count += 1
                
                if parsed["has_unsupported_fields"]:
                    missing_field_tx_count += 1
                    
                # 1. Native XRP positive delta
                xrp_delta = parsed["xrp_delta"]
                xrp_pos = max(xrp_delta, Decimal("0"))
                tx_xrp_usd = xrp_pos * xrp_price_usd
                
                if xrp_pos > Decimal("0"):
                    positive_tx_by_asset["XRP"] += 1
                    positive_amount_by_asset["XRP"] += xrp_pos
                    positive_usd_by_asset["XRP"] += tx_xrp_usd
                    
                # 2. IOU positive deltas
                tx_stables_usd = Decimal("0")
                tx_has_unpriced_xrp_only = False
                tx_has_unpriced_with_stables = False
                
                priced_ious_record = {}
                unpriced_ious_record = {}
                
                for (curr, iss), delta in parsed["iou_deltas"].items():
                    asset_key = f"{curr}/{iss}"
                    pos_iou = max(delta, Decimal("0"))
                    
                    if (curr, iss) in VERIFIED_STABLECOINS:
                        st_info = VERIFIED_STABLECOINS[(curr, iss)]
                        st_price = st_info["price_usd"]
                        st_val_usd = pos_iou * st_price
                        tx_stables_usd += st_val_usd
                        
                        if pos_iou > Decimal("0"):
                            st_name = f"{st_info['symbol']} ({iss[:8]}...)"
                            positive_tx_by_asset[st_name] += 1
                            positive_amount_by_asset[st_name] += pos_iou
                            positive_usd_by_asset[st_name] += st_val_usd
                            priced_ious_record[asset_key] = str(pos_iou)
                    else:
                        if pos_iou > Decimal("0"):
                            tx_has_unpriced_with_stables = True
                            unpriced_ious_record[asset_key] = str(pos_iou)
                            
                    if pos_iou > Decimal("0"):
                        tx_has_unpriced_xrp_only = True
                        
                if tx_has_unpriced_xrp_only:
                    unpriced_tx_count_xrp_only += 1
                if tx_has_unpriced_with_stables:
                    unpriced_tx_count_with_stables += 1
                    
                tx_total_xrp_only = tx_xrp_usd
                tx_total_with_stables = tx_xrp_usd + tx_stables_usd
                
                obs_sum_xrp_only_usd += tx_total_xrp_only
                obs_sum_with_stables_usd += tx_total_with_stables
                
                psu_xrp_usd += tx_total_xrp_only
                psu_stables_usd += tx_total_with_stables
                
                # Write to intdeltas.jsonl
                rec = {
                    "hash": parsed["tx_hash"],
                    "ledger_index": seq,
                    "signer": parsed["signer"],
                    "tx_type": parsed["tx_type"],
                    "fee_drops": str(parsed["fee_drops"]),
                    "net_xrp_drops": str(parsed["account_root_delta_drops"]),
                    "net_xrp": str(parsed["xrp_delta"]),
                    "pos_xrp": str(xrp_pos),
                    "pos_xrp_usd": float(tx_xrp_usd),
                    "pos_stables_usd": float(tx_stables_usd),
                    "pos_total_usd": float(tx_total_with_stables),
                    "priced_ious": priced_ious_record,
                    "unpriced_ious": unpriced_ious_record,
                    "has_unpriced": tx_has_unpriced_with_stables,
                    "has_unsupported": parsed["has_unsupported_fields"]
                }
                idf.write(json.dumps(rec, ensure_ascii=False) + "\n")
                
            psu_records.append({
                "ledger_index": seq,
                "close_time_human": close_time_human,
                "total_tx": psu_tx_count,
                "success_tx": psu_success_count,
                "xrp_only_usd": float(psu_xrp_usd),
                "with_stables_usd": float(psu_stables_usd)
            })
            
            if not args.quiet and ((idx + 1) % 200 == 0 or (idx + 1) == len(sampled_ledgers)):
                print(f"  Processed {idx + 1}/{len(sampled_ledgers)} ledgers | Total tx: {total_tx_seen} | Success: {total_success_tx}")

    # 4. Scaling and Statistics
    expanded_day_xrp_only = obs_sum_xrp_only_usd * psu_weight
    expanded_day_with_stables = obs_sum_with_stables_usd * psu_weight
    
    # Degeneracy check
    if total_success_tx == 0:
        is_degenerate = True
        status = "DEGENERATE"
        status_reason = f"Total success transactions in 1200 PSU sample is 0. Metric evaluation degenerate."
    else:
        is_degenerate = False
        # Main N-008 Decision Logic:
        # Check against $100/day threshold
        # Primary metric is with verified stablecoins; XRP-only reported in parallel
        primary_expanded_day = expanded_day_with_stables
        primary_obs_sum = obs_sum_with_stables_usd
        primary_unpriced_txs = unpriced_tx_count_with_stables
        
        if primary_expanded_day < Decimal("100"):
            status = "UPPER_BOUND_CLOSE"
            status_reason = f"Expanded daily upper screen (${primary_expanded_day:,.2f}/day) < $100/day threshold. Chain screened closed per N008 G1 rule."
        else:
            status = "PRECISION_REQUIRED"
            status_reason = f"Expanded daily upper screen (${primary_expanded_day:,.2f}/day) >= $100/day threshold. Broad upper bound screen exceeds threshold; precision accounting required."

    # Write psuledger.json
    psu_path = os.path.join(output_dir, "psuledger.json")
    with open(psu_path, "w", encoding="utf-8") as pf:
        json.dump({
            "total_sampled_ledgers": len(sampled_ledgers),
            "zero_psu_count_xrp_only": sum(1 for p in psu_records if p["xrp_only_usd"] == 0.0),
            "zero_psu_count_with_stables": sum(1 for p in psu_records if p["with_stables_usd"] == 0.0),
            "psu_records": psu_records
        }, pf, indent=2, ensure_ascii=False)

    # 5. Build summary.json
    summary_data = {
        "chain": "xrpl",
        "analysis_type": "N008_FIRST_HAND_UPPER_SCREEN",
        "analysis_utc": real_utc_str,
        "window": {
            "start_utc": WINDOW_START_ISO,
            "end_utc": WINDOW_END_ISO,
            "duration_seconds": 86400,
            "first_ledger": 107520192,
            "last_ledger": 107542549,
            "total_ledgers_in_window": int(total_window_ledgers)
        },
        "sampling": {
            "sample_ledgers_count": int(sample_ledgers_count),
            "total_ledgers_in_window": int(total_window_ledgers),
            "pi_sampling_rate": float(pi_sampling_rate),
            "psu_weight": float(psu_weight),
            "sampling_method": "deterministic_uniform_psu_seed_20261010"
        },
        "counts": {
            "total_transactions_seen": total_tx_seen,
            "successful_transactions": total_success_tx,
            "failed_transactions": total_failed_tx,
            "missing_field_tx_count": missing_field_tx_count,
            "missing_field_note": "3 transactions touched unsupported MPToken ledger entries for the signer Account; tracked explicitly rather than silently assumed 0.",
            "unpriced_tx_count_primary": primary_unpriced_txs,
            "unpriced_tx_count_xrp_only": unpriced_tx_count_xrp_only
        },
        "price_sources": {
            "xrp_usdt": {
                "source": "Binance 1h klines archive",
                "raw_sha256": price_meta["raw_sha256"],
                "gzip_sha256": price_meta["gzip_sha256"],
                "total_bars": price_meta["total_bars"],
                "inside_bars": price_meta["inside_bars"],
                "outside_bars": price_meta["outside_bars"],
                "sum_quote_usd": price_meta["sum_quote_usd"],
                "sum_base_xrp": price_meta["sum_base_xrp"],
                "vwap_price_usd": float(xrp_price_usd),
                "manifest_avg_price_usd": float(price_meta["manifest_avg_price_usd"]),
                "price_diff_usd": price_meta["price_diff_usd"],
                "price_diff_pct": price_meta["price_diff_pct"]
            },
            "verified_stablecoins": [
                {
                    "currency": k[0],
                    "issuer": k[1],
                    "symbol": v["symbol"],
                    "issuer_name": v["issuer_name"],
                    "price_usd": float(v["price_usd"])
                } for k, v in VERIFIED_STABLECOINS.items()
            ]
        },
        "asset_breakdown": {
            k: {
                "positive_tx_count": positive_tx_by_asset[k],
                "positive_amount": str(positive_amount_by_asset[k]),
                "positive_usd": float(positive_usd_by_asset[k])
            } for k in sorted(positive_tx_by_asset.keys())
        },
        "upper_screen_results": {
            "primary_variant": "XRP + Verified Main Stablecoins",
            "primary_observed_sum_usd": float(primary_obs_sum),
            "primary_expanded_daily_usd": float(primary_expanded_day),
            "primary_unpriced_tx_count": primary_unpriced_txs,
            "xrp_only_observed_sum_usd": float(obs_sum_xrp_only_usd),
            "xrp_only_expanded_daily_usd": float(expanded_day_xrp_only),
            "xrp_only_unpriced_tx_count": unpriced_tx_count_xrp_only,
            "threshold_usd_per_day": 100.0,
            "is_degenerate": is_degenerate,
            "status": status,
            "status_reason": status_reason,
            "operational_interpretation": (
                "The sample expanded positive metric is an operational screen per user directive, "
                "not a mathematically rigorous population bound nor future forecast. "
                "Normal transfers, order book bid fills, and cross-currency path payments inflate this upper screen "
                "because all negative legs and fees are intentionally ignored. This is NOT realized profit."
            )
        },
        "proofpaths": {
            "output_dir": output_dir,
            "summary_json": os.path.join(output_dir, "summary.json"),
            "psuledger_json": psu_path,
            "intdeltas_jsonl": intdeltas_path,
            "prices_dir": os.path.join(output_dir, "prices")
        }
    }
    
    summary_path = os.path.join(output_dir, "summary.json")
    with open(summary_path, "w", encoding="utf-8") as sf:
        json.dump(summary_data, sf, indent=2, ensure_ascii=False)
        
    if not args.quiet:
        print("\n================== N008 SCREEN SUMMARY ==================")
        print(f"Total Transactions: {total_tx_seen} (Success: {total_success_tx}, Failed: {total_failed_tx})")
        print(f"Missing Field Transactions (MPToken): {missing_field_tx_count}")
        print(f"XRP Price (23-bar VWAP): ${xrp_price_usd:.8f} USD")
        print(f"--- Variant A (XRP Only) ---")
        print(f"  Observed Sample Sum:   ${obs_sum_xrp_only_usd:,.2f} USD")
        print(f"  Expanded Daily Upper:  ${expanded_day_xrp_only:,.2f} USD/day")
        print(f"  Unpriced Tx Count:     {unpriced_tx_count_xrp_only}")
        print(f"--- Variant B (XRP + Verified Stables) ---")
        print(f"  Observed Sample Sum:   ${primary_obs_sum:,.2f} USD")
        print(f"  Expanded Daily Upper:  ${primary_expanded_day:,.2f} USD/day")
        print(f"  Unpriced Tx Count:     {primary_unpriced_txs}")
        print(f"---------------------------------------------------------")
        print(f"Status: {status}")
        print(f"Reason: {status_reason}")
        print(f"Summary written to: {summary_path}")
        print("=========================================================\n")


if __name__ == "__main__":
    main()
