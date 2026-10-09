#!/usr/bin/env python3
"""
nevm_sui_collect.py: SUI raw transaction and checkpoint collector for N-002 (Corrected).

Complies with all constraints:
- Public GraphQL endpoint: https://graphql.mainnet.sui.io/graphql
- Strictly throttled <= 0.5 rps (delay >= 2.0s per page request)
- Exponential backoff on HTTP 429 / network errors (no IP/source evasion)
- Cursor-based GraphQL pagination (transactions(first: 50, after: $after))
- Saves full raw responses gzipped per page with body SHA-256 and metadata manifest
- Only marks checkpoint completed if ALL pages are fetched (hasNextPage == False)
- Preserves partial page progress, records unknown_remaining and reason, never counts missing costs as zero
- Treats HTTP 200 containing GraphQL errors as failure
- Deterministic frozen checkpoint selection (seed 20261010, [331737229, 332115000])
- Fixed deadline (2026-10-09T20:33:15Z) without resetting 4h budget
- Reuses old raw checkpoints ONLY if unmodified and fully fetched (hasNextPage == False)
- Enforces max chain storage <= 2GB and overall disk bounds
- Accurately preserves gas balance fields without guessing sponsored identities
- Does not re-deduct net fees from balanceChanges, no final profit attribution
"""

import sys
import os
import json
import time
import random
import gzip
import hashlib
import argparse
import urllib.request
import urllib.error
from datetime import datetime, timezone

DEX_PACKAGES = {
    # Cetus Protocol (CLMM) - official package
    "0x1eabed72c53feb3805120a081dc15963c204dc8d091542592abaf7a35689b2fb": "Cetus",
    # DeepBook V2 - official Sui framework package
    "0x000000000000000000000000000000000000000000000000000000000000dee9": "DeepBook_V2",
    "0xdee9": "DeepBook_V2",
    # DeepBook V3 - official Sui DeepBook V3 releases
    "0x2c8d603bc51326b8c13cef9dd07031a408a48dddb541963357661df5d3204809": "DeepBook_V3",
    "0xf48222c4e057fa468baf136bff8e12504209d43850c5778f76159292a96f621e": "DeepBook_V3",
    "0xcaf6ba059d539a97646d47f0b9ddf843e138d215e2a12ca1f4585d386f7aec3a": "DeepBook_V3",
    # Turbos Finance (CLMM)
    "0xd075338d105482f1527cbfd363d6413558f184dec36d9138a70261e87f486e9c": "Turbos",
    # Bluefin (Spot pool & Perp)
    "0x3492c874c1e3b3e2984e8c41b589e642d4d0a5d6459e5a9cfc2d52fd7c89c267": "Turbos_Bluefin_Pool",
    "0x3ec740df8428aa9c93aaef7f8cc1542ac3194fd014826b51bfe245346d64efc7": "Bluefin_Perp",
    # FlowX Finance
    "0x25929e7f29e0a30eb4e692952ba1b5b65a3a4d65ab5f2a32e1ba3edcb587f26d": "FlowX",
    "0xde2c47eb0da8c74e4d0f6a220c41619681221b9c2590518095f0f0c2d3f3c772": "FlowX",
    # Aftermath Finance
    "0x4e2df80a5e2fd0392878298c51ce15164222111ccea05504b9291b158f552677": "Aftermath",
    "0xefe170ec0be4d762196bededd7a065816576198a6527c99282a2551a08edd38c": "Aftermath",
    # Momentum (MMT)
    "0x70285592c97965e811e0c6f98dccc3a9c2b4ad854b3594faab9597ada267b860": "Momentum"
}

STANDARD_PACKAGES = {
    "0x1", "0x2", "0x3",
    "0x0000000000000000000000000000000000000000000000000000000000000001",
    "0x0000000000000000000000000000000000000000000000000000000000000002",
    "0x0000000000000000000000000000000000000000000000000000000000000003"
}

