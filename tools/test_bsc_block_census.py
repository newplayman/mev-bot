#!/usr/bin/env python3
"""
Unit tests for BSC Block-Level Arbitrage Census (tools/bsc_block_census.py).
Fully offline mock tests covering:
1. Two-pool cycle profit classified as ARB
2. Token net outflow classified as NOT_ARB
3. Single swap transaction NOT classified as ARB
4. status == 0 NOT classified as ARB but counted in failed stats
5. Trigger gap and BACKRUN_ADJACENT calculation
6. bribe_ratio is null for UNPRICED_ARB
7. Offline replay produces identical results to online dump
8. Request quota triggers truncated = True
9. System transaction identification (gasPrice == 0 and system address range)
10. Condition 1b: tx.value > 0 classified as EXCLUDED_VALUE_BEARING
11. Condition 1c: Non-closed loop classified as EXCLUDED_NOT_CLOSED_LOOP
12. Condition 1d: User outflow (< 0) classified as EXCLUDED_USER_OUTFLOW
13. Fallback from tx.to negative delta to tx.from as valid arb entity
14. Closed-loop requirement: token must have both inflow, outflow, and net positive gain
15. PRICED_ARB vs UNPRICED_ARB split & DEGENERATE quantile flagging
16. Cross-block lookback trigger resolution & LOOKBACK_TRUNCATED
17. Stablecoin symbol/decimals RPC query & 6-decimal vs 18-decimal conversion
"""

import gzip
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from tools.bsc_block_census import (
    ADDR_USDC,
    ADDR_USDT,
    ADDR_WBNB,
    TOPIC_DEPOSIT,
    TOPIC_TRANSFER,
    TOPIC_WITHDRAWAL,
    ArbTransactionRecord,
    BlockCensusAnalysis,
    BscRpcClient,
    BscRpcError,
    analyze_block,
    calculate_quantiles,
    fetch_token_meta_online,
    generate_aggregated_report,
    inspect_transaction_arbitrage,
    is_system_transaction,
    resolve_triggers_for_window,
    run_census,
    write_raw_blocks_gz,
)
from tools.bsc_event_topics import get_event_topic


def _pad_addr(addr: str) -> str:
    raw = addr.lower().replace("0x", "")
    return "0x" + raw.rjust(64, "0")


def _encode_uint256(val: int) -> str:
    return hex(val)[2:].rjust(64, "0")


def _make_transfer_log(
    token: str, from_addr: str, to_addr: str, amount: int
) -> Dict[str, Any]:
    return {
        "address": token.lower(),
        "topics": [
            TOPIC_TRANSFER,
            _pad_addr(from_addr),
            _pad_addr(to_addr),
        ],
        "data": "0x" + _encode_uint256(amount),
        "logIndex": "0x1",
        "transactionIndex": "0x0",
    }


def _make_v2_swap_log(pool: str, sender: str, to: str) -> Dict[str, Any]:
    t0 = get_event_topic("PancakeV2_Swap")
    return {
        "address": pool.lower(),
        "topics": [
            t0,
            _pad_addr(sender),
            _pad_addr(to),
        ],
        "data": "0x" + ("0" * 64 * 4),
        "logIndex": "0x0",
        "transactionIndex": "0x0",
    }


DEFAULT_TEST_TOKEN_META = {
    ADDR_USDT: {"symbol": "USDT", "decimals": 18, "valid_usd": True, "error": None},
    ADDR_USDC: {"symbol": "USDC", "decimals": 18, "valid_usd": True, "error": None},
}


# ==========================================
# Original 9 Core Tests (Adapted)
# ==========================================


