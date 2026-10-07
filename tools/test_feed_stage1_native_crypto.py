#!/usr/bin/env python3
"""
test_feed_stage1_native_crypto.py - Validation & Benchmark for Native Libcrypto Acceleration

SELF005 verification script:
1. Tests native secp256k1 ecrecover and Keccak-256 probing.
2. Evaluates failclosed behavior when library is missing or invalid.
3. Tests strict bounds, curve membership, and point-at-infinity checks against negative samples.
4. Validates against 180 real raw transactions from T003 candidates comparing with
   feed_stage1_shadow.pure_decode_signed_tx and eth_account.Account.recover_transaction.
5. Measures per-tx recovery and full-decode latencies (n, P50, P95, max, mean).
6. Assembles all conclusions strictly from computed criteria without static boilerplate.
"""

import os
import sys
import json
import time
import math
import hashlib
import argparse
from typing import Dict, List, Any, Tuple, Optional

# Ensure project root is in sys.path
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from tools.feed_stage1_native_crypto import (
    get_crypto_loader,
    native_ecrecover,
    native_keccak256,
    pure_ecrecover_fallback,
    pure_keccak256,
    SECP_N,
    SECP_P,
    KECCAK256_EMPTY_HEX,
    SHA3_256_EMPTY_HEX,
)
from tools.feed_stage1_shadow import (
    pure_decode_signed_tx,
    pure_ecrecover as shadow_pure_ecrecover,
    pure_keccak256 as shadow_pure_keccak256,
    rlp_decode,
    rlp_encode,
    DecodedSignedTx,
    UnsupportedTxError,
)
from eth_account import Account


def compute_sha256(filepath: str) -> str:
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def calc_percentiles(values: List[float]) -> Dict[str, float]:
    n = len(values)
    if n == 0:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "max": 0.0, "min": 0.0, "mean": 0.0}
    s = sorted(values)
    mean_val = sum(s) / n
    min_val = s[0]
    max_val = s[-1]

    def p(pct: float) -> float:
        k = (n - 1) * pct
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return s[int(k)]
        d0 = s[int(f)] * (c - k)
        d1 = s[int(c)] * (k - f)
        return d0 + d1

    return {
        "n": n,
        "p50": p(0.50),
        "p95": p(0.95),
        "max": max_val,
        "min": min_val,
        "mean": mean_val,
    }


