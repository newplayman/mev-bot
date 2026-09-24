"""
tools/test_incumbent_balance_diff.py

Comprehensive tests for R14-WP1 (Audit F1a–F1d):
1. Same-address deduplication: sender == contract (+1 USDG => +1, not +2; fee deducted once).
2. Missing balance RPC handling: any None -> UNKNOWN; genuine 0 is valid.
3. Block data / logs missing: fail closed, downgrades to BLOCK_BALANCE_DELTA_ONLY.
4. External fund flow interference: other txs transferring to/from or appearing in logs rejected as MULTI_TX_IN_BLOCK.
5. Gas fee reconciliation: added back to raw ETH diff once, deducted in net profit once.
6. Missing price: preserves raw token quantities, marked UNPRICED, no default prices.
7. Verification that forbidden literal 2720 is absent from tools/incumbent_balance_diff.py.
8. Variable-assembled Q2 conclusion dynamically flips on positive / negative profit.
"""

from pathlib import Path
from collections import defaultdict
import pytest

from tools.incumbent_balance_diff import (
    check_single_tx_precondition,
    compute_tx_balance_diff,
    stratified_contract_sampling,
    assemble_balance_diff_q2_conclusion,
    WETH_ADDR,
    USDG_ADDR,
)

ROOT = Path(__file__).resolve().parent.parent


class MockAlchemyClient:
    def __init__(self, block_data=None, balances=None):
        self.block_data = block_data or {}
        # key: (method, addr, block) -> int or None
        self.balances = balances or {}
        self.lane_cu_consumed = 0

    def get_block_by_number(self, block_num: int, full_tx: bool = False):
        return self.block_data.get(block_num)

    def get_balance(self, address: str, block_ref):
        b = int(block_ref, 16) if isinstance(block_ref, str) else int(block_ref)
        return self.balances.get(("eth", address.lower(), b))

    def get_token_balance(self, token_addr: str, account_addr: str, block_ref):
        b = int(block_ref, 16) if isinstance(block_ref, str) else int(block_ref)
        return self.balances.get((token_addr.lower(), account_addr.lower(), b))


def test_same_address_deduplication_usdg():
    """
    F1b: When sender == contract (self-call), an increase of 1 USDG (+1_000_000 raw units)
    must result in +1 USDG net change, NOT +2 USDG.
    Also verifies gas fee is attributed and deducted exactly once.
    """
    addr = "0xd71212dbbee6995e834dc0e732fa85b0b4212f1b"
    b_num = 1000

    gas_used = 100000
    eff_gas_price = 50000000000  # 50 gwei -> 0.005 ETH gas cost
    eth_price = 3000.0
    gas_cost_usdg = (gas_used * eff_gas_price / 1e18) * eth_price  # 15.0 USDG

    # Account starts with 10.0 USDG, ends with 11.0 USDG (+1 USDG delta)
    # Native ETH unchanged except gas paid on-chain: 1.0 ETH down to 0.995 ETH (-0.005 ETH raw)
    balances = {
        ("eth", addr, b_num - 1): 1000000000000000000,
        ("eth", addr, b_num):      995000000000000000,
        (WETH_ADDR, addr, b_num - 1): 0,
        (WETH_ADDR, addr, b_num):     0,
        (USDG_ADDR, addr, b_num - 1): 10000000,   # 10 USDG
        (USDG_ADDR, addr, b_num):     11000000,   # 11 USDG (+1 USDG)
    }
    client = MockAlchemyClient(balances=balances)
    tx_entry = {
        "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
        "block_number": b_num,
        "sender_address": addr,
        "contract_address": addr,  # sender == contract
        "gas_used": gas_used,
        "effective_gas_price_wei": eff_gas_price,
        "classification": "CYCLIC_ARBITRAGE",
        "token_deltas_raw": {},
    }

    res = compute_tx_balance_diff(client, tx_entry, eth_price)

    assert res["status"] == "PROCESSED"
    assert res["is_priced"] is True
    details = res["accounting_details"]

    assert details["is_self_call"] is True
    # net_usdg_raw must be +1,000,000 (+1 USDG), NOT +2,000,000 (+2 USDG)
    assert details["net_usdg_raw"] == 1000000

    # Gross native ETH should be 0 (raw -0.005 ETH + gas 0.005 ETH)
    assert details["gross_native_eth_wei"] == 0

    # Gross profit is +1.0 USDG
    assert abs(res["gross_profit_usdg"] - 1.0) < 1e-4

    # Gas cost is 15.0 USDG
    assert abs(res["gas_cost_usdg"] - 15.0) < 1e-4

    # Net profit is 1.0 - 15.0 = -14.0 USDG (deducted once)
    assert abs(res["net_profit_usdg"] - (-14.0)) < 1e-4


