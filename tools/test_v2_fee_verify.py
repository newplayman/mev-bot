#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_fee_verify.py: Unit tests for tools/v2_fee_verify.py
(R20-V2FEEVERIFY).

Fully hermetic: a FakeRpcClient stands in for
tools.alchemy_audit_client.AlchemyAuditClient (never a real network call),
so these tests exercise the ABI encode/decode helpers, the request-budget
cap, the router-discovery/pair-check control flow, and the
VERIFIED/NOT-VERIFIED decision boundary without touching any RPC endpoint
or secret.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.v2_fee_verify import (
    RequestBudgetExceeded,
    RpcBudget,
    SELECTOR_FACTORY,
    SELECTOR_GET_AMOUNTS_OUT,
    SELECTOR_GET_RESERVES,
    SWAP_EVENT_TOPIC0,
    _addr_from_word,
    _decode_get_reserves,
    _decode_uint256_array,
    _discover_router,
    _encode_get_amounts_out,
    _fee_variants,
    _render_verdict,
    _test_one_pair,
    verify_factory,
)
from tools.v2_quote_adapter import compute_v2_amount_out

FACTORY = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
ROUTER = "0x1111111111111111111111111111111111111111"
POOL_A = "0x2222222222222222222222222222222222222222"
POOL_B = "0x3333333333333333333333333333333333333333"
TOKEN0 = "0x4444444444444444444444444444444444444444"
TOKEN1 = "0x5555555555555555555555555555555555555555"
TX_A = "0xaaaa000000000000000000000000000000000000000000000000000000000001"
TX_B = "0xbbbb000000000000000000000000000000000000000000000000000000000002"


def _word_addr(addr: str) -> str:
    return "0x" + "00" * 12 + addr[2:].lower()


def _encode_reserves(reserve0: int, reserve1: int, ts: int = 0) -> str:
    return "0x" + f"{reserve0:064x}" + f"{reserve1:064x}" + f"{ts:064x}"


def _encode_amounts_out(amount_in: int, amount_out: int) -> str:
    # returns (uint256[] memory): offset(0x20) + length(2) + amounts[0] + amounts[1]
    return "0x" + f"{0x20:064x}" + f"{2:064x}" + f"{amount_in:064x}" + f"{amount_out:064x}"


class FakeRpcClient:
    """Deterministic stand-in for AlchemyAuditClient.call_raw. `script` maps
    (method, target_or_None) -> a canned {"ok":.., "result":.., "error":..}
    dict, or a callable(params) -> dict for cases that need to branch on
    params (e.g. distinguishing two different eth_call targets)."""

    def __init__(self, script: Dict[str, Any]):
        self.script = script
        self.calls: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        self.calls.append({"method": method, "params": params})
        key_candidates = []
        if method == "eth_call":
            key_candidates.append((method, params[0]["to"].lower()))
        elif method == "eth_getTransactionByHash":
            key_candidates.append((method, params[0].lower()))
        key_candidates.append((method, None))
        for key in key_candidates:
            if key in self.script:
                entry = self.script[key]
                resp = entry(params) if callable(entry) else dict(entry)
                resp.setdefault("cu_cost", 26)
                resp.setdefault("http_status", 200)
                resp.setdefault("sha256", "deadbeef")
                return resp
        raise AssertionError(f"FakeRpcClient: no script entry for {method} {params}")


# ---------------------------------------------------------------------------
# ABI encode/decode helpers
# ---------------------------------------------------------------------------


def test_selectors_are_nonempty_and_distinct():
    assert SELECTOR_FACTORY != SELECTOR_GET_RESERVES != SELECTOR_GET_AMOUNTS_OUT
    for sel in (SELECTOR_FACTORY, SELECTOR_GET_RESERVES, SELECTOR_GET_AMOUNTS_OUT):
        assert sel.startswith("0x")
        assert len(sel) == 10  # 0x + 4 bytes
    assert SWAP_EVENT_TOPIC0.startswith("0x")
    assert len(SWAP_EVENT_TOPIC0) == 66


def test_addr_from_word_strips_padding():
    addr = "0xabcdefabcdefabcdefabcdefabcdefabcdefabcd"
    word = _word_addr(addr)
    assert _addr_from_word(word) == addr.lower()


def test_encode_get_amounts_out_layout():
    data = _encode_get_amounts_out(1000, [TOKEN0, TOKEN1])
    assert data.startswith(SELECTOR_GET_AMOUNTS_OUT)
    body = data[len(SELECTOR_GET_AMOUNTS_OUT):]
    words = [body[i : i + 64] for i in range(0, len(body), 64)]
    assert int(words[0], 16) == 1000
    assert int(words[1], 16) == 0x40
    assert int(words[2], 16) == 2
    assert _addr_from_word(words[3]) == TOKEN0.lower()
    assert _addr_from_word(words[4]) == TOKEN1.lower()