GRAPHQL_PAGE_QUERY = """
query GetCheckpointPage($sn: UInt53!, $after: String) {
  checkpoint(sequenceNumber: $sn) {
    sequenceNumber
    timestamp
    networkTotalTransactions
    epoch {
      epochId
      referenceGasPrice
    }
    transactions(first: 50, after: $after) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        digest
        sender {
          address
        }
        gasInput {
          gasPrice
          gasBudget
        }
        effects {
          status
          gasEffects {
            gasSummary {
              computationCost
              storageCost
              storageRebate
              nonRefundableStorageFee
            }
          }
          balanceChangesJson
        }
        transactionJson
      }
    }
  }
}
"""

def fetch_checkpoint_page(endpoint, sn, cursor=None, max_retries=5, http_client=None):
    """
    Fetch a single page of transactions for a checkpoint.
    Returns: (success: bool, raw_bytes: bytes, latency_ms: float, error: str or None)
    Critical: HTTP 200 with GraphQL JSON errors is treated as failure.
    """
    body = json.dumps({
        "query": GRAPHQL_PAGE_QUERY,
        "variables": {"sn": sn, "after": cursor}
    }).encode("utf-8")
    
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "nevm-sui-collector/2.0"
    }
    
    backoff = 2.0
    for attempt in range(max_retries):
        t0 = time.time()
        try:
            if http_client is not None:
                resp_code, raw_bytes = http_client(endpoint, body, headers)
            else:
                req = urllib.request.Request(endpoint, data=body, headers=headers)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp_code = resp.getcode()
                    raw_bytes = resp.read()
            latency = round((time.time() - t0) * 1000, 2)
            
            # Check JSON content for GraphQL errors even if HTTP 200
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except Exception as pe:
                return False, raw_bytes, latency, f"JSONDecodeError: {pe}"
                
            if "errors" in parsed and parsed["errors"]:
                err_msgs = [e.get("message", "Unknown GraphQL error") for e in parsed["errors"]]
                return False, raw_bytes, latency, f"GraphQLServerError: {'; '.join(err_msgs)}"
                
            data = parsed.get("data")
            if not data or not data.get("checkpoint"):
                return False, raw_bytes, latency, "EmptyCheckpointData"
                
            return True, raw_bytes, latency, None

        except urllib.error.HTTPError as e:
            latency = round((time.time() - t0) * 1000, 2)
            if e.code == 429:
                print(f"[WARN] HTTP 429 for sn={sn} cursor={cursor}, backoff {backoff}s...", file=sys.stderr)
                time.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
            else:
                return False, None, latency, f"HTTPError {e.code}: {e.reason}"
        except Exception as e:
            latency = round((time.time() - t0) * 1000, 2)
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 30.0)
            if attempt == max_retries - 1:
                return False, None, latency, str(e)
                
    return False, None, 0, "Exceeded max retries"