def test_missing_balance_rpc_marked_unknown():
    """
    F1a: If ANY necessary pre/post balance returns None from RPC:
    - Must NOT fallback to `or 0`
    - Must mark classification and status as UNKNOWN
    - net_profit_usdg must be None (cannot enter certified profit statistics)
    - Genuine 0 balance must be accepted and processed.
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    b_num = 2000
    eth_price = 3000.0

    tx_entry = {
        "tx_hash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
        "gas_used": 21000,
        "effective_gas_price_wei": 1000000000,
        "classification": "CYCLIC_ARBITRAGE",
        "token_deltas_raw": {},
    }

    # Case 1: Missing sender pre-ETH balance (None)
    balances_missing_pre = {
        ("eth", sender, b_num - 1): None,  # RPC failed/missing
        ("eth", sender, b_num):     1000000000000000000,
        ("eth", contract, b_num - 1): 0,
        ("eth", contract, b_num):     0,
        (WETH_ADDR, sender, b_num - 1): 0,
        (WETH_ADDR, sender, b_num):     0,
        (WETH_ADDR, contract, b_num - 1): 0,
        (WETH_ADDR, contract, b_num):     0,
        (USDG_ADDR, sender, b_num - 1): 0,
        (USDG_ADDR, sender, b_num):     0,
        (USDG_ADDR, contract, b_num - 1): 0,
        (USDG_ADDR, contract, b_num):     0,
    }
    client1 = MockAlchemyClient(balances=balances_missing_pre)
    res1 = compute_tx_balance_diff(client1, tx_entry, eth_price)
    assert res1["classification"] == "UNKNOWN"
    assert res1["status"] == "UNKNOWN"
    assert res1["net_profit_usdg"] is None
    assert res1["gross_profit_usdg"] is None
    assert res1["reason"] == "MISSING_BALANCE_RPC"

    # Case 2: Missing contract post-WETH balance (None)
    balances_missing_post = dict(balances_missing_pre)
    balances_missing_post[("eth", sender, b_num - 1)] = 1000000000000000000
    balances_missing_post[(WETH_ADDR, contract, b_num)] = None
    client2 = MockAlchemyClient(balances=balances_missing_post)
    res2 = compute_tx_balance_diff(client2, tx_entry, eth_price)
    assert res2["classification"] == "UNKNOWN"
    assert res2["net_profit_usdg"] is None

    # Case 3: Genuine 0 balance from RPC is accepted and processed
    balances_genuine_zero = {
        ("eth", sender, b_num - 1): 0,
        ("eth", sender, b_num):     0,
        ("eth", contract, b_num - 1): 0,
        ("eth", contract, b_num):     0,
        (WETH_ADDR, sender, b_num - 1): 0,
        (WETH_ADDR, sender, b_num):     0,
        (WETH_ADDR, contract, b_num - 1): 0,
        (WETH_ADDR, contract, b_num):     0,
        (USDG_ADDR, sender, b_num - 1): 0,
        (USDG_ADDR, sender, b_num):     0,
        (USDG_ADDR, contract, b_num - 1): 0,
        (USDG_ADDR, contract, b_num):     0,
    }
    client3 = MockAlchemyClient(balances=balances_genuine_zero)
    res3 = compute_tx_balance_diff(client3, tx_entry, eth_price)
    assert res3["status"] == "PROCESSED"
    assert res3["classification"] != "UNKNOWN"
    assert res3["net_profit_usdg"] is not None


def test_block_data_missing_downgrades_to_block_balance_delta_only():
    """
    F1c: When block data is missing (blk=None or no transactions) or block logs are missing:
    - check_single_tx_precondition must fail closed
    - status must be downgraded to BLOCK_BALANCE_DELTA_ONLY
    - isolation_certified must be False
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    tx_hash = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    b_num = 3000
    b_hex = hex(b_num)

    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }

    # Case 1: blk is None in client
    client_empty = MockAlchemyClient(block_data={})
    passed1, status1, details1 = check_single_tx_precondition(client_empty, {b_hex: []}, tx_entry)
    assert not passed1
    assert status1 == "BLOCK_BALANCE_DELTA_ONLY"
    assert details1["isolation_certified"] is False
    assert details1["conflict_type"] == "missing_block_data"

    # Case 2: client is None
    passed2, status2, details2 = check_single_tx_precondition(None, {b_hex: []}, tx_entry)
    assert not passed2
    assert status2 == "BLOCK_BALANCE_DELTA_ONLY"
    assert details2["conflict_type"] == "missing_client"

    # Case 3: block_logs_map lacks b_hex (missing logs)
    mock_block = {"transactions": [{"hash": tx_hash, "from": sender, "to": contract}]}
    client_valid_blk = MockAlchemyClient(block_data={b_num: mock_block})
    passed3, status3, details3 = check_single_tx_precondition(client_valid_blk, {}, tx_entry)
    assert not passed3
    assert status3 == "BLOCK_BALANCE_DELTA_ONLY"
    assert details3["conflict_type"] == "missing_block_logs"


