import json, os

HERE = os.path.dirname(os.path.abspath(__file__))

def main():
    print("=== Consolidating evidence into evidence_d_v2.json ===")
    
    # 1. Base tokens & pool info from evidence_d.json
    with open(os.path.join(HERE, "evidence_d.json"), "r") as f:
        ev1 = json.load(f)
        
    # 2. Buyback investigation
    with open(os.path.join(HERE, "buyback_investigation.json"), "r") as f:
        buyback = json.load(f)
        
    # 3. Top 10 discounts
    with open(os.path.join(HERE, "top10_v3_discounts.json"), "r") as f:
        top10 = json.load(f)
        
    # 4. Fork parsed results
    with open(os.path.join(HERE, "fork_parsed_results.json"), "r") as f:
        fork_parsed = json.load(f)
        
    # 5. Fork execution records summary
    with open(os.path.join(HERE, "fork_execution_records.json"), "r") as f:
        fork_records = json.load(f)
        
    summary_tests = []
    for t in fork_records["tests"]:
        summary_tests.append({
            "test_name": t["test_name"],
            "command": t["command"],
            "exit_code": t["exit_code"],
            "result": "PASS" if t["exit_code"] == 0 else "FAIL"
        })
        
    evidence_v2 = {
        "version": "v2",
        "timestamp": "2026-10-19T15:50:00Z",
        "freeze_block": 92414432,
        "freeze_hash": "0x1e86bd0f1af7db931b322af72f2579283221598b345db0f6d3978c3c73d80940",
        "tokens": ev1.get("contracts", {}),
        "protocol_friction": {
            "v3_fee_pct": 1.0,
            "net_transfer_tax_pct": 5.0,
            "v2_fee_pct": 0.3,
            "total_friction_pct": 6.232
        },
        "fork_closure_test": {
            "test_contract": "reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol",
            "state_a_freeze_block": 92414432,
            "state_b_dump_state": {
                "dump_block": 89101399,
                "dump_tx": "0xcbadceb35c5805edc3cb9af7fda0fdec8324be0e27a1d8b2b5e0cde515af493e",
                "next_touch_tx": "0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403"
            },
            "measurements": fork_parsed,
            "test_runs": summary_tests
        },
        "buyback_tx_audit": {
            "tx_hash": buyback["buyback_full_hash"],
            "block_number": int(buyback["buyback_tx"]["blockNumber"], 16),
            "tx_index": int(buyback["buyback_tx"]["transactionIndex"], 16),
            "from_address": buyback["buyback_tx"]["from"],
            "from_is_contract": buyback["from_is_contract"],
            "to_address": buyback["buyback_tx"]["to"],
            "gas_used": int(buyback["buyback_rcpt"]["gasUsed"], 16),
            "has_v2_pair_interaction": buyback["has_v2_pair_interaction"],
            "has_staking_interaction": buyback["has_staking_interaction"],
            "has_unwrap_interaction": buyback["has_unwrap_interaction"],
            "usdg_spent": 3122.397067,
            "wwsnet_acquired": 4.88589076,
            "nature_of_transaction": "Spot buyback / liquidity addition by smart account user, NOT an atomic closed-loop arbitrageur"
        },
        "top10_largest_discounts_across_1629_swaps": top10["top10_discounts"]
    }
    
    out_file = os.path.join(HERE, "evidence_d_v2.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(evidence_v2, f, indent=2)
    print(f"Consolidated evidence written to {out_file}")

if __name__ == "__main__":
    main()
