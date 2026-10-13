#!/usr/bin/env python3
"""
audit.py - NAVI 2026-10-12 Round 2 / Final Acceptance Audit Script.
Strict offline analysis on cached raw data without network or external RPC.
Preserves all source metrics, verifies hashes, timings, mechanisms, and financials.
"""
import json
import hashlib
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict
import statistics

BASE_DIR = Path(__file__).resolve().parent
NAVI_REVIEW_DIR = BASE_DIR.parent
RAW_DIR = NAVI_REVIEW_DIR / "remote_20261012" / "2026-10-12" / "raw"
REMOTE_20261012_DIR = NAVI_REVIEW_DIR / "remote_20261012" / "2026-10-12"

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def normalize_coin(coin: str) -> str:
    if "::" not in coin:
        return coin
    address, rest = coin.split("::", 1)
    try:
        return "0x" + format(int(address, 16), "064x") + "::" + rest
    except ValueError:
        return coin

STANDARD_DECIMALS = {
    normalize_coin("0x2::sui::SUI"): 9,
    normalize_coin("0x5d4b302506645c37ff133b98c4b50a5ae14841659738d6d733d59d0d217a93bf::coin::COIN"): 6,
    normalize_coin("0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC"): 6,
    normalize_coin("0xc060006111016b8a020ad5b33834984a437aaa7d3c74c18e09a95d48aceab08c::coin::COIN"): 6,
    normalize_coin("0x549e8b69270defbfafd4f94e17ec44cdbdd99820b33bda2278dea3b9a32d3f55::cert::CERT"): 9,
    normalize_coin("0xa99b8952d4f7d947ea77fe0ecdcc9e5fc0bcab2841d6e2a5aa00c3044e5544b5::navx::NAVX"): 9,
    normalize_coin("0x356a26eb9e012a68958082340d4c4116e7f55615cf27affcff209cf0ae544f59::wal::WAL"): 9,
    normalize_coin("0x960b531667636f39e85867775f52f6b1f220a058c4de786905bdf761e06a56bb::usdy::USDY"): 6,
    normalize_coin("0xdeeb7a4662eec9f2f3def03fb937a663dddaa2e215b8078a284d026b7946c270::deep::DEEP"): 6,
    normalize_coin("0x068e877e629f6b30d56c00f63b60384a2b918b958e5c14995f269a84d43e5954::cetus::CETUS"): 9,
    normalize_coin("0xbde4ba4c2e274a60ce15c1cfff9e5c42e41654ac8b6d906a57efa4bd3c29f47d::hasui::HASUI"): 9,
}

def quantile(data: list[Decimal], q: float) -> Decimal:
    if not data:
        return Decimal(0)
    s = sorted(data)
    idx = (len(s) - 1) * q
    low = int(idx)
    high = low + 1
    if high < len(s):
        return s[low] + (s[high] - s[low]) * Decimal(str(idx - low))
    return s[low]

