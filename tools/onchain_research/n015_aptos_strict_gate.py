#!/usr/bin/env python3
"""Offline fail-closed strict-loop gate and frozen-cache audit for N015."""
import hashlib
import json
from pathlib import Path

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z-high-luna")
OPS = Path("ops/t2/nevm/N015/APTOS")
SENDER = "0x711c7e34e53a868ed757a59c5fb93644a1ccbef3342da90f474b51391d9de813"
ASSET_A = "0xa"
DUST = 1443


def strict_loop(tx, dust_limit=DUST):
    """Accept only explicit owner balances and observed DEX calls; missing evidence rejects."""
    required = {"sender", "asset_flow_owner", "asset_flows", "intermediate_deltas", "dex_invocations", "success"}
    if not isinstance(tx, dict) or not required.issubset(tx):
        return False, "missing_required_evidence"
    if tx["sender"] != SENDER or tx["success"] is not True:
        return False, "wrong_sender_or_failed"
    if tx["asset_flow_owner"] != SENDER:
        return False, "asset_flow_owner_unverified_or_wrong"
    flows = tx["asset_flows"]
    a = flows.get(ASSET_A) if isinstance(flows, dict) else None
    if not isinstance(a, dict) or not isinstance(a.get("outgoing"), int) or not isinstance(a.get("incoming"), int):
        return False, "missing_asset_A_owner_flows"
    if a["outgoing"] <= 0 or a["incoming"] <= 0 or a["incoming"] <= a["outgoing"]:
        return False, "no_positive_same_asset_cycle"
    deltas = tx["intermediate_deltas"]
    if not isinstance(deltas, dict) or any(not isinstance(v, int) or abs(v) > dust_limit for v in deltas.values()):
        return False, "intermediate_delta_exceeds_dust_or_unknown"
    calls = tx["dex_invocations"]
    if not isinstance(calls, list) or len(calls) < 2 or any(not c.get("recognized") or not c.get("actual_call") for c in calls):
        return False, "fewer_than_two_verified_actual_dex_calls"
    return True, "synthetic_or_external_evidence_satisfies_gate"