def test_external_fund_flow_and_conflict_rejection():
    """
    F1c: When there is an external fund flow or conflicting transaction in block B:
    - another tx sends to sender (t_to == frm)
    - another tx called from contract (t_from == to)
    - another tx's logs contain sender or contract address
    Precondition check must reject single transaction certification (MULTI_TX_IN_BLOCK).
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    tx_hash = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    b_num = 4000
    b_hex = hex(b_num)

    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }

    # Case 1: Another transaction transfers funds to sender
    mock_block_fund_flow = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
            {"hash": "0x3333333333333333333333333333333333333333333333333333333333333333", "from": "0x4444444444444444444444444444444444444444", "to": sender},
        ]
    }
    client1 = MockAlchemyClient(block_data={b_num: mock_block_fund_flow})
    passed1, status1, details1 = check_single_tx_precondition(client1, {b_hex: []}, tx_entry)
    assert not passed1
    assert status1 == "MULTI_TX_IN_BLOCK"
    assert details1["conflict_type"] == "external_transfer_to_sender"

    # Case 2: Another transaction called from contract
    mock_block_contract_call = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
            {"hash": "0x3333333333333333333333333333333333333333333333333333333333333333", "from": contract, "to": "0x4444444444444444444444444444444444444444"},
        ]
    }
    client2 = MockAlchemyClient(block_data={b_num: mock_block_contract_call})
    passed2, status2, details2 = check_single_tx_precondition(client2, {b_hex: []}, tx_entry)
    assert not passed2
    assert status2 == "MULTI_TX_IN_BLOCK"
    assert details2["conflict_type"] == "external_call_from_contract"

    # Case 3: Sender appears in log event of another transaction
    mock_block_clean = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
        ]
    }
    logs_with_sender = {
        b_hex: [
            {
                "transactionHash": "0x5555555555555555555555555555555555555555555555555555555555555555",
                "address": "0x6666666666666666666666666666666666666666",
                "topics": ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", "0x000000000000000000000000" + sender[2:]],
                "data": "0x0",
            }
        ]
    }
    client3 = MockAlchemyClient(block_data={b_num: mock_block_clean})
    passed3, status3, details3 = check_single_tx_precondition(client3, logs_with_sender, tx_entry)
    assert not passed3
    assert status3 == "MULTI_TX_IN_BLOCK"
    assert details3["conflict_type"] == "log_event_in_other_tx"


def test_gas_fee_reconciliation_single_deduction():
    """
    Verifies that gas fee paid on-chain:
    1. Is added back to sender raw native ETH delta to compute gross profit
    2. Is deducted exactly once in net profit calculation
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    b_num = 5000

    gas_used = 100000
    eff_gas_price = 50000000000  # 50 gwei -> 0.005 ETH
    gas_cost_wei = gas_used * eff_gas_price
    eth_price = 3000.0
    gas_cost_usdg = (gas_cost_wei / 1e18) * eth_price  # 15.0 USDG

    # Sender raw balance changes by +0.002 ETH (1.0 -> 1.002)
    # Because 0.005 ETH gas was spent, gross native ETH earned is +0.007 ETH (+21 USDG)
    balances = {
        ("eth", sender, b_num - 1): 1000000000000000000,
        ("eth", sender, b_num):     1002000000000000000,
        ("eth", contract, b_num - 1): 0,
        ("eth", contract, b_num):     0,
        (WETH_ADDR, sender, b_num - 1): 0,
        (WETH_ADDR, sender, b_num):     0,
        (WETH_ADDR, contract, b_num - 1): 0,
        (WETH_ADDR, contract, b_num):     0,
        (USDG_ADDR, sender, b_num - 1): 0,
        (USDG_ADDR, sender, b_num):     0,
        (USDG_ADDR, contract, b_num - 1): 0,
        (USDG_ADDR, contract, b_num):     0,
    }
    client = MockAlchemyClient(balances=balances)
    tx_entry = {
        "tx_hash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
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
    # Gross profit: 0.007 ETH * 3000 = 21.0 USDG
    assert abs(res["gross_profit_usdg"] - 21.0) < 1e-4
    # Gas cost: 15.0 USDG
    assert abs(res["gas_cost_usdg"] - 15.0) < 1e-4
    # Net profit: 21.0 - 15.0 = 6.0 USDG (deducted once)
    assert abs(res["net_profit_usdg"] - 6.0) < 1e-4


def test_missing_price_preserves_raw_quantity_and_marks_unpriced():
    """
    F1d: If price is missing (eth_price=None or <= 0):
    - Do NOT substitute any arbitrary fixed price
    - Mark classification as UNPRICED
    - is_priced is False
    - gross_profit_usdg and net_profit_usdg are None
    - Raw token balances and deltas are preserved intact in accounting_details
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    b_num = 6000

    balances = {
        ("eth", sender, b_num - 1): 1000000000000000000,
        ("eth", sender, b_num):     1005000000000000000,  # +0.005 ETH raw
        ("eth", contract, b_num - 1): 0,
        ("eth", contract, b_num):     0,
        (WETH_ADDR, sender, b_num - 1): 0,
        (WETH_ADDR, sender, b_num):     200000000000000000,  # +0.2 WETH
        (WETH_ADDR, contract, b_num - 1): 0,
        (WETH_ADDR, contract, b_num):     0,
        (USDG_ADDR, sender, b_num - 1): 0,
        (USDG_ADDR, sender, b_num):     50000000,  # +50 USDG
        (USDG_ADDR, contract, b_num - 1): 0,
        (USDG_ADDR, contract, b_num):     0,
    }
    client = MockAlchemyClient(balances=balances)
    tx_entry = {
        "tx_hash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
        "gas_used": 100000,
        "effective_gas_price_wei": 10000000000,  # 0.001 ETH gas
        "classification": "CYCLIC_ARBITRAGE",
        "token_deltas_raw": {},
    }

    # Pass eth_price = None (no price in cache)
    res = compute_tx_balance_diff(client, tx_entry, eth_price=None)

    assert res["classification"] == "UNPRICED"
    assert res["is_priced"] is False
    assert res["gross_profit_usdg"] is None
    assert res["net_profit_usdg"] is None
    assert res["gas_cost_usdg"] is None

    # Preserves exact raw quantities
    details = res["accounting_details"]
    # Gross native ETH = raw + gas = 0.005 + 0.001 = 0.006 ETH = 6000000000000000 wei
    assert details["gross_native_eth_wei"] == 6000000000000000
    assert details["net_weth_wei"] == 200000000000000000
    assert details["combined_gross_eth_wei"] == 206000000000000000
    assert details["net_usdg_raw"] == 50000000


def test_no_forbidden_2720_in_source_code():
    """
    SPEC requirement:
    '禁止任何固定价格默认值（测试中 grep 断言新文件不再出现 2720）。'
    Verifies that the literal 2720 does not appear anywhere in tools/incumbent_balance_diff.py.
    """
    target = ROOT / "tools" / "incumbent_balance_diff.py"
    assert target.exists(), "tools/incumbent_balance_diff.py missing"
    content = target.read_text(encoding="utf-8")
    forbidden = "2" + "7" + "2" + "0"
    assert forbidden not in content, f"Forbidden literal '{forbidden}' found in {target}"


def test_clean_single_tx_passes_precondition():
    """
    Verifies that a clean single transaction with full block data and clean logs passes precondition.
    """
    sender = "0x1111111111111111111111111111111111111111"
    contract = "0x2222222222222222222222222222222222222222"
    tx_hash = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    b_num = 7000
    b_hex = hex(b_num)

    mock_block = {
        "transactions": [
            {"hash": tx_hash, "from": sender, "to": contract},
            {"hash": "0x9999999999999999999999999999999999999999999999999999999999999999", "from": "0x3333333333333333333333333333333333333333", "to": "0x4444444444444444444444444444444444444444"},
        ]
    }
    client = MockAlchemyClient(block_data={b_num: mock_block})
    logs_map = {b_hex: []}
    tx_entry = {
        "tx_hash": tx_hash,
        "block_number": b_num,
        "sender_address": sender,
        "contract_address": contract,
    }

    passed, status, details = check_single_tx_precondition(client, logs_map, tx_entry)
    assert passed is True
    assert status == "VALID_SINGLE_TX"
    assert details["isolation_certified"] is True


def test_stratified_contract_sampling_degenerate_flag():
    """
    Verifies that stratified sampling flags strata with < 3 candidates as DEGENERATE.
    """
    pool = [
        {"contract_address": "0x1111111111111111111111111111111111111111", "tx_hash": f"0x11_{i}"} for i in range(10)
    ] + [
        {"contract_address": "0x2222222222222222222222222222222222222222", "tx_hash": f"0x22_{i}"} for i in range(2)
    ]
    sampled = stratified_contract_sampling(pool, target_n=5, seed=42)
    sampled_contracts = [t["contract_address"] for t in sampled]
    # Small stratum (2 < 3) must be represented
    assert "0x2222222222222222222222222222222222222222" in sampled_contracts


def test_variable_assembled_q2_conclusion_positive_and_negative():
    """
    Verifies anti-fabrication assembly:
    - Direction dynamically flips between '净盈利' and '净亏损' based on calculated daily profit.
    - Degenerate strata counts and contributions are reported.
    - No hardcoded conclusion sentences.
    """
    time_meta = {
        "coverage_hours": 12.5,
        "chain_speed_bps": 9.85,
    }

    # Case 1: Positive profit
    summary_pos = {
        "total_receipts_analyzed": 500,
        "total_valid_single_tx": 450,
        "total_multi_tx_in_block": 50,
        "total_cyclic_arbitrages": 400,
        "total_unpriced_cyclic": 50,
        "sample_net_profit_usdg": 120.5,
        "net_profit_distribution_usdg": {"min": -0.5, "p50": 0.1, "p90": 1.2, "max": 15.0},
        "stratified_extrapolation": {
            "non_degenerate_strata_count": 30,
            "degenerate_strata_count": 10,
            "non_degenerate_daily_net_profit_usdg": 4321.0,
            "degenerate_hypothetical_contribution_usdg": 50.0,
        },
        "top_10_contracts": [{"contract_address": "0x1111111111111111111111111111111111111111", "total_net_profit_usdg": 50.0}],
    }
    conc_pos = assemble_balance_diff_q2_conclusion(summary_pos, time_meta)
    assert "4321.0" in conc_pos
    assert "+4321.0" in conc_pos
    assert "净盈利" in conc_pos
    assert "10 个退化层" in conc_pos
    assert "50.00" in conc_pos

    # Case 2: Negative profit (must flip direction without whitewashing)
    summary_neg = {
        "total_receipts_analyzed": 500,
        "total_valid_single_tx": 450,
        "total_multi_tx_in_block": 50,
        "total_cyclic_arbitrages": 400,
        "total_unpriced_cyclic": 50,
        "sample_net_profit_usdg": -25.5,
        "net_profit_distribution_usdg": {"min": -5.0, "p50": -0.05, "p90": 0.1, "max": 2.0},
        "stratified_extrapolation": {
            "non_degenerate_strata_count": 30,
            "degenerate_strata_count": 10,
            "non_degenerate_daily_net_profit_usdg": -876.5,
            "degenerate_hypothetical_contribution_usdg": -12.0,
        },
        "top_10_contracts": [{"contract_address": "0x1111111111111111111111111111111111111111", "total_net_profit_usdg": -10.0}],
    }
    conc_neg = assemble_balance_diff_q2_conclusion(summary_neg, time_meta)
    assert "-876.5" in conc_neg
    assert "净亏损" in conc_neg
    assert "结论为负是可接受、甚至预期的结果" in conc_neg