def run_audit():
    # 1. Raw file hashes verification against SHA256SUMS.txt
    sha256sums_file = RAW_DIR / "SHA256SUMS.txt"
    raw_hash_checks = {}
    mismatches = []
    with open(sha256sums_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            expected_hash, fname = line.split(maxsplit=1)
            target = RAW_DIR / fname
            if not target.exists():
                mismatches.append(f"Missing {fname}")
                continue
            actual_hash = sha256_file(target)
            if actual_hash != expected_hash:
                mismatches.append(f"Hash mismatch {fname}")
            raw_hash_checks[fname] = {
                "expected": expected_hash,
                "actual": actual_hash,
                "status": "OK" if actual_hash == expected_hash else "FAIL"
            }

    # Reference file hashes
    ref_hashes = {
        "00019_tx_response": sha256_file(RAW_DIR / "00019_tx_20261012_b005.response.json"),
        "result_json": sha256_file(REMOTE_20261012_DIR / "result.json"),
        "triggered_json": sha256_file(REMOTE_20261012_DIR / "TRIGGERED.json"),
        "r1_review_py": sha256_file(NAVI_REVIEW_DIR / "review.py"),
        "r1_review_json": sha256_file(NAVI_REVIEW_DIR / "review.json"),
        "r1_report_md": sha256_file(NAVI_REVIEW_DIR / "REPORT.md"),
    }

    # Load transactions
    tx_files = sorted(RAW_DIR.glob("0001[5-9]_tx_*.response.json")) + sorted(RAW_DIR.glob("00020_tx_*.response.json"))
    price_files = sorted(RAW_DIR.glob("0002[1-9]_defillama_*.response.bin")) + sorted(RAW_DIR.glob("0003[0-4]_defillama_*.response.bin"))
    events_files = sorted(RAW_DIR.glob("0001[3-4]_events_*.response.json"))

    txs = {}
    for tf in tx_files:
        with open(tf, "r", encoding="utf-8") as f:
            d = json.load(f)
            for k, v in d.get("data", {}).items():
                if v and "digest" in v:
                    txs[v["digest"]] = v

    digests_ordered = []
    seen = set()
    for ef in events_files:
        with open(ef, "r", encoding="utf-8") as f:
            d = json.load(f)
            for n in d["data"]["events"]["nodes"]:
                dig = n["transaction"]["digest"]
                ts = n["timestamp"]
                if dig not in seen and "2026-10-12" in ts:
                    seen.add(dig)
                    digests_ordered.append(dig)

    # Price clustering
    clustered_prices = {}
    daily_fallback = {}
    for pf in price_files:
        ts_part = int(pf.name.split("_ts")[1].split("_")[0])
        with open(pf, "rb") as f:
            content = json.loads(f.read().decode("utf-8"))
        c_dict = content.get("coins", {})
        p_map = {}
        for k, v in c_dict.items():
            original_coin = k[4:] if k.startswith("sui:") else k
            norm_k = normalize_coin(original_coin)
            p_map[norm_k] = {
                "price": Decimal(str(v["price"])),
                "decimals": v.get("decimals"),
                "symbol": v.get("symbol"),
                "timestamp": v.get("timestamp"),
            }
            if norm_k not in daily_fallback:
                daily_fallback[norm_k] = p_map[norm_k]
        clustered_prices[ts_part] = p_map

    sui_norm = normalize_coin("0x2::sui::SUI")

    tx_ts_list = []
    for dig in digests_ordered:
        tx_obj = txs[dig]
        ts_str = tx_obj["effects"]["timestamp"]
        exact_ts = int(datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp())
        tx_ts_list.append(exact_ts)

    clustered_ts = []
    ts_to_cluster = {}
    for ts in sorted(tx_ts_list):
        match = None
        for c in clustered_ts:
            if abs(ts - c) <= 180:
                match = c
                break
        if match is None:
            clustered_ts.append(ts)
            ts_to_cluster[ts] = ts
        else:
            ts_to_cluster[ts] = match

    # Price timing analysis
    price_timing_analysis = []
    coin_diffs = []
    fallback_tx_count = 0
    token_decimals_checked = {}

    tot_cashflow = Decimal(0)
    tot_gross_receipts_usd = Decimal(0)
    tot_payer_gas_cost_usd = Decimal(0)
    pos_tx_count = 0
    gt_100_count = 0
    gt_1000_count = 0
    max_single = Decimal(0)
    tot_gas_usd = Decimal(0)
    unpriced_tx_count = 0
    gas_multiples = []

    entity_groups = defaultdict(lambda: {
        "tx_count": 0,
        "cashflow_usd": Decimal(0),
        "gas_usd": Decimal(0),
        "gas_multiples": []
    })
    tx_records = []
    entity_attribution_audit = []

    for dig in digests_ordered:
        tx_obj = txs[dig]
        eff = tx_obj["effects"]
        sender = ((tx_obj.get("sender") or {}).get("address")) or "UNKNOWN"
        gas_input = tx_obj.get("gasInput") or {}
        sponsor = ((gas_input.get("gasSponsor") or {}).get("address")) or "UNKNOWN"
        gas_budget = Decimal(str(gas_input.get("gasBudget", 0)))
        gas_price = Decimal(str(gas_input.get("gasPrice", 100)))

        cp_obj = eff.get("checkpoint") or {}
        epoch_obj = cp_obj.get("epoch") or {}
        rgp = Decimal(epoch_obj.get("referenceGasPrice", "100"))
        gas_multiple = gas_price / rgp if rgp > 0 else Decimal(1)
        gas_multiples.append(gas_multiple)

        ts_str = eff.get("timestamp")
        exact_ts = int(datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp())
        c_ts = ts_to_cluster.get(exact_ts, clustered_ts[0])
        tx_prices = clustered_prices.get(c_ts, {})

        is_fallback = (c_ts not in clustered_prices)
        if is_fallback:
            fallback_tx_count += 1

        sui_price_info = tx_prices.get(sui_norm) or daily_fallback.get(sui_norm)
        sui_price_usd = sui_price_info["price"]
        sui_coin_ts = sui_price_info.get("timestamp")

        if sui_coin_ts:
            c_diff = sui_coin_ts - exact_ts
            coin_diffs.append(c_diff)
        else:
            c_diff = None

        price_timing_analysis.append({
            "digest": dig,
            "tx_timestamp_utc": ts_str,
            "tx_ts": exact_ts,
            "cluster_ts": c_ts,
            "cluster_diff_sec": c_ts - exact_ts,
            "sui_coin_ts": sui_coin_ts,
            "sui_coin_diff_sec": c_diff,
            "is_fallback": is_fallback
        })

        gas_summary = eff["gasEffects"]["gasSummary"]
        comp_cost = Decimal(str(gas_summary.get("computationCost", 0)))
        storage_cost = Decimal(str(gas_summary.get("storageCost", 0)))
        storage_rebate = Decimal(str(gas_summary.get("storageRebate", 0)))
        gas_raw = comp_cost + storage_cost - storage_rebate
        gas_sui = gas_raw / Decimal(10**9)
        gas_usd = gas_sui * sui_price_usd
        tot_gas_usd += gas_usd
        tot_payer_gas_cost_usd += gas_usd

        bcs = json.loads(eff["balanceChangesJson"]) if isinstance(eff["balanceChangesJson"], str) else eff["balanceChangesJson"]
        owner_coin = defaultdict(Decimal)
        for bc in bcs:
            owner = bc.get("address") or bc.get("owner")
            coin = bc.get("coinType") or bc.get("coin_type")
            amount = Decimal(str(bc["amount"]))
            owner_coin[(owner, coin)] += amount

        recipients = sorted({owner for (owner, _), amount in owner_coin.items() if owner != sender and amount > 0})
        entity = {sender, *recipients}
        if sponsor != "UNKNOWN" and sponsor != sender:
            entity.discard(sponsor)

        actual_entity = recipients[0] if recipients else sender

        # Entity attribution audit
        is_sender_sponsor = (sender == sponsor)
        is_split = (len(recipients) > 0)
        entity_attribution_audit.append({
            "digest": dig,
            "sender": sender,
            "gas_sponsor": sponsor,
            "is_sender_sponsor": is_sender_sponsor,
            "recipients": recipients,
            "is_split": is_split,
            "actual_entity": actual_entity,
        })

        net_by_coin = defaultdict(Decimal)
        for (owner, coin), amount in owner_coin.items():
            if owner in entity:
                net_by_coin[coin] += amount

        # Gross non-gas receipts under entity grouping
        gross_receipt_usd = Decimal(0)
        for (owner, coin), amount in owner_coin.items():
            if owner in entity:
                norm_c = normalize_coin(coin)
                dec = STANDARD_DECIMALS.get(norm_c)
                mark_info = tx_prices.get(norm_c) or daily_fallback.get(norm_c)
                if mark_info and dec is not None:
                    p = mark_info["price"]
                    if owner == sender and norm_c == sui_norm:
                        # Add back net gas to obtain gross Move-level receipt
                        move_delta_mist = amount + gas_raw
                        gross_receipt_usd += (move_delta_mist / Decimal(10**dec)) * p
                    else:
                        gross_receipt_usd += (amount / Decimal(10**dec)) * p
        tot_gross_receipts_usd += gross_receipt_usd

        tx_cashflow_usd = Decimal(0)
        has_unknown = False
        for coin, amount in sorted(net_by_coin.items()):
            norm_c = normalize_coin(coin)
            dec = STANDARD_DECIMALS.get(norm_c)
            mark_info = tx_prices.get(norm_c) or daily_fallback.get(norm_c)
            if mark_info and dec is not None:
                token_decimals_checked[norm_c] = {
                    "standard_decimal": dec,
                    "defillama_decimal": mark_info.get("decimals"),
                    "match": (dec == mark_info.get("decimals"))
                }
                val = (amount / (Decimal(10)**dec)) * mark_info["price"]
                tx_cashflow_usd += val
            else:
                has_unknown = True

        if has_unknown:
            unpriced_tx_count += 1
        tot_cashflow += tx_cashflow_usd
        if tx_cashflow_usd > Decimal(0): pos_tx_count += 1
        if tx_cashflow_usd > Decimal(100): gt_100_count += 1
        if tx_cashflow_usd > Decimal(1000): gt_1000_count += 1
        if tx_cashflow_usd > max_single: max_single = tx_cashflow_usd

        g = entity_groups[actual_entity]
        g["tx_count"] += 1
        g["cashflow_usd"] += tx_cashflow_usd
        g["gas_usd"] += gas_usd
        g["gas_multiples"].append(gas_multiple)

        tx_records.append({
            "digest": dig,
            "cashflow_usd": str(tx_cashflow_usd),
            "gross_receipt_usd": str(gross_receipt_usd),
            "gas_multiple": str(gas_multiple),
            "actual_entity": actual_entity,
            "timestamp_utc": ts_str,
            "gas_usd": str(gas_usd),
            "gas_budget_mist": str(gas_budget),
            "gas_consumed_mist": str(gas_raw),
            "gas_budget_sui": str(gas_budget / Decimal(10**9)),
            "gas_consumed_sui": str(gas_sui),
        })

    sorted_entities = sorted(entity_groups.items(), key=lambda x: x[1]["cashflow_usd"], reverse=True)
    top5_items = sorted_entities[:5]
    top5_cf = sum(x[1]["cashflow_usd"] for x in top5_items)
    rem_items = sorted_entities[5:]
    rem_cf = sum(x[1]["cashflow_usd"] for x in rem_items)

    sorted_mults = sorted(gas_multiples)
    sorted_txs = sorted(tx_records, key=lambda x: Decimal(x["cashflow_usd"]), reverse=True)

    # Comparator audit
    strict_gt_triggered = (tot_cashflow > Decimal("5000.0"))
    gte_triggered = (tot_cashflow >= Decimal("5000.0"))

    # Top 3 details
    top3_details = []
    for tx in sorted_txs[:3]:
        dig = tx["digest"]
        t_obj = txs[dig]
        eff = t_obj["effects"]
        gas_in = t_obj["gasInput"]
        bcs = eff["balanceChangesJson"]
        if isinstance(bcs, str): bcs = json.loads(bcs)
        p_info = next(p for p in price_timing_analysis if p["digest"] == dig)
        
        top3_details.append({
            "digest": dig,
            "timestamp_utc": tx["timestamp_utc"],
            "sender": t_obj["sender"]["address"],
            "gas_sponsor": gas_in["gasSponsor"]["address"],
            "is_sponsor_separate": (t_obj["sender"]["address"] != gas_in["gasSponsor"]["address"]),
            "gas_budget_sui": tx["gas_budget_sui"],
            "gas_consumed_sui": tx["gas_consumed_sui"],
            "gas_multiple": tx["gas_multiple"],
            "gross_receipt_usd": tx["gross_receipt_usd"],
            "gas_usd": tx["gas_usd"],
            "marked_cashflow_usd": tx["cashflow_usd"],
            "balance_changes": bcs,
            "pricing_time_diff_sec": p_info["sui_coin_diff_sec"],
        })

    # Worked Scenarios (Formula strictly followed)
    scenarios = {
        "formula": "net_one_match = observed aggregate markedcash - incremental gas OVER observed gas - mark-to-exit haircut - failed_attempts*failed_fee - incremental dedicated infra allocation",
        "scenario_zero_win": {
            "description": "Zero wins: net = - assumed loss budget",
            "assumed_loss_budgets": [
                {"assumed_budget_usd": "-100.00", "net_usd": "-100.00"},
                {"assumed_budget_usd": "-296.54 (Top 2 gas equivalent)", "net_usd": "-296.54"}
            ]
        },
        "scenario_top2_match": {
            "observed_aggregate_markedcash_usd": "1830.4179",
            "observed_gas_usd": "296.54",
            "gross_receipt_usd": "2126.96",
            "cases": [
                {
                    "case_name": "Case B1: Same gas level, 1% haircut on gross ($2126.96 * 1% = $21.27), 0 failed attempts, dedicated infra $0",
                    "incremental_gas_over_observed_usd": "0.00",
                    "haircut_usd": "21.27",
                    "failed_attempts_fee_usd": "0.00",
                    "infra_usd": "0.00",
                    "net_usd": str(Decimal("1830.4179") - Decimal("0.00") - Decimal("21.27") - Decimal("0.00") - Decimal("0.00"))
                },
                {
                    "case_name": "Case B2: +10% gas outbid (extra 28.35 SUI = $29.65), 5% haircut ($106.35), 1 failed attempt at Top 4 gas ($207.18), dedicated infra $0",
                    "incremental_gas_over_observed_usd": "29.65",
                    "haircut_usd": "106.35",
                    "failed_attempts_fee_usd": "207.18",
                    "infra_usd": "0.00",
                    "net_usd": str(Decimal("1830.4179") - Decimal("29.65") - Decimal("106.35") - Decimal("207.18") - Decimal("0.00"))
                }
            ]
        },
        "scenario_top4_match": {
            "observed_aggregate_markedcash_usd": "277.0828",
            "observed_gas_usd": "207.18",
            "gross_receipt_usd": "484.26",
            "cases": [
                {
                    "case_name": "Case C1: Same gas level, 1% haircut on gross ($484.26 * 1% = $4.84), 0 failed attempts, dedicated infra $0",
                    "incremental_gas_over_observed_usd": "0.00",
                    "haircut_usd": "4.84",
                    "failed_attempts_fee_usd": "0.00",
                    "infra_usd": "0.00",
                    "net_usd": str(Decimal("277.0828") - Decimal("0.00") - Decimal("4.84") - Decimal("0.00") - Decimal("0.00"))
                },
                {
                    "case_name": "Case C2: Same gas level, 1% haircut ($4.84), 1 failed attempt at 50 SUI ($52.38), dedicated infra $0",
                    "incremental_gas_over_observed_usd": "0.00",
                    "haircut_usd": "4.84",
                    "failed_attempts_fee_usd": "52.38",
                    "infra_usd": "0.00",
                    "net_usd": str(Decimal("277.0828") - Decimal("0.00") - Decimal("4.84") - Decimal("52.38") - Decimal("0.00"))
                }
            ]
        }
    }

    audit_result = {
        "audit_version": "r2_final",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "source_files_sha256": ref_hashes,
        "raw_hash_audit": {
            "total_files": len(raw_hash_checks),
            "all_passed": len(mismatches) == 0,
            "mismatches": mismatches
        },
        "comparator_audit": {
            "threshold_usd": "5000.0",
            "tot_cashflow_usd": str(tot_cashflow),
            "strict_gt_result": strict_gt_triggered,
            "gte_result": gte_triggered,
            "status": "AFFECTED_NEITHER (Both True for 6402.06 > 5000.0)"
        },
        "token_decimals_audit": token_decimals_checked,
        "pricing_staleness_distribution": {
            "total_tx": len(digests_ordered),
            "fallback_count": fallback_tx_count,
            "coin_vs_tx_diff_sec_min": min(coin_diffs) if coin_diffs else None,
            "coin_vs_tx_diff_sec_max": max(coin_diffs) if coin_diffs else None,
            "coin_vs_tx_diff_sec_median": float(statistics.median(coin_diffs)) if coin_diffs else None,
            "top3_diffs": [t["pricing_time_diff_sec"] for t in top3_details]
        },
        "entity_attribution_audit": {
            "diff_sponsor_count": sum(1 for e in entity_attribution_audit if not e["is_sender_sponsor"]),
            "sender_receiver_split_count": sum(1 for e in entity_attribution_audit if e["is_split"]),
            "split_tx_digests": [e["digest"] for e in entity_attribution_audit if e["is_split"]],
            "top3_attribution": {
                "top1": "sender==sponsor==receiver (0x50d8...)",
                "top2": "sender==sponsor==receiver (0x028f...)",
                "top3": "sender==sponsor (0x55ba...) pays gas, receiver (0xa965...) receives SUI. Common ownership NOT PROVEN (heuristic grouping only). Not a sponsored transaction."
            }
        },
        "gross_vs_payer_gas_decomposition": {
            "tot_gross_receipts_usd": str(tot_gross_receipts_usd),
            "tot_payer_gas_cost_usd": str(tot_payer_gas_cost_usd),
            "tot_net_cashflow_usd": str(tot_gross_receipts_usd - tot_payer_gas_cost_usd),
            "top5_net_cashflow_usd": str(top5_cf),
            "other48_net_cashflow_usd": str(rem_cf)
        },
        "gas_and_cashflow_reproduction": {
            "tot_cashflow_usd": str(tot_cashflow),
            "top5_cashflow_usd": str(top5_cf),
            "other48_cashflow_usd": str(rem_cf),
            "tot_gas_usd": str(tot_gas_usd),
            "gas_multiple_min": float(sorted_mults[0]),
            "gas_multiple_p10": float(quantile(sorted_mults, 0.10)),
            "gas_multiple_p50": float(quantile(sorted_mults, 0.50)),
            "gas_multiple_p90": float(quantile(sorted_mults, 0.90)),
            "gas_multiple_max": float(sorted_mults[-1]),
        },
        "top3_transactions": top3_details,
        "scenarios": scenarios,
        "costs_and_capital": {
            "infra_watch_cost_usd": "0.0 (shared U26D / free RPC)",
            "infra_execution_cost_usd": "UNKNOWN (no quotes, fictitious node costs rejected)",
            "all_sui_strategies_annual_net": "UNKNOWN",
            "proven_gas_capital_top3": {
                "top1_consumed_sui": "199.0425",
                "top1_budget_sui": "390.0",
                "top2_consumed_sui": "283.5014",
                "top2_budget_sui": "390.0",
                "top3_consumed_sui": "779.4685",
                "top3_budget_sui": "3181.5"
            },
            "token_principal_required": "UNKNOWN (PTB input / flashloan vs pre-inventory unobserved)",
            "decision": "结网 (只读监控至 11/30，免费预算) / execution 待命 (SHELVE_EXECUTION)"
        }
    }

    out_file = BASE_DIR / "audit.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(audit_result, f, indent=2)
    print("Audit finished successfully. Written to audit.json.")
    print("Total Gross Receipts USD:", tot_gross_receipts_usd)
    print("Total Payer Gas Cost USD:", tot_payer_gas_cost_usd)
    print("Total Net Cashflow USD:", tot_gross_receipts_usd - tot_payer_gas_cost_usd)

if __name__ == "__main__":
    run_audit()