def test_decode_uint256_array_round_trip():
    blob = _encode_amounts_out(1000, 987)
    assert _decode_uint256_array(blob) == [1000, 987]


def test_decode_uint256_array_rejects_truncated():
    # Claims length 2 but only supplies 1 value.
    blob = "0x" + f"{0x20:064x}" + f"{2:064x}" + f"{5:064x}"
    with pytest.raises(ValueError):
        _decode_uint256_array(blob)


def test_decode_get_reserves():
    blob = _encode_reserves(123456, 7891011)
    r0, r1 = _decode_get_reserves(blob)
    assert (r0, r1) == (123456, 7891011)


def test_fee_variants():
    assert _fee_variants(30) == {"f_minus_1": 29, "f": 30, "f_plus_1": 31}


# ---------------------------------------------------------------------------
# Request budget
# ---------------------------------------------------------------------------


def test_budget_dry_run_never_calls_client():
    budget = RpcBudget(max_requests=5, dry_run=True)
    resp = budget.call("eth_blockNumber", [], purpose="test")
    assert resp["dry_run"] is True
    assert budget.used == 1
    assert budget.log[0]["executed"] is False


def test_budget_hard_cap_refuses_before_sending():
    client = FakeRpcClient({("eth_blockNumber", None): {"ok": True, "result": "0x1"}})
    budget = RpcBudget(max_requests=1, dry_run=False, client=client)
    budget.call("eth_blockNumber", [], purpose="first")
    with pytest.raises(RequestBudgetExceeded):
        budget.call("eth_blockNumber", [], purpose="second")
    # The second call must never have reached the network client.
    assert len(client.calls) == 1


def test_budget_tracks_cu_cost():
    client = FakeRpcClient({("eth_blockNumber", None): {"ok": True, "result": "0x1", "cu_cost": 10}})
    budget = RpcBudget(max_requests=5, dry_run=False, client=client)
    budget.call("eth_blockNumber", [], purpose="x")
    budget.call("eth_blockNumber", [], purpose="y")
    assert budget.total_cu_cost == 20


# ---------------------------------------------------------------------------
# Router discovery
# ---------------------------------------------------------------------------


def test_discover_router_confirms_matching_factory():
    script = {
        ("eth_getTransactionByHash", TX_A.lower()): {"ok": True, "result": {"to": ROUTER}},
        ("eth_call", ROUTER.lower()): {"ok": True, "result": _word_addr(FACTORY)},
    }
    client = FakeRpcClient(script)
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pools = [{"pool": POOL_A, "candidate_swap_events": [{"tx_hash": TX_A, "block_number": "0x1"}]}]
    result = _discover_router(budget, FACTORY, pools)
    assert result["found"] is True
    assert result["router"] == ROUTER.lower()


def test_discover_router_rejects_mismatched_factory():
    other_factory = "0x9999999999999999999999999999999999999999"
    script = {
        ("eth_getTransactionByHash", TX_A.lower()): {"ok": True, "result": {"to": ROUTER}},
        ("eth_call", ROUTER.lower()): {"ok": True, "result": _word_addr(other_factory)},
    }
    client = FakeRpcClient(script)
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pools = [{"pool": POOL_A, "candidate_swap_events": [{"tx_hash": TX_A, "block_number": "0x1"}]}]
    result = _discover_router(budget, FACTORY, pools)
    assert result["found"] is False
    assert result["attempts"][0]["router_confirmed"] is False


def test_discover_router_falls_through_to_second_candidate():
    other_factory = "0x9999999999999999999999999999999999999999"
    bad_router = "0x6666666666666666666666666666666666666666"
    script = {
        ("eth_getTransactionByHash", TX_A.lower()): {"ok": True, "result": {"to": bad_router}},
        ("eth_call", bad_router.lower()): {"ok": True, "result": _word_addr(other_factory)},
        ("eth_getTransactionByHash", TX_B.lower()): {"ok": True, "result": {"to": ROUTER}},
        ("eth_call", ROUTER.lower()): {"ok": True, "result": _word_addr(FACTORY)},
    }
    client = FakeRpcClient(script)
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pools = [
        {
            "pool": POOL_A,
            "candidate_swap_events": [
                {"tx_hash": TX_A, "block_number": "0x1"},
                {"tx_hash": TX_B, "block_number": "0x2"},
            ],
        }
    ]
    result = _discover_router(budget, FACTORY, pools)
    assert result["found"] is True
    assert result["router"] == ROUTER.lower()
    assert len(result["attempts"]) == 2


# ---------------------------------------------------------------------------
# Pair check: the actual exact-integer-match verification logic
# ---------------------------------------------------------------------------