def main():
    raw_path = DATA / "incumbent_raw_txs.json"
    raw_sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    txs = json.loads(raw_path.read_text())
    by_version = {int(t["version"]): t for t in txs}
    samples = [7560910505, 7561230772, 7561300249]
    sample_rows = []
    for v in samples:
        t = by_version[v]
        absent = [k for k in ("asset_flow_owner", "asset_flows", "intermediate_deltas", "dex_invocations") if k not in t]
        sample_rows.append({"version": v, "explorer_url": f"https://explorer.aptoslabs.com/txn/{v}?network=mainnet",
                            "transaction_hash": t["hash"], "raw_cache_sha256": raw_sha,
                            "assertions": {"sender": t["sender"], "success": t["success"],
                                           "gas_used": int(t["gas_used"]), "gas_unit_price_octa": int(t["gas_unit_price"]),
                                           "gas_fee_octa": int(t["gas_used"]) * int(t["gas_unit_price"]),
                                           "missing_required_fields": absent,
                                           "strict_gate": "REJECT_UNKNOWN" if absent else "RECHECK"}})

    pos = {"sender": SENDER, "asset_flow_owner": SENDER, "success": True, "asset_flows": {ASSET_A: {"outgoing": 1000, "incoming": 1010}},
           "intermediate_deltas": {"0xcoin": 1}, "dex_invocations": [{"recognized": True, "actual_call": True}, {"recognized": True, "actual_call": True}]}
    negatives = [
        ({**pos, "sender": "0xwrong"}, "wrong_sender_or_failed"),
        ({**pos, "asset_flow_owner": "0xother"}, "asset_flow_owner_unverified_or_wrong"),
        ({**pos, "intermediate_deltas": {"0xcoin": DUST + 1}}, "intermediate_delta_exceeds_dust_or_unknown"),
        ({**pos, "asset_flows": {ASSET_A: {"outgoing": 1000, "incoming": 999}}}, "no_positive_same_asset_cycle"),
        ({**pos, "dex_invocations": pos["dex_invocations"][:1]}, "fewer_than_two_verified_actual_dex_calls"),
    ]
    assert strict_loop(pos)[0], "positive synthetic control must pass"
    for sample, expected in negatives:
        accepted, reason = strict_loop(sample)
        assert not accepted and reason == expected, (reason, expected)
    missing, reason = strict_loop(by_version[samples[0]])
    assert not missing and reason == "missing_required_evidence"

    strict_unknown = any(row["assertions"]["missing_required_fields"] for row in sample_rows)
    classification = ("待一级裁决：严格循环数量与我方可达净额 UNKNOWN" if strict_unknown else "按可复核严格循环数量重算分类")
    out = {"chain": "APTOS", "task": "N015", "evidence_mode": "frozen offline cache; no network requests",
           "data_dir": str(DATA), "raw_cache_sha256": raw_sha,
           "strict_direct_arbitrage": {"strict_candidate_count": None, "status": "UNKNOWN",
             "reason": "Raw Move events do not establish complete sender-owned asset A outflow/inflow, all intermediate balances, or independently observed actual DEX invocations; custom events are leads only.",
             "candidate_count_is_zero": False, "sampled_actor_rows_rejected_as_unproven": len(sample_rows)},
           "actor_scope_facts": {"cached_transactions_total": len(txs), "window_versions": [7560854944, 7561326546],
             "cached_window_transaction_count": sum(7560854944 <= int(t["version"]) <= 7561326546 for t in txs),
             "failed_count_in_cached_window": sum(not t["success"] for t in txs if 7560854944 <= int(t["version"]) <= 7561326546),
             "successful_tx_count": sum(t["success"] for t in txs if 7560854944 <= int(t["version"]) <= 7561326546),
             "failed_tx_count": sum(not t["success"] for t in txs if 7560854944 <= int(t["version"]) <= 7561326546),
             "successful_fee_octa": sum(int(t["gas_used"])*int(t["gas_unit_price"]) for t in txs if t["success"] and 7560854944 <= int(t["version"]) <= 7561326546),
             "failed_fee_octa": sum(int(t["gas_used"])*int(t["gas_unit_price"]) for t in txs if not t["success"] and 7560854944 <= int(t["version"]) <= 7561326546),
             "fee_scope_note": "Fees are calculated from the cached 57 window transactions only; cache completeness for all actor transactions is UNKNOWN"},
           "samples": sample_rows, "offline_gate": {"positive_synthetic_passed": True, "negative_synthetic_cases_passed": len(negatives),
             "real_sample_missing_evidence_rejected": True, "synthetic_only": True},
           "pricing": {"realized_usd_net": "UNKNOWN: cached APT price timestamp is outside transaction window; strict asset cashflows unproven"},
           "classification": classification, "source_urls": ["https://fullnode.mainnet.aptoslabs.com/v1", "https://explorer.aptoslabs.com/", "https://api.binance.com/api/v3/ticker/price?symbol=APTUSDT"]}
    (OPS / "RESULT.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    row = {"chain": "APTOS", "strict_loop_count": "UNKNOWN (not zero)", "our_attainable_net_usd_day": "UNKNOWN",
           "classification": "待一级裁决", "basis": "strict owner-balance and actual-call evidence incomplete"}
    (OPS / "PROPOSED_ROW.json").write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n")
    print(f"offline gate: positive synthetic=PASS; negative synthetic={len(negatives)}/{len(negatives)} rejected; real cached samples={len(sample_rows)}/{len(sample_rows)} rejected as UNKNOWN")
    print(f"window cached actor rows={out['actor_scope_facts']['cached_window_transaction_count']}; failed={out['actor_scope_facts']['failed_count_in_cached_window']}; strict_count=UNKNOWN")
    print(f"raw_cache_sha256={raw_sha}; samples={len(sample_rows)}; no network requests")


if __name__ == "__main__":
    main()
