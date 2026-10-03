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
from typing import Any, Dict, List, Mapping, Optional, Sequence

import pytest

from tools.live.analyze_v2_skips import (
    HISTORICAL_STATE_UNAVAILABLE,
    OK_PROFIT,
    REVERT_DEADLINE,
    REVERT_MAX_BLOCK,
    REVERT_MIN_PROFIT,
    REVERT_NO_EDGE,
    REVERT_OTHER,
    RPC_ERROR,
    ReadOnlyRpcClient,
    SecretRedactor,
    analyze_skips,
    classify_unguarded_call,
    compute_guard_deviation,
    generate_summary_md,
    is_historical_state_unavailable,
    load_ledger_entries,
    parse_order_sources,
    percentile,
)
from tools.live.arbplan import ArbPlan, LegSpec, PoolGuard, encode_execute_arb_guarded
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
        txs: Mapping[str, Any],
        receipts: Mapping[str, Any],
        calls: Mapping[str, Any],
        max_calls: int = 400,
    ) -> None:
        super().__init__("http://fake-rpc.example.internal:8545/secretkey999", max_calls=max_calls)
        self.txs = dict(txs)
        self.receipts = dict(receipts)
        self.calls = dict(calls)
        self.recorded_calls: List[Tuple[str, Sequence[Any]]] = []

    def call(self, method: str, params: Sequence[Any]) -> Any:
        self.recorded_calls.append((method, list(params)))
        self.call_count += 1
        if self.call_count > self._max_calls:
            raise RuntimeError(f"Budget exceeded: {self.call_count} > {self._max_calls}")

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


