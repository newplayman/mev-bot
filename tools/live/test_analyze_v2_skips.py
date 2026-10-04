#!/usr/bin/env python3
"""
tools/live/test_analyze_v2_skips.py -- Offline tests for analyze_v2_skips.

Verifies:
1. Decoding executeArbGuarded and re-encoding unguarded executeArb calldata.
2. Guard deviation calculation for V2 reserves and V3/V4 sqrtPrice.
3. Classification of simulation outcomes (OK_PROFIT, REVERTs, HISTORICAL_STATE_UNAVAILABLE).
4. End-to-end pipeline reading runner_orders, simulate.jsonl, and ledger cross-checks.
5. Strict secret redactor masking URLs, tokens, and keys from skips.jsonl, summary.md, and logs.
6. Summary metrics formatting, cross-tabulation, and DEGENERATE (n < 20) labelling.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import pytest

from tools.live.analyze_v2_skips import (
    ATTR_EATEN_BY_COMPETITOR,
    ATTR_EATEN_BY_OTHER_ARB,
    ATTR_NO_INTERVENING_EVENTS,
    ATTR_UNKNOWN,
    ATTR_UNRELATED_SWAPS_ONLY,
    DEFAULT_COMPETITOR,
    DEFAULT_COMPETITORS,
    HISTORICAL_STATE_UNAVAILABLE,
    OK_PROFIT,
    REVERT_DEADLINE,
    REVERT_MAX_BLOCK,
    REVERT_MIN_PROFIT,
    REVERT_NO_EDGE,
    REVERT_OTHER,
    RPC_ERROR,
    ReadOnlyRpcClient,
    RpcBudgetExceeded,
    SecretRedactor,
    V2_SYNC_TOPIC,
    V2_SWAP_TOPIC,
    V3_SWAP_TOPIC_UNISWAP,
    V4_SWAP_TOPIC,
    analyze_skips,
    attribute_intervening_events,
    classify_unguarded_call,
    compute_guard_deviation,
    decode_event_name_and_post_state,
    generate_summary_md,
    is_historical_state_unavailable,
    load_ledger_entries,
    parse_order_sources,
    percentile,
)
import math
from tools.live.arbplan import ArbPlan, LegSpec, PoolGuard, POOL_MANAGER, encode_execute_arb_guarded
from tools.live.arbplan_decode import decode_execute_arb_calldata, decode_execute_arb_guarded_calldata
from tools.live.receipt_ledger import ARB_SKIPPED_TOPIC0

DUMMY_POOL_V2 = "0x1111111111111111111111111111111111111111"
DUMMY_POOL_V3 = "0x2222222222222222222222222222222222222222"
DUMMY_TOKEN_QUOTE = "0x3333333333333333333333333333333333333333"
DUMMY_TOKEN_BASE = "0x4444444444444444444444444444444444444444"
DUMMY_SIGNER = "0x5555555555555555555555555555555555555555"
DUMMY_EXECUTOR = "0x6666666666666666666666666666666666666666"


def _build_test_guarded_calldata() -> Tuple[str, ArbPlan, List[PoolGuard]]:
    leg_a = LegSpec(kind="v2", pool=DUMMY_POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(kind="v3", pool=DUMMY_POOL_V3).encode()
    plan = ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=DUMMY_TOKEN_QUOTE,
        token_base=DUMMY_TOKEN_BASE,
        direction=0,
        amount_in=1_000_000,
        min_profit=50_000,
        deadline=1_900_000_000,
        max_block_number=80_000_000,
    )
    guard0 = PoolGuard(kind=1, target=DUMMY_POOL_V2, lo=500_000, hi=500_000, which=0)
    guard1 = PoolGuard(kind=2, target=DUMMY_POOL_V3, lo=2**96, hi=2**96)
    guards = [guard0, guard1]
    calldata = encode_execute_arb_guarded(plan, guards)
    return calldata, plan, guards


def _build_arb_skipped_log(guard_index: int, observed: int) -> Dict[str, Any]:
    data = guard_index.to_bytes(32, "big").hex() + observed.to_bytes(32, "big").hex()
    return {
        "address": DUMMY_EXECUTOR,
        "topics": [ARB_SKIPPED_TOPIC0],
        "data": "0x" + data,
    }


class FakeRpcClient(ReadOnlyRpcClient):
    """Offline test fake providing pre-configured responses for read-only RPC calls."""

    def __init__(
        self,
        txs: Optional[Mapping[str, Any]] = None,
        receipts: Optional[Mapping[str, Any]] = None,
        calls: Optional[Mapping[str, Any]] = None,
        logs: Optional[Sequence[Dict[str, Any]]] = None,
        logs_handler: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None,
        max_calls: int = 1500,
        endpoint_url: str = "https://fake-rpc.example.internal:8545/secretkey999",
    ) -> None:
        super().__init__(endpoint_url, max_calls=max_calls)
        self.txs = dict(txs or {})
        self.receipts = dict(receipts or {})
        self.calls = dict(calls or {})
        self.logs_list = list(logs or [])
        self.logs_handler = logs_handler
        self.recorded_calls: List[Tuple[str, Sequence[Any]]] = []

    def call(self, method: str, params: Sequence[Any]) -> Any:
        self.recorded_calls.append((method, list(params)))
        self.call_count += 1
        self.calls_by_method[method] = self.calls_by_method.get(method, 0) + 1
        if self.call_count > self._max_calls:
            raise RpcBudgetExceeded(f"Budget exceeded: {self.call_count} > {self._max_calls}")

        if method == "eth_getTransactionByHash":
            tx_h = str(params[0]).lower()
            if tx_h in self.txs:
                return {"ok": True, "result": self.txs[tx_h]}
            return {"ok": True, "result": None}

        if method == "eth_getTransactionReceipt":
            tx_h = str(params[0]).lower()
            if tx_h in self.receipts:
                return {"ok": True, "result": self.receipts[tx_h]}
            return {"ok": True, "result": None}

        if method == "eth_call":
            call_tx, block_tag = params[0], params[1]
            key = f"{call_tx.get('to', '').lower()}@{block_tag}"
            if key in self.calls:
                val = self.calls[key]
                if isinstance(val, dict) and "error" in val:
                    return {"ok": False, "error": val["error"]}
                return {"ok": True, "result": val}
            return {"ok": True, "result": "0x0000000000000000000000000000000000000000000000000000000000000001"}

        if method == "eth_getLogs":
            filt = params[0]
            if self.logs_handler:
                return {"ok": True, "result": self.logs_handler(filt)}
            res_logs = []
            raw_from = filt.get("fromBlock", "0x0")
            from_blk = int(raw_from, 16) if isinstance(raw_from, str) and raw_from.startswith("0x") else int(raw_from or 0)
            raw_to = filt.get("toBlock", "0x0")
            to_blk = int(raw_to, 16) if isinstance(raw_to, str) and raw_to.startswith("0x") else int(raw_to or 0)
            target_addrs = filt.get("address")
            if isinstance(target_addrs, str):
                target_addrs = [target_addrs.lower()]
            elif isinstance(target_addrs, (list, tuple)):
                target_addrs = [str(a).lower() for a in target_addrs]
            else:
                target_addrs = None

            for l in self.logs_list:
                raw_b = l.get("blockNumber", "0x0")
                b = int(raw_b, 16) if isinstance(raw_b, str) and raw_b.startswith("0x") else int(raw_b or 0)
                if from_blk <= b <= to_blk:
                    if target_addrs is None or str(l.get("address", "")).lower() in target_addrs:
                        res_logs.append(l)
            return {"ok": True, "result": res_logs}

        if method == "eth_getBlockByNumber":
            return {"ok": True, "result": {"number": params[0]}}

        raise ValueError(f"Unexpected method {method}")


# ---------------------------------------------------------------------------
# Test 1: Deviation Calculation
# ---------------------------------------------------------------------------
def test_compute_guard_deviation_v2():
    guard = {"kind": 1, "lo": 1_000_000, "hi": 1_000_000}

    # +0.005% (<0.01%)
    rel_diff, price_diff, abs_diff, bucket = compute_guard_deviation(guard, 1_000_050)
    assert pytest.approx(rel_diff, abs=1e-8) == 0.00005
    assert pytest.approx(price_diff, abs=1e-8) == 0.00005
    assert pytest.approx(abs_diff, abs=1e-8) == 0.00005
    assert bucket == "<0.01%"

    # +0.05% (0.01-0.1%)
    _, _, _, bucket = compute_guard_deviation(guard, 1_000_500)
    assert bucket == "0.01-0.1%"

    # -0.5% (0.1-1%)
    rel_diff, _, abs_diff, bucket = compute_guard_deviation(guard, 995_000)
    assert pytest.approx(rel_diff, abs=1e-8) == -0.005
    assert pytest.approx(abs_diff, abs=1e-8) == 0.005
    assert bucket == "0.1-1%"

    # +2.0% (>1%)
    _, _, _, bucket = compute_guard_deviation(guard, 1_020_000)
    assert bucket == ">1%"

    # UINT256_MAX read failure
    rel_diff, _, abs_diff, bucket = compute_guard_deviation(guard, (1 << 256) - 1)
    assert rel_diff is None
    assert bucket == "READ_FAILED"


def test_compute_guard_deviation_v3_v4():
    g = 1_000_000
    guard = {"kind": 2, "lo": g, "hi": g}

    # sqrtPrice observed = 1_000_025 -> ratio = 1.000025 -> ratio^2 - 1 ~ 0.000050000625 (<0.01%)
    rel_diff, price_diff, abs_diff, bucket = compute_guard_deviation(guard, 1_000_025)
    assert pytest.approx(rel_diff, abs=1e-8) == 0.000025
    expected_price_diff = (1.000025 ** 2) - 1.0
    assert pytest.approx(price_diff, abs=1e-8) == expected_price_diff
    assert pytest.approx(abs_diff, abs=1e-8) == expected_price_diff
    assert bucket == "<0.01%"

    # sqrtPrice observed = 1_005_000 -> ratio = 1.005 -> price_diff ~ 0.010025 (>1%)
    _, price_diff, _, bucket = compute_guard_deviation(guard, 1_005_000)
    assert pytest.approx(price_diff, abs=1e-8) == (1.005 ** 2) - 1.0
    assert bucket == ">1%"


# ---------------------------------------------------------------------------
# Test 2: Calldata Decoding and Unguarded Re-encoding
# ---------------------------------------------------------------------------
def test_calldata_decoding_and_reencoding():
    calldata, orig_plan, orig_guards = _build_test_guarded_calldata()

    # Decode guarded calldata
    decoded = decode_execute_arb_guarded_calldata(calldata)
    assert decoded["amountIn"] == orig_plan.amount_in
    assert decoded["minProfit"] == orig_plan.min_profit
    assert len(decoded["guards"]) == 2
    assert decoded["guards"][0]["lo"] == orig_guards[0].lo

    # Re-encode unguarded calldata
    from tools.live.arbplan import encode_execute_arb

    leg_a_b = bytes.fromhex(decoded["legA"][2:])
    leg_b_b = bytes.fromhex(decoded["legB"][2:])
    unguarded = encode_execute_arb(
        leg_a_bytes=leg_a_b,
        leg_b_bytes=leg_b_b,
        token_quote=decoded["tokenQuote"],
        token_base=decoded["tokenBase"],
        direction=decoded["direction"],
        amount_in=decoded["amountIn"],
        min_profit=decoded["minProfit"],
        deadline=decoded["deadline"],
        max_block_number=decoded["maxBlockNumber"],
    )

    # Decode unguarded calldata using executeArb decoder
    dec_un = decode_execute_arb_calldata(unguarded)
    assert dec_un["selector"] == "0x5e24f239"
    assert dec_un["amountIn"] == orig_plan.amount_in
    assert dec_un["minProfit"] == orig_plan.min_profit
    assert dec_un["tokenQuote"].lower() == orig_plan.token_quote.lower()


# ---------------------------------------------------------------------------
# Test 3: Simulation Classification and Historical State Detection
# ---------------------------------------------------------------------------
def test_classification():
    # Success
    cls, r = classify_unguarded_call({"ok": True, "result": "0x0001"})
    assert cls == OK_PROFIT

    # Historical state unavailable
    assert is_historical_state_unavailable({"message": "historical state is not available"})
    assert is_historical_state_unavailable({"message": "missing trie node 0xabc"})
    assert is_historical_state_unavailable({"message": "header not found"})
    assert is_historical_state_unavailable({"message": "archive node required"})

    cls, _ = classify_unguarded_call(
        {"ok": False, "error": {"code": -32000, "message": "historical state is not available"}}
    )
    assert cls == HISTORICAL_STATE_UNAVAILABLE

    # Revert classifications
    cls, _ = classify_unguarded_call(
        {"ok": False, "error": {"message": "execution reverted: INSUFFICIENT_PROFIT", "data": "0x"}}
    )
    assert cls == REVERT_MIN_PROFIT

    cls, _ = classify_unguarded_call(
        {"ok": False, "error": {"message": "execution reverted: INSUFFICIENT_QUOTE_FOR_REPAY", "data": "0x"}}
    )
    assert cls == REVERT_NO_EDGE

    cls, _ = classify_unguarded_call(
        {"ok": False, "error": {"message": "execution reverted: BLOCK_TOO_HIGH", "data": "0x"}}
    )
    assert cls == REVERT_MAX_BLOCK

    cls, _ = classify_unguarded_call(
        {"ok": False, "error": {"message": "execution reverted: EXPIRED", "data": "0x"}}
    )
    assert cls == REVERT_DEADLINE


# ---------------------------------------------------------------------------
# Test 4: Percentiles and Summary Formatting
# ---------------------------------------------------------------------------
def test_percentile_and_summary_degenerate():
    vals = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert percentile(vals, 0.0) == 1.0
    assert percentile(vals, 50.0) == 3.0
    assert percentile(vals, 100.0) == 5.0
    assert percentile([], 50.0) is None

    redactor = SecretRedactor()
    records = [
        {
            "order_id": "ord-1",
            "abs_rel_diff": 0.00005,
            "rel_diff_bucket": "<0.01%",
            "block_delay": 2,
            "unguarded_sim_class": OK_PROFIT,
        }
    ]
    summary = generate_summary_md(records, redactor)
    assert "DEGENERATE (n = 1 < 20)" in summary
    assert "<0.01%" in summary
    assert "OK_PROFIT" in summary
    assert "落块距离分布" in summary


# ---------------------------------------------------------------------------
# Test 5: Secret Redaction
# ---------------------------------------------------------------------------
def test_secret_redactor():
    redactor = SecretRedactor()
    secret_url = "https://arbitrum-mainnet.infura.io/v3/my_secret_token_12345"
    redactor.add(secret_url)

    text = f"Connecting to {secret_url} with token my_secret_token_12345"
    redacted = redactor.redact(text)
    assert "my_secret_token_12345" not in redacted
    assert "arbitrum-mainnet.infura.io" not in redacted
    assert "<redacted>" in redacted


# ---------------------------------------------------------------------------
# Test 6: End-to-End Pipeline with Fake RPC
# ---------------------------------------------------------------------------
def test_end_to_end_analysis(tmp_path: Path):
    run_dir = tmp_path / "run_01"
    run_dir.mkdir()
    state_dir = tmp_path / "live_state_v2"
    state_dir.mkdir()
    out_dir = tmp_path / "analysis_out"

    # Secrets file
    secrets_file = tmp_path / ".env.secret"
    secrets_file.write_text(
        "RH_SHADOW_RPC_HTTP_URL=https://super-private-node.example.com/api/KEY_SHADOW_PRIVATE_98765\n",
        encoding="utf-8",
    )

    tx_hash = "0x" + "aa" * 32
    order_id = "test-order-001"

    # 1. runner_orders.jsonl
    p_orders = run_dir / "runner_orders.jsonl"
    p_orders.write_text(
        json.dumps({"ts": 100.0, "order_id": order_id, "outcome": "sent", "tx_hash": tx_hash, "nonce": 42})
        + "\n"
        + json.dumps({"ts": 102.0, "order_id": order_id, "outcome": "settled", "result": "skipped"})
        + "\n",
        encoding="utf-8",
    )

    # 2. simulate.jsonl
    p_sim = run_dir / "simulate.jsonl"
    p_sim.write_text(
        json.dumps({"order_id": order_id, "quote_block": 10_000_000, "class": "GATE_SKIPPED_V2_GUARD"})
        + "\n",
        encoding="utf-8",
    )

    # 3. receipt_ledger.jsonl
    p_ledger = state_dir / "receipt_ledger.jsonl"
    p_ledger.write_text(
        json.dumps({"seq": 1, "event": "register", "order_id": order_id, "reservation": {}}) + "\n"
        + json.dumps({"seq": 2, "event": "bind_tx", "order_id": order_id, "tx_hash": tx_hash, "nonce": 42}) + "\n"
        + json.dumps({"seq": 3, "event": "settle", "order_id": order_id, "settlement": {"result": "skipped"}}) + "\n",
        encoding="utf-8",
    )

    # 4. Construct Fake RPC
    calldata, _, _ = _build_test_guarded_calldata()
    tx_obj = {
        "hash": tx_hash,
        "from": DUMMY_SIGNER,
        "to": DUMMY_EXECUTOR,
        "input": calldata,
    }
    rcpt_obj = {
        "transactionHash": tx_hash,
        "blockNumber": hex(10_000_002),  # Delay = 10_000_002 - 10_000_000 = 2 blocks
        "transactionIndex": "0x5",
        "status": "0x1",
        "logs": [_build_arb_skipped_log(guard_index=0, observed=500_010)],  # observed 500_010 vs lo 500_000
    }

    # Simulate success on blockNumber - 1 = 10_000_001
    sim_key = f"{DUMMY_EXECUTOR.lower()}@{hex(10_000_001)}"
    fake_client = FakeRpcClient(
        txs={tx_hash: tx_obj},
        receipts={tx_hash: rcpt_obj},
        calls={sim_key: "0x0000000000000000000000000000000000000000000000000000000000000001"},
    )

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=secrets_file,
        out_dir=out_dir,
        max_rpc=100,
        rpc_client_override=fake_client,
    )

    assert len(skips) == 1
    rec = skips[0]
    assert rec["order_id"] == order_id
    assert rec["tx_hash"] == tx_hash
    assert rec["mined_block"] == 10_000_002
    assert rec["quote_block"] == 10_000_000
    assert rec["block_delay"] == 2
    assert rec["guard_index"] == 0
    assert rec["observed"] == 500_010
    # rel_diff = (500010 - 500000) / 500000 = 0.00002 (<0.01%)
    assert pytest.approx(rec["abs_rel_diff"], abs=1e-8) == 0.00002
    assert rec["rel_diff_bucket"] == "<0.01%"
    assert rec["unguarded_sim_class"] == OK_PROFIT
    assert rec["settled_result"] == "skipped"
    assert rec["ledger_cross_check"] == "OK"

    # Check written files
    assert (out_dir / "skips.jsonl").is_file()
    assert (out_dir / "summary.md").is_file()

    skips_content = (out_dir / "skips.jsonl").read_text(encoding="utf-8")
    summary_text = (out_dir / "summary.md").read_text(encoding="utf-8")

    # Verify secret redaction
    assert "KEY_SHADOW_PRIVATE_98765" not in skips_content
    assert "KEY_SHADOW_PRIVATE_98765" not in summary_text
    assert "super-private-node.example.com" not in skips_content
    assert "super-private-node.example.com" not in summary_text

    # Verify summary contents
    assert "DEGENERATE (n = 1 < 20)" in summary_text
    assert "10_000_002" not in summary_text or "落块距离" in summary_text
    assert "<0.01%" in summary_text
    assert "OK_PROFIT" in summary_text


# ---------------------------------------------------------------------------
# Test 7: Multi-order categorization and ledger cross-checks
# ---------------------------------------------------------------------------
def test_multi_orders_and_cross_check(tmp_path: Path):
    run_dir = tmp_path / "run_multi"
    run_dir.mkdir()
    state_dir = tmp_path / "state_multi"
    state_dir.mkdir()
    out_dir = tmp_path / "out_multi"

    secrets_file = tmp_path / ".env"
    secrets_file.write_text("RH_SHADOW_RPC_HTTP_URL=http://127.0.0.1:8545\n", encoding="utf-8")

    tx1 = "0x" + "11" * 32
    tx2 = "0x" + "22" * 32
    tx3 = "0x" + "33" * 32
    tx4 = "0x" + "44" * 32

    # runner_orders.jsonl
    p_orders = run_dir / "runner_orders.jsonl"
    p_orders.write_text(
        "\n".join([
            json.dumps({"order_id": "ord-1", "outcome": "sent", "tx_hash": tx1}),
            json.dumps({"order_id": "ord-1", "outcome": "settled", "result": "skipped"}),
            json.dumps({"order_id": "ord-2", "outcome": "sent", "tx_hash": tx2}),
            json.dumps({"order_id": "ord-2", "outcome": "settled", "result": "skipped"}),
            json.dumps({"order_id": "ord-3", "outcome": "sent", "tx_hash": tx3}),
            json.dumps({"order_id": "ord-3", "outcome": "settled", "result": "skipped"}),
            json.dumps({"order_id": "ord-4", "outcome": "sent", "tx_hash": tx4}),
            json.dumps({"order_id": "ord-4", "outcome": "settled", "result": "skipped"}),
        ]) + "\n",
        encoding="utf-8",
    )

    # simulate.jsonl
    p_sim = run_dir / "simulate.jsonl"
    p_sim.write_text(
        "\n".join([
            json.dumps({"order_id": "ord-1", "quote_block": 20_000_000}),
            json.dumps({"order_id": "ord-2", "quote_block": 20_000_010}),
            json.dumps({"order_id": "ord-3", "quote_block": 20_000_020}),
            json.dumps({"order_id": "ord-4", "quote_block": 20_000_030}),
        ]) + "\n",
        encoding="utf-8",
    )

    # ledger snapshot
    p_snap = state_dir / "receipt_ledger_snapshot.json"
    p_snap.write_text(
        json.dumps({
            "version": 1,
            "seq": 10,
            "entries": {
                "ord-1": {"order_id": "ord-1", "state": "settled", "tx_hash": tx1, "settlement": {"result": "skipped"}},
                "ord-2": {"order_id": "ord-2", "state": "settled", "tx_hash": tx2, "settlement": {"result": "skipped"}},
                "ord-3": {"order_id": "ord-3", "state": "settled", "tx_hash": "0x" + "99" * 32, "settlement": {"result": "skipped"}},  # mismatch!
                # ord-4 not in ledger
            }
        }),
        encoding="utf-8",
    )

    calldata, _, _ = _build_test_guarded_calldata()
    tx_map = {
        tx: {"hash": tx, "from": DUMMY_SIGNER, "to": DUMMY_EXECUTOR, "input": calldata}
        for tx in (tx1, tx2, tx3, tx4)
    }

    # Receipts with different deviations:
    # guard 0 has lo=500_000
    # tx1: observed 500_010 (+0.002% -> <0.01%) -> OK_PROFIT
    # tx2: observed 500_200 (+0.04% -> 0.01-0.1%) -> REVERT_MIN_PROFIT
    # tx3: observed 502_500 (+0.5% -> 0.1-1%) -> REVERT_NO_EDGE
    # tx4: observed 510_000 (+2.0% -> >1%) -> HISTORICAL_STATE_UNAVAILABLE
    receipts_map = {
        tx1: {"blockNumber": hex(20_000_001), "transactionIndex": "0x1", "logs": [_build_arb_skipped_log(0, 500_010)]},
        tx2: {"blockNumber": hex(20_000_012), "transactionIndex": "0x2", "logs": [_build_arb_skipped_log(0, 500_200)]},
        tx3: {"blockNumber": hex(20_000_023), "transactionIndex": "0x3", "logs": [_build_arb_skipped_log(0, 502_500)]},
        tx4: {"blockNumber": hex(20_000_034), "transactionIndex": "0x4", "logs": [_build_arb_skipped_log(0, 510_000)]},
    }

    calls_map = {
        f"{DUMMY_EXECUTOR.lower()}@{hex(20_000_000)}": "0x0001",
        f"{DUMMY_EXECUTOR.lower()}@{hex(20_000_011)}": {"error": {"message": "execution reverted: INSUFFICIENT_PROFIT"}},
        f"{DUMMY_EXECUTOR.lower()}@{hex(20_000_022)}": {"error": {"message": "execution reverted: INSUFFICIENT_QUOTE_FOR_REPAY"}},
        f"{DUMMY_EXECUTOR.lower()}@{hex(20_000_033)}": {"error": {"code": -32000, "message": "historical state is not available"}},
    }

    fake_client = FakeRpcClient(txs=tx_map, receipts=receipts_map, calls=calls_map)

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=secrets_file,
        out_dir=out_dir,
        rpc_client_override=fake_client,
    )

    assert len(skips) == 4
    by_oid = {s["order_id"]: s for s in skips}

    assert by_oid["ord-1"]["unguarded_sim_class"] == OK_PROFIT
    assert by_oid["ord-1"]["rel_diff_bucket"] == "<0.01%"
    assert by_oid["ord-1"]["ledger_cross_check"] == "OK"

    assert by_oid["ord-2"]["unguarded_sim_class"] == REVERT_MIN_PROFIT
    assert by_oid["ord-2"]["rel_diff_bucket"] == "0.01-0.1%"
    assert by_oid["ord-2"]["ledger_cross_check"] == "OK"

    assert by_oid["ord-3"]["unguarded_sim_class"] == REVERT_NO_EDGE
    assert by_oid["ord-3"]["rel_diff_bucket"] == "0.1-1%"
    assert "TX_HASH_MISMATCH" in by_oid["ord-3"]["ledger_cross_check"]

    assert by_oid["ord-4"]["unguarded_sim_class"] == HISTORICAL_STATE_UNAVAILABLE
    assert by_oid["ord-4"]["rel_diff_bucket"] == ">1%"
    assert by_oid["ord-4"]["ledger_cross_check"] == "NOT_IN_LEDGER"

    # Cross-table checks in summary
    assert "| <0.01% | 1 | 1 | 0 | 0 | 0 | 0 | 100.0% |" in summary
    assert "| 0.01-0.1% | 1 | 0 | 1 | 0 | 0 | 0 | 0.0% |" in summary
    assert "| 0.1-1% | 1 | 0 | 0 | 1 | 0 | 0 | 0.0% |" in summary
    assert "| >1% | 1 | 0 | 0 | 0 | 1 | 0 | 0.0% |" in summary


# ---------------------------------------------------------------------------
# Test 8: Budget Limit and Empty Runs
# ---------------------------------------------------------------------------
def test_budget_exhaustion(tmp_path: Path):
    run_dir = tmp_path / "run_b"
    run_dir.mkdir()
    state_dir = tmp_path / "state_b"
    state_dir.mkdir()
    out_dir = tmp_path / "out_b"

    tx_h = "0x" + "55" * 32
    (run_dir / "runner_orders.jsonl").write_text(
        json.dumps({"order_id": "ord-budget", "outcome": "sent", "tx_hash": tx_h}) + "\n",
        encoding="utf-8",
    )

    calldata, _, _ = _build_test_guarded_calldata()
    tx_obj = {"hash": tx_h, "from": DUMMY_SIGNER, "to": DUMMY_EXECUTOR, "input": calldata}

    # Max calls set to 1 -> fails during receipt fetch
    fake_client = FakeRpcClient(
        txs={tx_h: tx_obj},
        receipts={},
        calls={},
        max_calls=1,
    )

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=None,
        out_dir=out_dir,
        max_rpc=1,
        rpc_client_override=fake_client,
    )

    # Ended before completing receipt fetch -> 0 skips recorded
    assert len(skips) == 0
    assert "DEGENERATE (n = 0 < 20)" in summary


# ---------------------------------------------------------------------------
# Test 9: CLI Main Invocation
# ---------------------------------------------------------------------------
def test_cli_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run_dir = tmp_path / "cli_run"
    run_dir.mkdir()
    state_dir = tmp_path / "cli_state"
    state_dir.mkdir()
    out_dir = tmp_path / "cli_out"
    secrets_file = tmp_path / ".env.cli"
    secrets_file.write_text("RH_SHADOW_RPC_HTTP_URL=http://localhost:8545\n", encoding="utf-8")

    from tools.live.analyze_v2_skips import main

    # Run with empty run dir (no orders)
    exit_code = main([
        "--run-dirs", str(run_dir),
        "--state-dir", str(state_dir),
        "--secrets-file", str(secrets_file),
        "--out", str(out_dir),
        "--max-rpc", "50",
    ])
    assert exit_code == 0
    assert (out_dir / "skips.jsonl").is_file()
    assert (out_dir / "summary.md").is_file()


# ---------------------------------------------------------------------------
# Helpers for Intermediate Event Attribution Tests
# ---------------------------------------------------------------------------
def _make_sync_log(
    pair: str, r0: int, r1: int, blk: int, tx_idx: int, tx_h: str, log_idx: int = 0
) -> Dict[str, Any]:
    data = r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    return {
        "address": pair.lower(),
        "topics": [V2_SYNC_TOPIC],
        "data": "0x" + data,
        "blockNumber": hex(blk),
        "transactionIndex": hex(tx_idx),
        "transactionHash": tx_h.lower(),
        "logIndex": hex(log_idx),
    }


def _make_v3_swap_log(
    pool: str, sqrt_p: int, blk: int, tx_idx: int, tx_h: str, log_idx: int = 0
) -> Dict[str, Any]:
    data = (0).to_bytes(32, "big").hex() + (0).to_bytes(32, "big").hex() + sqrt_p.to_bytes(32, "big").hex()
    return {
        "address": pool.lower(),
        "topics": [V3_SWAP_TOPIC_UNISWAP],
        "data": "0x" + data,
        "blockNumber": hex(blk),
        "transactionIndex": hex(tx_idx),
        "transactionHash": tx_h.lower(),
        "logIndex": hex(log_idx),
    }


# ---------------------------------------------------------------------------
# Test 10: Attribution EATEN_BY_COMPETITOR
# ---------------------------------------------------------------------------
def test_attribute_eaten_by_competitor():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_comp = "0x" + "aa" * 32
    comp_addr = DEFAULT_COMPETITOR.lower()

    # Intermediate event in block 105 touches DUMMY_POOL_V2 (failed guard pool)
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_010, 500_000, 105, 1, tx_comp),
    ]
    tx_map = {
        tx_comp: {"from": comp_addr, "to": "0x9999999999999999999999999999999999999999"},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_010,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    assert attr["attribution"] == ATTR_EATEN_BY_COMPETITOR
    assert attr["failed_guard_pool"] == DUMMY_POOL_V2.lower()
    assert attr["n_intervening_txs"] == 1
    assert len(attr["intervening_events"]) == 1
    ev = attr["intervening_events"][0]
    assert ev["is_competitor"] is True
    assert ev["tx_hash"] == tx_comp
    assert ev["event_name"] == "Sync"
    assert attr["observed_matches_last_event"] == "true"


# ---------------------------------------------------------------------------
# Test 11: Attribution EATEN_BY_OTHER_ARB
# ---------------------------------------------------------------------------
def test_attribute_eaten_by_other_arb():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_other = "0x" + "bb" * 32
    non_comp = "0x8888888888888888888888888888888888888888"

    # Transaction touches BOTH DUMMY_POOL_V2 and DUMMY_POOL_V3
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_050, 500_000, 105, 1, tx_other, log_idx=0),
        _make_v3_swap_log(DUMMY_POOL_V3, 2**96 + 10, 105, 1, tx_other, log_idx=1),
    ]
    tx_map = {
        tx_other: {"from": non_comp, "to": "0x7777777777777777777777777777777777777777"},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_050,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    assert attr["attribution"] == ATTR_EATEN_BY_OTHER_ARB
    assert len(attr["intervening_events"]) == 2
    ev0 = attr["intervening_events"][0]
    assert ev0["is_competitor"] is False
    assert DUMMY_POOL_V2.lower() in ev0["touched_pools"]
    assert DUMMY_POOL_V3.lower() in ev0["touched_pools"]
    assert attr["observed_matches_last_event"] == "true"


# ---------------------------------------------------------------------------
# Test 12: Attribution UNRELATED_SWAPS_ONLY
# ---------------------------------------------------------------------------
def test_attribute_unrelated_swaps_only():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_user = "0x" + "cc" * 32
    user_addr = "0x7777777777777777777777777777777777777777"

    # Transaction touches ONLY DUMMY_POOL_V2
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_020, 500_000, 105, 1, tx_user),
    ]
    tx_map = {
        tx_user: {"from": user_addr, "to": DUMMY_POOL_V2.lower()},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_020,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    assert attr["attribution"] == ATTR_UNRELATED_SWAPS_ONLY
    assert attr["n_intervening_txs"] == 1
    assert attr["observed_matches_last_event"] == "true"


# ---------------------------------------------------------------------------
# Test 13: Attribution NO_INTERVENING_EVENTS
# ---------------------------------------------------------------------------
def test_attribute_no_intervening_events():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # Empty intermediate logs for the failed pool
    client = FakeRpcClient(txs={}, logs=[])
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    assert attr["attribution"] == ATTR_NO_INTERVENING_EVENTS
    assert attr["n_intervening_txs"] == 0
    assert attr["intervening_events"] == []
    assert attr["observed_matches_last_event"] == "unknown"


# ---------------------------------------------------------------------------
# Test 14: Attribution UNKNOWN (Algebra Pool and RPC Budget Exhaustion)
# ---------------------------------------------------------------------------
def test_attribute_unknown_cases():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # Case 1: Pool is recognized as Algebra variant -> UNKNOWN
    client = FakeRpcClient(txs={}, logs=[])
    attr_alg = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=110,
        tx_index=2,
        algebra_pools={DUMMY_POOL_V2.lower()},
    )
    assert attr_alg["attribution"] == ATTR_UNKNOWN

    # Case 2: RPC budget exceeded during intervening logs query
    tx_fail = "0x" + "ff" * 32
    logs = [_make_sync_log(DUMMY_POOL_V2, 500_000, 500_000, 105, 1, tx_fail)]
    tight_client = FakeRpcClient(txs={}, logs=logs, max_calls=1)
    # The first call will be eth_getLogs for quote state, second call for intervening logs will exceed budget
    attr_budget = attribute_intervening_events(
        client=tight_client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )
    assert attr_budget["attribution"] == ATTR_UNKNOWN


# ---------------------------------------------------------------------------
# Test 15: Mined Block Index Filtering
# ---------------------------------------------------------------------------
def test_mined_block_index_filtering():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_before = "0x" + "11" * 32
    tx_after = "0x" + "22" * 32

    # In mined_block (110):
    # tx_before has transactionIndex = 1 (< our tx_index 2) -> retained
    # tx_after has transactionIndex = 3 (>= our tx_index 2) -> excluded
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_010, 500_000, 110, 1, tx_before),
        _make_sync_log(DUMMY_POOL_V2, 500_020, 500_000, 110, 3, tx_after),
    ]
    tx_map = {
        tx_before: {"from": "0x3333333333333333333333333333333333333333", "to": DUMMY_POOL_V2.lower()},
        tx_after: {"from": DEFAULT_COMPETITOR.lower(), "to": DUMMY_POOL_V2.lower()},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_010,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    # tx_after (competitor) was excluded because txIndex 3 >= 2!
    # Therefore, attribution should be UNRELATED_SWAPS_ONLY from tx_before, NOT EATEN_BY_COMPETITOR
    assert attr["attribution"] == ATTR_UNRELATED_SWAPS_ONLY
    assert len(attr["intervening_events"]) == 1
    assert attr["intervening_events"][0]["tx_hash"] == tx_before
    assert attr["observed_matches_last_event"] == "true"


# ---------------------------------------------------------------------------
# Test 16: Same Transaction Queried Only Once (tx_cache)
# ---------------------------------------------------------------------------
def test_tx_cached_once_per_hash():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_multi = "0x" + "33" * 32

    # Multiple logs produced in the same tx
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_010, 500_000, 105, 1, tx_multi, log_idx=0),
        _make_v3_swap_log(DUMMY_POOL_V3, 2**96 + 5, 105, 1, tx_multi, log_idx=1),
    ]
    tx_map = {
        tx_multi: {"from": "0x4444444444444444444444444444444444444444", "to": "0x5555555555555555555555555555555555555555"},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    tx_cache = {}
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_010,
        quote_block=100,
        mined_block=110,
        tx_index=2,
        tx_cache=tx_cache,
    )

    assert len(attr["intervening_events"]) == 2
    # Count eth_getTransactionByHash calls for tx_multi
    tx_calls = [
        c for c in client.recorded_calls
        if c[0] == "eth_getTransactionByHash" and c[1][0].lower() == tx_multi
    ]
    assert len(tx_calls) == 1
    assert tx_multi in tx_cache


# ---------------------------------------------------------------------------
# Test 17: Competitor Address Case-Insensitivity
# ---------------------------------------------------------------------------
def test_competitor_case_insensitivity():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_comp = "0x" + "44" * 32
    # Passed with uppercase letters in competitor list
    competitor_input = "0x2B833798B5F8988583BD3AFF2AA1A88CBE9206BF"

    # Chain returns lowercase
    logs = [_make_sync_log(DUMMY_POOL_V2, 500_010, 500_000, 105, 1, tx_comp)]
    tx_map = {
        tx_comp: {"from": competitor_input.lower(), "to": "0x9999999999999999999999999999999999999999"},
    }

    client = FakeRpcClient(txs=tx_map, logs=logs)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_010,
        quote_block=100,
        mined_block=110,
        tx_index=2,
        competitors=[competitor_input],
    )

    assert attr["attribution"] == ATTR_EATEN_BY_COMPETITOR
    assert attr["intervening_events"][0]["is_competitor"] is True


# ---------------------------------------------------------------------------
# Test 18: guard_matches_quote_state (True and False)
# ---------------------------------------------------------------------------
def test_guard_matches_quote_state_true_and_false():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)
    # guard 0: lo = 500_000

    tx_quote = "0x" + "55" * 32

    # Case 1: Prior state in quote window exactly matches lo (500_000) -> true
    logs_true = [_make_sync_log(DUMMY_POOL_V2, 500_000, 500_000, 95, 0, tx_quote)]
    client_true = FakeRpcClient(txs={}, logs=logs_true)
    attr_true = attribute_intervening_events(
        client=client_true,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=105,
        tx_index=2,
    )
    assert attr_true["guard_matches_quote_state"] == "true"

    # Case 2: Prior state differs from guard (490_000 != 500_000) -> false
    logs_false = [_make_sync_log(DUMMY_POOL_V2, 490_000, 500_000, 95, 0, tx_quote)]
    client_false = FakeRpcClient(txs={}, logs=logs_false)
    attr_false = attribute_intervening_events(
        client=client_false,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=105,
        tx_index=2,
    )
    assert attr_false["guard_matches_quote_state"] == "false"


# ---------------------------------------------------------------------------
# Test 19: observed_matches_last_event Check
# ---------------------------------------------------------------------------
def test_observed_matches_last_event():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_ev1 = "0x" + "66" * 32
    tx_ev2 = "0x" + "77" * 32

    # Event 1 (block 102): r0 = 500_010
    # Event 2 (block 104): r0 = 500_020 (latest prior to our tx)
    logs = [
        _make_sync_log(DUMMY_POOL_V2, 500_010, 500_000, 102, 1, tx_ev1),
        _make_sync_log(DUMMY_POOL_V2, 500_020, 500_000, 104, 1, tx_ev2),
    ]
    tx_map = {
        tx_ev1: {"from": "0x1111111111111111111111111111111111111111", "to": DUMMY_POOL_V2.lower()},
        tx_ev2: {"from": "0x2222222222222222222222222222222222222222", "to": DUMMY_POOL_V2.lower()},
    }

    # Case A: observed == 500_020 -> matches last event -> "true"
    client_match = FakeRpcClient(txs=tx_map, logs=logs)
    attr_match = attribute_intervening_events(
        client=client_match,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_020,
        quote_block=100,
        mined_block=105,
        tx_index=2,
    )
    assert attr_match["observed_matches_last_event"] == "true"

    # Case B: observed == 500_010 (stale, matches ev1 not ev2) -> "false"
    client_mismatch = FakeRpcClient(txs=tx_map, logs=logs)
    attr_mismatch = attribute_intervening_events(
        client=client_mismatch,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_010,
        quote_block=100,
        mined_block=105,
        tx_index=2,
    )
    assert attr_mismatch["observed_matches_last_event"] == "false"


# ---------------------------------------------------------------------------
# Test 20: Range Truncation (>50 Blocks)
# ---------------------------------------------------------------------------
def test_range_truncated():
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    recorded_filters: List[Dict[str, Any]] = []

    def logs_handler(filt: Dict[str, Any]) -> List[Dict[str, Any]]:
        recorded_filters.append(filt)
        return []

    client = FakeRpcClient(logs_handler=logs_handler)

    # quote_block = 100, mined_block = 160 (span = 60 > 50)
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=160,
        tx_index=1,
    )

    assert attr["range_truncated"] is True
    assert attr["range_status"] == "RANGE_TRUNCATED"

    # Intervening log query is the second call (first was quote state query)
    assert len(recorded_filters) == 2
    intervening_filt = recorded_filters[1]
    # Truncated from_block = 160 - 49 = 111 (0x6f)
    assert intervening_filt["fromBlock"] == hex(111)
    assert intervening_filt["toBlock"] == hex(160)


# ---------------------------------------------------------------------------
# Test 21: Endpoint Mutual Exclusivity and HTTPS Validation
# ---------------------------------------------------------------------------
def test_endpoint_mutual_exclusivity_and_https(tmp_path: Path):
    from tools.live.analyze_v2_skips import main

    run_dir = tmp_path / "run_ep"
    run_dir.mkdir()
    state_dir = tmp_path / "state_ep"
    state_dir.mkdir()
    out_dir = tmp_path / "out_ep"
    secrets_file = tmp_path / ".env.test"
    secrets_file.write_text("RH_SHADOW_RPC_HTTP_URL=https://rpc.example.internal\n", encoding="utf-8")

    # 1. Both provided -> error
    with pytest.raises(SystemExit) as exc1:
        main([
            "--run-dirs", str(run_dir),
            "--state-dir", str(state_dir),
            "--secrets-file", str(secrets_file),
            "--rpc-url", "https://rpc.example.internal",
            "--out", str(out_dir),
        ])
    assert exc1.value.code != 0

    # 2. Neither provided -> error
    with pytest.raises(SystemExit) as exc2:
        main([
            "--run-dirs", str(run_dir),
            "--state-dir", str(state_dir),
            "--out", str(out_dir),
        ])
    assert exc2.value.code != 0

    # 3. HTTP instead of HTTPS -> error
    with pytest.raises(SystemExit) as exc3:
        main([
            "--run-dirs", str(run_dir),
            "--state-dir", str(state_dir),
            "--rpc-url", "http://insecure-rpc.example.internal",
            "--out", str(out_dir),
        ])
    assert exc3.value.code != 0

    # 4. In analyze_skips directly
    with pytest.raises(ValueError, match="Must specify either --rpc-url or --secrets-file"):
        analyze_skips(
            run_dirs=[run_dir],
            state_dir=state_dir,
            secrets_file=secrets_file,
            rpc_url="https://valid.example.com",
            out_dir=out_dir,
        )


# ---------------------------------------------------------------------------
# Test 22: RPC URL Redaction
# ---------------------------------------------------------------------------
def test_rpc_url_redaction(tmp_path: Path):
    run_dir = tmp_path / "run_redact"
    run_dir.mkdir()
    state_dir = tmp_path / "state_redact"
    state_dir.mkdir()
    out_dir = tmp_path / "out_redact"

    sensitive_rpc_url = "https://sensitiveuser:supersecretpass12345@rpc.example.com/node"

    fake_client = FakeRpcClient(endpoint_url=sensitive_rpc_url)

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=None,
        rpc_url=sensitive_rpc_url,
        out_dir=out_dir,
        rpc_client_override=fake_client,
    )

    skips_file = out_dir / "skips.jsonl"
    summary_file = out_dir / "summary.md"

    summary_text = summary_file.read_text(encoding="utf-8")
    assert "supersecretpass12345" not in summary_text
    assert sensitive_rpc_url not in summary_text
    if skips_file.is_file() and skips_file.stat().st_size > 0:
        skips_text = skips_file.read_text(encoding="utf-8")
        assert "supersecretpass12345" not in skips_text
        assert sensitive_rpc_url not in skips_text


# ---------------------------------------------------------------------------
# Test 23: --skip-unguarded-eth-call Flag
# ---------------------------------------------------------------------------
def test_skip_unguarded_eth_call_flag(tmp_path: Path):
    run_dir = tmp_path / "run_skip_sim"
    run_dir.mkdir()
    state_dir = tmp_path / "state_skip_sim"
    state_dir.mkdir()
    out_dir = tmp_path / "out_skip_sim"

    tx_h = "0x" + "88" * 32
    (run_dir / "runner_orders.jsonl").write_text(
        json.dumps({"order_id": "ord-skip-sim", "outcome": "sent", "tx_hash": tx_h}) + "\n",
        encoding="utf-8",
    )
    (run_dir / "simulate.jsonl").write_text(
        json.dumps({"order_id": "ord-skip-sim", "quote_block": 100}) + "\n",
        encoding="utf-8",
    )

    calldata, _, _ = _build_test_guarded_calldata()
    tx_map = {tx_h: {"hash": tx_h, "from": DUMMY_SIGNER, "to": DUMMY_EXECUTOR, "input": calldata}}
    receipts_map = {
        tx_h: {
            "blockNumber": hex(105),
            "transactionIndex": "0x1",
            "logs": [_build_arb_skipped_log(0, 500_010)],
        }
    }

    fake_client = FakeRpcClient(txs=tx_map, receipts=receipts_map, calls={})

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=None,
        rpc_url="https://fake.rpc.internal",
        out_dir=out_dir,
        skip_unguarded_eth_call=True,
        rpc_client_override=fake_client,
    )

    assert len(skips) == 1
    assert skips[0]["unguarded_sim_class"] == "SKIPPED"
    assert "skipped via --skip-unguarded-eth-call" in skips[0]["unguarded_sim_reason"]

    # Verify no eth_call was executed
    eth_calls = [c for c in fake_client.recorded_calls if c[0] == "eth_call"]
    assert len(eth_calls) == 0


# ---------------------------------------------------------------------------
# Test 24: Comprehensive Summary Report Format
# ---------------------------------------------------------------------------
def test_summary_content_comprehensive(tmp_path: Path):
    redactor = SecretRedactor()

    # Create dummy records covering different attributions and delays
    records = [
        {
            "order_id": "ord-1",
            "abs_rel_diff": 0.00005,
            "rel_diff_bucket": "<0.01%",
            "block_delay": 1,
            "unguarded_sim_class": OK_PROFIT,
            "attribution": ATTR_EATEN_BY_COMPETITOR,
            "guard_matches_quote_state": "true",
        },
        {
            "order_id": "ord-2",
            "abs_rel_diff": 0.005,
            "rel_diff_bucket": "0.1-1%",
            "block_delay": 2,
            "unguarded_sim_class": REVERT_MIN_PROFIT,
            "attribution": ATTR_UNRELATED_SWAPS_ONLY,
            "guard_matches_quote_state": "false",
        },
    ]

    rpc_method_counts = {
        "eth_getTransactionByHash": 10,
        "eth_getTransactionReceipt": 2,
        "eth_getLogs": 4,
        "eth_call": 2,
    }

    summary = generate_summary_md(records, redactor, rpc_calls_by_method=rpc_method_counts)

    # 1. Status and counts
    assert "DEGENERATE (n = 2 < 20)" in summary
    assert "- **总空操作交易数**: 2" in summary

    # 2. Attribution table
    assert "## 4. 中间事件归因分布 (Attribution)" in summary
    assert "| EATEN_BY_COMPETITOR | 1 | 50.0% |" in summary
    assert "| UNRELATED_SWAPS_ONLY | 1 | 50.0% |" in summary
    assert "| EATEN_BY_OTHER_ARB | 0 | 0.0% |" in summary

    # 3. Attribution x Delay table
    assert "## 5. 归因 × 落块距离交叉表" in summary
    assert "| EATEN_BY_COMPETITOR | 1 | 1 | 0 | 0 | 0 | 0 |" in summary

    # 4. guard_matches_quote_state table
    assert "## 6. 报价时链上状态与守卫匹配分布 (guard_matches_quote_state)" in summary
    assert "| true | 1 | 50.0% |" in summary
    assert "| false | 1 | 50.0% |" in summary

    # 5. RPC method counts
    assert "## 7. RPC 调用统计 (按方法)" in summary
    assert "| `eth_getTransactionByHash` | 10 |" in summary
    assert "| `eth_getLogs` | 4 |" in summary
    assert "| **总计** | **18** |" in summary

    # 6. Dynamic conclusion sentence (handling 0s and non-0s)
    assert "1 笔被对手吃掉" in summary
    assert "0 笔被其他套利吃掉" in summary
    assert "1 笔仅被无关 swap 改动" in summary
    assert "0 笔无中间事件" in summary


# ---------------------------------------------------------------------------
# Test 25: V4 Pool Intermediate Event Attribution
# ---------------------------------------------------------------------------
def test_attribute_v4_pool_intermediate_event():
    from tools.live.arbplan import POOL_MANAGER, LegSpec, encode_execute_arb_guarded
    from Crypto.Hash import keccak
    import eth_abi

    leg_a = LegSpec(kind="v2", pool=DUMMY_POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(
        kind="v4",
        token0=DUMMY_TOKEN_QUOTE,
        token1=DUMMY_TOKEN_BASE,
        fee=3000,
        tick_spacing=60,
    ).encode()

    plan = ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=DUMMY_TOKEN_QUOTE,
        token_base=DUMMY_TOKEN_BASE,
        direction=0,
        amount_in=1_000_000,
        min_profit=50_000,
        deadline=1_900_000_000,
        max_block_number=80_000_000,
    )

    key_tuple = (DUMMY_TOKEN_QUOTE, DUMMY_TOKEN_BASE, 3000, 60, "0x0000000000000000000000000000000000000000")
    key_bytes = eth_abi.encode(["address", "address", "uint24", "int24", "address"], key_tuple)
    k = keccak.new(digest_bits=256)
    k.update(key_bytes)
    v4_pool_id = "0x" + k.hexdigest().lower()

    guard_v4 = PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=2**96, hi=2**96)
    calldata = encode_execute_arb_guarded(plan, [guard_v4])
    decoded = decode_execute_arb_guarded_calldata(calldata)

    tx_v4 = "0x" + "99" * 32
    # V4 Swap event on POOL_MANAGER with topics[1] = v4_pool_id
    sqrt_p = 2**96 + 100
    v4_data = (
        (0).to_bytes(32, "big").hex()  # amount0
        + (0).to_bytes(32, "big").hex()  # amount1
        + sqrt_p.to_bytes(32, "big").hex()  # sqrtPriceX96
        + (1000).to_bytes(32, "big").hex()  # liquidity
        + (0).to_bytes(32, "big").hex()  # tick
        + (3000).to_bytes(32, "big").hex()  # fee
    )
    v4_log = {
        "address": POOL_MANAGER.lower(),
        "topics": [V4_SWAP_TOPIC, v4_pool_id, "0x" + "00"*12 + DUMMY_SIGNER[2:].lower()],
        "data": "0x" + v4_data,
        "blockNumber": hex(105),
        "transactionIndex": hex(1),
        "transactionHash": tx_v4,
        "logIndex": hex(0),
    }

    tx_map = {
        tx_v4: {"from": DEFAULT_COMPETITOR.lower(), "to": POOL_MANAGER.lower()},
    }

    client = FakeRpcClient(txs=tx_map, logs=[v4_log])
    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=sqrt_p,
        quote_block=100,
        mined_block=110,
        tx_index=2,
    )

    assert attr["attribution"] == ATTR_EATEN_BY_COMPETITOR
    assert attr["failed_guard_pool"] == f"{POOL_MANAGER.lower()}:{v4_pool_id}"
    assert attr["observed_matches_last_event"] == "true"
    assert len(attr["intervening_events"]) == 1
    assert attr["intervening_events"][0]["event_name"] == "Swap"


# ---------------------------------------------------------------------------
# Test 26: Defect 1 - Deviation calculation distinguishes s0 baseline from guard_lo
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
def test_compute_guard_deviation_vs_s0_distinguishes_old_and_new():
    """
    Verifies Defect 1:
    In #4 (lr-ENG_winv2-68-2121c5c25a), guard.lo is the favorable boundary (-500 bps).
    Legacy baseline against guard.lo inflated deviation to +6.39% (+6.4%).
    New baseline against inferred s0 gives +1.073% (+1.07%).
    Direction unknown marks s0_source='ambiguous' and rel_diff_vs_s0=None.
    """
    # Exact #4 bounds and observed sqrtPrice
    guard_no_s0 = {
        "kind": 3,
        "target": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "poolId": "0x7aebd80541bfaaf23dbb6e99ce13d4d31c1a84c91414f971eadbff7db5f85995",
        "lo": 27372990643261052034531,
        "hi": 28124245236852135164382,
    }
    observed = 28234394541242086964703

    # 1. Direction unknown -> ambiguous (rel_diff_vs_s0=None, does not guess)
    dev_ambig = compute_guard_deviation(guard_no_s0, observed)
    assert dev_ambig.price_rel_diff is not None
    assert pytest.approx(dev_ambig.price_rel_diff, abs=1e-4) == 0.06393
    assert dev_ambig.rel_diff_vs_s0 is None
    assert dev_ambig.s0_source == "ambiguous"
    assert dev_ambig.s0 == 0

    # 2. Cheap leg (#4, zero_for_one=False) -> low-side favorable -> rel_diff_vs_s0 ≈ +1.07%
    dev = compute_guard_deviation(guard_no_s0, observed, zero_for_one=False)
    assert dev.price_rel_diff is not None
    assert pytest.approx(dev.price_rel_diff, abs=1e-4) == 0.06393
    assert dev.rel_diff_vs_s0 is not None
    assert pytest.approx(dev.rel_diff_vs_s0, abs=1e-4) == 0.01073
    assert dev.s0_source == "inferred_center"
    assert dev.s0 == 28084095831815316330345

    # 3. When s0 is explicitly provided (e.g. from plan)
    guard_with_s0 = dict(guard_no_s0, s0=28084095831815316330345)
    dev_plan = compute_guard_deviation(guard_with_s0, observed)
    assert pytest.approx(dev_plan.rel_diff_vs_s0, abs=1e-4) == 0.01073
    assert dev_plan.s0_source == "plan"


def test_guard_s0_expensive_and_cheap_legs_fixture():
    """
    Verifies s0 inference on real fixture order lr-ENG_winv2-115-3704833a72:
    - guard_index=1, kind=3, lo=28588956650245909324017, hi=29361730612686820098308, observed=28565251774435020463942.
    - Resolves expensive leg (upper edge favorable): s0 = hi / sqrt(1.05) ≈ 28654.1e18, deviation ≈ -0.6%.
    - Resolves cheap leg (#4 lr-ENG_winv2-68-2121c5c25a: guard_index 0): deviation ≈ +1.07%.
    - Unknown direction -> ambiguous.
    """
    from Crypto.Hash import keccak
    import eth_abi

    # Construct two-leg arb plan:
    # legA: V3 pool (DUMMY_POOL_V3)
    # legB: V4 pool (currency0=DUMMY_TOKEN_QUOTE)
    # direction=0:
    # legA is secondLeg (tokenBase -> tokenQuote). token_in = tokenBase.
    # token0 = min(quote, base) = quote. token_in != token0 -> zero_for_one is False (cheap leg).
    # legB is firstLeg (tokenQuote -> tokenBase). token_in = tokenQuote.
    # currency0 = tokenQuote. token_in == currency0 -> zero_for_one is True (expensive leg).
    leg_a = LegSpec(kind="v3", pool=DUMMY_POOL_V3).encode()

    key_tuple = (DUMMY_TOKEN_QUOTE, DUMMY_TOKEN_BASE, 3000, 60, "0x0000000000000000000000000000000000000000")
    key_bytes = eth_abi.encode(["address", "address", "uint24", "int24", "address"], key_tuple)
    k = keccak.new(digest_bits=256)
    k.update(key_bytes)
    v4_pool_id = "0x" + k.hexdigest().lower()

    leg_b = LegSpec(
        kind="v4",
        token0=DUMMY_TOKEN_QUOTE,
        token1=DUMMY_TOKEN_BASE,
        fee=3000,
        tick_spacing=60,
    ).encode()

    plan = ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=DUMMY_TOKEN_QUOTE,
        token_base=DUMMY_TOKEN_BASE,
        direction=0,
        amount_in=1_000_000,
        min_profit=10_000,
        deadline=1_900_000_000,
        max_block_number=80_000_000,
    )

    # #115 expensive leg parameters
    lo_exp = 28588956650245909324017
    hi_exp = 29361730612686820098308
    obs_exp = 28565251774435020463942

    # #4 cheap leg parameters
    lo_chp = 27372990643261052034531
    hi_chp = 28124245236852135164382
    obs_chp = 28234394541242086964703

    guard0 = PoolGuard(kind=2, target=DUMMY_POOL_V3, lo=lo_chp, hi=hi_chp)
    guard1 = PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=lo_exp, hi=hi_exp)

    calldata = encode_execute_arb_guarded(plan, [guard0, guard1])
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # Expensive leg at guard_index 1:
    dev_exp = compute_guard_deviation(decoded["guards"][1], obs_exp, plan=decoded, guard_index=1)
    s0_exp_expected = math.isqrt((hi_exp * hi_exp * 10000) // 10500)
    assert dev_exp.s0 == s0_exp_expected
    assert dev_exp.s0 == 28654115046816247536788
    assert dev_exp.s0_source == "inferred_center"
    # Price relative deviation against s0 ≈ -0.62% (vs -5.16% under legacy wrong interpretation)
    assert pytest.approx(dev_exp.rel_diff_vs_s0, abs=1e-4) == -0.00619
    assert abs(dev_exp.rel_diff_vs_s0 - (-0.0516)) > 0.04

    # Cheap leg at guard_index 0:
    dev_chp = compute_guard_deviation(decoded["guards"][0], obs_chp, plan=decoded, guard_index=0)
    s0_chp_expected = math.isqrt((lo_chp * lo_chp * 10000) // 9500)
    assert dev_chp.s0 == s0_chp_expected
    assert dev_chp.s0 == 28084095831815316330345
    assert dev_chp.s0_source == "inferred_center"
    assert pytest.approx(dev_chp.rel_diff_vs_s0, abs=1e-4) == 0.01073

    # Direction unknown -> ambiguous
    dev_ambig = compute_guard_deviation(decoded["guards"][1], obs_exp)
    assert dev_ambig.s0_source == "ambiguous"
    assert dev_ambig.rel_diff_vs_s0 is None
    assert dev_ambig.s0 == 0


def test_guard_direction_resolution_and_v2_favorable_sides():
    """Verifies V2 and V3/V4 favorable edge resolution and direction determination."""
    from tools.live.analyze_v2_skips import determine_favorable_side, infer_guard_s0

    # V3 / V4 sqrtPrice
    assert determine_favorable_side(kind=2, zero_for_one=True) == "hi"
    assert determine_favorable_side(kind=2, zero_for_one=False) == "lo"
    assert determine_favorable_side(kind=3, zero_for_one=True) == "hi"
    assert determine_favorable_side(kind=3, zero_for_one=False) == "lo"

    # V2 reserves
    assert determine_favorable_side(kind=1, zero_for_one=True, which=0) == "lo"
    assert determine_favorable_side(kind=1, zero_for_one=True, which=1) == "hi"
    assert determine_favorable_side(kind=1, zero_for_one=False, which=0) == "hi"
    assert determine_favorable_side(kind=1, zero_for_one=False, which=1) == "lo"

    # Unknown direction
    assert determine_favorable_side(kind=1, zero_for_one=None) is None
    assert determine_favorable_side(kind=2, zero_for_one=None) is None

    # V2 reverse-calculations
    g_v2 = {"kind": 1, "lo": 1000000, "hi": 1050000, "which": 0}
    # zero_for_one=True, which=0 -> lo favorable: s0 = isqrt(lo^2 * 10500 // 10000)
    s0_v2_lo, src_lo = infer_guard_s0(g_v2, zero_for_one=True)
    assert src_lo == "inferred_center"
    assert s0_v2_lo == math.isqrt((1000000**2 * 10500) // 10000)

    # zero_for_one=False, which=0 -> hi favorable: s0 = isqrt(hi^2 * 10000 // 10500)
    s0_v2_hi, src_hi = infer_guard_s0(g_v2, zero_for_one=False)
    assert src_hi == "inferred_center"
    assert s0_v2_hi == math.isqrt((1050000**2 * 10000) // 10500)


def test_summary_percentiles_use_rel_diff_vs_s0_new_gauge():
    """Verifies that summary.md percentiles use rel_diff_vs_s0 rather than abs_rel_diff and excludes ambiguous."""
    redactor = SecretRedactor()
    records = [
        {
            "order_id": "ord-gauge-1",
            "abs_rel_diff": 0.06393,      # Legacy: 6.39%
            "rel_diff_vs_s0": 0.01073,    # New: 1.07%
            "s0_source": "inferred_center",
            "rel_diff_bucket": ">1%",
            "block_delay": 3,
            "unguarded_sim_class": OK_PROFIT,
            "attribution": ATTR_UNRELATED_SWAPS_ONLY,
            "guard_matches_quote_state": "true",
        },
        {
            "order_id": "ord-gauge-2",
            "abs_rel_diff": 0.1710,       # Legacy: 17.1%
            "rel_diff_vs_s0": 0.1130,     # New: 11.3%
            "s0_source": "inferred_center",
            "rel_diff_bucket": ">1%",
            "block_delay": 3,
            "unguarded_sim_class": OK_PROFIT,
            "attribution": ATTR_UNRELATED_SWAPS_ONLY,
            "guard_matches_quote_state": "true",
        },
        {
            "order_id": "ord-gauge-ambig",
            "abs_rel_diff": 0.50,         # Outlier legacy
            "rel_diff_vs_s0": None,       # Ambiguous excluded
            "s0_source": "ambiguous",
            "rel_diff_bucket": ">1%",
            "block_delay": 3,
            "unguarded_sim_class": OK_PROFIT,
            "attribution": ATTR_UNRELATED_SWAPS_ONLY,
            "guard_matches_quote_state": "false",
        },
    ]

    summary = generate_summary_md(records, redactor)
    # p50 with new gauge (excluding ambiguous): (1.073% + 11.30%) / 2 = 6.1865%
    # If ambiguous was included, p50 would be different
    assert "6.1865%" in summary
    assert "11.7465%" not in summary


# ---------------------------------------------------------------------------
# Test 27: Defect 2 - guard_matches_quote_state compares with s0 (tolerance 1e-9)
# ---------------------------------------------------------------------------
def test_guard_matches_quote_state_with_s0_distinguishes_old_and_new():
    """
    Verifies Defect 2:
    Comparing on-chain state with guard_lo is false under ranged guards.
    Comparing with s0 (relative tolerance 1e-9) yields true when state matches s0.
    Distinguishes true, false, and unknown.
    """
    from tools.live.arbplan import POOL_MANAGER, LegSpec, encode_execute_arb_guarded
    from Crypto.Hash import keccak
    import eth_abi

    leg_a = LegSpec(kind="v2", pool=DUMMY_POOL_V2, fee_bps=30).encode()
    leg_b = LegSpec(
        kind="v4",
        token0=DUMMY_TOKEN_QUOTE,
        token1=DUMMY_TOKEN_BASE,
        fee=3000,
        tick_spacing=60,
    ).encode()

    plan = ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=DUMMY_TOKEN_QUOTE,
        token_base=DUMMY_TOKEN_BASE,
        direction=0,
        amount_in=1_000_000,
        min_profit=50_000,
        deadline=1_900_000_000,
        max_block_number=80_000_000,
    )
    key_tuple = (DUMMY_TOKEN_QUOTE, DUMMY_TOKEN_BASE, 3000, 60, "0x0000000000000000000000000000000000000000")
    key_bytes = eth_abi.encode(["address", "address", "uint24", "int24", "address"], key_tuple)
    k = keccak.new(digest_bits=256)
    k.update(key_bytes)
    v4_pool_id = "0x" + k.hexdigest().lower()

    # Ranged guard: lo != hi. s0 is center:
    lo = 27372990643261052034531
    hi = 28124245236852135164382
    s0 = 28084095831815316330345

    guard_v4 = PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=lo, hi=hi)
    calldata = encode_execute_arb_guarded(plan, [guard_v4])
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # Helper to construct a V4 swap log at quote_block
    def make_quote_log(post_sqrt: int) -> Dict[str, Any]:
        v4_data = (
            (0).to_bytes(32, "big").hex()
            + (0).to_bytes(32, "big").hex()
            + post_sqrt.to_bytes(32, "big").hex()
            + (1000).to_bytes(32, "big").hex()
            + (0).to_bytes(32, "big").hex()
            + (3000).to_bytes(32, "big").hex()
        )
        return {
            "address": POOL_MANAGER.lower(),
            "topics": [V4_SWAP_TOPIC, v4_pool_id, "0x" + "00"*12 + DUMMY_SIGNER[2:].lower()],
            "data": "0x" + v4_data,
            "blockNumber": hex(100),
            "transactionIndex": hex(1),
            "transactionHash": "0x" + "11"*32,
            "logIndex": hex(5),
        }

    # Case 1: On-chain state matches s0 exactly (post_sqrt == s0 != guard_lo)
    # Old logic: post_sqrt == guard_lo -> False!
    # New logic: abs(post_sqrt - s0)/s0 <= 1e-9 -> True!
    client_match = FakeRpcClient(logs=[make_quote_log(s0)])
    attr_match = attribute_intervening_events(
        client=client_match,
        decoded_plan=decoded,
        guard_idx=0,
        observed=s0,
        quote_block=100,
        mined_block=105,
        tx_index=1,
    )
    assert attr_match["guard_matches_quote_state"] == "true"

    # Case 2: On-chain state matches within 1e-9 tolerance
    close_s0 = s0 + int(s0 * 5e-10)
    client_close = FakeRpcClient(logs=[make_quote_log(close_s0)])
    attr_close = attribute_intervening_events(
        client=client_close,
        decoded_plan=decoded,
        guard_idx=0,
        observed=s0,
        quote_block=100,
        mined_block=105,
        tx_index=1,
    )
    assert attr_close["guard_matches_quote_state"] == "true"

    # Case 3: On-chain state deviates significantly (e.g. 1e-7 relative difference)
    deviated_s0 = s0 + int(s0 * 1e-6)
    client_dev = FakeRpcClient(logs=[make_quote_log(deviated_s0)])
    attr_dev = attribute_intervening_events(
        client=client_dev,
        decoded_plan=decoded,
        guard_idx=0,
        observed=s0,
        quote_block=100,
        mined_block=105,
        tx_index=1,
    )
    assert attr_dev["guard_matches_quote_state"] == "false"

    # Case 4: No logs found -> "unknown"
    client_no_log = FakeRpcClient(logs=[])
    attr_no_log = attribute_intervening_events(
        client=client_no_log,
        decoded_plan=decoded,
        guard_idx=0,
        observed=s0,
        quote_block=100,
        mined_block=105,
        tx_index=1,
    )
    assert attr_no_log["guard_matches_quote_state"] == "unknown"


# ---------------------------------------------------------------------------
# Test 28: Defect 3 - Intermediate event range includes quote_block
# ---------------------------------------------------------------------------
def test_intervening_events_includes_quote_block_distinguishes_old_and_new():
    """
    Verifies Defect 3:
    Events occurring within quote_block with logIndex > trigger_log_index are captured.
    In legacy code, from_block = quote_block + 1 dropped all events in quote_block,
    causing spurious NO_INTERVENING_EVENTS classifications.
    Events with logIndex <= trigger_log_index inside quote_block are properly ignored.
    """
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # quote_block = 100, mined_block = 102
    # Trigger logIndex = 68 (encoded in order_id lr-ENG_winv2-68-xxx)
    tx_early = "0x" + "aa"*32
    tx_late = "0x" + "bb"*32

    # Event in quote_block with logIndex 50 <= 68 (should be filtered out)
    log_early = {
        "address": DUMMY_POOL_V2.lower(),
        "topics": [V2_SWAP_TOPIC],
        "data": "0x" + "00"*128,
        "blockNumber": hex(100),
        "transactionIndex": hex(1),
        "transactionHash": tx_early,
        "logIndex": hex(50),
    }

    # Late event in quote_block with logIndex 80 > 68 (must be captured)
    log_late = {
        "address": DUMMY_POOL_V2.lower(),
        "topics": [V2_SWAP_TOPIC],
        "data": "0x" + "00"*128,
        "blockNumber": hex(100),
        "transactionIndex": hex(2),
        "transactionHash": tx_late,
        "logIndex": hex(80),
    }

    client = FakeRpcClient(
        txs={
            tx_early: {"from": "0x1111", "to": "0x2222"},
            tx_late: {"from": "0x3333", "to": "0x4444"},
        },
        logs=[log_early, log_late],
    )

    attr = attribute_intervening_events(
        client=client,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=102,
        tx_index=5,
        order_id="lr-ENG_winv2-68-2121c5c25a",
    )

    # Under new logic: log_late is captured -> NOT NO_INTERVENING_EVENTS!
    assert attr["attribution"] != ATTR_NO_INTERVENING_EVENTS
    assert attr["attribution"] == ATTR_UNRELATED_SWAPS_ONLY
    assert len(attr["intervening_events"]) == 1
    assert attr["intervening_events"][0]["tx_hash"] == tx_late
    assert attr["intervening_events"][0]["block"] == 100


# ---------------------------------------------------------------------------
# Test 29: Defect 3 - Attribution counts tx touching any plan pool
# ---------------------------------------------------------------------------
def test_attribution_touches_any_plan_pool_distinguishes_old_and_new():
    """
    Verifies Defect 3 attribution logic:
    A transaction touching ANY plan pool is counted, not just failed_guard_pool.
    Touching >= 2 plan pools classifies as EATEN_BY_OTHER_ARB.
    """
    calldata, plan, guards = _build_test_guarded_calldata()
    decoded = decode_execute_arb_guarded_calldata(calldata)

    # Guard 0 is on DUMMY_POOL_V2.
    # An intermediate transaction touches ONLY DUMMY_POOL_V3 (the other plan leg).
    tx_arb = "0x" + "cc"*32
    log_v3 = {
        "address": DUMMY_POOL_V3.lower(),
        "topics": [V3_SWAP_TOPIC_UNISWAP],
        "data": "0x" + "00"*192,
        "blockNumber": hex(101),
        "transactionIndex": hex(1),
        "transactionHash": tx_arb,
        "logIndex": hex(1),
    }

    client_single = FakeRpcClient(
        txs={tx_arb: {"from": "0x9999", "to": "0x8888"}},
        logs=[log_v3],
    )

    attr_single = attribute_intervening_events(
        client=client_single,
        decoded_plan=decoded,
        guard_idx=0,  # failed guard is pool V2
        observed=500_000,
        quote_block=100,
        mined_block=102,
        tx_index=5,
    )
    # Under new logic: touching V3 is counted as intervening -> UNRELATED_SWAPS_ONLY (1 plan pool)
    # Under old logic: since it did not touch V2 (failed_guard_pool), it was NO_INTERVENING_EVENTS!
    assert attr_single["attribution"] == ATTR_UNRELATED_SWAPS_ONLY

    # Now if the transaction touches BOTH plan pools (>= 2 plan pools) -> EATEN_BY_OTHER_ARB
    log_v2 = {
        "address": DUMMY_POOL_V2.lower(),
        "topics": [V2_SWAP_TOPIC],
        "data": "0x" + "00"*128,
        "blockNumber": hex(101),
        "transactionIndex": hex(1),
        "transactionHash": tx_arb,
        "logIndex": hex(2),
    }

    client_multi = FakeRpcClient(
        txs={tx_arb: {"from": "0x9999", "to": "0x8888"}},
        logs=[log_v3, log_v2],
    )
    attr_multi = attribute_intervening_events(
        client=client_multi,
        decoded_plan=decoded,
        guard_idx=0,
        observed=500_000,
        quote_block=100,
        mined_block=102,
        tx_index=5,
    )
    assert attr_multi["attribution"] == ATTR_EATEN_BY_OTHER_ARB


# ---------------------------------------------------------------------------
# Test 30: End-to-End Offline Fixture for #4 (lr-ENG_winv2-68-2121c5c25a)
# ---------------------------------------------------------------------------
def test_offline_fixture_order4_end_to_end(tmp_path: Path):
    """
    Offline end-to-end fixture replicating #4 (lr-ENG_winv2-68-2121c5c25a):
    - Asserts rel_diff_vs_s0 ≈ +1.07% (vs legacy price_rel_diff ≈ +6.39%).
    - Asserts interval includes late V4 swap in quote_block (logIndex 80 > 68),
      so attribution is NO LONGER NO_INTERVENING_EVENTS.
    - Tests deduplication of touched_pools.
    """
    from tools.live.arbplan import POOL_MANAGER, LegSpec, encode_execute_arb_guarded
    from Crypto.Hash import keccak
    import eth_abi

    run_dir = tmp_path / "run_order4"
    run_dir.mkdir()
    state_dir = tmp_path / "state_order4"
    state_dir.mkdir()
    out_dir = tmp_path / "out_order4"

    order_id = "lr-ENG_winv2-68-2121c5c25a"
    tx_hash = "0x00925ba83def1769866f62fae47ffe5c960eb51ff4d913b5fd48a576955cc543"
    quote_block = 79230496
    mined_block = 79230499

    (run_dir / "runner_orders.jsonl").write_text(
        json.dumps({"order_id": order_id, "outcome": "sent", "tx_hash": tx_hash}) + "\n"
        + json.dumps({"order_id": order_id, "outcome": "settled", "result": "skipped_onchain"}) + "\n",
        encoding="utf-8",
    )
    (run_dir / "simulate.jsonl").write_text(
        json.dumps({"order_id": order_id, "quote_block": quote_block}) + "\n",
        encoding="utf-8",
    )

    # Leg A: V4 pool 0x7aebd80541bfaaf23dbb6e99ce13d4d31c1a84c91414f971eadbff7db5f85995
    # Leg B: V3 pool DUMMY_POOL_V3
    key_tuple = (DUMMY_TOKEN_QUOTE, DUMMY_TOKEN_BASE, 3000, 60, "0x0000000000000000000000000000000000000000")
    key_bytes = eth_abi.encode(["address", "address", "uint24", "int24", "address"], key_tuple)
    k = keccak.new(digest_bits=256)
    k.update(key_bytes)
    v4_pool_id = "0x" + k.hexdigest().lower()

    leg_a = LegSpec(
        kind="v4",
        token0=DUMMY_TOKEN_QUOTE,
        token1=DUMMY_TOKEN_BASE,
        fee=3000,
        tick_spacing=60,
    ).encode()
    leg_b = LegSpec(kind="v3", pool=DUMMY_POOL_V3).encode()

    plan = ArbPlan(
        leg_a=leg_a,
        leg_b=leg_b,
        token_quote=DUMMY_TOKEN_QUOTE,
        token_base=DUMMY_TOKEN_BASE,
        direction=0,
        amount_in=25_000_000,
        min_profit=96_698,
        deadline=1_900_000_000,
        max_block_number=80_000_000,
    )

    # #4 guard values
    lo = 27372990643261052034531
    hi = 28124245236852135164382
    observed = 28234394541242086964703
    guard0 = PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=lo, hi=hi)
    calldata = encode_execute_arb_guarded(plan, [guard0])

    # Receipt for order tx: ArbSkipped event with guard_index 0, observed
    receipts_map = {
        tx_hash: {
            "blockNumber": hex(mined_block),
            "transactionIndex": hex(8),
            "logs": [_build_arb_skipped_log(0, observed)],
        }
    }
    tx_map = {
        tx_hash: {"hash": tx_hash, "from": DUMMY_SIGNER, "to": DUMMY_EXECUTOR, "input": calldata}
    }

    # Intervening log: Late V4 swap in quote_block with logIndex 80 > trigger li 68
    tx_interv = "0x" + "77" * 32
    tx_map[tx_interv] = {"from": "0xaaaa", "to": POOL_MANAGER.lower()}
    v4_data = (
        (0).to_bytes(32, "big").hex()
        + (0).to_bytes(32, "big").hex()
        + observed.to_bytes(32, "big").hex()
        + (1000).to_bytes(32, "big").hex()
        + (0).to_bytes(32, "big").hex()
        + (3000).to_bytes(32, "big").hex()
    )
    late_v4_log = {
        "address": POOL_MANAGER.lower(),
        "topics": [V4_SWAP_TOPIC, v4_pool_id, "0x" + "00"*12 + DUMMY_SIGNER[2:].lower()],
        "data": "0x" + v4_data,
        "blockNumber": hex(quote_block),
        "transactionIndex": hex(4),
        "transactionHash": tx_interv,
        "logIndex": hex(80),
    }

    client = FakeRpcClient(
        txs=tx_map,
        receipts=receipts_map,
        logs=[late_v4_log],
    )

    skips, summary = analyze_skips(
        run_dirs=[run_dir],
        state_dir=state_dir,
        secrets_file=None,
        rpc_url="https://fake.rpc.internal",
        out_dir=out_dir,
        skip_unguarded_eth_call=True,
        rpc_client_override=client,
    )

    assert len(skips) == 1
    rec = skips[0]

    # 1. Assert Defect 1: rel_diff_vs_s0 ≈ +1.07%, while price_rel_diff remains legacy ≈ +6.39%
    assert pytest.approx(rec["rel_diff_vs_s0"], abs=1e-4) == 0.01073
    assert pytest.approx(rec["price_rel_diff"], abs=1e-4) == 0.06393
    assert rec["s0_source"] == "inferred_center"
    assert rec["s0"] == 28084095831815316330345

    # 2. Assert Defect 3: intervening interval captured late swap in quote_block
    # so attribution is NO LONGER NO_INTERVENING_EVENTS
    assert rec["attribution"] != ATTR_NO_INTERVENING_EVENTS
    assert rec["attribution"] == ATTR_UNRELATED_SWAPS_ONLY
    assert len(rec["intervening_events"]) == 1
    assert rec["intervening_events"][0]["block"] == quote_block
    assert rec["observed_matches_last_event"] == "true"

    # 3. Assert touched_pools deduplication
    pools = rec["intervening_events"][0]["touched_pools"]
    assert len(pools) == len(set(pools))