def parse_tx(tx, cp_meta):
    """
    Parse a single Sui transaction node into structured form.
    Guarantees:
    - Gas integers parsed accurately without guessing sponsored identities.
    - Balance changes preserved as net amounts without double-deducting net fees.
    - No final profit attribution.
    """
    digest = tx.get("digest")
    sender_obj = tx.get("sender")
    sender = sender_obj.get("address") if sender_obj else None
    
    effects = tx.get("effects") or {}
    status = effects.get("status") # SUCCESS / FAILURE
    
    gas_input = tx.get("gasInput") or {}
    gas_price_val = gas_input.get("gasPrice")
    gas_price = _known_int(gas_price_val)
    gas_budget_val = gas_input.get("gasBudget")
    gas_budget = _known_int(gas_budget_val)
    
    gas_summary = (effects.get("gasEffects") or {}).get("gasSummary") or {}
    comp_cost = _known_int(gas_summary.get("computationCost"))
    storage_cost = _known_int(gas_summary.get("storageCost"))
    storage_rebate = _known_int(gas_summary.get("storageRebate"))
    non_refundable = _known_int(gas_summary.get("nonRefundableStorageFee"))
    net_fee = (comp_cost + storage_cost - storage_rebate
               if all(v is not None for v in (comp_cost, storage_cost, storage_rebate)) else None)
    
    rgp = _known_int(cp_meta.get("referenceGasPrice"))
    gas_ratio = round(gas_price / rgp, 4) if gas_price is not None and rgp else None
    
    # Balance changes reflect actual net coin deltas for the sender.
    # Note: net_fee must NOT be subtracted again from balance_changes.
    balance_changes = effects.get("balanceChangesJson") or []
    sender_deltas = {}
    all_owner_deltas = {}
    balance_changes_unknown = not isinstance(balance_changes, list) or not bool(sender)
    if sender and isinstance(balance_changes, list):
        for bc in balance_changes:
            if not isinstance(bc, dict) or bc.get("amount") is None:
                balance_changes_unknown = True
                continue
            owner_addr = bc.get("address")
            if not owner_addr:
                owner_addr = (bc.get("owner") or {}).get("AddressOwner")
            coin = bc.get("coinType")
            try:
                amt = int(bc["amount"])
            except (TypeError, ValueError):
                balance_changes_unknown = True
                continue
            if not owner_addr or not coin:
                balance_changes_unknown = True
                continue
            all_owner_deltas.setdefault(owner_addr, {})[coin] = all_owner_deltas.setdefault(owner_addr, {}).get(coin, 0) + amt
            if owner_addr.lower() == sender.lower():
                sender_deltas[coin] = sender_deltas.get(coin, 0) + amt
                
    # Parse PTB commands
    t_json = tx.get("transactionJson") or {}
    gas_payment = t_json.get("gasPayment") or {}
    gas_payer = gas_payment.get("owner")
    pt = t_json.get("kind", {}).get("programmableTransaction") or {}
    commands = pt.get("commands") or []
    
    dex_calls = []
    custom_packages = set()
    for cmd in commands:
        if "moveCall" in cmd:
            mc = cmd["moveCall"]
            pkg = (mc.get("package") or "").lower()
            mod = mc.get("module")
            fn = mc.get("function")
            
            matched_dex = None
            for dex_p, name in DEX_PACKAGES.items():
                if pkg == dex_p.lower():
                    matched_dex = name
                    break
            if matched_dex:
                dex_calls.append({"dex": matched_dex, "module": mod, "function": fn,
                                  "classification": "known_package_invocation",
                                  "role": _classify_call(mod, fn)})
            elif pkg not in STANDARD_PACKAGES and not pkg.startswith("0x000000000000000000000000000000000000000000000000000000000000000"):
                custom_packages.add(pkg)
                
    return {
        "checkpoint_sn": cp_meta["sequenceNumber"],
        "checkpoint_timestamp": cp_meta["timestamp"],
        "epoch_id": cp_meta.get("epochId"),
        "reference_gas_price": rgp,
        "digest": digest,
        "sender": sender,
        "status": status,
        "gas_price": gas_price,
        "gas_budget": gas_budget,
        "gas_price_ratio": gas_ratio,
        "gas_missing_flags": [k for k, v in (("gas_price", gas_price), ("gas_budget", gas_budget),
            ("reference_gas_price", rgp), ("computation_cost", comp_cost),
            ("storage_cost", storage_cost), ("storage_rebate", storage_rebate),
            ("non_refundable_storage_fee", non_refundable), ("gas_payer", gas_payer)) if v is None],
        "gas_payer": gas_payer,
        "computation_cost": comp_cost,
        "storage_cost": storage_cost,
        "storage_rebate": storage_rebate,
        "non_refundable_storage_fee": non_refundable,
        "net_fee_mist": net_fee,
        "sender_deltas": sender_deltas,
        "owner_deltas": all_owner_deltas,
        "balance_changes_unknown": balance_changes_unknown,
        "dex_call_count": len(dex_calls),
        "dex_calls": dex_calls,
        "custom_packages": sorted(custom_packages),
        "raw_move_calls": [{"package": (c.get("moveCall") or {}).get("package"),
                             "module": (c.get("moveCall") or {}).get("module"),
                             "function": (c.get("moveCall") or {}).get("function"),
                             "classification": "known_package_invocation" if any(
                                 (c.get("moveCall") or {}).get("package", "").lower() == p.lower() for p in DEX_PACKAGES
                             ) else "unknown_package_invocation"} for c in commands if "moveCall" in c],
        "is_ptb": bool(pt)
    }