def _pair_script(pool_addr: str, reserve0: int, reserve1: int, router_out: int, amount_in: int) -> Dict[str, Any]:
    return {
        ("eth_call", pool_addr.lower()): (
            lambda params: (
                {"ok": True, "result": _word_addr(FACTORY)}
                if params[0]["data"] == SELECTOR_FACTORY
                else {"ok": True, "result": _encode_reserves(reserve0, reserve1)}
            )
        ),
        ("eth_call", ROUTER.lower()): {"ok": True, "result": _encode_amounts_out(amount_in, router_out)},
    }


def test_pair_verified_when_router_matches_exactly_at_table_fee_and_not_at_neighbors():
    reserve0, reserve1, fee_bps = 10**12, 2 * 10**12, 30
    amount_in = reserve0 // 1000
    router_out = compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps, 10000)
    # Sanity: the neighbours really must differ, or this fixture proves nothing.
    assert router_out != compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps - 1, 10000)
    assert router_out != compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps + 1, 10000)

    client = FakeRpcClient(_pair_script(POOL_A, reserve0, reserve1, router_out, amount_in))
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pool = {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1}
    result = _test_one_pair(budget, FACTORY, ROUTER, pool, fee_bps, "0x1")

    assert "degraded" not in result
    assert result["router_out"] == router_out
    assert result["match_at_f"] is True
    assert result["mismatch_at_f_minus_1"] is True
    assert result["mismatch_at_f_plus_1"] is True
    assert result["pair_verified"] is True


def test_pair_not_verified_when_router_output_does_not_match_table_fee():
    reserve0, reserve1, table_fee_bps = 10**12, 2 * 10**12, 30
    amount_in = reserve0 // 1000
    # Router actually charges 25bps, not the table's 30bps.
    router_out = compute_v2_amount_out(amount_in, reserve0, reserve1, 25, 10000)

    client = FakeRpcClient(_pair_script(POOL_A, reserve0, reserve1, router_out, amount_in))
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pool = {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1}
    result = _test_one_pair(budget, FACTORY, ROUTER, pool, table_fee_bps, "0x1")

    assert result["match_at_f"] is False
    assert result["pair_verified"] is False


def test_pair_degraded_ambiguous_when_amount_in_too_small_to_discriminate_fee():
    # amount_in=1 against large reserves floors to the same integer output at
    # f=29/30/31 -- an exact match at f would not actually discriminate f
    # from its neighbours here, so this must be flagged AMBIGUOUS_RESOLUTION
    # and excluded from the verdict, never silently counted as verified.
    reserve0, reserve1, fee_bps = 10**12, 2 * 10**12, 30
    amount_in = 1
    router_out = compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps, 10000)
    assert router_out == compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps - 1, 10000)
    assert router_out == compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps + 1, 10000)

    client = FakeRpcClient(_pair_script(POOL_A, reserve0, reserve1, router_out, amount_in))
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pool = {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1}
    result = _test_one_pair(budget, FACTORY, ROUTER, pool, fee_bps, "0x1", amount_in_override=amount_in)

    assert "degraded" in result
    assert "AMBIGUOUS_RESOLUTION" in result["degraded"]
    assert "pair_verified" not in result


def test_pair_degraded_when_pool_factory_mismatches():
    other_factory = "0x9999999999999999999999999999999999999999"
    client = FakeRpcClient({("eth_call", POOL_A.lower()): {"ok": True, "result": _word_addr(other_factory)}})
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    pool = {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1}
    result = _test_one_pair(budget, FACTORY, ROUTER, pool, 30, "0x1")
    assert "degraded" in result
    assert "pair_verified" not in result


# ---------------------------------------------------------------------------
# Full factory verdict: the VERIFIED / NOT VERIFIED boundary
# ---------------------------------------------------------------------------


