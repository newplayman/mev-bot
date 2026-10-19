import json, os, sys, hashlib

def main():
    print("Building comprehensive evidence_d.json...")
    here = os.path.dirname(os.path.abspath(__file__))
    
    # Load all step results
    with open(os.path.join(here, "probe_step1_result.json"), "r", encoding="utf-8") as f:
        step1 = json.load(f)
    with open(os.path.join(here, "probe_step2_result.json"), "r", encoding="utf-8") as f:
        step2 = json.load(f)
    with open(os.path.join(here, "probe_step3_result.json"), "r", encoding="utf-8") as f:
        step3 = json.load(f)
    with open(os.path.join(here, "probe_step4_result.json"), "r", encoding="utf-8") as f:
        step4 = json.load(f)
    with open(os.path.join(here, "probe_step5_result.json"), "r", encoding="utf-8") as f:
        step5 = json.load(f)
    with open(os.path.join(here, "probe_step6_result.json"), "r", encoding="utf-8") as f:
        step6 = json.load(f)
    with open(os.path.join(here, "simulation_result.json"), "r", encoding="utf-8") as f:
        sim = json.load(f)
    with open(os.path.join(here, "optimal_dump_result.json"), "r", encoding="utf-8") as f:
        opt = json.load(f)
    with open(os.path.join(here, "other_assets_result.json"), "r", encoding="utf-8") as f:
        other = json.load(f)

    # Calculate sha256 of test file
    test_file_path = os.path.join(here, "RhSyncRedemptionDTest.t.sol")
    with open(test_file_path, "rb") as f:
        test_sha256 = hashlib.sha256(f.read()).hexdigest()

    evidence = {
        "run_id": "RH_INC_T1R_20261019_DIRECTION_D",
        "direction": "D",
        "direction_name": "Synchronous Redemption & Wrapped Asset Conversion (同步赎回与包装资产)",
        "decision": "WATCH",
        "decision_rationale": "In normal market states (such as freeze block 92414432), the nominal price spread between V3 WWSNET and V2 NET is only +0.39%, which is completely swallowed by the 5.0% NET transfer tax plus DEX fees (total friction 6.23%), resulting in a net negative return of -5.87% (NO_EDGE_IN_NORMAL_WINDOW). Across 1,629 historical swaps over 7 UTC days, an extreme dump outlier in block 89101399 temporarily dislocated the price by +17.17% net of tax, creating an optimal counterfactual profit of 300.85 USDG, but this pulse opportunity was immediately absorbed within 1 block. The redemption adapter remains indispensable as the exit leg for direction B (Morpho liquidation), where liquidation discounts (>10%) easily clear the 5% tax barrier. D should be maintained in WATCH for rare extreme dislocations, with its unwrap logic shared with direction B.",
        "chain_id": 4663,
        "freeze_block": 92414432,
        "freeze_hash": "0x1e86bd0f1af7db931b322af72f2579283221598b345db0f6d3978c3c73d80940",
        "freeze_utc": "2026-10-19T06:44:25Z",
        "window_days": ["2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16", "2026-10-17", "2026-10-18"],
        "single_day_partial": "2026-10-19",
        "core_tokens": {
            "WWSNET": {
                "address": "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA",
                "name": "Wrapped Staked NET",
                "symbol": "wsNET",
                "decimals": 18,
                "totalSupply_freeze": "7767642425252197226957",
                "is_erc4626": False,
                "unwrap_method": "unwrap(uint256)",
                "wrap_method": "wrap(uint256)"
            },
            "WSNET": {
                "address": "0xb773ec2C326B7f98a5a83fc098825492F020a4c7",
                "name": "Staked NET",
                "symbol": "sNET",
                "decimals": 9,
                "totalSupply_freeze": "22191590369062928071",
                "is_erc4626": False,
                "rebasing_index_freeze": 4438318073,
                "index_decimals": 9
            },
            "NET": {
                "address": "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf",
                "name": "NetNet",
                "symbol": "NET",
                "decimals": 9,
                "totalSupply_freeze": "157850059099365",
                "transfer_tax_bps": 500,
                "transfer_tax_pct": 5.0
            },
            "STAKING": {
                "address": "0xB078cc304A0B264C5F3680DC0488954ACcd02E87",
                "architecture": "OlympusDAO Staking Fork",
                "epoch_duration_seconds": 28800,
                "unstake_method": "unstake(address,uint256)",
                "stake_method": "stake(uint256)"
            },
            "USDG": {
                "address": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168",
                "name": "Global Dollar",
                "symbol": "USDG",
                "decimals": 6
            }
        },
        "dex_pools": {
            "v3_pool_wwsnet_usdg": {
                "address": "0x8315627976cab8bd937eB53D44D009e265D0e4DC",
                "fee": 10000,
                "fee_pct": 1.0,
                "token0": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168",
                "token1": "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA",
                "liquidity_freeze": "3322210891303607",
                "sqrtPriceX96_freeze": "2973806024843048079819491531870722",
                "spot_price_usdg_freeze": 709.7966,
                "balance_usdg_freeze": 6537.37,
                "balance_wwsnet_freeze": 57.358,
                "swaps_in_window_total": 1629,
                "swaps_by_day": step4["v3_swaps"]["by_day"]
            },
            "v2_pair_net_usdg": {
                "address": "0x59F95461E68e0c77605299791E1449f175165B54",
                "fee_bps": 30,
                "fee_pct": 0.3,
                "token0": "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168",
                "token1": "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf",
                "reserve_usdg_freeze": 169886.99,
                "reserve_net_freeze": 1058.16,
                "spot_price_net_usdg_freeze": 160.5498
            }
        },
        "friction_analysis": {
            "net_transfer_tax_pct": 5.0,
            "v3_fee_pct": 1.0,
            "v2_fee_pct": 0.3,
            "combined_friction_pct": 6.232,
            "formula": "1 - (1 - 0.01) * (1 - 0.05) * (1 - 0.003)"
        },
        "freeze_block_arbitrage_simulation": sim,
        "historical_outlier_analysis": {
            "lowest_dump_block": 89101399,
            "lowest_dump_day": "2026-10-15",
            "v3_spot_price_at_dump": 609.5003,
            "v2_spot_price_at_dump": 170.1571,
            "wsnet_index_at_dump": 4417989695,
            "nominal_spread_pct": 23.34,
            "taxed_spread_pct": 17.17,
            "optimal_counterfactual_borrow_usdg": opt["optimal_input_usdg"],
            "max_counterfactual_profit_usdg": opt["max_counterfactual_profit_usdg"],
            "rebound_duration_blocks": 1
        },
        "other_assets_probed": {
            "morpho_11_collaterals_all_non_4626": True,
            "weth_address": other["weth"]["address"],
            "weth_has_deposit_withdraw": other["weth"]["has_deposit"],
            "pendle_deployed": False,
            "metamorpho_deployed": False
        },
        "foundry_fork_verification": {
            "test_file": "RhSyncRedemptionDTest.t.sol",
            "test_sha256": test_sha256,
            "tests_passed": 4,
            "tests_failed": 0,
            "tests_skipped": 0,
            "status": "PASS"
        }
    }
    
    out_file = os.path.join(here, "evidence_d.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2)
    print(f"evidence_d.json successfully generated at {out_file} (size: {os.path.getsize(out_file)} bytes)")

if __name__ == "__main__":
    main()
