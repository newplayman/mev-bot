import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest
from tools.chain_census.t009_uniswapx_quote_map import (
    UniswapXQuoteMapEngine,
    normalize_address,
    NATIVE_CURRENCY_ADDRESSES,
    DEFAULT_QUOTE_TOKENS,
)


@pytest.fixture
def clean_engine():
    """Create an engine with mock injected data for deterministic pure testing."""
    engine = UniswapXQuoteMapEngine()
    engine.tax_cache = {
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": {
            "buy_tax_bps": 0.0,
            "sell_tax_bps": 0.0,
        },
        "0xdac17f958d2ee523a2206206994597c13d831ec7": {
            "buy_tax_bps": 10.0,
            "sell_tax_bps": 15.0,
        },
    }
    engine.pool_whitelist = {
        "0xpool_direct_whitelisted",
        "0xpool_leg1_whitelisted",
        "0xpool_leg2_whitelisted",
        "0xv4_pool_whitelisted",
    }
    engine.watchlist_pools = {
        "0xpool_direct_whitelisted": {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xdac17f958d2ee523a2206206994597c13d831ec7",
            "fee": 500,
            "fee_bps": 5.0,
            "fee_ok": True,
            "venue": "uniswap_v3",
            "is_v4": False,
            "hooks": None,
        },
        "0xpool_direct_unwhitelisted": {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xdac17f958d2ee523a2206206994597c13d831ec7",
            "fee": 3000,
            "fee_bps": 30.0,
            "fee_ok": True,
            "venue": "uniswap_v3",
            "is_v4": False,
            "hooks": None,
        },
        "0xv4_pool_whitelisted": {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xdac17f958d2ee523a2206206994597c13d831ec7",
            "fee": 1000,
            "fee_bps": 10.0,
            "fee_ok": True,
            "venue": "uniswap_v4",
            "is_v4": True,
            "hooks": "0x0000000000000000000000000000000000000000",
        },
        "0xv4_pool_with_hook": {
            "token0": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "token1": "0xdac17f958d2ee523a2206206994597c13d831ec7",
            "fee": 1000,
            "fee_bps": 10.0,
            "fee_ok": True,
            "venue": "uniswap_v4",
            "is_v4": True,
            "hooks": "0x1111111111111111111111111111111111111111",
        },
    }
    return engine


def test_single_output_order_mapping(clean_engine):
    """Test standard single output order mapping and timing."""
    order = {
        "orderHash": "0xhash1",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "inputStartAmount": 1000000,
        "outputs": [
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xuser1",
                "startAmount": 999000,
                "minAmount": 990000,
                "requiredAmountAtHead": 995000,
            }
        ],
    }
    clean_engine.load_orders([order])
    assert len(clean_engine.orders) == 1
    o = clean_engine.orders[0]
    assert o.input_transfer_timing == "BEFORE_CALLBACK"
    assert o.output_transfer_timing == "AFTER_CALLBACK"
    assert len(o.outputs) == 1
    assert o.outputs[0].recipient_type == "SWAPPER_SELF"
    assert o.outputs[0].tax_status == "TAX_FEE_ON_TRANSFER"
    assert o.outputs[0].buy_tax_bps == 10.0


def test_multi_output_order_mapping(clean_engine):
    """Test multi-output order with separate recipients and fee splits."""
    order = {
        "orderHash": "0xhash_multi",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "inputStartAmount": 1000000,
        "outputs": [
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xuser1",
                "startAmount": 990000,
                "requiredAmountAtHead": 990000,
            },
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xfee_collector",
                "startAmount": 10000,
                "requiredAmountAtHead": 10000,
            },
        ],
    }
    clean_engine.load_orders([order])
    o = clean_engine.orders[0]
    assert len(o.outputs) == 2
    assert o.outputs[0].recipient_type == "SWAPPER_SELF"
    assert o.outputs[1].recipient_type == "THIRD_PARTY_RECIPIENT"
    assert clean_engine.metrics["swapper_self_outputs"] == 1
    assert clean_engine.metrics["third_party_outputs"] == 1


def test_swap_direct_no_2leg_arb_duplication(clean_engine):
    """Verify direct pool exchange is cleanly separated from historical 2-leg arb loops."""
    order = {
        "orderHash": "0xhash_direct",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "inputStartAmount": 1000000,
        "outputs": [
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xuser1",
                "startAmount": 990000,
            }
        ],
    }
    clean_engine.load_orders([order])
    candidates = clean_engine.map_routes_for_orders()

    direct_candidates = [c for c in candidates if c.route_type == "DIRECT_SAME_PAIR"]
    assert len(direct_candidates) == 4  # 4 direct pools in clean_engine

    for c in direct_candidates:
        assert len(c.legs) == 1
        assert c.legs[0].token_in == "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
        assert c.legs[0].token_out == "0xdac17f958d2ee523a2206206994597c13d831ec7"
        assert c.runtime_cash_status == "UNKNOWN_PENDING_FROZEN_STATES"


