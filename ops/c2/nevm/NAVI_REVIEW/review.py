#!/usr/bin/env python3
"""
review.py - Offline reproducible verification of NAVI 2026-10-12 trigger assessment.
Operates purely on downloaded local raw data without network calls.
"""
import json
import glob
from collections import defaultdict
from decimal import Decimal
from datetime import datetime
from pathlib import Path
import statistics

BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "remote_20261012" / "2026-10-12" / "raw"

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

def run_review():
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

    tot_cashflow = Decimal(0)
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

    for dig in digests_ordered:
        tx_obj = txs[dig]
        eff = tx_obj["effects"]
        sender = ((tx_obj.get("sender") or {}).get("address")) or "UNKNOWN"
        gas_input = tx_obj.get("gasInput") or {}
        sponsor = ((gas_input.get("gasSponsor") or {}).get("address")) or "UNKNOWN"

        cp_obj = eff.get("checkpoint") or {}
        epoch_obj = cp_obj.get("epoch") or {}
        rgp = Decimal(epoch_obj.get("referenceGasPrice", "100"))
        gas_price = Decimal(str(gas_input.get("gasPrice", 100)))
        gas_multiple = gas_price / rgp if rgp > 0 else Decimal(1)
        gas_multiples.append(gas_multiple)

        ts_str = eff.get("timestamp")
        exact_ts = int(datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp())
        c_ts = ts_to_cluster.get(exact_ts, clustered_ts[0])
        tx_prices = clustered_prices.get(c_ts, {})

        sui_price_info = tx_prices.get(sui_norm) or daily_fallback.get(sui_norm)
        sui_price_usd = sui_price_info["price"]

        gas_summary = eff["gasEffects"]["gasSummary"]
        comp_cost = Decimal(str(gas_summary.get("computationCost", 0)))
        storage_cost = Decimal(str(gas_summary.get("storageCost", 0)))
        storage_rebate = Decimal(str(gas_summary.get("storageRebate", 0)))
        gas_raw = comp_cost + storage_cost - storage_rebate
        gas_sui = gas_raw / Decimal(10**9)
        gas_usd = gas_sui * sui_price_usd
        tot_gas_usd += gas_usd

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

        net_by_coin = defaultdict(Decimal)
        for (owner, coin), amount in owner_coin.items():
            if owner in entity:
                net_by_coin[coin] += amount

        tx_cashflow_usd = Decimal(0)
        has_unknown = False
        for coin, amount in sorted(net_by_coin.items()):
            norm_c = normalize_coin(coin)
            dec = STANDARD_DECIMALS.get(norm_c)
            mark_info = tx_prices.get(norm_c) or daily_fallback.get(norm_c)
            if mark_info and dec is not None:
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
            "gas_multiple": str(gas_multiple),
            "actual_entity": actual_entity,
            "timestamp_utc": ts_str,
            "gas_usd": str(gas_usd)
        })

    sorted_entities = sorted(entity_groups.items(), key=lambda x: x[1]["cashflow_usd"], reverse=True)
    top5_items = sorted_entities[:5]
    top5_cf = sum(x[1]["cashflow_usd"] for x in top5_items)
    rem_items = sorted_entities[5:]
    rem_cf = sum(x[1]["cashflow_usd"] for x in rem_items)

    sorted_mults = sorted(gas_multiples)
    sorted_txs = sorted(tx_records, key=lambda x: Decimal(x["cashflow_usd"]), reverse=True)

    result = {
        "date": "2026-10-12",
        "threshold_usd": "5000.0",
        "triggered": tot_cashflow >= Decimal("5000.0"),
        "known_marked_entity_cashflow_usd": str(tot_cashflow),
        "metrics": {
            "count": len(digests_ordered),
            "known_marked_entity_cashflow_usd": str(tot_cashflow),
            "positive_tx": pos_tx_count,
            "gt100": gt_100_count,
            "gt1000": gt_1000_count,
            "max_single_usd": str(max_single),
            "gas_usd": str(tot_gas_usd),
            "unpriced_tx": unpriced_tx_count,
            "gas_multiple_p50": float(quantile(sorted_mults, 0.50)),
            "gas_multiple_p90": float(quantile(sorted_mults, 0.90)),
        },
        "entity_tiers": {
            "Tier 1 (Top 1-5)": {
                "entities_count": len(top5_items),
                "tx_count": sum(x[1]["tx_count"] for x in top5_items),
                "cashflow_usd": str(top5_cf),
                "share_of_total": float(top5_cf / tot_cashflow) if tot_cashflow > 0 else 0.0,
                "median_gas_multiple": float(statistics.median([float(m) for x in top5_items for m in x[1]["gas_multiples"]])),
            },
            "Tier 2 (Top 6-20)": {
                "entities_count": len(rem_items[:15]),
                "tx_count": sum(x[1]["tx_count"] for x in rem_items[:15]),
                "cashflow_usd": str(rem_cf),
                "share_of_total": float(rem_cf / tot_cashflow) if tot_cashflow > 0 else 0.0,
                "median_gas_multiple": float(statistics.median([float(m) for x in rem_items[:15] for m in x[1]["gas_multiples"]])) if rem_items else 1.0,
            },
            "Tier 3 (Rest)": {
                "entities_count": 0,
                "tx_count": 0,
                "cashflow_usd": "0",
                "share_of_total": 0.0,
                "median_gas_multiple": 1.0,
            }
        },
        "top5_winners": [
            {
                "actual_entity": ent,
                "tx_count": data["tx_count"],
                "cashflow_usd": str(data["cashflow_usd"])
            }
            for ent, data in top5_items
        ],
        "top3_single_tx": [
            {
                "digest": tx["digest"],
                "cashflow_usd": tx["cashflow_usd"],
                "gas_multiple": tx["gas_multiple"],
                "timestamp_utc": tx["timestamp_utc"]
            }
            for tx in sorted_txs[:3]
        ],
        "gas_multiple_distribution": {
            "count": len(sorted_mults),
            "min": float(sorted_mults[0]),
            "p10": float(quantile(sorted_mults, 0.10)),
            "p50": float(quantile(sorted_mults, 0.50)),
            "p90": float(quantile(sorted_mults, 0.90)),
            "max": float(sorted_mults[-1]),
        }
    }

    out_file = BASE_DIR / "review.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print("Verification completed successfully. Written to review.json.")
    print("Triggered:", result["triggered"])
    print("Cashflow USD:", result["metrics"]["known_marked_entity_cashflow_usd"])

if __name__ == "__main__":
    run_review()