def test_two_pool_cycle_classified_as_arb():
    """1. Two-pool cycle profit with both transfer-out and transfer-in classified as ARB."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    eoa_from = "0x000000000000000000000000000000000000e001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xaaaa1111",
        "from": eoa_from,
        "to": bot_contract,
        "gasPrice": "0x12a05f200",  # 5 Gwei
        "transactionIndex": "0x1",
        "value": "0x0",
    }
    receipt = {
        "transactionHash": "0xaaaa1111",
        "transactionIndex": "0x1",
        "status": "0x1",
        "gasUsed": "0x30d40",  # 200,000
        "effectiveGasPrice": "0x12a05f200",
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_v2_swap_log(pool_b, bot_contract, bot_contract),
            # Closed-loop: bot sends 1.0 WBNB to pool_a, receives 1.5 WBNB from pool_b -> net +0.5 WBNB
            _make_transfer_log(ADDR_WBNB, bot_contract, pool_a, int(1.0 * 1e18)),
            _make_transfer_log(ADDR_WBNB, pool_b, bot_contract, int(1.5 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=receipt,
        block_tx_count=10,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )

    assert reason is None
    assert res is not None
    assert res.tx_hash == "0xaaaa1111"
    assert res.arb_entity == bot_contract
    assert res.arb_subclass == "PRICED_ARB"
    assert res.gross_profit_usd == 300.0  # 0.5 WBNB * 600
    assert res.gas_cost_usd is not None and res.gas_cost_usd > 0
    assert res.net_profit_usd is not None and res.net_profit_usd > 0
    assert res.bribe_ratio is not None and res.bribe_ratio > 0
    assert len(res.pools) == 2


def test_token_net_outflow_classified_as_not_arb():
    """2. Transaction where candidate suffers net outflow is classified as NOT_ARB."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xbbbb2222",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "transactionIndex": "0x1",
        "value": "0x0",
    }
    receipt = {
        "transactionHash": "0xbbbb2222",
        "transactionIndex": "0x1",
        "status": "0x1",
        "gasUsed": "0x30d40",
        "effectiveGasPrice": "0x12a05f200",
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_v2_swap_log(pool_b, bot_contract, bot_contract),
            # Net inflow 1.0 USDT, but net outflow 0.01 WBNB
            _make_transfer_log(ADDR_USDT, pool_b, bot_contract, int(1.0 * 1e18)),
            _make_transfer_log(ADDR_WBNB, bot_contract, pool_a, int(0.01 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=receipt,
        block_tx_count=10,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason in ("EXCLUDED_NOT_CLOSED_LOOP", "EXCLUDED_USER_OUTFLOW")


def test_single_swap_not_arb():
    """3. Single swap does not qualify as atomic arbitrage."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"

    tx = {
        "hash": "0xcccc3333",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "transactionIndex": "0x1",
        "value": "0x0",
    }
    receipt = {
        "transactionHash": "0xcccc3333",
        "transactionIndex": "0x1",
        "status": "0x1",
        "gasUsed": "0x30d40",
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_transfer_log(ADDR_WBNB, pool_a, bot_contract, int(1.0 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=receipt,
        block_tx_count=10,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason is None


def test_reverted_tx_not_arb_but_counted_in_failed():
    """4. status == 0 is NOT ARB but counted in failed stats if matching ARB entity."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    tx = {
        "hash": "0xdddd4444",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "value": "0x0",
    }
    receipt = {
        "transactionHash": "0xdddd4444",
        "transactionIndex": "0x0",
        "status": "0x0",  # Reverted
        "gasUsed": "0xc350",  # 50,000
        "effectiveGasPrice": "0x12a05f200",
        "logs": [],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=receipt,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason is None

    block = {
        "number": "0x10",
        "timestamp": "0x65000000",
        "miner": "0x0000000000000000000000000000000000000001",
        "transactions": [tx],
    }
    b_ana = analyze_block(
        block=block,
        receipts=[receipt],
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
        known_arb_entities={bot_contract},
    )
    assert len(b_ana.arbs) == 0
    assert b_ana.failed_tx_count_by_arb_entities == 1
    assert b_ana.failed_tx_burned_gas_usd > 0


def test_trigger_gap_and_backrun_adjacent():
    """5. Verify trigger gap and BACKRUN_ADJACENT in same block."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx0 = {
        "hash": "0xtx00",
        "from": "0x000000000000000000000000000000000000u001",
        "to": "0x000000000000000000000000000000000000router",
        "gasPrice": "0x12a05f200",
        "transactionIndex": 0,
        "value": "0x0",
    }
    rc0 = {
        "transactionHash": "0xtx00",
        "transactionIndex": 0,
        "status": 1,
        "gasUsed": 50000,
        "logs": [_make_v2_swap_log(pool_a, "0xuser", "0xuser")],
    }

    tx1 = {
        "hash": "0xtx01",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "transactionIndex": 1,
        "value": "0x0",
    }
    rc1 = {
        "transactionHash": "0xtx01",
        "transactionIndex": 1,
        "status": 1,
        "gasUsed": 100000,
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_v2_swap_log(pool_b, bot_contract, bot_contract),
            _make_transfer_log(ADDR_WBNB, bot_contract, pool_a, int(1.0 * 1e18)),
            _make_transfer_log(ADDR_WBNB, pool_b, bot_contract, int(1.1 * 1e18)),
        ],
    }

    block = {
        "number": "0x20",
        "timestamp": "0x65000000",
        "miner": "0x0000000000000000000000000000000000000001",
        "transactions": [tx0, tx1],
    }

    b_ana = analyze_block(
        block=block,
        receipts=[rc0, rc1],
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
        known_arb_entities=None,
    )
    resolve_triggers_for_window(
        window_blocks_data=[{"block": block, "receipts": [rc0, rc1]}],
        window_analyses=[b_ana],
        lookback_blocks=40,
    )

    assert len(b_ana.arbs) == 1
    arb = b_ana.arbs[0]
    assert arb.trigger_gap == 1
    assert arb.trigger_type == "BACKRUN_ADJACENT"
    assert arb.trigger_tx_hash == "0xtx00"
    assert arb.prev_trigger_block_gap == 0
    assert arb.prev_trigger_time_gap_ms == 0


def test_bribe_ratio_null_for_unpriced_arb():
    """6. bribe_ratio and net_profit are null for UNPRICED_ARB."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"
    unknown_token = "0x9999999999999999999999999999999999999999"

    tx = {
        "hash": "0xeeee5555",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "transactionIndex": 0,
        "value": "0x0",
    }
    receipt = {
        "transactionHash": "0xeeee5555",
        "transactionIndex": 0,
        "status": 1,
        "gasUsed": 100000,
        "effectiveGasPrice": 5000000000,
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_v2_swap_log(pool_b, bot_contract, bot_contract),
            _make_transfer_log(unknown_token, bot_contract, pool_a, int(50 * 1e18)),
            _make_transfer_log(unknown_token, pool_b, bot_contract, int(100 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=receipt,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert reason is None
    assert res is not None
    assert res.arb_subclass == "UNPRICED_ARB"
    assert res.unpriced_tokens_count == 1
    assert res.net_profit_usd is None
    assert res.bribe_ratio is None


def test_system_transaction_identification():
    """9. System transactions identification (gasPrice == 0 and system addresses)."""
    tx_sys_addr = {
        "from": "0x0000000000000000000000000000000000000000",
        "to": "0x0000000000000000000000000000000000001000",
        "gasPrice": "0x12a05f200",
    }
    assert is_system_transaction(tx_sys_addr) is True

    tx_sys_zero_gas = {
        "from": "0x1111111111111111111111111111111111111111",
        "to": "0x2222222222222222222222222222222222222222",
        "gasPrice": "0x0",
    }
    assert is_system_transaction(tx_sys_zero_gas) is True

    tx_normal = {
        "from": "0x1111111111111111111111111111111111111111",
        "to": "0x2222222222222222222222222222222222222222",
        "gasPrice": "0x12a05f200",
    }
    assert is_system_transaction(tx_normal) is False


def test_request_quota_triggers_truncated():
    """8. Reaching request limit triggers truncated = True."""
    client = BscRpcClient(
        rpc_url="http://localhost:8545",
        max_requests=2,
        max_rps=100.0,
    )

    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"result": "0x100"}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        # 1st call
        client.call("eth_blockNumber", [])
        # 2nd call
        client.call("eth_blockNumber", [])

        # 3rd call should trigger quota limit
        with pytest.raises(BscRpcError) as exc_info:
            client.call("eth_blockNumber", [])
        assert "Global request limit reached" in str(exc_info.value)
        assert client.truncated is True


def test_offline_replay_matches_dump(tmp_path: Path):
    """7. Offline replay produces identical arbs count as online dump."""
    bot_contract = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0x1234abcd",
        "from": "0x000000000000000000000000000000000000e001",
        "to": bot_contract,
        "gasPrice": "0x12a05f200",
        "transactionIndex": 0,
        "value": "0x0",
    }
    rc = {
        "transactionHash": "0x1234abcd",
        "transactionIndex": 0,
        "status": 1,
        "gasUsed": 150000,
        "effectiveGasPrice": 5000000000,
        "logs": [
            _make_v2_swap_log(pool_a, bot_contract, bot_contract),
            _make_v2_swap_log(pool_b, bot_contract, bot_contract),
            _make_transfer_log(ADDR_WBNB, bot_contract, pool_a, int(1.0 * 1e18)),
            _make_transfer_log(ADDR_WBNB, pool_b, bot_contract, int(1.2 * 1e18)),
        ],
    }
    block = {
        "number": "0x64",  # 100
        "timestamp": "0x65000000",
        "miner": "0x0000000000000000000000000000000000000001",
        "transactions": [tx],
    }

    raw_items = [{"block": block, "receipts": [rc]}]
    raw_file = tmp_path / "raw" / "blocks_100_100.jsonl.gz"
    write_raw_blocks_gz(raw_file, raw_items)

    out_dir = tmp_path / "output"
    report_json, report_md, arbs = run_census(
        rpc_url="OFFLINE",
        windows_arg="",
        out_dir=out_dir,
        offline_from=tmp_path,
    )

    assert len(arbs) == 1
    assert arbs[0].tx_hash == "0x1234abcd"
    assert report_json["overall_summary"]["arbitrage_count"] == 1
    assert (out_dir / "census_report.json").exists()
    assert (out_dir / "census_report.md").exists()
    assert (out_dir / "arbs.jsonl").exists()


# ==========================================
# New Requirement 6 Tests
# ==========================================


def test_exclusion_1b_value_bearing():
    """Requirement 1b: tx.value > 0 is excluded as EXCLUDED_VALUE_BEARING."""
    bot = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xval01",
        "from": "0xuser",
        "to": bot,
        "value": "0xde0b6b3a7640000",  # 1 BNB
        "gasPrice": "0x12a05f200",
    }
    rc = {
        "transactionHash": "0xval01",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason == "EXCLUDED_VALUE_BEARING"


def test_exclusion_1c_not_closed_loop():
    """Requirement 1c: Candidate receives tokens but never transfers same token out -> EXCLUDED_NOT_CLOSED_LOOP."""
    router = "0x000000000000000000000000000000000000r001"
    user = "0x000000000000000000000000000000000000u001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xncl01",
        "from": user,
        "to": router,
        "value": "0x0",
    }
    # Router only receives 10 USDT fee, user has no outflow, router never sent USDT out
    rc = {
        "transactionHash": "0xncl01",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, router, router),
            _make_v2_swap_log(pool_b, router, router),
            _make_transfer_log(ADDR_USDT, pool_b, router, int(10 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason == "EXCLUDED_NOT_CLOSED_LOOP"


def test_exclusion_1d_user_outflow():
    """Requirement 1d: Candidate (router) is profitable, but tx.from suffered token outflow -> EXCLUDED_USER_OUTFLOW."""
    router = "0x000000000000000000000000000000000000r001"
    user = "0x000000000000000000000000000000000000u001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xuo01",
        "from": user,
        "to": router,
        "value": "0x0",
    }
    rc = {
        "transactionHash": "0xuo01",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, router, router),
            _make_v2_swap_log(pool_b, router, router),
            # Router has closed-loop on USDT (out 100, in 105 -> +5)
            _make_transfer_log(ADDR_USDT, router, pool_a, int(100 * 1e18)),
            _make_transfer_log(ADDR_USDT, pool_b, router, int(105 * 1e18)),
            # But user suffered token outflow on WBNB (user paid for trade)
            _make_transfer_log(ADDR_WBNB, user, pool_a, int(1 * 1e18)),
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res is None
    assert reason == "EXCLUDED_USER_OUTFLOW"


def test_fallback_to_tx_from_when_tx_to_has_negative_delta():
    """Requirement 1 note: When tx.to has negative delta, fallback to check tx.from as valid entity."""
    intermediate_pool = "0x000000000000000000000000000000000000pool"
    bot_eoa = "0x000000000000000000000000000000000000e001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {
        "hash": "0xfb01",
        "from": bot_eoa,
        "to": intermediate_pool,  # Called pool directly
        "value": "0x0",
    }
    # intermediate_pool has net negative delta (-10 USDT), but bot_eoa has closed loop (+2 USDT)
    rc = {
        "transactionHash": "0xfb01",
        "status": 1,
        "gasUsed": 50000,
        "effectiveGasPrice": 5000000000,
        "logs": [
            _make_v2_swap_log(intermediate_pool, bot_eoa, bot_eoa),
            _make_v2_swap_log(pool_b, bot_eoa, bot_eoa),
            # intermediate_pool loses 10 USDT
            _make_transfer_log(ADDR_USDT, intermediate_pool, bot_eoa, int(10 * 1e18)),
            # bot_eoa sends 8 USDT to pool_b
            _make_transfer_log(ADDR_USDT, bot_eoa, pool_b, int(8 * 1e18)),
            # pool_b sends 10 USDT to bot_eoa -> bot_eoa in: 10, out: 8, net: +2 USDT (closed loop)
            # intermediate_pool out: 10, in: 0, net: -10 (negative delta!)
        ],
    }

    res, reason = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert reason is None
    assert res is not None
    assert res.arb_entity == bot_eoa
    assert res.gross_profit_usd == 2.0


def test_closed_loop_requires_inflow_and_outflow_and_gain():
    """Requirement 1c: Closed-loop requires same token to have both inflow, outflow, and net positive gain."""
    bot = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"

    tx = {"hash": "0xcl01", "from": bot, "to": bot, "value": "0x0"}

    # Case A: Bot sends Token A out, receives Token B in -> No closed-loop token!
    token_a = "0xaaaa000000000000000000000000000000000001"
    token_b = "0xbbbb000000000000000000000000000000000002"
    rc_no_loop = {
        "transactionHash": "0xcl01",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            _make_transfer_log(token_a, bot, pool_a, int(10 * 1e18)),
            _make_transfer_log(token_b, pool_b, bot, int(20 * 1e18)),
        ],
    }
    res_a, reason_a = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc_no_loop,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert res_a is None
    assert reason_a == "EXCLUDED_NOT_CLOSED_LOOP"

    # Case B: Bot sends Token A out, receives Token A back with net gain -> Closed loop!
    rc_loop = {
        "transactionHash": "0xcl01",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            _make_transfer_log(ADDR_USDT, bot, pool_a, int(10 * 1e18)),
            _make_transfer_log(ADDR_USDT, pool_b, bot, int(15 * 1e18)),
        ],
    }
    res_b, reason_b = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc_loop,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert reason_b is None
    assert res_b is not None
    assert res_b.gross_profit_usd == 5.0


def test_priced_vs_unpriced_arb_split_and_degenerate():
    """Requirement 2: PRICED_ARB vs UNPRICED_ARB split and DEGENERATE marking when priced count < 30."""
    bot = "0x000000000000000000000000000000000000a001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"
    unpriced_token = "0x7777000000000000000000000000000000000001"

    # 1 PRICED_ARB
    tx_p = {"hash": "0xp01", "from": bot, "to": bot, "value": "0x0"}
    rc_p = {
        "transactionHash": "0xp01",
        "status": 1,
        "gasUsed": 50000,
        "effectiveGasPrice": 5000000000,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            _make_transfer_log(ADDR_USDT, bot, pool_a, int(10 * 1e18)),
            _make_transfer_log(ADDR_USDT, pool_b, bot, int(20 * 1e18)),
        ],
    }
    arb_p, _ = inspect_transaction_arbitrage(
        tx=tx_p,
        receipt=rc_p,
        block_tx_count=2,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert arb_p is not None
    assert arb_p.arb_subclass == "PRICED_ARB"

    # 1 UNPRICED_ARB
    tx_u = {"hash": "0xu01", "from": bot, "to": bot, "value": "0x0"}
    rc_u = {
        "transactionHash": "0xu01",
        "status": 1,
        "gasUsed": 50000,
        "effectiveGasPrice": 5000000000,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            _make_transfer_log(unpriced_token, bot, pool_a, int(10 * 1e18)),
            _make_transfer_log(unpriced_token, pool_b, bot, int(20 * 1e18)),
        ],
    }
    arb_u, _ = inspect_transaction_arbitrage(
        tx=tx_u,
        receipt=rc_u,
        block_tx_count=2,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    assert arb_u is not None
    assert arb_u.arb_subclass == "UNPRICED_ARB"
    assert arb_u.unpriced_tokens == [unpriced_token]

    # Generate report with only 1 priced ARB (< 30)
    block_ana = BlockCensusAnalysis(
        block_number=1,
        block_timestamp=1000,
        miner="0xminer",
        tx_count=2,
        non_system_gas_price_median=5e9,
        last_three_txs=[],
        last_non_system_tx={"from": "0xbuilder", "to": "0xrec", "value_bnb": 0.0, "gas_price": 5e9, "tx_index": 1},
        arbs=[arb_p, arb_u],
        failed_tx_count_by_arb_entities=0,
        failed_tx_burned_gas_usd=0.0,
    )

    report_json, report_md = generate_aggregated_report(
        window_results=[{
            "spec": "test:1",
            "start_block": 1,
            "end_block": 1,
            "blocks": [block_ana],
            "arbs": [arb_p, arb_u],
            "bnb_usd_price": 600.0,
            "bnb_price_source": "test",
        }],
        metadata={"generated_at_utc": "2026-10-03T00:00:00Z", "rpc_url": "test", "total_requests": 0, "failed_requests": 0, "truncated": False},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )

    summary = report_json["overall_summary"]
    assert summary["arbitrage_count"] == 2
    assert summary["priced_arb_count"] == 1
    assert summary["unpriced_arb_count"] == 1
    assert summary["is_priced_degenerate"] is True
    assert summary["gross_profit_usd_distribution"]["status"] == "DEGENERATE"
    assert "DEGENERATE (n=1)" in report_md
    assert unpriced_token in summary["unpriced_profit_tokens_top20"][0]["address"]


def test_cross_block_lookback_and_truncated():
    """Requirement 4: Cross-block trigger lookback, block gap, time gap, and LOOKBACK_TRUNCATED."""
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"
    bot = "0x000000000000000000000000000000000000a001"

    # Block 10 (b_idx 0): non-ARB tx touching pool_a at timestamp 1000
    tx_trig = {"hash": "0xtrigger", "from": "0xuser", "to": "0xrouter", "value": "0x0"}
    rc_trig = {"transactionHash": "0xtrigger", "transactionIndex": 0, "status": 1, "logs": [_make_v2_swap_log(pool_a, "0xuser", "0xuser")]}
    blk10 = {"number": 10, "timestamp": 1000, "transactions": [tx_trig]}

    # Block 11 (b_idx 1): unrelated tx at timestamp 1003
    tx_mid = {"hash": "0xmid", "from": "0xuser2", "to": "0xrouter2", "value": "0x0"}
    rc_mid = {"transactionHash": "0xmid", "transactionIndex": 0, "status": 1, "logs": []}
    blk11 = {"number": 11, "timestamp": 1003, "transactions": [tx_mid]}

    # Block 12 (b_idx 2): ARB touching pool_a and pool_b at timestamp 1006
    tx_arb = {"hash": "0xarb", "from": bot, "to": bot, "value": "0x0"}
    rc_arb = {
        "transactionHash": "0xarb",
        "transactionIndex": 0,
        "status": 1,
        "gasUsed": 50000,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            _make_transfer_log(ADDR_USDT, bot, pool_a, int(10 * 1e18)),
            _make_transfer_log(ADDR_USDT, pool_b, bot, int(15 * 1e18)),
        ],
    }
    blk12 = {"number": 12, "timestamp": 1006, "transactions": [tx_arb]}

    b10_ana = BlockCensusAnalysis(10, 1000, "0xm", 1, 5e9, [], None, [], 0, 0.0)
    b11_ana = BlockCensusAnalysis(11, 1003, "0xm", 1, 5e9, [], None, [], 0, 0.0)
    arb_rec, _ = inspect_transaction_arbitrage(
        tx=tx_arb,
        receipt=rc_arb,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    b12_ana = BlockCensusAnalysis(12, 1006, "0xm", 1, 5e9, [], None, [arb_rec], 0, 0.0)

    window_blocks = [
        {"block": blk10, "receipts": [rc_trig]},
        {"block": blk11, "receipts": [rc_mid]},
        {"block": blk12, "receipts": [rc_arb]},
    ]
    window_anas = [b10_ana, b11_ana, b12_ana]

    # Run window resolution with lookback=40
    resolve_triggers_for_window(window_blocks, window_anas, lookback_blocks=40)

    # In Block 12, arb should have trigger_type CROSS_BLOCK, gap = 2 blocks, time gap = 6000 ms
    assert arb_rec.trigger_type == "CROSS_BLOCK"
    assert arb_rec.prev_trigger_block_gap == 2
    assert arb_rec.prev_trigger_time_gap_ms == 6000
    assert arb_rec.trigger_tx_hash == "0xtrigger"

    # Test LOOKBACK_TRUNCATED: An ARB in the very first block (b_idx=0) without same-block trigger
    b10_arb_rec, _ = inspect_transaction_arbitrage(
        tx=tx_arb,
        receipt=rc_arb,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=DEFAULT_TEST_TOKEN_META,
    )
    b10_ana_with_arb = BlockCensusAnalysis(10, 1000, "0xm", 1, 5e9, [], None, [b10_arb_rec], 0, 0.0)
    resolve_triggers_for_window(
        window_blocks_data=[{"block": blk10, "receipts": [rc_arb]}],
        window_analyses=[b10_ana_with_arb],
        lookback_blocks=40,
    )
    assert b10_arb_rec.trigger_type == "LOOKBACK_TRUNCATED"


def test_stablecoin_decimals_and_symbol_rpc():
    """Requirement 3: Test online RPC symbol() & decimals() query, decimal conversion, and invalid symbol rejection."""
    client = BscRpcClient(rpc_url="http://mock:8545", max_requests=10, max_rps=100.0)

    token_usdt = "0x55d398326f99059ff775485246999027b3197955"
    token_usdc6 = "0x0000000000000000000000000000000000000006"
    token_pepe = "0x0000000000000000000000000000000000000007"

    def mock_call(method, params):
        to_addr = params[0].get("to")
        data = params[0].get("data")
        # symbol()
        if data == "0x95d89b41":
            if to_addr == token_usdt:
                # Dynamic ABI string for "USDT"
                return "0x0000000000000000000000000000000000000000000000000000000000000020" + \
                       "0000000000000000000000000000000000000000000000000000000000000004" + \
                       "5553445400000000000000000000000000000000000000000000000000000000"
            elif to_addr == token_usdc6:
                # bytes32 for "USDC"
                return "0x5553444300000000000000000000000000000000000000000000000000000000"
            elif to_addr == token_pepe:
                # bytes32 for "PEPE"
                return "0x5045504500000000000000000000000000000000000000000000000000000000"
        # decimals()
        elif data == "0x313ce567":
            if to_addr == token_usdt:
                return "0x0000000000000000000000000000000000000000000000000000000000000012"  # 18
            elif to_addr == token_usdc6:
                return "0x0000000000000000000000000000000000000000000000000000000000000006"  # 6
            elif to_addr == token_pepe:
                return "0x0000000000000000000000000000000000000000000000000000000000000012"  # 18
        raise ValueError("Unknown call")

    with patch.object(client, "call", side_effect=mock_call):
        meta = fetch_token_meta_online(client, [token_usdt, token_usdc6, token_pepe])

    assert meta[token_usdt]["symbol"] == "USDT"
    assert meta[token_usdt]["decimals"] == 18
    assert meta[token_usdt]["valid_usd"] is True

    assert meta[token_usdc6]["symbol"] == "USDC"
    assert meta[token_usdc6]["decimals"] == 6
    assert meta[token_usdc6]["valid_usd"] is True

    assert meta[token_pepe]["symbol"] == "PEPE"
    assert meta[token_pepe]["valid_usd"] is False
    assert "does not contain 'USD'" in meta[token_pepe]["error"]

    # Verify that a 6-decimal token uses 10**6 for gross_profit calculation
    bot = "0x000000000000000000000000000000000000b001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"
    tx = {"hash": "0x6dec", "from": bot, "to": bot, "value": "0x0"}
    rc = {
        "transactionHash": "0x6dec",
        "status": 1,
        "logs": [
            _make_v2_swap_log(pool_a, bot, bot),
            _make_v2_swap_log(pool_b, bot, bot),
            # Inflow 10,000,000 (10 USDC with 6 decimals), outflow 5,000,000 -> net +5 USDC
            _make_transfer_log(token_usdc6, bot, pool_a, int(5 * 1e6)),
            _make_transfer_log(token_usdc6, pool_b, bot, int(10 * 1e6)),
        ],
    }
    arb_6, reason_6 = inspect_transaction_arbitrage(
        tx=tx,
        receipt=rc,
        block_tx_count=1,
        block_gas_price_median=5e9,
        bnb_usd_price=600.0,
        priced_tokens={},
        token_meta=meta,
    )
    assert reason_6 is None
    assert arb_6 is not None
    assert arb_6.gross_profit_usd == 5.0