def test_v4_pool_id_distinct_from_manager(clean_engine):
    """Verify V4 pool ID (bytes32 hex) is preserved and distinct from PoolManager address."""
    order = {
        "orderHash": "0xhash_v4",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "inputStartAmount": 1000000,
        "outputs": [
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xuser1",
                "startAmount": 990000,
            }
        ],
    }
    clean_engine.load_orders([order])
    candidates = clean_engine.map_routes_for_orders()

    v4_candidates = [
        c for c in candidates if any(l.is_v4 for l in c.legs)
    ]
    assert len(v4_candidates) > 0
    for vc in v4_candidates:
        for leg in vc.legs:
            if leg.is_v4:
                assert leg.pool_manager is not None
                assert leg.pool_id != leg.pool_manager
                assert leg.pool_manager.startswith("0x")


def test_native_currency_alias_vs_weth(clean_engine):
    """Test that address(0) and 0xeee are classified as native ETH, distinct from ERC20/WETH."""
    order = {
        "orderHash": "0xhash_native",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0x0000000000000000000000000000000000000000",
        "inputStartAmount": 10**18,
        "outputs": [
            {
                "token": "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
                "recipient": "0xuser1",
                "startAmount": 10**18,
            }
        ],
    }
    clean_engine.load_orders([order])
    o = clean_engine.orders[0]
    assert o.is_input_native is True
    assert o.outputs[0].is_native is True
    assert o.outputs[0].tax_status == "TAX_ZERO"


def test_tax_gate_unknown_policy(clean_engine):
    """Test that uncaptured tokens fail tax gate and are flagged as TAX_UNKNOWN_NOT_CAPTURED."""
    order = {
        "orderHash": "0xhash_untaxed",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xunknown_token_input",
        "inputStartAmount": 1000,
        "outputs": [
            {
                "token": "0xunknown_token_output",
                "recipient": "0xuser1",
                "startAmount": 2000,
            }
        ],
    }
    clean_engine.load_orders([order])
    o = clean_engine.orders[0]
    assert o.input_tax_status == "TAX_UNKNOWN_NOT_CAPTURED"
    assert o.outputs[0].tax_status == "TAX_UNKNOWN_NOT_CAPTURED"


def test_whitelist_and_hook_gates(clean_engine):
    """Test whitelist rejection and V4 hook rejection logic."""
    order = {
        "orderHash": "0xhash_gates",
        "hashMatch": True,
        "swapper": "0xuser1",
        "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "inputStartAmount": 1000000,
        "outputs": [
            {
                "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                "recipient": "0xuser1",
                "startAmount": 990000,
            }
        ],
    }
    clean_engine.load_orders([order])
    candidates = clean_engine.map_routes_for_orders()

    # Find the unwhitelisted pool route
    unwl_routes = [
        c for c in candidates if any(l.pool_id == "0xpool_direct_unwhitelisted" for l in c.legs)
    ]
    assert len(unwl_routes) == 1
    assert unwl_routes[0].whitelist_gate_pass is False
    assert "POOL_NOT_IN_WHITELIST" in unwl_routes[0].gate_block_reasons

    # Find the hooked pool route
    hook_routes = [
        c for c in candidates if any(l.pool_id == "0xv4_pool_with_hook" for l in c.legs)
    ]
    assert len(hook_routes) == 1
    assert hook_routes[0].hook_gate_pass is False
    assert any("UNSUPPORTED_V4_HOOK" in r for r in hook_routes[0].gate_block_reasons)


def test_dynamic_verdicts_and_degenerate_exclusion(clean_engine):
    """Verify that small samples are marked DEGENERATE and not falsified."""
    clean_engine.load_orders([])
    verdicts = clean_engine.assemble_dynamic_verdicts()
    assert any("[DEGENERATE]" in v for v in verdicts)

    # Now add 6 dummy orders to surpass degenerate threshold
    dummy_orders = [
        {
            "orderHash": f"0xdummy_{i}",
            "hashMatch": True,
            "swapper": "0xswapper",
            "inputToken": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "inputStartAmount": 100,
            "outputs": [
                {
                    "token": "0xdac17f958d2ee523a2206206994597c13d831ec7",
                    "recipient": "0xswapper",
                    "startAmount": 100,
                }
            ],
        }
        for i in range(6)
    ]
    clean_engine.load_orders(dummy_orders)
    clean_engine.map_routes_for_orders()
    clean_engine.generate_proposals()
    normal_verdicts = clean_engine.assemble_dynamic_verdicts()
    assert not any("[DEGENERATE] 订单样本容量判据" in v for v in normal_verdicts)
    assert any("订单样本与ABI验证判据: 总计=6" in v for v in normal_verdicts)


def test_production_evidence_integration():
    """Integration test checking loading of production evidence without network."""
    engine = UniswapXQuoteMapEngine()
    engine.load_source_manifest()
    engine.load_chain_deployment_metadata()
    engine.load_shadow_inputs()
    engine.load_orders()
    engine.map_routes_for_orders()
    engine.generate_proposals()

    assert len(engine.orders) >= 13
    assert len(engine.route_candidates) > 0
    assert len(engine.proposals) >= 13
    assert engine.metrics["engineering_gaps_identified"] > 0
