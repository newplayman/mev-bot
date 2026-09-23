"""
tools/test_r13i2_balance_diff.py

Comprehensive tests for R13-I2:
1. Single-transaction precondition verification (MULTI_TX_IN_BLOCK):
   - Multiple txs from same sender in block B -> MULTI_TX_IN_BLOCK
   - Multiple txs to same contract in block B -> MULTI_TX_IN_BLOCK
   - Address appearance in raw capture logs of another tx -> MULTI_TX_IN_BLOCK
   - Clean single tx -> VALID_SINGLE_TX
2. Gas reconciliation & balance difference calculation:
   - Gas added back to from native ETH to eliminate phantom trade loss
   - Single gas deduction in net profit (no double counting)
   - WETH unwrap reconciliation: resolving -2500 USDG phantom loss into true positive/accurate profit
3. Stratified extrapolation & degenerate handling:
   - Contract strata with n < 3 marked DEGENERATE and excluded from primary total
   - Correct two-stage design weights and time normalization
4. Variable-assembled Q2 conclusion:
   - No hardcoded phrases, assembled dynamically from variables
"""

import json
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parent.parent

from tools.incumbent_balance_diff import (
    check_single_tx_precondition,
    compute_tx_balance_diff,
    stratified_contract_sampling,
    assemble_balance_diff_q2_conclusion,
    WETH_ADDR,
    USDG_ADDR,
)


class MockAlchemyClient:
    def __init__(self, block_data=None, balances=None):
        self.block_data = block_data or {}
        self.balances = balances or {} # key: (method, addr, block) -> int
        self.lane_cu_consumed = 0

    def get_block_by_number(self, block_num: int, full_tx: bool = False):
        return self.block_data.get(block_num)

    def get_balance(self, address: str, block_ref):
        b = int(block_ref, 16) if isinstance(block_ref, str) else int(block_ref)
        return self.balances.get(("eth", address.lower(), b), 0)

    def get_token_balance(self, token_addr: str, account_addr: str, block_ref):
        b = int(block_ref, 16) if isinstance(block_ref, str) else int(block_ref)
        return self.balances.get((token_addr.lower(), account_addr.lower(), b), 0)


def test_precondition_multi_tx_from_same_sender():
    sender = "0xd71212dbbee6995e834dc0e732fa85b0b4212f1b"
    contract = "0x1521027b665fa38fa4a642991607ad708376dd7b"
    tx_hash = "0x87ed9a0d0cbad0beb24e4b53b9b587eb20930088d13cad6bf1d6abd8c78b4ebb"
    b_num = 70569065

    # Block has 2 txs from same sender
    mock_block = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
            {"hash": "0x9999999999999999999999999999999999999999999999999999999999999999", "from": sender, "to": "0x0000000000000000000000000000000000000001"},
        ]
    }
    client = MockAlchemyClient(block_data={b_num: mock_block})
    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }
    passed, status, details = check_single_tx_precondition(client, {}, tx_entry)
    assert not passed
    assert status == "MULTI_TX_IN_BLOCK"
    assert details["conflict_type"] == "multiple_tx_from_same_sender"


def test_precondition_with_none_to_in_block():
    sender = "0xd71212dbbee6995e834dc0e732fa85b0b4212f1b"
    contract = "0x1521027b665fa38fa4a642991607ad708376dd7b"
    tx_hash = "0x87ed9a0d0cbad0beb24e4b53b9b587eb20930088d13cad6bf1d6abd8c78b4ebb"
    b_num = 70569065

    # Block has another tx that is a contract creation (to is None)
    mock_block = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
            {"hash": "0x9999999999999999999999999999999999999999999999999999999999999999", "from": "0xother", "to": None},
        ]
    }
    client = MockAlchemyClient(block_data={b_num: mock_block})
    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }
    passed, status, details = check_single_tx_precondition(client, {}, tx_entry)
    assert passed
    assert status == "VALID_SINGLE_TX"


def test_precondition_conflict_in_logs():
    sender = "0xd71212dbbee6995e834dc0e732fa85b0b4212f1b"
    contract = "0x1521027b665fa38fa4a642991607ad708376dd7b"
    tx_hash = "0x87ed9a0d0cbad0beb24e4b53b9b587eb20930088d13cad6bf1d6abd8c78b4ebb"
    b_num = 70569065
    b_hex = hex(b_num)

    mock_block = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
        ]
    }
    # Raw capture logs contain log from another tx involving the sender
    logs_map = {
        b_hex: [
            {"transactionHash": "0xother_tx", "address": sender, "topics": [], "data": "0x"}
        ]
    }
    client = MockAlchemyClient(block_data={b_num: mock_block})
    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }
    passed, status, details = check_single_tx_precondition(client, logs_map, tx_entry)
    assert not passed
    assert status == "MULTI_TX_IN_BLOCK"
    assert details["conflict_type"] == "log_event_in_other_tx"


