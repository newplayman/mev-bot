#!/usr/bin/env python3
"""Offline Aptos Move event/write-set adapter for the N016 economic closure."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "ops/t2/nevm/N016/HIGH_SOURCE_n016_economic.py"
DEFAULT_RAW = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z/incumbent_raw_txs.json")
DEFAULT_OUT = ROOT / "ops/t2/nevm/N016/APTOS"
ACTOR = "0x711c7e34e53a868ed757a59c5fb93644a1ccbef3342da90f474b51391d9de813"
WINDOW_START_VERSION = 7560854944
WINDOW_END_VERSION = 7561326546
COIN_EVENT = re.compile(r"^0x1::coin::(WithdrawEvent|DepositEvent)<(.+)>$")


def load_closure():
    spec = importlib.util.spec_from_file_location("n016_economic_shared", COMMON)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module.closure


def obj_addr(value):
    if isinstance(value, dict):
        return value.get("inner") or value.get("addr")
    return value if isinstance(value, str) else None


def canonical_addr(value):
    if not isinstance(value, str):
        return None
    raw = value.lower().removeprefix("0x").lstrip("0") or "0"
    return "0x" + raw


def aptos_adapter(tx: dict, raw_sha: str) -> dict:
    """Use only explicit Move asset events and write-set owner/object evidence."""
    owner = canonical_addr(tx.get("sender"))
    status = "success" if tx.get("success") is True else "failed"
    object_owner = {}
    store_meta = {}
    store_coin = {}
    control_fields = []
    for ch in tx.get("changes", []):
        data = ch.get("data") or {}
        typ, body = data.get("type"), data.get("data") or {}
        address = canonical_addr(ch.get("address"))
        if typ == "0x1::object::ObjectCore" and body.get("owner") is not None:
            object_owner[address] = canonical_addr(body.get("owner"))
            control_fields.append({"address": address, "owner": object_owner[address], "source": "write_set.ObjectCore.owner"})
        elif typ == "0x1::fungible_asset::FungibleStore":
            store_meta[address] = canonical_addr(obj_addr(body.get("metadata")))
        else:
            match = re.fullmatch(r"0x1::coin::CoinStore<(.+)>", str(typ or ""))
            if match:
                store_coin[address] = match.group(1)

    def resolved_owner(store):
        current = canonical_addr(store)
        visited = set()
        while current and current not in visited:
            visited.add(current)
            if current == owner:
                return owner, "direct_or_object_owner_chain"
            current = object_owner.get(current)
        if current is None:
            return None, "objectcore_owner_missing"
        return current, "object_owner_chain_ends_elsewhere"

    transfers, swaps, unresolved = [], [], []
    seen_event_ids = set()
    known_swap_events = 0
    for index, event in enumerate(tx.get("events", [])):
        etype, data = event.get("type", ""), event.get("data") or {}
        event_id = event.get("guid", {}).get("id")
        dedup = (str(event_id), str(event.get("sequence_number"))) if event_id else (index, etype)
        if etype in ("0x1::fungible_asset::Withdraw", "0x1::fungible_asset::Deposit"):
            store = canonical_addr(data.get("store"))
            asset = store_meta.get(store)
            resolved, basis = resolved_owner(store)
            if asset is None:
                unresolved.append({"event_index": index, "type": etype, "reason": "FungibleStore.metadata missing in same transaction write_set", "store": store})
            elif resolved is None:
                unresolved.append({"event_index": index, "type": etype, "reason": basis, "store": store, "asset": asset})
            else:
                transfers.append({"owner": resolved, "asset": "fa:" + asset, "direction": "out" if etype.endswith("Withdraw") else "in", "amount": str(data.get("amount")), "event_type": etype, "store": store, "owner_basis": basis, "event_id": str(dedup)})
        elif COIN_EVENT.match(etype):
            match = COIN_EVENT.match(etype)
            kind, coin_type = match.group(1), match.group(2)
            account = canonical_addr(data.get("account"))
            amount = data.get("amount")
            # Coin event handles are associated to an account via guid.id.addr.
            guid = event.get("guid") or {}
            guid_addr = canonical_addr(guid.get("account_address"))
            if account is None or amount is None or guid_addr is None or guid_addr != account:
                unresolved.append({"event_index": index, "type": etype, "reason": "Coin event account/amount missing or event-handle guid account does not match event account", "guid_account_address": guid_addr, "event_account": account})
            else:
                transfers.append({"owner": account, "asset": "coin:" + coin_type, "direction": "out" if kind == "WithdrawEvent" else "in", "amount": str(amount), "event_type": etype, "guid_addr": guid_addr, "owner_basis": "coin event data.account", "event_id": str(dedup)})
        # Recognize observed DEX event schemas only. Executor declarations and
        # custom TradeCompleted markers are intentionally not fills.
        if "::" in etype and ("::pool_v3::SwapEventV3" in etype or "::swap::SwapEvent" in etype or "::stable_pool::SwapEvent" in etype or "::pool::SwapEvent" in etype):
            known_swap_events += 1
            token_in = obj_addr(data.get("from_token")) or obj_addr(data.get("token_in"))
            token_out = obj_addr(data.get("to_token")) or obj_addr(data.get("token_out"))
            amount_in = data.get("amount_in") or data.get("in_amount")
            amount_out = data.get("amount_out") or data.get("out_amount")
            pool = data.get("pool_id") or data.get("pool")
            complete = all(x is not None for x in (token_in, token_out, amount_in, amount_out, pool))
            event_guid = event.get("guid") or {}
            swaps.append({"id": f"{tx.get('hash')}:{event_guid.get('account_address')}:{event_guid.get('creation_number')}:{event.get('sequence_number')}:{index}", "owner": owner if owner and tx.get("success") is True else None,
                          "executed": bool(tx.get("success") is True and complete), "evidence": {"event_type": etype, "event_data": data},
                          "asset_in": "fa:" + canonical_addr(token_in) if token_in else None,
                          "asset_out": "fa:" + canonical_addr(token_out) if token_out else None,
                          "pool": pool, "binding_basis": "same successful transaction sender + emitted concrete pool swap event" if tx.get("success") is True and complete else None})

    # Select only a same-asset positive gross cycle that is present in standard
    # owner-mapped raw events. No symbol or executor arguments choose identity.
    amounts = defaultdict(lambda: [0, 0])
    for row in transfers:
        if row["owner"] == owner:
            amounts[row["asset"]][0 if row["direction"] == "out" else 1] += int(row["amount"])
    candidates = [asset for asset, (out_amt, in_amt) in amounts.items() if out_amt > 0 and in_amt > out_amt]
    profit_asset = candidates[0] if len(candidates) == 1 else None
    if len(candidates) > 1:
        unresolved.append({"reason": "multiple positive same-asset candidates; profit asset not uniquely established", "assets": sorted(candidates)})
    if not owner:
        unresolved.append({"reason": "raw transaction.sender missing"})
    # Require a connected sequence of actual Swap event asset pairs that starts
    # and ends in the observed positive-cycle asset. A transaction call or a
    # collection of disconnected pool events does not establish a route.
    connected = []
    if profit_asset:
        for start in range(len(swaps)):
            route = [swaps[start]]
            if not route[0].get("executed") or route[0].get("asset_in") != profit_asset:
                continue
            for nxt in swaps[start + 1:]:
                if nxt.get("executed") and route[-1].get("asset_out") == nxt.get("asset_in"):
                    route.append(nxt)
                    if len(route) >= 2 and route[-1].get("asset_out") == profit_asset:
                        connected = route
                        break
            if connected:
                break
    connected_ids = {x["id"] for x in connected}
    for swap in swaps:
        swap["executed"] = bool(swap.get("id") in connected_ids)
        if not swap["executed"]:
            swap["owner"] = None
            swap["binding_basis"] = None
        else:
            swap["binding_basis"] = "same successful transaction; connected emitted DEX event route starts/ends at owner gross-cycle asset"
    # Fee payer is the transaction sender only for the ordinary single-signer
    # Aptos transaction schema; multi-agent / fee-payer signatures are not
    # represented by these cached fields and therefore remain UNKNOWN.
    sig = tx.get("signature") or {}
    fee_payer = owner if sig.get("type") == "ed25519_signature" and owner else None
    multi_agent = sig.get("type") in ("multi_ed25519_signature", "multi_agent_signature", "fee_payer_signature") or bool(tx.get("secondary_signers") or sig.get("secondary_signer_addresses") or sig.get("secondary_signers"))
    if multi_agent:
        fee_payer = None
    fees = []
    if tx.get("gas_used") is not None and tx.get("gas_unit_price") is not None:
        # Aptos native gas is denominated in APT octas; its canonical asset
        # identity here is the same FA metadata object 0xa used by raw Move
        # events, so the shared closure subtracts it exactly once on APT rows.
        fees.append({"payer": fee_payer, "asset": "fa:0xa", "amount": str(int(tx["gas_used"]) * int(tx["gas_unit_price"])), "unit": "octas", "status": status, "kind": "gas_used*gas_unit_price", "included_in_native_net": False, "gas_used": str(tx["gas_used"]), "gas_unit_price_octa": str(tx["gas_unit_price"])})
    else:
        unresolved.append({"reason": "gas_used or gas_unit_price missing"})
    fee_complete = fee_payer is not None and bool(fees)
    return {"candidate_id": tx.get("hash"), "version": tx.get("version"), "owner": owner, "owner_proven": bool(owner),
            "owner_basis": "raw transaction.sender; transfer recipients/debits attributed only via same-tx ObjectCore.owner chain or explicit Coin event account",
            "fee_payer": fee_payer, "fee_payer_basis": "raw single ed25519 transaction sender" if fee_payer else "signature schema does not prove fee payer",
            "status": status, "profit_asset": profit_asset, "transfers": transfers, "swaps": swaps, "fees": fees,
            "fee_coverage_complete": fee_complete, "raw_sha256": raw_sha, "raw_adapter": "aptos_move_events_write_set",
            "owner_control_fields": control_fields, "unresolved_fields": unresolved, "observed_swap_event_count": known_swap_events,
            "ignored_custom_profit_markers": [e.get("type") for e in tx.get("events", []) if "TradeCompleted" in e.get("type", "") or "actual_profit" in (e.get("data") or {})]}


def analyze(raw_path: Path) -> dict:
    raw_bytes = raw_path.read_bytes()
    raw_sha = hashlib.sha256(raw_bytes).hexdigest()
    txs = json.loads(raw_bytes)
    close = load_closure()
    # This finite actor census is the intersection of the previously frozen
    # Aptos sample window and the raw sender; the other 43 cached rows precede
    # the window and are retained only for raw SHA/context, not fee totals.
    candidates = [t for t in txs if canonical_addr(t.get("sender")) == ACTOR and WINDOW_START_VERSION <= int(t.get("version", -1)) <= WINDOW_END_VERSION]
    rows = []
    for tx in candidates:
        adapted = aptos_adapter(tx, raw_sha)
        result = aptos_guard(adapted, close(adapted))
        result.update({"version": tx.get("version"), "hash": tx.get("hash"), "raw_sha256": raw_sha,
                       "owner_basis": adapted["owner_basis"], "fee_payer": adapted["fee_payer"],
                       "fee_payer_basis": adapted["fee_payer_basis"], "raw_adapter": adapted["raw_adapter"],
                       "raw_gas_used": tx.get("gas_used"), "raw_gas_unit_price_octa": tx.get("gas_unit_price"),
                       "unresolved_fields": adapted["unresolved_fields"], "observed_swap_event_count": adapted["observed_swap_event_count"],
                       "ignored_custom_profit_markers": adapted["ignored_custom_profit_markers"],
                       "raw_owner_control_fields": adapted["owner_control_fields"]})
        rows.append(result)
    success = [x for x in rows if x["status"] == "success"]
    failed = [x for x in rows if x["status"] == "failed"]
    strict = [x for x in success if x["strict_cycle"]]
    known_fees = {"success": sum(int(r["raw_gas_used"]) * int(r["raw_gas_unit_price_octa"]) for r in success if r["raw_gas_used"] is not None and r["raw_gas_unit_price_octa"] is not None),
                  "failed": sum(int(r["raw_gas_used"]) * int(r["raw_gas_unit_price_octa"]) for r in failed if r["raw_gas_used"] is not None and r["raw_gas_unit_price_octa"] is not None)}
    fee_rows_missing = sum(1 for r in rows if r.get("fee_coverage_complete") is not True)
    unresolved_counts = Counter(u.get("reason", "unknown_reason") for row in rows for u in row.get("unresolved_fields", []))
    asset_aggregate = defaultdict(lambda: {"gross_out": 0, "gross_in": 0, "net_in_minus_out": 0, "transactions": 0})
    for row in rows:
        for asset, flow in row["gross_transfer_vectors"].items():
            agg = asset_aggregate[asset]
            agg["gross_out"] += int(flow["gross_out"]); agg["gross_in"] += int(flow["gross_in"]); agg["net_in_minus_out"] += int(flow["net_in_minus_out"]); agg["transactions"] += 1
    apt_native = asset_aggregate["fa:0xa"]
    apt_native_fee = known_fees["success"] + known_fees["failed"]
    apt_native["fee_octa_success_and_failed"] = apt_native_fee
    apt_native["known_net_after_fee_octa"] = apt_native["net_in_minus_out"] - apt_native_fee
    apt_native["net_completeness"] = f"PARTIAL: {unresolved_counts.get('objectcore_owner_missing', 0)} FA event rows lack same-transaction ObjectCore.owner mapping"
    strict_actors = sorted({r["owner"] for r in strict if r.get("owner")})
    strict_actor_n = len(strict_actors)
    degenerate = strict_actor_n < 3
    decision = "DEGENERATE_EXCLUDED" if degenerate else "REQUIRES_REVIEW"
    decision_basis = f"strict-cycle actor n={strict_actor_n}; minimum n=3; DEGENERATE={str(degenerate).lower()}; excluded_from_total={str(degenerate).lower()}; USD_net=UNKNOWN; facility_cost=UNKNOWN."
    versions = [int(t["version"]) for t in txs]
    span = WINDOW_END_VERSION - WINDOW_START_VERSION
    return {"task": "N016_APTOS", "source_scope": {"raw_path": str(raw_path), "raw_sha256": raw_sha, "raw_bytes": len(raw_bytes), "raw_transactions": len(txs), "actor_transactions": len(rows), "sample_window_versions": [WINDOW_START_VERSION, WINDOW_END_VERSION], "sample_window_version_delta": span, "raw_version_min": min(versions), "raw_version_max": max(versions), "sampling": f"Manifest lists 15 batches x 20 = 300 requested samples. This raw cache has {len(txs)} readable transactions; manifest-declared files are not present in this cache directory, so 300 is not verified raw coverage. Frozen sample window endpoint subtraction: {WINDOW_END_VERSION}-{WINDOW_START_VERSION}={span} version delta (inclusive count {span+1}); raw cache has 100 transactions, 57 in window. Coverage is finite and single-actor; not full-chain actor population or top1 share; no day expansion.", "requested_n016_cache_path_status": "empty at execution (0 files); read-only N015 cache used."},
            "actor_summary": {"success_transactions": len(success), "failed_transactions": len(failed), "patterns_count": sum(1 for r in rows if r["patterns"]), "potential_count": sum(1 for r in rows if r["potential"]), "strict_cycle_transactions": len(strict), "strict_arbitrage_actors": strict_actors, "strict_actor_n": len(strict_actors), "top1_share_of_strict_actors": "DEGENERATE: n<3; excluded from total verdict" if len(strict_actors) < 3 else 1 / len(strict_actors), "success_fee_total_octa": str(known_fees["success"]), "failed_fee_total_octa": str(known_fees["failed"]), "fee_rows_missing_or_unproven": fee_rows_missing, "fee_scope": "57 cached sender transactions inside frozen sample window; single actor only."},
            "native_asset_vectors_actor_sample": dict(sorted(asset_aggregate.items())),
            "event_summary": {"actual_swap_event_count": sum(r["observed_swap_event_count"] for r in rows), "transactions_with_two_or_more_actual_swap_events": sum(r["executed_dex_fills"] >= 2 for r in rows), "strict_cycle_count": len(strict), "candidate_claim_events_ignored": sum(len(r["ignored_custom_profit_markers"]) for r in rows)},
            "unresolved_summary": {"count": sum(unresolved_counts.values()), "by_reason": dict(unresolved_counts), "impact": "Unresolved FA owner/metadata rows may conceal inventory legs. Affected rows are patterns/potential only; full owner cycle and final net remain unknown, not a strict lower bound."},
            "rows": rows, "usd_net": "UNKNOWN: no proven complete same-window priced asset vector; APT is not assumed to equal USD", "facility_cost_usd": "UNKNOWN: no frozen quote/limit evidence", "reachable_net_to_facility_cost": "UNKNOWN: numerator and denominator are unavailable", "decision": decision, "decision_basis": decision_basis,
            "shared_closure_source": {"path": str(COMMON), "sha256": hashlib.sha256(COMMON.read_bytes()).hexdigest(), "imported_unchanged": True}}


def selftest(raw_path: Path) -> tuple[dict, list[str]]:
    data = json.loads(raw_path.read_text())
    sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    close = load_closure()
    checks = []
    by_hash = {str(t.get("hash", "")).lower(): t for t in data}
    target_hashes = ["0x069dd7bf8220dd2b5f9f4102688f0ebfa0d9ebf105c51447d773eda47bf085a1", "0x8423fb6ea0b1a4a5c52e50230864cc729dab76d062cfd06e10b08feb3bebe78b"]
    raw_cases = []
    for h in target_hashes:
        tx = by_hash[h]
        adapted = aptos_adapter(tx, sha)
        legacy = close(adapted)
        guarded = aptos_guard(adapted, legacy)
        assert legacy["strict_cycle"] and adapted["unresolved_fields"]
        assert guarded["patterns"] and not guarded["strict_cycle"] and guarded["net_A_final"] is None
        assert "aptos_owner_inventory_unresolved" in guarded["unknown"]
        raw_cases.append((tx, adapted, legacy, guarded))
    checks.append("real_069dd7bf_and_8423fb6e_patterns_owner_unproven_final_none")
    tx, baseline, legacy_result, result = raw_cases[0]
    assert baseline["raw_adapter"] == "aptos_move_events_write_set" and baseline["transfers"]
    assert all(t["asset"].startswith(("fa:", "coin:")) for t in baseline["transfers"])
    checks.append("real_Move_asset_events_and_full_asset_identity")
    # A synthetic complete-input positive control checks predicate sensitivity;
    # it is not evidence that the raw transaction is a complete cycle.
    positive = json.loads(json.dumps(baseline)); positive["unresolved_fields"] = []
    synthetic = aptos_guard(positive, close(positive))
    assert synthetic["strict_cycle"] and synthetic["net_A_final"] is not None
    checks.append("synthetic_complete_positive_control_flips_guard_scope_explicit")
    failed = json.loads(json.dumps(baseline)); failed["status"] = "failed"
    failed["swaps"] = [{**s, "executed": False} for s in failed["swaps"]]
    failed_result = aptos_guard(failed, close(failed))
    assert not failed_result["strict_cycle"] and failed_result["net_A_final"] is None
    checks.append("negative_failed_status_blocks_fills_and_final_net")
    duplicate = json.loads(json.dumps(positive))
    for swap in duplicate["swaps"]:
        swap["id"] = "same-external-fill"
    duplicate_result = aptos_guard(duplicate, close(duplicate))
    assert not duplicate_result["strict_cycle"] and duplicate_result["net_A_final"] is None
    checks.append("negative_repeated_external_fill_blocks_strict_and_final_net")
    unknown = json.loads(json.dumps(positive)); unknown["unresolved_fields"] = [{"reason": "objectcore_owner_missing", "asset": "0xabc"}]
    unknown_result = aptos_guard(unknown, close(unknown))
    assert unknown_result["patterns"] and not unknown_result["strict_cycle"] and unknown_result["net_A_final"] is None
    checks.append("negative_unknown_FA_owner_blocks_net_and_strict")
    native_tx = by_hash["0x03eb0ab667295b98e4ce0b3993c589b0895387f857b082d12bfa8aae7aa52fe7"]
    native_result = close(aptos_adapter(native_tx, sha))
    native_fee = sum(int(v) for fees in native_result["fee_vectors_by_payer"].values() for a, v in fees.items() if a == "fa:0xa")
    assert int(native_result["net_A_known"]) == int(native_result["gross_A"]) - native_fee; checks.append("native_APT_fee_subtracted_once_on_same_asset_identity")
    return result, checks


def aptos_guard(adapted: dict, result: dict) -> dict:
    """Propagate Aptos owner/asset uncertainty omitted by shared closure."""
    unresolved = [u for u in adapted.get("unresolved_fields", []) if u.get("reason") in
                  ("objectcore_owner_missing", "FungibleStore.metadata missing in same transaction write_set")]
    pattern = bool(result.get("strict_cycle"))
    out = dict(result)
    out["patterns"] = pattern
    out["potential"] = bool(result.get("executed_dex_fills", 0) >= 2)
    out["strict_unproven_reasons"] = ["aptos_owner_inventory_unresolved"] if unresolved else []
    if unresolved:
        out["strict_cycle"] = False
        out["net_A_final"] = None
        out["classification"] = "pattern_with_unproven_owner_inventory" if pattern else "partial_known_net"
        out["unknown"] = sorted(set(out.get("unknown", []) + ["aptos_owner_inventory_unresolved"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--audit-samples", action="store_true")
    args = ap.parse_args()
    result = analyze(args.raw)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "RESULT.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    native = result["native_asset_vectors_actor_sample"].get("fa:0xa", {})
    row = {"chain": "APTOS", "task": "N016", "patterns_count": result["actor_summary"]["patterns_count"], "potential_count": result["actor_summary"]["potential_count"], "strict_cycle_count": result["actor_summary"]["strict_cycle_transactions"], "sample_actor_count": len({r["owner"] for r in result["rows"] if r.get("owner")}), "native_APT_known_sample_gross_net_octa": native.get("net_in_minus_out", "UNKNOWN"), "known_fee_octa": native.get("fee_octa_success_and_failed", "UNKNOWN"), "native_APT_known_sample_subledger_arithmetic_octa": native.get("known_net_after_fee_octa", "UNKNOWN"), "native_APT_net_completeness": native.get("net_completeness"), "complete_net": "UNKNOWN", "our_attainable_net_usd_day": "UNKNOWN", "facility_cost_usd": "UNKNOWN", "classification": result["decision"], "basis": result["decision_basis"], "degenerate": result["actor_summary"]["strict_actor_n"] < 3, "raw_sha256": result["source_scope"]["raw_sha256"]}
    (args.out / "PROPOSED_ROW.json").write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n")
    checks = []
    if args.selftest:
        _, checks = selftest(args.raw)
        (args.out / "TEST_RESULT.json").write_text(json.dumps({"raw_sha256": result["source_scope"]["raw_sha256"], "checks": checks, "passed": len(checks)}, ensure_ascii=False, indent=2) + "\n")
    print(f"aptos raw_sha256={result['source_scope']['raw_sha256']} txs={result['source_scope']['raw_transactions']} actor_rows={result['source_scope']['actor_transactions']}")
    print(f"success={result['actor_summary']['success_transactions']} failed={result['actor_summary']['failed_transactions']} strict={result['actor_summary']['strict_cycle_transactions']} fees_success_octa={result['actor_summary']['success_fee_total_octa']} fees_failed_octa={result['actor_summary']['failed_fee_total_octa']}")
    print(f"actual_swap_events={result['event_summary']['actual_swap_event_count']} tx_ge2_swap_events={result['event_summary']['transactions_with_two_or_more_actual_swap_events']} decision={result['decision']} usd_net=UNKNOWN facility_cost=UNKNOWN")
    if args.selftest:
        print(f"raw-based checks: {len(checks)}/{len(checks)} PASS ({', '.join(checks)})")
    if args.audit_samples:
        wanted = {"0x8423fb6ea0b1a4a5c52e50230864cc729dab76d062cfd06e10b08feb3bebe78b", "0x069dd7bf8220dd2b5f9f4102688f0ebfa0d9ebf105c51447d773eda47bf085a1", "0x03eb0ab667295b98e4ce0b3993c589b0895387f857b082d12bfa8aae7aa52fe7"}
        selected = [r for r in result["rows"] if str(r["hash"]).lower() in wanted]
        if {str(r["hash"]).lower() for r in selected} != wanted:
            raise SystemExit("required raw audit samples missing")
        for row in selected:
            print("RAW_AUDIT " + json.dumps({"version": row["version"], "hash": row["hash"], "raw_sha256": row["raw_sha256"], "status": row["status"], "owner": row["owner"], "gross_vectors": row["gross_transfer_vectors"], "fee_vectors_by_payer": row["fee_vectors_by_payer"], "unresolved_fields": len(row["unresolved_fields"]), "patterns": row["patterns"], "potential": row["potential"], "strict_cycle": row["strict_cycle"], "strict_unproven_reasons": row["strict_unproven_reasons"], "net_A_final": row["net_A_final"], "fills": row["executed_dex_fills"]}, sort_keys=True))


if __name__ == "__main__":
    main()