def native_decode_signed_tx(raw_tx_bytes: bytes) -> DecodedSignedTx:
    """Decodes raw signed transaction bytes using native ecrecover and native keccak."""
    if not raw_tx_bytes:
        raise UnsupportedTxError("Empty raw transaction bytes")

    first_byte = raw_tx_bytes[0]
    tx_hash = "0x" + native_keccak256(raw_tx_bytes).hex()

    if first_byte == 0x03:
        raise UnsupportedTxError("Type 3 (EIP-4844 BlobTx) not supported")
    elif first_byte == 0x04:
        raise UnsupportedTxError("Type 4 (EIP-7702) unsupported")
    elif 0x64 <= first_byte < 0xC0:
        raise UnsupportedTxError(f"Internal Arbitrum tx prefix 0x{first_byte:02x} unsupported")
    elif first_byte not in (0x01, 0x02) and first_byte < 0xC0:
        raise UnsupportedTxError(f"Unrecognized transaction type prefix 0x{first_byte:02x}")

    if first_byte >= 0xC0:
        # Legacy
        items = rlp_decode(raw_tx_bytes)
        if not isinstance(items, list) or len(items) != 9:
            raise UnsupportedTxError(f"Legacy tx item count mismatch: {len(items)}")
        nonce_b, gp_b, gl_b, to_b, val_b, data_b, v_b, r_b, s_b = items
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gp_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(v_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        if v >= 35:
            chain_id = (v - 35) // 2
            recid = (v - 35) % 2
            signing_items = [nonce_b, gp_b, gl_b, to_b, val_b, data_b, chain_id, b"", b""]
        else:
            chain_id = None
            recid = v - 27
            signing_items = [nonce_b, gp_b, gl_b, to_b, val_b, data_b]

        sighash = native_keccak256(rlp_encode(signing_items))
        from_address = native_ecrecover(sighash, recid, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=0,
            input_data=input_data,
            chain_id=chain_id,
            gas_price=gas_price,
            raw_bytes=raw_tx_bytes,
        )

    elif first_byte == 0x01:
        # Type 1
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 11:
            raise UnsupportedTxError(f"Type-1 tx item count mismatch: {len(items)}")
        cid_b, nonce_b, gp_b, gl_b, to_b, val_b, data_b, al, y_b, r_b, s_b = items
        chain_id = int.from_bytes(cid_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        gas_price = int.from_bytes(gp_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(y_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        signing_items = [cid_b, nonce_b, gp_b, gl_b, to_b, val_b, data_b, al]
        sighash = native_keccak256(b"\x01" + rlp_encode(signing_items))
        from_address = native_ecrecover(sighash, v, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=1,
            input_data=input_data,
            chain_id=chain_id,
            gas_price=gas_price,
            access_list=al,
            raw_bytes=raw_tx_bytes,
        )

    elif first_byte == 0x02:
        # Type 2
        items = rlp_decode(raw_tx_bytes[1:])
        if not isinstance(items, list) or len(items) != 12:
            raise UnsupportedTxError(f"Type-2 tx item count mismatch: {len(items)}")
        cid_b, nonce_b, mp_b, mf_b, gl_b, to_b, val_b, data_b, al, y_b, r_b, s_b = items
        chain_id = int.from_bytes(cid_b, "big")
        nonce = int.from_bytes(nonce_b, "big")
        max_prio = int.from_bytes(mp_b, "big")
        max_fee = int.from_bytes(mf_b, "big")
        gas_limit = int.from_bytes(gl_b, "big")
        to_address = ("0x" + to_b.hex().lower()) if to_b else None
        value = int.from_bytes(val_b, "big")
        input_data = "0x" + data_b.hex()
        v = int.from_bytes(y_b, "big")
        r = int.from_bytes(r_b, "big")
        s = int.from_bytes(s_b, "big")

        signing_items = [cid_b, nonce_b, mp_b, mf_b, gl_b, to_b, val_b, data_b, al]
        sighash = native_keccak256(b"\x02" + rlp_encode(signing_items))
        from_address = native_ecrecover(sighash, v, r, s)
        return DecodedSignedTx(
            tx_hash=tx_hash,
            from_address=from_address,
            to_address=to_address,
            value=value,
            nonce=nonce,
            gas_limit=gas_limit,
            tx_type=2,
            input_data=input_data,
            chain_id=chain_id,
            max_priority_fee_per_gas=max_prio,
            max_fee_per_gas=max_fee,
            access_list=al,
            raw_bytes=raw_tx_bytes,
        )

    raise UnsupportedTxError(f"Unhandled transaction prefix 0x{first_byte:02x}")


def test_failclosed_behavior() -> Dict[str, Any]:
    """Tests that missing libcrypto triggers failclosed exception without false-passing."""
    loader = get_crypto_loader()
    real_lib = loader.lib
    real_group = loader._group
    real_order = loader._order

    dummy_hash = bytes(32)
    valid_r = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
    valid_s = 0x1234567890ABCDEF

    # Temporarily simulate uninitialized library state
    caught = False
    exc_type = None
    try:
        loader.lib = None
        native_ecrecover(dummy_hash, 0, valid_r, valid_s)
    except RuntimeError as e:
        caught = True
        exc_type = type(e).__name__
    except Exception as e:
        exc_type = type(e).__name__
    finally:
        loader.lib = real_lib
        loader._group = real_group
        loader._order = real_order

    status = "PASS" if caught else "FAIL"
    return {
        "test_name": "failclosed_on_missing_lib",
        "status": status,
        "expected_exception": "RuntimeError",
        "caught_exception": exc_type,
    }


def run_negative_checks() -> Dict[str, Any]:
    """Tests strict rejection of invalid signatures and boundary parameters."""
    dummy_hash = bytes(32)
    valid_r = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
    valid_s = 0x1234567890ABCDEF

    test_cases = [
        ("r_zero", dummy_hash, 0, 0, valid_s, ValueError),
        ("s_zero", dummy_hash, 0, valid_r, 0, ValueError),
        ("r_ge_n", dummy_hash, 0, SECP_N, valid_s, ValueError),
        ("s_ge_n", dummy_hash, 0, valid_r, SECP_N, ValueError),
        ("r_negative", dummy_hash, 0, -1, valid_s, ValueError),
        ("s_negative", dummy_hash, 0, valid_r, -1, ValueError),
        ("v_negative", dummy_hash, -1, valid_r, valid_s, ValueError),
        ("v_invalid_2", dummy_hash, 2, valid_r, valid_s, ValueError),
        ("v_invalid_35", dummy_hash, 35, valid_r, valid_s, ValueError),
        ("hash_short", b"\x00" * 31, 0, valid_r, valid_s, ValueError),
        ("hash_long", b"\x00" * 33, 0, valid_r, valid_s, ValueError),
        # Non-quadratic residue on secp256k1 (x=5: y^2 = 5^3 + 7 = 132 mod p has no root)
        ("non_curve_point_x5", dummy_hash, 0, 5, valid_s, ValueError),
    ]

    results = []
    passed_count = 0
    for name, mhash, v, r, s, expected_exc in test_cases:
        caught = False
        exc_name = None
        try:
            native_ecrecover(mhash, v, r, s)
        except expected_exc as e:
            caught = True
            exc_name = type(e).__name__
        except Exception as e:
            exc_name = type(e).__name__

        status = "PASS" if caught else "FAIL"
        if caught:
            passed_count += 1
        results.append({
            "test_name": name,
            "status": status,
            "expected_exception": expected_exc.__name__,
            "caught_exception": exc_name,
        })

    # Append failclosed check
    fc_res = test_failclosed_behavior()
    results.append(fc_res)
    total_cases = len(test_cases) + 1
    if fc_res["status"] == "PASS":
        passed_count += 1

    is_degenerate = total_cases == 0
    judgment = "PASS" if (passed_count == total_cases and not is_degenerate) else "FAIL"
    if is_degenerate:
        judgment = "DEGENERATE"

    return {
        "n_cases": total_cases,
        "n_passed": passed_count,
        "judgment": judgment,
        "details": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="SELF005 Native Crypto Acceleration Benchmark")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of txs tested (0=all 180)")
    args = parser.parse_args()

    start_wall_time = time.time()
    artifacts_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts"
    candidates_path = os.path.join(artifacts_dir, "ops/t2/feed/T003-logs/causal-input-candidates.jsonl")
    out_dir = os.path.join(artifacts_dir, "ops/t2/feed/SELF005-logs")
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "self005_report.json")

    loader = get_crypto_loader()

    # 1. Environment & Backend Info
    env_info = {
        "loaded_lib_path": loader.lib_path,
        "openssl_version": loader.openssl_version,
        "has_native_keccak": loader.has_native_keccak,
        "keccak_backend_desc": loader.keccak_backend_desc,
        "lib_loaded": loader.lib is not None,
    }

    # 2. Negative & failclosed checks
    neg_report = run_negative_checks()

    # 3. Real Transactions Test
    if not os.path.exists(candidates_path):
        print(f"ERROR: Candidates file not found at {candidates_path}")
        return 1

    all_raw_txs: List[str] = []
    with open(candidates_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            entry = json.loads(line_str)
            raw_txs = entry.get("raw_signed_transactions", [])
            all_raw_txs.extend(raw_txs)

    if args.limit > 0:
        all_raw_txs = all_raw_txs[: args.limit]

    n_txs = len(all_raw_txs)
    print(f"Loaded {n_txs} raw transactions from candidates.")

    # Verification against shadow and eth_account
    verification_results = []
    match_shadow_sender = 0
    match_eth_account_sender = 0
    match_shadow_hash = 0

    per_tx_native_ecrecover_latencies: List[float] = []
    per_tx_pure_ecrecover_latencies: List[float] = []
    per_tx_native_decode_latencies: List[float] = []
    per_tx_pure_decode_latencies: List[float] = []

    # Pre-extract decoded objects for pure recover timing
    prepared_recover_args = []

    for idx, raw_hex in enumerate(all_raw_txs):
        raw_bytes = bytes.fromhex(raw_hex.replace("0x", ""))

        # 1. Baseline decode via shadow
        t_pdec_start = time.perf_counter()
        shadow_dec = pure_decode_signed_tx(raw_bytes)
        t_pdec_end = time.perf_counter()
        per_tx_pure_decode_latencies.append((t_pdec_end - t_pdec_start) * 1e6)

        # 2. Native decode
        t_ndec_start = time.perf_counter()
        native_dec = native_decode_signed_tx(raw_bytes)
        t_ndec_end = time.perf_counter()
        per_tx_native_decode_latencies.append((t_ndec_end - t_ndec_start) * 1e6)

        # 3. Ground truth via eth_account
        eth_account_sender = Account.recover_transaction(raw_hex).lower()

        # Sender & Hash match checks
        c_shadow_sender = (native_dec.from_address.lower() == shadow_dec.from_address.lower())
        c_eth_sender = (native_dec.from_address.lower() == eth_account_sender)
        c_hash = (native_dec.tx_hash.lower() == shadow_dec.tx_hash.lower())

        if c_shadow_sender:
            match_shadow_sender += 1
        if c_eth_sender:
            match_eth_account_sender += 1
        if c_hash:
            match_shadow_hash += 1

        verification_results.append({
            "idx": idx,
            "tx_type": native_dec.tx_type,
            "match_shadow_sender": c_shadow_sender,
            "match_eth_sender": c_eth_sender,
            "match_hash": c_hash,
        })

        # Prepare for isolated ecrecover latency testing
        first_b = raw_bytes[0]
        if first_b >= 0xC0:
            items = rlp_decode(raw_bytes)
            v_b, r_b, s_b = items[6], items[7], items[8]
            v = int.from_bytes(v_b, "big")
            r = int.from_bytes(r_b, "big")
            s = int.from_bytes(s_b, "big")
            if v >= 35:
                recid = (v - 35) % 2
                signing_items = [items[0], items[1], items[2], items[3], items[4], items[5], (v - 35) // 2, b"", b""]
            else:
                recid = v - 27
                signing_items = [items[0], items[1], items[2], items[3], items[4], items[5]]
            sighash = native_keccak256(rlp_encode(signing_items))
        elif first_b == 0x01:
            items = rlp_decode(raw_bytes[1:])
            recid = int.from_bytes(items[8], "big")
            r = int.from_bytes(items[9], "big")
            s = int.from_bytes(items[10], "big")
            sighash = native_keccak256(b"\x01" + rlp_encode(items[:8]))
        elif first_b == 0x02:
            items = rlp_decode(raw_bytes[1:])
            recid = int.from_bytes(items[9], "big")
            r = int.from_bytes(items[10], "big")
            s = int.from_bytes(items[11], "big")
            sighash = native_keccak256(b"\x02" + rlp_encode(items[:9]))
        else:
            continue

        prepared_recover_args.append((sighash, recid, r, s))

    # Benchmark isolated ecrecover calls
    for sighash, recid, r, s in prepared_recover_args:
        # Native
        t0 = time.perf_counter()
        _ = native_ecrecover(sighash, recid, r, s)
        t1 = time.perf_counter()
        per_tx_native_ecrecover_latencies.append((t1 - t0) * 1e6)

        # Pure Python
        t0 = time.perf_counter()
        _ = pure_ecrecover_fallback(sighash, recid, r, s)
        t1 = time.perf_counter()
        per_tx_pure_ecrecover_latencies.append((t1 - t0) * 1e6)

    # Calculate statistics
    stats_native_ecrecover = calc_percentiles(per_tx_native_ecrecover_latencies)
    stats_pure_ecrecover = calc_percentiles(per_tx_pure_ecrecover_latencies)
    stats_native_decode = calc_percentiles(per_tx_native_decode_latencies)
    stats_pure_decode = calc_percentiles(per_tx_pure_decode_latencies)

    # Assemble speedup factors
    def calc_speedup(pure_val: float, native_val: float) -> Tuple[Optional[float], str]:
        if native_val <= 1e-9:
            return None, "DEGENERATE (native latency near zero)"
        speedup = pure_val / native_val
        diff = pure_val - native_val
        return speedup, f"{speedup:.2f}x (difference: {diff:.2f} us)"

    speedup_ecrecover_p50_val, speedup_ecrecover_p50_str = calc_speedup(
        stats_pure_ecrecover["p50"], stats_native_ecrecover["p50"]
    )
    speedup_ecrecover_mean_val, speedup_ecrecover_mean_str = calc_speedup(
        stats_pure_ecrecover["mean"], stats_native_ecrecover["mean"]
    )
    speedup_decode_p50_val, speedup_decode_p50_str = calc_speedup(
        stats_pure_decode["p50"], stats_native_decode["p50"]
    )
    speedup_decode_mean_val, speedup_decode_mean_str = calc_speedup(
        stats_pure_decode["mean"], stats_native_decode["mean"]
    )

    # Degradation and judgment checks
    is_tx_degenerate = (n_txs < 10)
    acc_shadow_sender = match_shadow_sender / n_txs if n_txs > 0 else 0.0
    acc_eth_sender = match_eth_account_sender / n_txs if n_txs > 0 else 0.0
    acc_hash = match_shadow_hash / n_txs if n_txs > 0 else 0.0

    verification_pass = (
        not is_tx_degenerate
        and match_shadow_sender == n_txs
        and match_eth_account_sender == n_txs
        and match_shadow_hash == n_txs
    )

    overall_judgment = (
        "PASS"
        if (verification_pass and neg_report["judgment"] == "PASS" and loader.lib is not None)
        else ("DEGENERATE" if (is_tx_degenerate or neg_report["judgment"] == "DEGENERATE") else "FAIL")
    )

    conclusion_text = (
        f"SELF005 judgment: {overall_judgment}. "
        f"Verified tx count: {n_txs}/180; "
        f"shadow match: {match_shadow_sender}/{n_txs} ({acc_shadow_sender*100:.2f}%), "
        f"eth_account match: {match_eth_account_sender}/{n_txs} ({acc_eth_sender*100:.2f}%), "
        f"hash match: {match_shadow_hash}/{n_txs} ({acc_hash*100:.2f}%); "
        f"Negative & failclosed tests: {neg_report['n_passed']}/{neg_report['n_cases']} passed; "
        f"ecrecover P50: pure={stats_pure_ecrecover['p50']:.2f}us, native={stats_native_ecrecover['p50']:.2f}us, "
        f"speedup={speedup_ecrecover_p50_str}; "
        f"Full decode P50: pure={stats_pure_decode['p50']:.2f}us, native={stats_native_decode['p50']:.2f}us, "
        f"speedup={speedup_decode_p50_str}."
    )

    report_data = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "overall_judgment": overall_judgment,
        "conclusion": conclusion_text,
        "environment": env_info,
        "negative_tests": neg_report,
        "tx_verification": {
            "n_total": n_txs,
            "match_shadow_sender": match_shadow_sender,
            "match_eth_account_sender": match_eth_account_sender,
            "match_shadow_hash": match_shadow_hash,
            "is_degenerate": is_tx_degenerate,
        },
        "benchmark_latencies_us": {
            "native_ecrecover": stats_native_ecrecover,
            "pure_ecrecover": stats_pure_ecrecover,
            "native_decode": stats_native_decode,
            "pure_decode": stats_pure_decode,
        },
        "speedup_summary": {
            "ecrecover_p50": speedup_ecrecover_p50_str,
            "ecrecover_mean": speedup_ecrecover_mean_str,
            "decode_p50": speedup_decode_p50_str,
            "decode_mean": speedup_decode_mean_str,
        },
    }

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)

    total_elapsed = time.time() - start_wall_time
    print("=== SELF005 Benchmark & Verification Completed ===")
    print(conclusion_text)
    print(f"Report JSON written to: {report_path}")
    print(f"Total script run time: {total_elapsed:.2f}s")

    return 0 if overall_judgment == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
