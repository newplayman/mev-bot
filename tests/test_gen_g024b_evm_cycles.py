"""Tests for G024B multi-chain cyclic arbitrage survey and re-audit.

Verifies:
1. Official runtime keccak topic generation matches ERC20 and Uniswap V2/V3 event signatures
2. Strict rejection of single-sided transfers / airdrops from closed-loop candidates (Parent Review Bug 1)
3. Strict rejection of malformed/non-hex Transfer logs as UNKNOWN without swallowing exceptions (Parent Review Bug 2)
4. ERC721 4-topic Transfer logs rejected as non-ERC20 UNKNOWN
5. Two-way asset flow requirement (both inflow > 0 and outflow > 0)
6. Internal transfer netting between from and to in union deltas
7. L1 fee handling: no deceptive fallback of execution fee as total fee when L1 fee is missing
8. LedgerClient state recovery from existing ledger files, cumulative attempt_id continuation, and fail-closed integrity
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

import pytest

from tools.onchain_research.gen_g024b_analyzer import (
    TRANSFER_TOPIC,
    analyze_tx_transfers,
    hexint,
    parse_transfer_logs,
)
from tools.onchain_research.gen_g024b_rpc_ledger import LedgerClient
from tools.onchain_research.keccak_topic import keccak256


def test_official_event_topics_keccak():
    """Verify runtime keccak generates exact canonical event topics from official ABI."""
    v2_swap = "0x" + keccak256(b"Swap(address,uint256,uint256,uint256,uint256,address)").hex().lower()
    v3_swap = "0x" + keccak256(b"Swap(address,address,int256,int256,uint160,uint128,int24)").hex().lower()
    transfer = "0x" + keccak256(b"Transfer(address,address,uint256)").hex().lower()

    assert v2_swap == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    assert v3_swap == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    assert transfer == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
    assert TRANSFER_TOPIC == transfer


def test_parent_bug1_airdrop_without_outflow_rejected():
    """Parent Review Bug 1: Airdrop/single-sided inflow to recipient cannot be declared closed-loop."""
    from_addr = "0x1111111111111111111111111111111111111111"
    to_addr = "0x2222222222222222222222222222222222222222"
    pool_token = "0x3333333333333333333333333333333333333333"

    # Only one transfer: pool -> to_addr (100 units). No outflow from to_addr or from_addr.
    rc_airdrop = {
        "from": from_addr,
        "to": to_addr,
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [{
            "address": pool_token,
            "topics": [
                TRANSFER_TOPIC,
                "0x" + "0" * 24 + "4" * 40,
                "0x" + "0" * 24 + to_addr[2:],
            ],
            "data": hex(100),
            "logIndex": "0x1",
        }],
    }
    res = analyze_tx_transfers("0xairdrop", rc_airdrop)

    # Must NOT be marked as strict closed loop or closed loop surplus!
    assert res["is_strict_closed_loop"] is False
    assert res["diagnostic_single_asset"] is False
    assert res["classification"] == "SINGLE_SIDED_TRANSFER_WITHOUT_OUTFLOW_OR_INFLOW"
    assert res["to_inflows"][pool_token] == 100
    assert res["to_outflows"].get(pool_token, 0) == 0


def test_parent_bug2_malformed_hex_transfer_rejected_as_unknown():
    """Parent Review Bug 2: Malformed hex in Transfer data must NOT be swallowed to 0; must be UNKNOWN."""
    from_addr = "0x1111111111111111111111111111111111111111"
    to_addr = "0x2222222222222222222222222222222222222222"
    token = "0x3333333333333333333333333333333333333333"

    rc_malformed = {
        "from": from_addr,
        "to": to_addr,
        "status": "0x1",
        "logs": [{
            "address": token,
            "topics": [
                TRANSFER_TOPIC,
                "0x" + "0" * 24 + "4" * 40,
                "0x" + "0" * 24 + to_addr[2:],
            ],
            "data": "0xnot_a_valid_hex_data",
            "logIndex": "0x1",
        }],
    }
    res = analyze_tx_transfers("0xmalformed", rc_malformed)

    assert res["is_strict_closed_loop"] is False
    assert res["diagnostic_single_asset"] is False
    assert "UNKNOWN_MALFORMED_TRANSFER" in res["classification"]


def test_erc721_transfer_rejected_as_unknown():
    """Verify that ERC721 Transfer (with 4 topics) is rejected and not parsed as ERC20."""
    from_addr = "0x1111111111111111111111111111111111111111"
    to_addr = "0x2222222222222222222222222222222222222222"
    token = "0x3333333333333333333333333333333333333333"

    rc_erc721 = {
        "from": from_addr,
        "to": to_addr,
        "status": "0x1",
        "logs": [{
            "address": token,
            "topics": [
                TRANSFER_TOPIC,
                "0x" + "0" * 24 + from_addr[2:],
                "0x" + "0" * 24 + to_addr[2:],
                "0x" + "0" * 63 + "1",  # tokenId indexed
            ],
            "data": "0x",
            "logIndex": "0x1",
        }],
    }
    res = analyze_tx_transfers("0xerc721", rc_erc721)

    assert res["is_strict_closed_loop"] is False
    assert res["diagnostic_single_asset"] is False
    assert "ERC721_NON_ERC20" in res["classification"]


def test_two_way_cycle_diagnostic_single_asset():
    """Verify genuine two-way flow: spending token A and receiving token A with no other token deltas."""
    from_addr = "0x" + "1" * 40
    to_addr = "0x" + "2" * 40
    pool_a = "0x" + "a" * 40
    pool_b = "0x" + "b" * 40

    token_in = "0x" + "e" * 40
    token_mid = "0x" + "f" * 40

    def make_log(token, src, dst, amount):
        return {
            "address": token,
            "topics": [
                TRANSFER_TOPIC,
                "0x" + "0" * 24 + src[2:],
                "0x" + "0" * 24 + dst[2:],
            ],
            "data": hex(amount),
            "logIndex": "0x1",
        }

    # to_addr pays 1000 token_in to pool_a, pool_a pays 2000 token_mid to pool_b, pool_b pays 1100 token_in to to_addr
    logs_cycle = [
        make_log(token_in, to_addr, pool_a, 1000),
        make_log(token_mid, pool_a, pool_b, 2000),
        make_log(token_in, pool_b, to_addr, 1100),
    ]
    rc = {
        "from": from_addr,
        "to": to_addr,
        "blockNumber": "0x100",
        "transactionIndex": "0x5",
        "status": "0x1",
        "gasUsed": "0x50000",
        "effectiveGasPrice": "0x10",
        "logs": logs_cycle,
    }
    res = analyze_tx_transfers("0xvalid", rc)

    # In absence of verified on-chain pool direction/registry, strictly marked as diagnostic single asset
    assert res["diagnostic_single_asset"] is True
    assert res["is_strict_closed_loop"] is False  # Strict route unverified
    assert res["cycle_asset"] == token_in
    assert res["net_asset_delta"] == 100
    assert res["classification"] == "DIAGNOSTIC_SINGLE_ASSET_SURPLUS_UNVERIFIED_POOL"
    assert res["to_outflows"][token_in] == 1000
    assert res["to_inflows"][token_in] == 1100


def test_fee_components_and_l1_absence():
    """Verify gas execution fee and UNKNOWN handling when L1 fee is absent."""
    # Case A: L1 fee is present
    rc_with_l1 = {
        "from": "0x1111",
        "to": "0x2222",
        "gasUsed": "0x5208",  # 21000
        "effectiveGasPrice": "0x3e496f5c",  # 1045000028
        "l1Fee": "0x100",  # 256
        "status": "0x1",
        "logs": [],
    }
    res_a = analyze_tx_transfers("0xfee_a", rc_with_l1, native_fee_symbol="ETH")
    assert res_a["gas_used"] == 21000
    assert res_a["execution_fee_wei"] == 21000 * 1045000028
    assert res_a["l1_fee_wei"] == 256
    assert res_a["total_fee_wei"] == (21000 * 1045000028) + 256

    # Case B: L1 fee is absent on L2 -> total fee MUST NOT fallback to execution fee; must be None (UNKNOWN)
    rc_no_l1 = {
        "from": "0x1111",
        "to": "0x2222",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x3e496f5c",
        "status": "0x1",
        "logs": [],
    }
    res_b = analyze_tx_transfers("0xfee_b", rc_no_l1, native_fee_symbol="MNT")
    assert res_b["gas_used"] == 21000
    assert res_b["execution_fee_wei"] == 21000 * 1045000028
    assert res_b["l1_fee_wei"] is None
    assert res_b["total_fee_wei"] is None  # UNKNOWN
    assert res_b["native_fee_symbol"] == "MNT"


def test_ledger_client_state_recovery_and_fail_closed():
    """Verify LedgerClient recovers cumulative state across restarts and fails closed on corruption."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        ledger_dir = tmp_path / "ledger"
        ledger_dir.mkdir()
        ledger_file = ledger_dir / "rpc_attempt_ledger.jsonl"

        # Write mock ledger lines: 2 completed calls
        entry_1_req = {"attempt_id": 1, "chain": "linea", "utc_before_dispatch": "2026-10-10T00:00:00Z"}
        entry_1_done = {"attempt_id": 1, "chain": "linea", "status_code": 200, "utc_completed": "2026-10-10T00:00:01Z"}
        entry_2_req = {"attempt_id": 2, "chain": "mantle", "utc_before_dispatch": "2026-10-10T00:00:02Z"}
        entry_2_done = {"attempt_id": 2, "chain": "mantle", "status_code": 429, "utc_completed": "2026-10-10T00:00:03Z"}

        ledger_file.write_text(
            json.dumps(entry_1_req) + "\n" +
            json.dumps(entry_1_done) + "\n" +
            json.dumps(entry_2_req) + "\n" +
            json.dumps(entry_2_done) + "\n"
        )

        client = LedgerClient(tmp_path)
        assert client.global_attempts == 2
        assert client.attempts["linea"] == 1
        assert client.attempts["mantle"] == 1
        assert "mantle" in client.stopped_chains  # Halted on 429!

        # Fail-closed test: corrupt line
        ledger_file.write_text("{invalid json line\n")
        with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
            LedgerClient(tmp_path)
