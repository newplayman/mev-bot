#!/usr/bin/env python3
"""Offline NAVI liquidation accounting from the frozen NF Sui event corpus."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import pathlib
import statistics
from collections import Counter, defaultdict
from decimal import Decimal

NF = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nf/20261011T094225Z")
NG = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng2/20261011T101816Z")
START = dt.datetime.fromisoformat("2026-09-11T09:42:25+00:00")
END = dt.datetime.fromisoformat("2026-10-11T09:42:25+00:00")
WINDOW = "[2026-09-11T09:42:25Z,2026-10-11T09:42:25Z)"


def parse_events(root: pathlib.Path = NF) -> list[dict]:
    rows = {}
    for path in (root / "raw").glob("*.response.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for e in (((data.get("data") or {}).get("events") or {}).get("nodes") or []):
            contents = e.get("contents") or {}
            typ = (contents.get("type") or {}).get("repr", "")
            if not typ.endswith("::event::LiquidationEvent"):
                continue
            digest = (e.get("transaction") or {}).get("digest")
            if not digest:
                continue
            rows[(digest, int(e["sequenceNumber"]))] = e
    return sorted(rows.values(), key=lambda e: (e["timestamp"], e["transaction"]["digest"], int(e["sequenceNumber"])))


def load_types() -> dict[int, str]:
    blob = json.loads((NF / "navi_asset_config_blob.json").read_text())
    import base64, re
    src = base64.b64decode(blob["content"]).decode()
    result = {}
    lines = src.splitlines()
    for i, line in enumerate(lines):
        m = re.search(r"assetId:\s*(\d+)", line)
        if m:
            for later in lines[i + 1:i + 7]:
                t = re.search(r'type:\s*"([^"]+)"', later)
                if t:
                    result[int(m.group(1))] = t.group(1)
                    break
    return result


def sample_effects() -> dict[str, dict]:
    data = json.loads((NG / "raw/000007.response.json").read_text()).get("data") or {}
    tx_data = json.loads((NG / "raw/000004.response.json").read_text()).get("data") or {}
    for key, value in data.items():
        value["transactionJson"] = (tx_data.get(key) or {}).get("transactionJson")
    return {k: v for k, v in data.items() if v}


def load_metadata() -> dict[int, dict]:
    metadata = {}
    for seq, ids in ((10, range(32)), (11, range(16, 24)), (12, range(24, 32))):
        path = NG / f"raw/{seq:06d}.response.json"
        if not path.exists():
            continue
        data = (json.loads(path.read_text()).get("data") or {})
        for i in ids:
            if data.get(f"m{i}"):
                metadata[i] = data[f"m{i}"]
    return metadata


def judge(trimmed_daily_net_usd: Decimal | None, share: Decimal) -> str:
    if trimmed_daily_net_usd is None:
        return "DATA_BLOCKED"
    if share < Decimal("0.05") or share > Decimal("0.10"):
        raise ValueError("share must be within the specified 5%-10% sensitivity band")
    return "FORWARD_CANDIDATE" if trimmed_daily_net_usd * share >= Decimal("50") else "NOT_CANDIDATE"


def build(out: pathlib.Path) -> dict:
    events = parse_events()
    types = load_types()
    metadata = load_metadata()
    sampled = sample_effects()
    sampled_by_digest = {v["digest"]: (k, v) for k, v in sampled.items()}
    tx_events: dict[str, list[dict]] = defaultdict(list)
    gas_emitted: set[str] = set()
    for e in events:
        tx_events[e["transaction"]["digest"]].append(e)
    rows = []
    for e in events:
        c = e["contents"]["json"]
        digest = e["transaction"]["digest"]
        sample = sampled_by_digest.get(digest)
        effect = sample[1].get("effects") if sample else None
        gas = (effect or {}).get("gasEffects", {}).get("gasSummary") or {}
        changes = (effect or {}).get("balanceChangesJson") or []
        actor = c.get("sender")
        actor_changes = [x for x in changes if x.get("address", "").lower() == (actor or "").lower()]
        commands = (((sample[1].get("transactionJson") or {}).get("kind") or {}).get("programmableTransaction") or {}).get("commands", []) if sample else []
        calls = [x.get("moveCall", {}) for x in commands if x.get("moveCall")]
        oracle_ptb = [{"package": x.get("package"), "module": x.get("module"), "function": x.get("function"), "arguments": x.get("arguments")} for x in calls if x.get("module") == "oracle_pro"]
        flash_ptb = [{"package": x.get("package"), "module": x.get("module"), "function": x.get("function"), "arguments": x.get("arguments")} for x in calls if "flash" in x.get("function", "") or "borrow_flashloan" in x.get("function", "")]
        rows.append({
            "timestamp_utc": e["timestamp"], "date_utc": e["timestamp"][:10], "digest": digest,
            "event_sequence": e["sequenceNumber"], "actor": actor, "event_type": e["contents"]["type"]["repr"],
            "collateral_asset_id": c.get("collateral_asset"), "collateral_coin_type_sdk_current": types.get(int(c["collateral_asset"])) if str(c.get("collateral_asset", "")).isdigit() else "UNKNOWN",
            "collateral_decimals_current_metadata": (metadata.get(int(c["collateral_asset"])) or {}).get("decimals", "UNKNOWN") if str(c.get("collateral_asset", "")).isdigit() else "UNKNOWN",
            "collateral_amount_raw_event": c.get("collateral_amount"), "collateral_treasury_raw_event": c.get("treasury"),
            "collateral_price_event_raw": c.get("collateral_price"), "debt_asset_id": c.get("debt_asset"),
            "debt_coin_type_sdk_current": types.get(int(c["debt_asset"])) if str(c.get("debt_asset", "")).isdigit() else "UNKNOWN",
            "debt_decimals_current_metadata": (metadata.get(int(c["debt_asset"])) or {}).get("decimals", "UNKNOWN") if str(c.get("debt_asset", "")).isdigit() else "UNKNOWN",
            "debt_amount_raw_event": c.get("debt_amount"), "debt_price_event_raw": c.get("debt_price"),
            "reward_raw": "UNKNOWN: NAVI LiquidationEvent has no reward field; source formula and per-asset decimals not verified",
            "gross_reward_usd": "UNKNOWN", "gas_sui_raw": (str(int(gas["computationCost"]) + int(gas["storageCost"]) - int(gas["storageRebate"])) if all(k in gas for k in ("computationCost", "storageCost", "storageRebate")) else "UNKNOWN") if sample and digest not in gas_emitted else ("ALLOCATED_ON_FIRST_EVENT_ROW" if sample else "UNKNOWN"),
            "gas_sui": (format(Decimal(int(gas["computationCost"]) + int(gas["storageCost"]) - int(gas["storageRebate"])) / Decimal(10**9), "f") if all(k in gas for k in ("computationCost", "storageCost", "storageRebate")) else "UNKNOWN") if sample and digest not in gas_emitted else ("ALLOCATED_ON_FIRST_EVENT_ROW" if sample else "UNKNOWN"),
            "gas_usd": "UNKNOWN: no matched historical USD quote for SUI at transaction timestamp",
            "gas_nonrefundable_storage_fee_raw_included_in_storage_cost": gas.get("nonRefundableStorageFee", "UNKNOWN") if gas and sample and digest not in gas_emitted else ("ALLOCATED_ON_FIRST_EVENT_ROW" if sample else "UNKNOWN"),
            "gas_owner": ((sample[1].get("gasInput", {}).get("gasSponsor") or {}).get("address", "UNKNOWN")) if sample else "UNKNOWN",
            "sample_actor_balance_changes_json": json.dumps(actor_changes, separators=(",", ":")) if sample else "UNKNOWN",
            "same_tx_oracle_update_ptb_calls": json.dumps(oracle_ptb, separators=(",", ":")) if sample else "UNKNOWN",
            "same_tx_flash_ptb_calls": json.dumps(flash_ptb, separators=(",", ":")) if sample else "UNKNOWN",
            "unique_tx_event_count": len(tx_events[digest]), "source_scope": "NF full-window event raw; selected NG2 transaction sample only",
        })
        if sample:
            gas_emitted.add(digest)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "navi_liquidations.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["status"], lineterminator="\n")
        w.writeheader(); w.writerows(rows)
    windows = [{"start": START + dt.timedelta(days=i), "end": START + dt.timedelta(days=i + 1), "events": []} for i in range(30)]
    for event in events:
        stamp = dt.datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        index = int((stamp - START).total_seconds() // 86400)
        if 0 <= index < 30:
            windows[index]["events"].append(event)
    daily = []
    for window in windows:
        day_events = window["events"]
        daily.append({"period_start_utc": window["start"].isoformat().replace("+00:00", "Z"), "period_end_exclusive_utc": window["end"].isoformat().replace("+00:00", "Z"), "event_count": len(day_events), "unique_tx_count": len({e["transaction"]["digest"] for e in day_events}), "gross_reward_usd": "UNKNOWN", "net_reward_usd": "UNKNOWN", "unknown_reason": "NAVI reward formula / oracle price scale / historical decimals and full gas coverage missing"})
    with (out / "navi_daily.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(daily[0]), lineterminator="\n"); w.writeheader(); w.writerows(daily)
    counts = Counter(r["digest"] for r in rows)
    both_decimals = sum(int(e["contents"]["json"]["collateral_asset"]) in metadata and int(e["contents"]["json"]["debt_asset"]) in metadata for e in events)
    result = {
        "protocol": "NAVI", "window": WINDOW, "source_commit": "327403e2d27a5b0983619a6c29a090a57a9adddc", "nf_analysis_source_commit": json.loads((pathlib.Path("ops/t2/nevm/NF/RESULT.json")).read_text())["source_commit"],
        "event_count": len(rows), "unique_transaction_count": len(counts), "event_sender_unique_count": len({r["actor"] for r in rows}),
        "daily_event_count_coverage_days": len(daily), "days_with_zero_events": sum(x["event_count"] == 0 for x in daily), "daily_event_count_sum": sum(x["event_count"] for x in daily),
        "daily_gross_reward_usd_median": "UNKNOWN", "gross_reward_usd_total": "UNKNOWN", "daily_peak_gross_reward_usd": "UNKNOWN", "burst_multiple": "UNKNOWN",
        "reward_buckets": "UNKNOWN: no verified NAVI per-event reward USD; bucket counts, sums, actors, top1 cannot be computed",
        "event_reward_definition": "UNKNOWN; verified LiquidationEvent fields are sender,user,collateral_asset,collateral_price,collateral_amount,treasury,debt_asset,debt_price,debt_amount,market_id; no reward field",
        "asset_coin_types": {str(k): v for k, v in sorted(types.items())}, "asset_decimals_current_metadata": {str(k): v.get("decimals") for k, v in sorted(metadata.items())}, "asset_decimals_historical": "UNKNOWN for coinMetadata null/error rows and unverified across historical package generations", "events_with_both_current_metadata_decimals": f"{both_decimals}/{len(events)}",
        "gross_and_net_usd_coverage": "0/2242 verified", "sampled_transaction_effects": {k: {"digest": v["digest"], "timestamp": v["effects"]["timestamp"], "success": v["effects"]["status"], "gas_sui_raw": str(int(v["effects"]["gasEffects"]["gasSummary"]["computationCost"]) + int(v["effects"]["gasEffects"]["gasSummary"]["storageCost"]) - int(v["effects"]["gasEffects"]["gasSummary"]["storageRebate"])), "gas_owner": (v.get("gasInput", {}).get("gasSponsor") or {}).get("address", "UNKNOWN"), "sender": (v.get("sender") or {}).get("address"), "fields": ["balanceChangesJson", "gasEffects.gasSummary", "gasInput.gasSponsor", "transactionJson.kind.programmableTransaction.commands"]} for k,v in sampled.items()},
        "gas_coverage": f"{len(sampled)}/{len(counts)} unique tx sampled; remaining UNKNOWN", "sampled_oracle_ptb_calls_by_tx": {k: [{"package": c["package"], "module": c["module"], "function": c["function"], "arguments": c.get("arguments")} for c in (((v.get("transactionJson") or {}).get("kind") or {}).get("programmableTransaction") or {}).get("commands", []) if (c.get("moveCall") or {}).get("module") == "oracle_pro" for c in [c["moveCall"]]] for k,v in sampled.items()},
        "sampled_flash_ptb_calls_by_tx": {k: [{"package": c["package"], "module": c["module"], "function": c["function"], "arguments": c.get("arguments")} for c in (((v.get("transactionJson") or {}).get("kind") or {}).get("programmableTransaction") or {}).get("commands", []) if "flash" in (c.get("moveCall") or {}).get("function", "") or "borrow_flashloan" in (c.get("moveCall") or {}).get("function", "") for c in [c["moveCall"]]] for k,v in sampled.items()},
        "first_liquidatable_delay": "UNKNOWN: historical positions / price thresholds not reconstructed",
        "economic_formula_source": "Current upstream lending_core/sources/logic.move::calculate_liquidation: total_bonus=liquidable_value*liquidation_bonus; treasury=total_bonus*treasury_factor; executor_bonus=total_bonus-treasury. Current lending.move::liquidation_v2 emits collateral_amount=obtainable_amount+treasury_amount and debt_amount=debt_amount-excess_amount; returned obtainable_balance excludes treasury. Current incentive_v3 entry forwards to that function. Historical source/config values for all package generations and e-mode users not verified.",
        "formula_source_hashes": {"incentive_v3_decoded_sha256": "95757f33809fc8dcab889230dcccdc849340a5b3234d20f635179d472a523172", "lending_decoded_sha256": "ca68a2cb46ed7e33b382b812b215f04a2f9b8f61ececed48d67e325292b4ef7c", "logic_decoded_sha256": "3d46e87e5969196500137603341131323a7dce1b4fbc3416fe66adeeb698b3c1", "calculator_decoded_sha256": "b3545e0dbc762e8fbabb75eea2d0e7d8e6d53c5724457e9964b6043e418660f8", "oracle_decoded_sha256": "f1fbebceebe7049d3881e62caa4cb4738bb35d04a601182c577614dc97472c99", "github_blob_sha": {"incentive_v3": "60a15422c7e1a539c5704a31f8d667a9d3f40d28", "lending": "7af4ffcab20a9d7f4c9d4c352e9130edd7c12fc7", "logic": "e45a3c0f319ba64eb31c6051ee8a753139cac75a", "calculator": "9eb8665c5108dce7d465f971130f871662a6eca0", "oracle": "aa4fb7db4baeb916e8349d1cab8f72e14b35437c"}},
        "price_basis": "Event contains raw price and asset ID, but oracle price_decimal is a separate field in upstream Oracle::Price and is absent from LiquidationEvent; current coinMetadata decimals do not establish oracle price scale. No event USD conversion asserted.",
        "decision": judge(None, Decimal("0.05")), "decision_reason": "gross/net USD rewards UNKNOWN, so trimmed daily net cannot be supplied to evaluator; 5% and 10% remain input sensitivities, not observed shares",
        "raw_nf_manifest_sha256": hashlib.sha256((NF / "raw_manifest.jsonl").read_bytes()).hexdigest(),
        "raw_ng_manifest_sha256": hashlib.sha256((NG / "raw_manifest.jsonl").read_bytes()).hexdigest(),
    }
    (out / "RESULT.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def main() -> None:
    p = argparse.ArgumentParser(); p.add_argument("--out", type=pathlib.Path, default=pathlib.Path("ops/t2/nevm/NG2")); a = p.parse_args()
    r = build(a.out); print(json.dumps({k: r[k] for k in ("event_count", "unique_transaction_count", "daily_event_count_coverage_days", "gross_reward_usd_total", "gas_coverage", "decision")}, ensure_ascii=False))


if __name__ == "__main__": main()
