#!/usr/bin/env python3
"""
nevm_xlm_collect.py
N-002 Raw Collection and Mechanical Extraction for Stellar (XLM) - Corrective Revision.

Audit Compliance (N001_XLM_ACCOUNTING_AUDIT_CN.md):
1. Exact UTC Ledger Boundary: Binary search on Horizon /ledgers/{seq} closed_at to freeze
   exact 24h UTC window [L_start, L_end]. No 17,280 constant estimates.
2. Uniform Whole-Ledger Sampling: Samples whole ledgers across strata with known inclusion
   probabilities. Captures full pages of transactions and payments for each selected ledger.
3. Rigorous Asset Identity: Evaluates (asset_type, asset_code, asset_issuer) tuple.
   Raw Decimal and integer stroops (1e-7 units) only, no floats.
4. Independent Failure Cost Accounting: Captures whole-ledger transactions with include_failed=true.
   Preserves fee_charged, fee_account, source_account, and failure rates.
5. Strict Accounting Boundaries: Nominal path profit is explicitly flagged as NOT proven net
   arbitrage without whole-transaction closure, fee sponsorship proof, and cross-asset proof.
6. Run Isolation & Provenance: Timestamped run_id and dedicated directory. Never overwrites
   previous smoke or partial runs. Emits frozen plan, STARTED, manifest, and COMPLETED markers.
7. Conservative Rate Limiting: <= 0.5 rps (interval >= 2.0s), 429 exponential backoff.
"""

import os
import sys
import time
import json
import gzip
import signal
import hashlib
import random
import argparse
import urllib.request
import urllib.error
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

STROOP_FACTOR = Decimal("10000000") # 1 XLM = 10^7 stroops
DEFAULT_BASE_URL = "https://horizon.stellar.lobstr.co"
DEFAULT_DATA_ROOT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm"
DEADLINE_UTC_DEFAULT = "2026-10-09T20:36:35Z"
MAX_DISK_MB_DEFAULT = 1900 # < 2GB hard ceiling