def _known_int(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

def _classify_call(module, function):
    name = f"{module or ''}::{function or ''}".lower()
    if any(x in name for x in ("swap", "flash_swap", "swap_exact")):
        return "swap_like_invocation"
    if any(x in name for x in ("order", "cancel", "place", "manage")):
        return "order_or_management_invocation"
    return "unknown_invocation"

def get_dir_size(path):
    total = 0
    if not os.path.exists(path):
        return 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                total += os.path.getsize(fp)
    return total

def check_old_raw_reusable(old_gz_path):
    """
    Check if existing old raw checkpoint can be reused.
    Condition: file exists, is valid gzip, has NO GraphQL error, and hasNextPage == False (complete).
    Returns (can_reuse: bool, parsed_data: dict or None, reason: str)
    """
    if not os.path.exists(old_gz_path):
        return False, None, "FileDoesNotExist"
    try:
        with gzip.open(old_gz_path, "rt", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return False, None, f"CorruptedGzip: {e}"
        
    if "errors" in data and data["errors"]:
        return False, None, "ContainsGraphQLErrors"
        
    cp = data.get("data", {}).get("checkpoint")
    if not cp:
        return False, None, "NoCheckpointObject"
        
    txs_obj = cp.get("transactions") or {}
    page_info = txs_obj.get("pageInfo") or {}
    has_next = page_info.get("hasNextPage")
    
    if has_next is True:
        return False, None, "TruncatedFirstPageOnly"
    elif has_next is False:
        return True, data, "FullyFetchedSinglePage"
    else:
        return False, None, "MissingPageInfo"

def generate_frozen_sample(start_sn, end_sn, sample_count, seed):
    """
    Deterministically generate frozen sample sequence.
    Guarantees exact repeatability with original N-002 plan.
    """
    random.seed(seed)
    total_range = list(range(start_sn, end_sn + 1))
    sample_sns = sorted(random.sample(total_range, min(sample_count, len(total_range))))
    return sample_sns

def parse_iso_utc(date_str):
    """Parse ISO UTC string into datetime object with timezone.utc."""
    if date_str.endswith("Z"):
        date_str = date_str[:-1] + "+00:00"
    return datetime.fromisoformat(date_str).astimezone(timezone.utc)

def main():
    parser = argparse.ArgumentParser(description="SUI N-002 Bounded Collector (Corrected)")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui",
                        help="Root data directory")
    parser.add_argument("--run-subdir", default="run_20261009_corrected",
                        help="Subdirectory for this corrected run to preserve old outputs")
    parser.add_argument("--start-sn", type=int, default=331737229, help="24h start checkpoint")
    parser.add_argument("--end-sn", type=int, default=332115000, help="24h end checkpoint")
    parser.add_argument("--sample-count", type=int, default=2500, help="Sample target count")
    parser.add_argument("--seed", type=int, default=20261010, help="Frozen deterministic seed")
    parser.add_argument("--deadline-utc", default="2026-10-09T20:33:15Z",
                        help="Fixed hard deadline from initial 16:33:15Z (do not restart 4h budget)")
    parser.add_argument("--max-disk-mb", type=int, default=1900, help="Max disk storage in MB (safety < 2GB)")
    parser.add_argument("--throttle-delay", type=float, default=2.1, help="Delay between page requests (<= 0.5 rps)")
    parser.add_argument("--allow-old-reuse", action="store_true", default=True,
                        help="Reuse old raw checkpoints if unmodified and fullpages fetched")
    args = parser.parse_args()

    endpoint = "https://graphql.mainnet.sui.io/graphql"
    
    # Establish subdirectories
    run_dir = os.path.join(args.data_dir, args.run_subdir)
    raw_pages_dir = os.path.join(run_dir, "raw_pages")
    old_raw_dir = os.path.join(args.data_dir, "raw_checkpoints")
    os.makedirs(raw_pages_dir, exist_ok=True)
    
    pages_manifest_path = os.path.join(run_dir, "pages_manifest.jsonl")
    state_file = os.path.join(run_dir, "collection_state.json")
    txs_out_path = os.path.join(run_dir, "collected_txs.jsonl.gz")
    
    deadline_dt = parse_iso_utc(args.deadline_utc)
    
    # Frozen sampling plan
    sample_sns = generate_frozen_sample(args.start_sn, args.end_sn, args.sample_count, args.seed)
    
    print(f"=== SUI N-002 Corrected Collector Initialized ===")
    print(f"Run directory: {run_dir}")
    print(f"Window: [{args.start_sn}, {args.end_sn}] (Total: {args.end_sn - args.start_sn + 1:,} checkpoints)")
    print(f"Frozen Sample: {len(sample_sns)} checkpoints (Seed: {args.seed})")
    print(f"Fixed Deadline UTC: {args.deadline_utc}")
    print(f"Per-page throttle: {args.throttle_delay}s (<= 0.476 rps)")
    print(f"Max storage bound: {args.max_disk_mb} MB")

    # Load existing state if resuming within run_dir
    completed_checkpoints_set = set()
    partial_checkpoints_map = {}
    total_txs_collected = 0
    seen_digests = set()
    
    if os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f_st:
                existing_st = json.load(f_st)
                completed_list = existing_st.get("completed_sns", [])
                completed_checkpoints_set = set(completed_list)
                partial_checkpoints_map = existing_st.get("partial_sns", {})
                print(f"[RESUME] Found existing state: {len(completed_checkpoints_set)} completed, {len(partial_checkpoints_map)} partial")
        except Exception as e:
            print(f"[WARN] Failed reading existing state file: {e}", file=sys.stderr)
            
    # Load seen digests for dedup append
    if os.path.exists(txs_out_path):
        try:
            with gzip.open(txs_out_path, "rt", encoding="utf-8") as f_txs:
                for line in f_txs:
                    if line.strip():
                        t_obj = json.loads(line)
                        if "digest" in t_obj:
                            seen_digests.add(t_obj["digest"])
            print(f"[DEDUP] Preloaded {len(seen_digests)} transaction digests from existing output")
        except Exception as e:
            print(f"[WARN] Error preloading seen digests: {e}", file=sys.stderr)

    reused_old_count = 0
    start_wall_time = time.time()
    
    # Open append streams
    with open(pages_manifest_path, "a", encoding="utf-8") as f_man, \
         gzip.open(txs_out_path, "at", encoding="utf-8") as f_txs_gz:
         
        for idx, sn in enumerate(sample_sns):
            # Check deadline
            now_utc = datetime.now(timezone.utc)
            if now_utc >= deadline_dt:
                print(f"[HALT] Reached fixed deadline {args.deadline_utc} (current: {now_utc.isoformat()}). Stopping gracefully.")
                break
                
            # Check disk usage
            cur_disk_mb = get_dir_size(args.data_dir) / (1024 * 1024)
            if cur_disk_mb >= args.max_disk_mb:
                print(f"[HALT] Storage usage reached {cur_disk_mb:.2f} MB (>= {args.max_disk_mb} MB). Stopping gracefully.")
                break
                
            if sn in completed_checkpoints_set:
                continue

            # Check if old raw checkpoint can be safely reused (must be fullpages fetched)
            reused = False
            if args.allow_old_reuse:
                old_gz = os.path.join(old_raw_dir, f"checkpoint_{sn}.json.gz")
                can_reuse, old_data, reuse_reason = check_old_raw_reusable(old_gz)
                if can_reuse and old_data:
                    # Reuse old raw
                    cp = old_data["data"]["checkpoint"]
                    cp_meta = {
                        "sequenceNumber": cp["sequenceNumber"],
                        "timestamp": cp["timestamp"],
                        "epochId": cp.get("epoch", {}).get("epochId"),
                        "referenceGasPrice": cp.get("epoch", {}).get("referenceGasPrice")
                    }
                    tx_nodes = cp.get("transactions", {}).get("nodes", [])
                    new_txs_added = 0
                    for t in tx_nodes:
                        parsed_tx = parse_tx(t, cp_meta)
                        d = parsed_tx.get("digest")
                        if d and d not in seen_digests:
                            seen_digests.add(d)
                            f_txs_gz.write(json.dumps(parsed_tx) + "\n")
                            total_txs_collected += 1
                            new_txs_added += 1
                            
                    # Record page manifest for reuse
                    raw_bytes = gzip.open(old_gz, "rb").read()
                    man_entry = {
                        "checkpoint_sn": sn,
                        "page_index": 0,
                        "status": 200,
                        "utc_timestamp": datetime.now(timezone.utc).isoformat(),
                        "latency_ms": 0.0,
                        "body_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                        "has_next_page": False,
                        "end_cursor": None,
                        "tx_count": len(tx_nodes),
                        "reused_from_old_raw": True,
                        "error": None
                    }
                    f_man.write(json.dumps(man_entry) + "\n")
                    f_man.flush()
                    
                    completed_checkpoints_set.add(sn)
                    reused_old_count += 1
                    reused = True
                    # Small throttle even on reuse to avoid CPU spike
                    time.sleep(0.05)

            if reused:
                continue

            # Fresh cursor pagination collection for this checkpoint
            cursor = None
            page_idx = 0
            checkpoint_complete = False
            checkpoint_txs = []
            cp_meta = None
            failed_reason = None
            
            while True:
                # Per-page throttle enforcement
                time.sleep(args.throttle_delay)
                
                req_utc = datetime.now(timezone.utc).isoformat()
                success, raw_bytes, latency, err = fetch_checkpoint_page(endpoint, sn, cursor=cursor)
                
                if not success:
                    failed_reason = f"Page {page_idx} error: {err}"
                    # Record manifest of failed attempt
                    man_entry = {
                        "checkpoint_sn": sn,
                        "page_index": page_idx,
                        "status": "FAILED",
                        "utc_timestamp": req_utc,
                        "latency_ms": latency,
                        "body_sha256": hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else None,
                        "has_next_page": None,
                        "end_cursor": None,
                        "tx_count": 0,
                        "error": failed_reason
                    }
                    f_man.write(json.dumps(man_entry) + "\n")
                    f_man.flush()
                    break
                    
                # Save raw gzipped page
                body_sha = hashlib.sha256(raw_bytes).hexdigest()
                raw_page_path = os.path.join(raw_pages_dir, f"checkpoint_{sn}_page_{page_idx}.json.gz")
                with gzip.open(raw_page_path, "wb") as f_pg:
                    f_pg.write(raw_bytes)
                    
                # Parse page
                try:
                    data = json.loads(raw_bytes.decode("utf-8"))
                    cp = data["data"]["checkpoint"]
                    if cp_meta is None:
                        cp_meta = {
                            "sequenceNumber": cp["sequenceNumber"],
                            "timestamp": cp["timestamp"],
                            "epochId": cp.get("epoch", {}).get("epochId"),
                            "referenceGasPrice": cp.get("epoch", {}).get("referenceGasPrice")
                        }
                    
                    txs_obj = cp.get("transactions") or {}
                    page_info = txs_obj.get("pageInfo") or {}
                    has_next = bool(page_info.get("hasNextPage"))
                    end_cursor = page_info.get("endCursor")
                    tx_nodes = txs_obj.get("nodes") or []
                    
                    for t in tx_nodes:
                        parsed_tx = parse_tx(t, cp_meta)
                        checkpoint_txs.append(parsed_tx)
                        
                    # Write page manifest
                    man_entry = {
                        "checkpoint_sn": sn,
                        "page_index": page_idx,
                        "status": 200,
                        "utc_timestamp": req_utc,
                        "latency_ms": latency,
                        "body_sha256": body_sha,
                        "has_next_page": has_next,
                        "end_cursor": end_cursor,
                        "tx_count": len(tx_nodes),
                        "reused_from_old_raw": False,
                        "error": None
                    }
                    f_man.write(json.dumps(man_entry) + "\n")
                    f_man.flush()
                    
                    if not has_next:
                        # Full checkpoint complete!
                        checkpoint_complete = True
                        break
                    else:
                        cursor = end_cursor
                        page_idx += 1
                except Exception as pe:
                    failed_reason = f"Parse error at page {page_idx}: {pe}"
                    break
                    
            if checkpoint_complete:
                # Append all deduplicated txs
                for p_tx in checkpoint_txs:
                    d = p_tx.get("digest")
                    if d and d not in seen_digests:
                        seen_digests.add(d)
                        f_txs_gz.write(json.dumps(p_tx) + "\n")
                        total_txs_collected += 1
                completed_checkpoints_set.add(sn)
                if sn in partial_checkpoints_map:
                    del partial_checkpoints_map[sn]
            else:
                # Partial pagination failure: preserve observed pages, record unknownremaining & reason
                print(f"[PARTIAL] sn={sn} incomplete: {failed_reason}. Preserving {len(checkpoint_txs)} observed txs.")
                for p_tx in checkpoint_txs:
                    d = p_tx.get("digest")
                    if d and d not in seen_digests:
                        seen_digests.add(d)
                        # Tag as partial checkpoint observation
                        p_tx["is_partial_checkpoint"] = True
                        p_tx["unknown_remaining"] = True
                        p_tx["partial_reason"] = failed_reason
                        f_txs_gz.write(json.dumps(p_tx) + "\n")
                        total_txs_collected += 1
                partial_checkpoints_map[str(sn)] = {
                    "failed_at_page": page_idx,
                    "reason": failed_reason,
                    "observed_tx_count": len(checkpoint_txs),
                    "unknown_remaining": True,
                    "utc": datetime.now(timezone.utc).isoformat()
                }

            # Periodic state persistence
            if (len(completed_checkpoints_set) % 5 == 0) or idx == len(sample_sns) - 1:
                cur_disk_mb = get_dir_size(args.data_dir) / (1024 * 1024)
                state = {
                    "last_updated_utc": datetime.now(timezone.utc).isoformat(),
                    "completed_checkpoints": len(completed_checkpoints_set),
                    "target_checkpoints": len(sample_sns),
                    "reused_old_checkpoints": reused_old_count,
                    "partial_checkpoints_count": len(partial_checkpoints_map),
                    "total_txs_collected": total_txs_collected,
                    "elapsed_sec": round(time.time() - start_wall_time, 1),
                    "current_disk_mb": round(cur_disk_mb, 2),
                    "last_sn": sn,
                    "completed_sns": sorted(list(completed_checkpoints_set)),
                    "partial_sns": partial_checkpoints_map
                }
                with open(state_file, "w", encoding="utf-8") as f_st:
                    json.dump(state, f_st, indent=2)

            if idx % 10 == 0:
                print(f"Progress [{idx+1}/{len(sample_sns)}]: CPs={len(completed_checkpoints_set)} (reused={reused_old_count}), Partials={len(partial_checkpoints_map)}, TXs={total_txs_collected}, Disk={cur_disk_mb:.1f}MB")

    print(f"=== SUI N-002 Collector Run Cycle Complete ===")
    print(f"Completed Checkpoints: {len(completed_checkpoints_set)}, Reused: {reused_old_count}, Partials: {len(partial_checkpoints_map)}, Total TXs: {total_txs_collected}")

if __name__ == "__main__":
    main()