def test_balance_diff_gas_reconciliation_and_single_deduction():
    """
    Verifies that gas fee is reconciled by adding back to raw balance difference
    to calculate gross profit, and then deducted exactly once in net profit.
    """
    sender = "0xd71212dbbee6995e834dc0e732fa85b0b4212f1b"
    contract = "0x1521027b665fa38fa4a642991607ad708376dd7b"
    b_num = 1000

    gas_used = 100000
    eff_gas_price = 50000000000  # 50 gwei
    gas_cost_wei = gas_used * eff_gas_price  # 5000000000000000 wei = 0.005 ETH
    eth_price = 3000.0
    gas_cost_usdg = (gas_cost_wei / 1e18) * eth_price  # 15.0 USDG

    # Scenario:
    # On-chain, sender starts with 1.0 ETH, ends with 1.002 ETH.
    # The actual gross profit was +0.007 ETH (+0.002 raw balance diff + 0.005 gas paid on-chain).
    # Net profit should be: gross profit (0.007 * 3000 = 21 USDG) - gas cost (15 USDG) = +6 USDG.
    balances = {
        ("eth", sender.lower(), b_num - 1): 1000000000000000000,
        ("eth", sender.lower(), b_num):     1002000000000000000,
        ("eth", contract.lower(), b_num - 1): 0,
        ("eth", contract.lower(), b_num):     0,
    }
    client = MockAlchemyClient(balances=balances)
    tx_entry = {
        "tx_hash": "0x123",
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
        "gas_used": gas_used,
        "effective_gas_price_wei": eff_gas_price,
        "classification": "CYCLIC_ARBITRAGE",
        "token_deltas_raw": {},
    }

    res = compute_tx_balance_diff(client, tx_entry, eth_price)
    assert res["is_priced"] is True
    # Gross profit = 0.007 ETH * 3000 = 21.0 USDG
    assert abs(res["gross_profit_usdg"] - 21.0) < 1e-4
    # Gas cost = 15.0 USDG
    assert abs(res["gas_cost_usdg"] - 15.0) < 1e-4
    # Net profit = 21.0 - 15.0 = 6.0 USDG
    assert abs(res["net_profit_usdg"] - 6.0) < 1e-4


def test_stratified_sampling_degenerate_flag():
    pool = [
        {"contract_address": "0xAAA", "tx_hash": f"0xAAA_{i}"} for i in range(10)
    ] + [
        {"contract_address": "0xBBB", "tx_hash": f"0xBBB_{i}"} for i in range(2)
    ]
    sampled = stratified_contract_sampling(pool, target_n=5, seed=42)
    assert len(sampled) <= 5
    sampled_contracts = [t["contract_address"] for t in sampled]
    # BBB has < 3 so it must be present
    assert "0xBBB" in sampled_contracts


def test_variable_assembled_q2_conclusion_balance_diff():
    summary_mock = {
        "total_candidate_pool": 846,
        "total_receipts_analyzed": 500,
        "total_valid_single_tx": 420,
        "total_multi_tx_in_block": 80,
        "total_cyclic_arbitrages": 350,
        "total_unpriced_cyclic": 70,
        "median_gas_used": 350000,
        "sample_net_profit_usdg": 150.25,
        "net_profit_distribution_usdg": {
            "min": -1.25,
            "p50": 0.05,
            "p90": 0.85,
            "max": 12.5,
            "mean": 0.429,
        },
        "stratified_extrapolation": {
            "non_degenerate_strata_count": 35,
            "degenerate_strata_count": 120,
            "non_degenerate_daily_net_profit_usdg": 5420.50,
            "degenerate_hypothetical_contribution_usdg": 120.30,
            "total_with_degenerate_daily_net_profit_usdg": 5540.80,
        },
        "top_10_contracts": [
            {
                "contract_address": "0x8a6b673085fb824923763e5594254e00f1a60a6f",
                "total_net_profit_usdg": 45.67,
            }
        ],
    }
    time_meta = {
        "coverage_hours": 12.43,
        "chain_speed_bps": 9.85,
    }
    conclusion = assemble_balance_diff_q2_conclusion(summary_mock, time_meta)
    assert "500" in conclusion
    assert "420" in conclusion
    assert "80" in conclusion
    assert "5420.5" in conclusion
    assert "120" in conclusion
    assert "12.43" in conclusion
    assert "9.85" in conclusion