def log(msg, logfile=None):
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    if logfile:
        try:
            with open(logfile, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

def parse_iso_utc(ts_str):
    """Parses ISO8601 / RFC3339 string (e.g. 2026-10-09T16:30:00Z) to epoch float."""
    if not ts_str:
        return 0.0
    ts_str = ts_str.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(ts_str)
        return dt.timestamp()
    except Exception:
        return 0.0

def to_stroops(val):
    """Converts a string or numeric value with up to 7 decimal places to integer stroops."""
    if val is None:
        return 0
    try:
        d = Decimal(str(val))
        return int((d * STROOP_FACTOR).to_integral_value())
    except (InvalidOperation, TypeError):
        return 0

def from_stroops(stroops):
    """Converts integer stroops back to exact Decimal string."""
    d = Decimal(stroops) / STROOP_FACTOR
    return f"{d:.7f}"

def get_asset_identity(asset_type, asset_code=None, asset_issuer=None):
    """
    Returns canonical asset identity dict.
    For native: asset_type='native', asset_code='XLM', asset_issuer=None.
    For credit: asset_type, asset_code, asset_issuer required.
    """
    if asset_type == "native" or (not asset_code and not asset_issuer):
        return {
            "asset_type": "native",
            "asset_code": "XLM",
            "asset_issuer": None,
            "canonical_id": "native:XLM:None"
        }
    return {
        "asset_type": str(asset_type),
        "asset_code": str(asset_code) if asset_code else "UNKNOWN",
        "asset_issuer": str(asset_issuer) if asset_issuer else "UNKNOWN",
        "canonical_id": f"{asset_type}:{asset_code}:{asset_issuer}"
    }

def are_assets_equal(a1, a2):
    """Strictly checks if two asset identities are identical in type, code, and issuer."""
    if not a1 or not a2:
        return False
    return (a1.get("asset_type") == a2.get("asset_type") and
            a1.get("asset_code") == a2.get("asset_code") and
            a1.get("asset_issuer") == a2.get("asset_issuer"))

def fetch_json_with_manifest(url, throttle=2.0, max_retries=3, logfile=None, manifest=None, raw_store_dir=None, store_prefix="http"):
    """
    Shared HTTP GET fetcher honoring throttle, recording manifest and saving gzipped raw response.
    """
    time.sleep(throttle)
    t0 = time.perf_counter()
    utc_start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    headers = {"User-Agent": "nevm-xlm-corrective-collector/2.0", "Accept": "application/json"}

    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                t1 = time.perf_counter()
                latency_ms = round((t1 - t0) * 1000.0, 2)
                raw_bytes = resp.read()
                status = resp.status
                sha256 = hashlib.sha256(raw_bytes).hexdigest()

                raw_rel_path = None
                if raw_store_dir:
                    os.makedirs(raw_store_dir, exist_ok=True)
                    fname = f"{store_prefix}_{int(time.time()*1000)}_{sha256[:10]}.json.gz"
                    full_p = os.path.join(raw_store_dir, fname)
                    with gzip.open(full_p, "wb") as f_gz:
                        f_gz.write(raw_bytes)
                    raw_rel_path = fname

                entry = {
                    "url": url,
                    "method": "GET",
                    "status": status,
                    "latency_ms": latency_ms,
                    "utc_timestamp": utc_start,
                    "bytes_len": len(raw_bytes),
                    "body_sha256": sha256,
                    "raw_gz_file": raw_rel_path
                }
                if manifest is not None:
                    manifest.append(entry)

                data = json.loads(raw_bytes.decode("utf-8"))
                return data

        except urllib.error.HTTPError as e:
            t1 = time.perf_counter()
            latency_ms = round((t1 - t0) * 1000.0, 2)
            if e.code == 429:
                backoff = (2 ** (attempt + 1)) * 5
                log(f"HTTP 429 for {url}. Exponential backoff {backoff}s...", logfile)
                time.sleep(backoff)
            else:
                log(f"HTTP {e.code} for {url} (attempt {attempt+1}/{max_retries}): {e}", logfile)
                time.sleep(2.0)
        except Exception as e:
            log(f"Fetch error for {url} (attempt {attempt+1}/{max_retries}): {e}", logfile)
            time.sleep(3.0)

    # If all failed:
    if manifest is not None:
        manifest.append({
            "url": url,
            "method": "GET",
            "status": 0,
            "latency_ms": 0.0,
            "utc_timestamp": utc_start,
            "bytes_len": 0,
            "body_sha256": None,
            "error": "Max retries exceeded"
        })
    return None

def get_ledger_meta(base_url, seq, throttle=2.0, logfile=None, manifest=None, raw_store_dir=None):
    """Retrieves ledger metadata (sequence, closed_at) for sequence."""
    url = f"{base_url}/ledgers/{seq}"
    data = fetch_json_with_manifest(url, throttle=throttle, logfile=logfile, manifest=manifest,
                                    raw_store_dir=raw_store_dir, store_prefix=f"ledger_{seq}_meta")
    if data and "sequence" in data and "closed_at" in data:
        return data["sequence"], data["closed_at"]
    return None, None

def get_latest_ledger(base_url, throttle=2.0, logfile=None, manifest=None, raw_store_dir=None):
    """Retrieves current tip ledger sequence and closed_at."""
    url = f"{base_url}/ledgers?order=desc&limit=1"
    data = fetch_json_with_manifest(url, throttle=throttle, logfile=logfile, manifest=manifest,
                                    raw_store_dir=raw_store_dir, store_prefix="ledger_latest")
    if data and "_embedded" in data and "records" in data["_embedded"]:
        records = data["_embedded"]["records"]
        if records:
            return records[0]["sequence"], records[0]["closed_at"]
    return None, None

def find_24h_boundary_ledger(base_url, end_seq, end_closed_at, throttle=2.0, logfile=None, manifest=None, raw_store_dir=None):
    """
    Binary search over Horizon /ledgers/{seq} closed_at to freeze exact 24h UTC window boundary.
    Target: find lowest ledger sequence L_start such that closed_at(L_start) >= (closed_at(end_seq) - 86400s).
    """
    end_epoch = parse_iso_utc(end_closed_at)
    target_start_epoch = end_epoch - 86400.0
    target_start_iso = datetime.fromtimestamp(target_start_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log(f"Searching exact 24h boundary for target UTC {target_start_iso} (epoch {target_start_epoch})...", logfile)

    # Initial bracket estimate around 17,280 ledgers (5s average)
    est_offset = 17280
    low = max(1, end_seq - 18500)
    high = end_seq - 16000

    # Verify low bracket
    _, low_closed_at = get_ledger_meta(base_url, low, throttle=throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_store_dir)
    low_epoch = parse_iso_utc(low_closed_at)
    while low_epoch > target_start_epoch and low > 1:
        low = max(1, low - 2000)
        _, low_closed_at = get_ledger_meta(base_url, low, throttle=throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_store_dir)
        low_epoch = parse_iso_utc(low_closed_at)

    # Verify high bracket
    _, high_closed_at = get_ledger_meta(base_url, high, throttle=throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_store_dir)
    high_epoch = parse_iso_utc(high_closed_at)
    while high_epoch < target_start_epoch and high < end_seq:
        high = min(end_seq, high + 2000)
        _, high_closed_at = get_ledger_meta(base_url, high, throttle=throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_store_dir)
        high_epoch = parse_iso_utc(high_closed_at)

    # Binary search to narrow down to exact ledger
    best_seq = high
    best_closed_at = high_closed_at

    while low <= high:
        mid = (low + high) // 2
        _, mid_closed_at = get_ledger_meta(base_url, mid, throttle=throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_store_dir)
        mid_epoch = parse_iso_utc(mid_closed_at)

        if mid_epoch >= target_start_epoch:
            best_seq = mid
            best_closed_at = mid_closed_at
            high = mid - 1
        else:
            low = mid + 1

    log(f"Exact 24h boundary frozen: L_start={best_seq} (closed_at={best_closed_at}) -> L_end={end_seq} (closed_at={end_closed_at})", logfile)
    return best_seq, best_closed_at

def generate_sampling_plan(start_seq, end_seq, start_closed_at, end_closed_at, sample_count=24, seed=20261010):
    """
    Generates a reproducible, stratified uniform whole-ledger sampling plan with known inclusion probabilities.
    Divides [start_seq, end_seq] into sample_count strata.
    """
    total_ledgers = end_seq - start_seq + 1
    if sample_count > total_ledgers:
        sample_count = total_ledgers

    rng = random.Random(seed)
    step = total_ledgers // sample_count

    strata = []
    sample_ledgers = []

    for i in range(sample_count):
        s_low = start_seq + i * step
        s_high = start_seq + (i + 1) * step - 1 if i < sample_count - 1 else end_seq
        stratum_size = s_high - s_low + 1
        chosen = s_low + rng.randint(0, stratum_size - 1)
        prob = round(1.0 / stratum_size, 8)

        strata.append({
            "stratum_index": i,
            "start_ledger": s_low,
            "end_ledger": s_high,
            "stratum_size": stratum_size,
            "sampled_ledger": chosen,
            "inclusion_probability": prob
        })
        sample_ledgers.append(chosen)

    plan = {
        "sampling_method": "stratified_uniform_whole_ledger",
        "seed": seed,
        "sample_count": sample_count,
        "window_start_ledger": start_seq,
        "window_start_closed_at": start_closed_at,
        "window_end_ledger": end_seq,
        "window_end_closed_at": end_closed_at,
        "total_ledgers_in_window": total_ledgers,
        "sample_ledgers": sample_ledgers,
        "strata": strata
    }
    return plan

def check_disk_usage(path, max_mb=MAX_DISK_MB_DEFAULT):
    """Checks total MB used in path; returns True if within budget."""
    if not os.path.exists(path):
        return True
    total_bytes = 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                total_bytes += os.path.getsize(fp)
            except Exception:
                pass
    mb = total_bytes / (1024 * 1024)
    return mb <= max_mb

def process_ledger_full(base_url, seq, run_dir, throttle=2.0, logfile=None, manifest=None, raw_pages_dir=None):
    """
    Fetches all pages of /ledgers/{seq}/transactions?include_failed=true
    and /ledgers/{seq}/payments?include_failed=true.
    Returns:
    - tx_summary: summary dict of ledger transactions and failure statistics
    - tx_meta_map: dict of tx_hash -> tx metadata
    - candidate_arbs: list of extracted candidate path payment arbitrage records
    - payment_count: count of payments in ledger
    """
    # 1. Fetch transactions with include_failed=true
    tx_records = []
    tx_url = f"{base_url}/ledgers/{seq}/transactions?include_failed=true&limit=200&order=asc"
    page = 1

    while tx_url:
        data = fetch_json_with_manifest(
            tx_url, throttle=throttle, logfile=logfile, manifest=manifest,
            raw_store_dir=raw_pages_dir, store_prefix=f"ledger_{seq}_tx_p{page}"
        )
        if not data or "_embedded" not in data or "records" not in data["_embedded"]:
            break
        recs = data["_embedded"]["records"]
        # Ensure records belong to this ledger
        ledger_recs = [r for r in recs if r.get("ledger") == seq]
        tx_records.extend(ledger_recs)

        # Check pagination
        next_link = data.get("_links", {}).get("next", {}).get("href")
        if next_link and len(recs) == 200 and len(ledger_recs) == len(recs):
            tx_url = next_link
            page += 1
        else:
            break

    # Build tx map and calculate failure statistics
    tx_meta_map = {}
    failed_tx_list = []
    total_fee_charged = 0
    failed_fee_charged = 0
    successful_tx_count = 0
    failed_tx_count = 0

    for tx in tx_records:
        h = tx.get("hash")
        if h:
            tx_meta_map[h] = tx
        fee = int(tx.get("fee_charged", 0) or 0)
        total_fee_charged += fee
        is_succ = tx.get("successful", True)
        if is_succ:
            successful_tx_count += 1
        else:
            failed_tx_count += 1
            failed_fee_charged += fee
            failed_tx_list.append({
                "hash": h,
                "fee_charged": fee,
                "fee_account": tx.get("fee_account"),
                "source_account": tx.get("source_account"),
                "operation_count": tx.get("operation_count")
            })

    tx_summary = {
        "ledger": seq,
        "total_transactions": len(tx_records),
        "successful_transactions": successful_tx_count,
        "failed_transactions": failed_tx_count,
        "total_fee_charged_stroops": total_fee_charged,
        "failed_fee_charged_stroops": failed_fee_charged,
        "failed_transactions_detail": failed_tx_list
    }

    # 2. Fetch payments with include_failed=true
    pay_records = []
    pay_url = f"{base_url}/ledgers/{seq}/payments?include_failed=true&limit=200&order=asc"
    page = 1

    while pay_url:
        data = fetch_json_with_manifest(
            pay_url, throttle=throttle, logfile=logfile, manifest=manifest,
            raw_store_dir=raw_pages_dir, store_prefix=f"ledger_{seq}_pay_p{page}"
        )
        if not data or "_embedded" not in data or "records" not in data["_embedded"]:
            break
        recs = data["_embedded"]["records"]
        # Verify paging token / ledger принадлежность
        valid_recs = []
        for r in recs:
            pt = int(r.get("paging_token", 0) or 0)
            rec_seq = pt >> 32
            if rec_seq == seq:
                valid_recs.append(r)
        pay_records.extend(valid_recs)

        next_link = data.get("_links", {}).get("next", {}).get("href")
        if next_link and len(recs) == 200 and len(valid_recs) == len(recs):
            pay_url = next_link
            page += 1
        else:
            break

    # 3. Extract candidate path payments and nominal loops
    candidate_arbs = []
    for rec in pay_records:
        rec_type = rec.get("type", "")
        if "path_payment" not in rec_type:
            continue

        sender = rec.get("from")
        recipient = rec.get("to")
        is_self_loop = (sender is not None and sender == recipient)

        src_asset = get_asset_identity(rec.get("source_asset_type"), rec.get("source_asset_code"), rec.get("source_asset_issuer"))
        dst_asset = get_asset_identity(rec.get("asset_type"), rec.get("asset_code"), rec.get("asset_issuer"))
        is_same_asset = are_assets_equal(src_asset, dst_asset)

        src_stroops = to_stroops(rec.get("source_amount"))
        dst_stroops = to_stroops(rec.get("amount"))

        is_profitable_nominal = False
        nominal_profit_stroops = None
        if is_self_loop and is_same_asset and dst_stroops > src_stroops:
            is_profitable_nominal = True
            nominal_profit_stroops = dst_stroops - src_stroops

        tx_hash = rec.get("transaction_hash")
        tx_meta = tx_meta_map.get(tx_hash, {})

        # Check fee sponsorship
        fee_account = tx_meta.get("fee_account")
        source_account = tx_meta.get("source_account")
        is_sponsored_fee = bool(fee_account and source_account and fee_account != source_account)

        if is_self_loop or is_profitable_nominal:
            cand = {
                "transaction_hash": tx_hash,
                "operation_id": rec.get("id"),
                "ledger": seq,
                "created_at": rec.get("created_at"),
                "type": rec_type,
                "from": sender,
                "to": recipient,
                "is_self_loop": is_self_loop,
                "is_same_asset": is_same_asset,
                "source_asset": src_asset,
                "destination_asset": dst_asset,
                "source_amount_stroops": src_stroops,
                "destination_amount_stroops": dst_stroops,
                "source_amount_decimal": rec.get("source_amount"),
                "destination_amount_decimal": rec.get("amount"),
                "path": rec.get("path", []),
                "is_profitable_nominal": is_profitable_nominal,
                "nominal_profit_stroops": nominal_profit_stroops,
                "strict_arbitrage_proven": False, # Accounting rule: cannot claim complete net arb without full proof
                "accounting_caveat": "Nominal path profit only; other operations, cross-asset values, and fee payer control unverified.",
                "tx_successful": tx_meta.get("successful"),
                "fee_charged_stroops": tx_meta.get("fee_charged"),
                "max_fee_stroops": tx_meta.get("max_fee"),
                "fee_account": fee_account,
                "source_account": source_account,
                "is_sponsored_fee": is_sponsored_fee,
                "raw_operation": rec
            }
            candidate_arbs.append(cand)

    return tx_summary, pay_records, candidate_arbs

def terminate_conflicting_collector(own_pid, logfile=None):
    """
    Deliverable 3: Signals ONLY own research PID 98894 SIGTERM if it exists and matches
    nevm_xlm_collect.py. Does not touch original agy 91228 or other PIDs.
    """
    target_pid = 98894
    if target_pid == own_pid:
        return

    try:
        # Check if PID 98894 exists
        os.kill(target_pid, 0)
    except OSError:
        log(f"PID {target_pid} does not exist. No conflicting process to terminate.", logfile)
        return

    # Verify process command line contains nevm_xlm_collect.py
    try:
        with open(f"/proc/{target_pid}/cmdline", "rb") as f:
            cmd = f.read().decode("utf-8", errors="ignore")
    except Exception:
        # On macOS /proc does not exist; use ps
        import subprocess
        try:
            out = subprocess.check_output(["ps", "-p", str(target_pid), "-o", "command="]).decode("utf-8")
            cmd = out.strip()
        except Exception:
            cmd = ""

    if "nevm_xlm_collect" in cmd:
        log(f"Sending SIGTERM to matched prior research collector PID {target_pid} ({cmd[:60]})...", logfile)
        try:
            os.kill(target_pid, signal.SIGTERM)
            time.sleep(1.0)
            log(f"SIGTERM sent to PID {target_pid}.", logfile)
        except Exception as e:
            log(f"Failed to send SIGTERM to PID {target_pid}: {e}", logfile)
    else:
        log(f"PID {target_pid} command line does not match nevm_xlm_collect ('{cmd[:60]}'). Leaving untouched.", logfile)

def main():
    parser = argparse.ArgumentParser(description="Stellar N-002 Corrective Collector")
    parser.add_argument("--seed", type=int, default=20261010)
    parser.add_argument("--samples", type=int, default=24, help="Number of whole ledgers to sample across 24h")
    parser.add_argument("--throttle", type=float, default=2.0, help="Sleep seconds between HTTP requests (<=0.5 rps)")
    parser.add_argument("--data-root", type=str, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--deadline-utc", type=str, default=DEADLINE_UTC_DEFAULT)
    parser.add_argument("--max-disk-mb", type=int, default=MAX_DISK_MB_DEFAULT)
    parser.add_argument("--terminate-prior-pid", action="store_true", default=True, help="Signal SIGTERM to PID 98894 if matched")
    args = parser.parse_args()

    # Generate unique run ID and dedicated directory
    ts_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_id = f"run_{ts_str}_{random.randint(1000, 9999)}"
    run_dir = os.path.join(args.data_root, "runs", run_id)
    raw_pages_dir = os.path.join(run_dir, "raw_pages")
    extracted_dir = os.path.join(run_dir, "extracted")
    logs_dir = os.path.join(run_dir, "logs")

    os.makedirs(raw_pages_dir, exist_ok=True)
    os.makedirs(extracted_dir, exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)

    logfile = os.path.join(logs_dir, "collector.log")
    plan_file = os.path.join(run_dir, "plan.json")
    started_file = os.path.join(run_dir, "N002_STARTED.json")
    completed_file = os.path.join(run_dir, "N002_COMPLETED.json")
    manifest_file = os.path.join(run_dir, "manifest.json")

    log(f"==================================================================", logfile)
    log(f"Starting Stellar N-002 Corrective Collector", logfile)
    log(f"Run ID: {run_id} | PID: {os.getpid()} | Run Dir: {run_dir}", logfile)
    log(f"Rate throttle: {args.throttle}s (<= {round(1.0/args.throttle, 3)} rps) | Seed: {args.seed}", logfile)
    log(f"Deadline UTC: {args.deadline_utc} | Max Disk MB: {args.max_disk_mb}", logfile)
    log(f"==================================================================", logfile)

    # Deliverable 3: When new collector is ready, signal PID 98894 SIGTERM
    if args.terminate_prior_pid:
        terminate_conflicting_collector(os.getpid(), logfile=logfile)

    manifest = []
    deadline_epoch = parse_iso_utc(args.deadline_utc)

    # 1. Query latest ledger
    latest_seq, latest_closed_at = get_latest_ledger(DEFAULT_BASE_URL, throttle=args.throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_pages_dir)
    if not latest_seq:
        log("FATAL: Failed to query latest ledger from Horizon. Aborting.", logfile)
        sys.exit(1)

    # 2. Binary search exact 24h UTC boundary ledger
    start_seq, start_closed_at = find_24h_boundary_ledger(
        DEFAULT_BASE_URL, latest_seq, latest_closed_at,
        throttle=args.throttle, logfile=logfile, manifest=manifest, raw_store_dir=raw_pages_dir
    )

    # 3. Generate frozen sampling plan
    plan = generate_sampling_plan(
        start_seq=start_seq, end_seq=latest_seq,
        start_closed_at=start_closed_at, end_closed_at=latest_closed_at,
        sample_count=args.samples, seed=args.seed
    )
    with open(plan_file, "w", encoding="utf-8") as f_plan:
        json.dump(plan, f_plan, indent=2, ensure_ascii=False)
    log(f"Frozen sampling plan saved to {plan_file} ({len(plan['sample_ledgers'])} ledgers)", logfile)

    # 4. Emit unique N002_STARTED.json
    utc_start = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    started_meta = {
        "status": "STARTED",
        "run_id": run_id,
        "collector_pid": os.getpid(),
        "started_at": utc_start,
        "deadline_utc": args.deadline_utc,
        "run_dir": run_dir,
        "plan_file": plan_file,
        "rate_throttle_sec": args.throttle,
        "rate_throttle_rps": round(1.0 / args.throttle, 3),
        "window_start_ledger": start_seq,
        "window_start_closed_at": start_closed_at,
        "window_end_ledger": latest_seq,
        "window_end_closed_at": latest_closed_at,
        "sample_points_planned": len(plan["sample_ledgers"]),
        "disk_limit_mb": args.max_disk_mb
    }
    with open(started_file, "w", encoding="utf-8") as f_st:
        json.dump(started_meta, f_st, indent=2, ensure_ascii=False)
    log(f"Emitted unique STARTED marker at {started_file}", logfile)

    # 5. Open output files for streaming extracted data
    candidates_file = os.path.join(extracted_dir, "candidate_arb_transactions_raw.jsonl.gz")
    payments_file = os.path.join(extracted_dir, "sampled_payments_raw.jsonl.gz")
    tx_summary_file = os.path.join(extracted_dir, "ledger_transactions_summary.jsonl.gz")

    total_payments = 0
    total_candidates = 0
    nominal_profitable_count = 0
    total_ledger_txs = 0
    total_failed_txs = 0
    total_fee_charged = 0
    total_failed_fee_charged = 0
    ledgers_processed = 0
    termination_reason = "COMPLETED"

    with gzip.open(candidates_file, "wt", encoding="utf-8") as gz_cand, \
         gzip.open(payments_file, "wt", encoding="utf-8") as gz_pay, \
         gzip.open(tx_summary_file, "wt", encoding="utf-8") as gz_tx:

        for idx, lseq in enumerate(plan["sample_ledgers"]):
            # Check deadline
            now_epoch = time.time()
            if now_epoch >= (deadline_epoch - 60):
                log(f"Approaching deadline {args.deadline_utc} (remaining < 60s). Gracefully stopping.", logfile)
                termination_reason = "DEADLINE_REACHED"
                break

            # Check disk usage
            if not check_disk_usage(args.data_root, max_mb=args.max_disk_mb):
                log(f"Disk quota limit ({args.max_disk_mb} MB) reached. Gracefully stopping.", logfile)
                termination_reason = "DISK_LIMIT_REACHED"
                break

            log(f"[{idx+1}/{len(plan['sample_ledgers'])}] Processing ledger {lseq}...", logfile)
            tx_sum, pay_recs, cands = process_ledger_full(
                DEFAULT_BASE_URL, lseq, run_dir, throttle=args.throttle,
                logfile=logfile, manifest=manifest, raw_pages_dir=raw_pages_dir
            )

            gz_tx.write(json.dumps(tx_sum, ensure_ascii=False) + "\n")
            for p in pay_recs:
                gz_pay.write(json.dumps(p, ensure_ascii=False) + "\n")
            for c in cands:
                gz_cand.write(json.dumps(c, ensure_ascii=False) + "\n")

            ledgers_processed += 1
            total_ledger_txs += tx_sum["total_transactions"]
            total_failed_txs += tx_sum["failed_transactions"]
            total_fee_charged += tx_sum["total_fee_charged_stroops"]
            total_failed_fee_charged += tx_sum["failed_fee_charged_stroops"]
            total_payments += len(pay_recs)
            total_candidates += len(cands)
            nominal_profitable_count += len([c for c in cands if c.get("is_profitable_nominal")])

            log(f"  -> Ledger {lseq}: Txs={tx_sum['total_transactions']} (Failed={tx_sum['failed_transactions']}, FailedFee={tx_sum['failed_fee_charged_stroops']} stroops), Payments={len(pay_recs)}, Candidates={len(cands)}", logfile)

            # Periodically write manifest to disk
            with open(manifest_file, "w", encoding="utf-8") as f_man:
                json.dump(manifest, f_man, indent=2, ensure_ascii=False)

    # 6. Final manifest and COMPLETED summary
    utc_end = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(manifest_file, "w", encoding="utf-8") as f_man:
        json.dump(manifest, f_man, indent=2, ensure_ascii=False)

    completed_meta = {
        "status": termination_reason,
        "run_id": run_id,
        "collector_pid": os.getpid(),
        "utc_started": utc_start,
        "utc_completed": utc_end,
        "sample_points_planned": len(plan["sample_ledgers"]),
        "sample_points_collected": ledgers_processed,
        "total_ledger_txs": total_ledger_txs,
        "total_failed_txs": total_failed_txs,
        "failure_rate": round(total_failed_txs / total_ledger_txs, 4) if total_ledger_txs > 0 else 0.0,
        "total_fee_charged_stroops": total_fee_charged,
        "failed_fee_charged_stroops": total_failed_fee_charged,
        "total_payments_sampled": total_payments,
        "candidate_arb_count": total_candidates,
        "profitable_same_asset_nominal_loops": nominal_profitable_count,
        "strict_arbitrage_proven_count": 0,
        "accounting_note": "Nominal profit counts are path-level candidates; full-tx net closure and cross-asset equivalence not asserted.",
        "files": {
            "plan": plan_file,
            "manifest": manifest_file,
            "raw_pages_dir": raw_pages_dir,
            "candidates_gz": candidates_file,
            "payments_gz": payments_file,
            "transactions_summary_gz": tx_summary_file,
            "logfile": logfile
        }
    }

    with open(completed_file, "w", encoding="utf-8") as f_comp:
        json.dump(completed_meta, f_comp, indent=2, ensure_ascii=False)

    log(f"Collection finished with status {termination_reason}. Completed marker at {completed_file}", logfile)

if __name__ == "__main__":
    main()