def test_verify_factory_end_to_end_verified_with_two_distinct_pools():
    reserve0, reserve1, fee_bps = 10**12, 2 * 10**12, 30
    amount_in = reserve0 // 1000
    router_out = compute_v2_amount_out(amount_in, reserve0, reserve1, fee_bps, 10000)

    script = {
        ("eth_getTransactionByHash", TX_A.lower()): {"ok": True, "result": {"to": ROUTER}},
        ("eth_call", ROUTER.lower()): (
            lambda params: {"ok": True, "result": _word_addr(FACTORY)}
            if params[0]["data"] == SELECTOR_FACTORY
            else {"ok": True, "result": _encode_amounts_out(amount_in, router_out)}
        ),
        ("eth_call", POOL_A.lower()): (
            lambda params: {"ok": True, "result": _word_addr(FACTORY)}
            if params[0]["data"] == SELECTOR_FACTORY
            else {"ok": True, "result": _encode_reserves(reserve0, reserve1)}
        ),
        ("eth_call", POOL_B.lower()): (
            lambda params: {"ok": True, "result": _word_addr(FACTORY)}
            if params[0]["data"] == SELECTOR_FACTORY
            else {"ok": True, "result": _encode_reserves(reserve0, reserve1)}
        ),
        ("eth_blockNumber", None): {"ok": True, "result": "0x1"},
    }
    client = FakeRpcClient(script)
    budget = RpcBudget(max_requests=30, dry_run=False, client=client)
    factory_cfg = {
        "pools": [
            {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1, "candidate_swap_events": [{"tx_hash": TX_A, "block_number": "0x1"}]},
            {"pool": POOL_B, "token0": TOKEN0, "token1": TOKEN1, "candidate_swap_events": []},
        ]
    }
    result = verify_factory(budget, FACTORY, factory_cfg, fee_bps, max_pairs=3)
    assert result["verified"] is True
    assert result["n_samples"] == 2
    assert result["n_pair_verified"] == 2
    # The verdict sentence must be assembled from these same numbers, not a
    # separate hardcoded claim.
    assert str(result["n_pair_verified"]) in result["verdict_reason"]
    assert str(result["n_samples"]) in result["verdict_reason"]


def test_verify_factory_not_verified_when_no_router_found():
    client = FakeRpcClient({("eth_getTransactionByHash", TX_A.lower()): {"ok": False, "result": None, "error": "not found"}})
    budget = RpcBudget(max_requests=10, dry_run=False, client=client)
    factory_cfg = {
        "pools": [
            {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1, "candidate_swap_events": [{"tx_hash": TX_A, "block_number": "0x1"}]},
        ]
    }
    result = verify_factory(budget, FACTORY, factory_cfg, 30, max_pairs=3)
    assert result["verified"] is False
    assert "NO_ROUTER_FOUND" in result["degraded"]


def test_verify_factory_single_pool_is_flagged_degraded_pair_diversity():
    reserve0, reserve1, fee_bps = 10**12, 2 * 10**12, 30
    amount_in_1 = reserve0 // 1000
    amount_in_2 = reserve0 // 500
    router_out_1 = compute_v2_amount_out(amount_in_1, reserve0, reserve1, fee_bps, 10000)
    router_out_2 = compute_v2_amount_out(amount_in_2, reserve0, reserve1, fee_bps, 10000)

    def router_eth_call(params):
        if params[0]["data"] == SELECTOR_FACTORY:
            return {"ok": True, "result": _word_addr(FACTORY)}
        data = params[0]["data"]
        # amountIn is the first 32-byte word after the 4-byte selector.
        amount_in_hex = data[len(SELECTOR_GET_AMOUNTS_OUT):][:64]
        amount_in = int(amount_in_hex, 16)
        out = router_out_1 if amount_in == amount_in_1 else router_out_2
        return {"ok": True, "result": _encode_amounts_out(amount_in, out)}

    script = {
        ("eth_getTransactionByHash", TX_A.lower()): {"ok": True, "result": {"to": ROUTER}},
        ("eth_call", ROUTER.lower()): router_eth_call,
        ("eth_call", POOL_A.lower()): (
            lambda params: {"ok": True, "result": _word_addr(FACTORY)}
            if params[0]["data"] == SELECTOR_FACTORY
            else {"ok": True, "result": _encode_reserves(reserve0, reserve1)}
        ),
        ("eth_blockNumber", None): {"ok": True, "result": "0x1"},
    }
    client = FakeRpcClient(script)
    budget = RpcBudget(max_requests=30, dry_run=False, client=client)
    factory_cfg = {
        "pools": [
            {"pool": POOL_A, "token0": TOKEN0, "token1": TOKEN1, "candidate_swap_events": [{"tx_hash": TX_A, "block_number": "0x1"}]},
        ]
    }
    result = verify_factory(budget, FACTORY, factory_cfg, fee_bps, max_pairs=3)
    assert result["verification_method"] == "single_pool_multi_amount_degraded"
    assert "degraded_pair_diversity" in result
    assert result["n_samples"] == 2
    assert result["verified"] is True  # both samples matched exactly


def test_render_verdict_never_a_bare_literal_it_always_contains_the_factory_and_numbers():
    out = {
        "factory": FACTORY,
        "verified": True,
        "router": ROUTER,
        "n_samples": 3,
        "n_clean_samples": 3,
        "n_pair_verified": 3,
        "verification_method": "distinct_pools",
        "table_fee_bps": 30,
    }
    sentence = _render_verdict(out)
    assert FACTORY in sentence
    assert ROUTER in sentence
    assert "3" in sentence
    assert "30" in sentence
    assert "29" in sentence
    assert "31" in sentence
