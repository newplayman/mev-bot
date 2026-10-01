#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/live/test_verify_arbplan_calldata.py -- R20-ARBPLAN-ETHCALL unit tests for
tools/live/verify_arbplan_calldata.py.

Every test here uses a FAKE RPC transport (FakeRpcClient below) or no
transport at all (dry-run / decode-only paths) -- nothing in this file ever
opens a socket. Covers, per this task's spec: the calldata decode check
(match + each mismatch shape), classification of every revert/error class,
the hard budget-cap abort (before any call is sent), --dry-run sending
nothing, and RPC URL redaction.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import tools.live.verify_arbplan_calldata as vac
from tools.exec_verify_candidates import BudgetedRpcClient, BudgetExhaustedError, TARGET_OVERRIDE_ADDR
from tools.exec0_verify_replay import OWNER_ADDR, owner_slot0_value, slot_hex
from tools.live.arbplan import ArbPlan, EXECUTE_ARB_SELECTOR, LegSpec, build_arb_plan, encode_execute_arb_calldata
from tools.shadow.provider import ProviderConfig

POOL_A = "0x" + "a1" * 20
POOL_B = "0x" + "b2" * 20
TOK_QUOTE = "0x" + "c3" * 20
TOK_BASE = "0x" + "d4" * 20

REALISTIC_L2_BLOCK = 72_524_222


def _build_plan(target_l2_block: int = REALISTIC_L2_BLOCK, amount_in: int = 1_000_000) -> ArbPlan:
    return build_arb_plan(
        leg_a=LegSpec(kind="v3", pool=POOL_A),
        leg_b=LegSpec(kind="v3", pool=POOL_B),
        token_quote=TOK_QUOTE,
        token_base=TOK_BASE,
        direction=1,
        amount_in=amount_in,
        est_net_profit_raw=1000,
        target_l2_block=target_l2_block,
        deadline=9_999_999_999,
    )


def _shadow_record(
    plan: Optional[ArbPlan] = None,
    calldata: Optional[str] = None,
    quote_block_number_used: int = REALISTIC_L2_BLOCK,
    run_id: str = "test-run",
    target_block: int = REALISTIC_L2_BLOCK,
) -> Dict[str, Any]:
    """Builds a dict shaped exactly like one ShadowOrder.to_json_line() JSON
    object, carrying real tools.live.arbplan-encoded calldata for `plan`
    (unless `calldata` overrides it, e.g. to inject a mismatch/corruption)."""
    plan = plan or _build_plan()
    real_calldata = encode_execute_arb_calldata(plan)
    return {
        "schema_version": "r16-shadow0/1.0",
        "run_id": run_id,
        "run_mode": "replay",
        "detected_at_block": target_block,
        "target_block": target_block,
        "quote_block_number_used": quote_block_number_used,
        "quote_block_ref_mode": "hash",
        "pool_cheap": POOL_A,
        "pool_expensive": POOL_B,
        "pair_token0": TOK_QUOTE,
        "pair_token1": TOK_BASE,
        "direction": plan.direction,
        "est_net_profit_usd": 1.23,
        "arb_executor_v1_calldata": calldata if calldata is not None else real_calldata,
        "arb_plan": plan.as_dict(),
        "arbplan_error": "",
    }


def _no_calldata_record(run_id: str = "no-calldata") -> Dict[str, Any]:
    return {
        "run_id": run_id,
        "run_mode": "replay",
        "target_block": REALISTIC_L2_BLOCK,
        "quote_block_number_used": REALISTIC_L2_BLOCK,
        "arb_executor_v1_calldata": "",
        "arb_plan": {},
        "arbplan_error": "ArbPlanError: NON_POSITIVE_EST_PROFIT: ...",
    }


RUNTIME_BYTECODE_FIXTURE = "0x600160005500"  # arbitrary, never actually executed by any test


class FakeRpcClient:
    """No-network fake matching tools.shadow.provider.JsonRpcHttpClient's
    call_raw(method, params) -> {"ok": bool, "result"|"error": ...} shape.
    `responses` is consumed in order (one entry per call_raw invocation);
    every call is recorded in `self.calls` so a test can assert exactly how
    many (if any) were made."""

    def __init__(self, responses: Optional[List[Dict[str, Any]]] = None):
        self.responses = list(responses or [])
        self.calls: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        self.calls.append({"method": method, "params": params})
        if not self.responses:
            return {"ok": True, "result": "0x"}
        return self.responses.pop(0)


# ---------------------------------------------------------------------------
# decode_execute_arb_calldata / verify_decode
# ---------------------------------------------------------------------------


def test_decode_execute_arb_calldata_matches_known_plan_fields():
    plan = _build_plan()
    calldata = encode_execute_arb_calldata(plan)
    decoded = vac.decode_execute_arb_calldata(calldata)

    assert decoded["selector"].lower() == EXECUTE_ARB_SELECTOR.lower()
    assert decoded["legA"] == "0x" + plan.leg_a.hex()
    assert decoded["legB"] == "0x" + plan.leg_b.hex()
    assert decoded["tokenQuote"].lower() == TOK_QUOTE.lower()
    assert decoded["tokenBase"].lower() == TOK_BASE.lower()
    assert decoded["direction"] == plan.direction
    assert decoded["amountIn"] == plan.amount_in
    assert decoded["minProfit"] == plan.min_profit
    assert decoded["deadline"] == plan.deadline
    assert decoded["maxBlockNumber"] == plan.max_block_number


def test_decode_execute_arb_calldata_too_short_raises():
    with pytest.raises(ValueError, match="too short"):
        vac.decode_execute_arb_calldata("0x1234")


def test_decode_execute_arb_calldata_requires_0x_prefix():
    with pytest.raises(ValueError, match="0x-prefixed"):
        vac.decode_execute_arb_calldata("deadbeef")


def test_decode_execute_arb_calldata_truncated_tuple_head_raises():
    plan = _build_plan()
    calldata = encode_execute_arb_calldata(plan)
    # Chop off everything after the selector + top-level offset word + a few
    # head words -- structurally truncated, must raise, never return a
    # partial/garbage dict.
    truncated = calldata[: 2 + 8 + 64 + 64]
    with pytest.raises(ValueError, match="truncated"):
        vac.decode_execute_arb_calldata(truncated)


def test_verify_decode_ok_for_well_formed_matching_record():
    record = _shadow_record()
    result = vac.verify_decode(record)
    assert result["decode_status"] == "OK"
    assert result["decode_mismatches"] == []
    assert result["decode_error"] == ""


def test_verify_decode_mismatch_when_arb_plan_field_disagrees_with_calldata():
    """Simulates the exact bug class this tool exists to catch: the calldata
    bytes and the record's own arb_plan dict disagree on a field (here,
    minProfit) -- must be reported as MISMATCH, not silently ignored or
    confused with a revert classification."""
    plan = _build_plan()
    real_calldata = encode_execute_arb_calldata(plan)
    record = _shadow_record(plan=plan, calldata=real_calldata)
    record["arb_plan"]["minProfit"] = plan.min_profit + 1  # drifted from what the calldata actually encodes

    result = vac.verify_decode(record)
    assert result["decode_status"] == "MISMATCH"
    assert "minProfit" in result["decode_mismatches"]


def test_verify_decode_mismatch_on_leg_bytes_drift():
    plan = _build_plan()
    real_calldata = encode_execute_arb_calldata(plan)
    record = _shadow_record(plan=plan, calldata=real_calldata)
    record["arb_plan"]["legA"] = "0x" + ("ff" * 20)

    result = vac.verify_decode(record)
    assert result["decode_status"] == "MISMATCH"
    assert "legA" in result["decode_mismatches"]


def test_verify_decode_flags_wrong_selector():
    plan = _build_plan()
    real_calldata = encode_execute_arb_calldata(plan)
    corrupted = "0xdeadbeef" + real_calldata[10:]
    record = _shadow_record(plan=plan, calldata=corrupted)

    result = vac.verify_decode(record)
    assert result["decode_status"] == "MISMATCH"
    assert "selector" in result["decode_mismatches"]


def test_verify_decode_error_on_malformed_calldata_is_distinguishable_from_mismatch():
    record = _shadow_record(calldata="0xdeadbeef")
    result = vac.verify_decode(record)
    assert result["decode_status"] == "DECODE_ERROR"
    assert result["decode_mismatches"] == []
    assert "too short" in result["decode_error"] or "ValueError" in result["decode_error"]


# ---------------------------------------------------------------------------
# classify_rpc_error: each revert/error class, and the RPC_ERROR/REVERT_OTHER split
# ---------------------------------------------------------------------------


def _error_string_revert(reason: str) -> Dict[str, Any]:
    """Builds a JSON-RPC error object shaped like a real node's response to
    a require(cond, reason) revert -- data is the ABI-encoded Error(string)."""
    from Crypto.Hash import keccak

    selector = keccak.new(digest_bits=256)
    selector.update(b"Error(string)")
    sel_hex = selector.hexdigest()[:8]
    reason_bytes = reason.encode("utf-8")
    pad_len = ((len(reason_bytes) + 31) // 32) * 32
    encoded = (
        bytes.fromhex(sel_hex)
        + (32).to_bytes(32, "big")
        + len(reason_bytes).to_bytes(32, "big")
        + reason_bytes.ljust(pad_len, b"\x00")
    )
    return {"code": 3, "message": f"execution reverted: {reason}", "data": "0x" + encoded.hex()}


def test_classify_rpc_error_min_profit():
    cls, detail = vac.classify_rpc_error(_error_string_revert("INSUFFICIENT_PROFIT"))
    assert cls == "REVERT_MIN_PROFIT"
    assert "INSUFFICIENT_PROFIT" in detail


def test_classify_rpc_error_insufficient_quote_for_repay_is_no_edge_not_other_not_min_profit():
    """ArbExecutorV1.sol:371 `INSUFFICIENT_QUOTE_FOR_REPAY`: the round trip did not even earn the principal back
    (R2 diagnosis: simulated on a state that lacked the triggering swap). It must not be folded into REVERT_OTHER
    (the "calldata encoding bug" signal) nor into REVERT_MIN_PROFIT (profit floor missed)."""
    cls, detail = vac.classify_rpc_error(_error_string_revert("INSUFFICIENT_QUOTE_FOR_REPAY"))
    assert cls == "REVERT_NO_EDGE"
    assert "INSUFFICIENT_QUOTE_FOR_REPAY" in detail
    # message-only shape (no data) too
    cls2, _ = vac.classify_rpc_error({"code": 3, "message": "execution reverted: INSUFFICIENT_QUOTE_FOR_REPAY"})
    assert cls2 == "REVERT_NO_EDGE"
    # the neighbouring contract strings keep their classes
    assert vac.classify_rpc_error(_error_string_revert("INSUFFICIENT_PROFIT"))[0] == "REVERT_MIN_PROFIT"


def test_contract_revert_strings_the_classifier_keys_on_exist_in_the_contract_source():
    src = (Path(__file__).resolve().parent.parent.parent / "contracts" / "ArbExecutorV1.sol").read_text()
    for reason in ("INSUFFICIENT_QUOTE_FOR_REPAY", "INSUFFICIENT_PROFIT", "BLOCK_TOO_HIGH", "EXPIRED"):
        assert f'"{reason}"' in src, reason


def test_classify_rpc_error_max_block():
    cls, detail = vac.classify_rpc_error(_error_string_revert("BLOCK_TOO_HIGH"))
    assert cls == "REVERT_MAX_BLOCK"
    assert "BLOCK_TOO_HIGH" in detail


def test_classify_rpc_error_other_for_unrelated_revert_reason():
    """An encoding bug (e.g. a malformed V3 leg) would revert with some OTHER
    ArbExecutorV1 reason string -- must land in REVERT_OTHER, distinguishable
    from REVERT_MIN_PROFIT/REVERT_MAX_BLOCK ("opportunity closed")."""
    cls, detail = vac.classify_rpc_error(_error_string_revert("INVALID_V3_LEG_LENGTH"))
    assert cls == "REVERT_OTHER"
    assert "INVALID_V3_LEG_LENGTH" in detail


def test_classify_rpc_error_transport_string_is_rpc_error():
    cls, detail = vac.classify_rpc_error("HTTP 403")
    assert cls == "RPC_ERROR"
    assert detail == "HTTP 403"


def test_classify_rpc_error_connection_error_string_is_rpc_error():
    cls, detail = vac.classify_rpc_error("connection error (TimeoutError)")
    assert cls == "RPC_ERROR"


def test_classify_rpc_error_node_level_error_without_revert_shape_is_rpc_error_not_revert_other():
    """A node-level error (unknown/pruned block, no `data`, message doesn't
    say 'revert') must NOT be misclassified as REVERT_OTHER -- that would
    make a node/provider problem indistinguishable from a genuine
    ArbExecutorV1 revert, exactly the conflation the anti-fabrication rules
    forbid."""
    node_error = {"code": -32000, "message": "missing trie node deadbeef (path )"}
    cls, detail = vac.classify_rpc_error(node_error)
    assert cls == "RPC_ERROR"
    assert "missing trie node" in detail


def test_classify_rpc_error_empty_dict_is_rpc_error():
    cls, detail = vac.classify_rpc_error({})
    assert cls == "RPC_ERROR"


# ---------------------------------------------------------------------------
# build_block_ref: RECORD_BLOCK vs STATE_DRIFT_LATEST
# ---------------------------------------------------------------------------


def test_build_block_ref_uses_record_block_when_present():
    record = _shadow_record(quote_block_number_used=REALISTIC_L2_BLOCK)
    block_ref, basis = vac.build_block_ref(record)
    assert block_ref == {"blockNumber": hex(REALISTIC_L2_BLOCK)}
    assert basis == "RECORD_BLOCK"


def test_build_block_ref_falls_back_to_latest_when_missing():
    record = _shadow_record(quote_block_number_used=0)
    block_ref, basis = vac.build_block_ref(record)
    assert block_ref == "latest"
    assert basis == "STATE_DRIFT_LATEST"


def test_build_block_ref_falls_back_to_latest_when_field_absent():
    record = _shadow_record()
    del record["quote_block_number_used"]
    block_ref, basis = vac.build_block_ref(record)
    assert block_ref == "latest"
    assert basis == "STATE_DRIFT_LATEST"


# ---------------------------------------------------------------------------
# build_state_override / build_eth_call_request: reuse of exec0_verify_replay's
# owner/paused/_locked convention, TARGET_OVERRIDE_ADDR placeholder
# ---------------------------------------------------------------------------


def test_build_state_override_matches_exec0_verify_replay_convention():
    override = vac.build_state_override(RUNTIME_BYTECODE_FIXTURE)
    assert TARGET_OVERRIDE_ADDR in override
    entry = override[TARGET_OVERRIDE_ADDR]
    assert entry["code"] == RUNTIME_BYTECODE_FIXTURE
    assert entry["stateDiff"][slot_hex(0)] == owner_slot0_value(OWNER_ADDR)
    assert entry["stateDiff"][slot_hex(1)] == slot_hex(1)


def test_build_eth_call_request_never_signs_or_sets_a_private_key_field():
    record = _shadow_record()
    request = vac.build_eth_call_request(record, RUNTIME_BYTECODE_FIXTURE)
    tx = request["params"][0]
    assert request["method"] == "eth_call"
    assert tx["to"] == TARGET_OVERRIDE_ADDR
    assert tx["from"] == OWNER_ADDR
    assert "gas" in tx
    assert set(tx.keys()) == {"from", "to", "data", "gas"}


# ---------------------------------------------------------------------------
# filter_eligible / select_sample
# ---------------------------------------------------------------------------


def test_filter_eligible_skips_records_with_no_calldata_or_plan():
    records = [_shadow_record(run_id="ok-1"), _no_calldata_record(), _shadow_record(run_id="ok-2")]
    eligible, n_skipped = vac.filter_eligible(records)
    assert n_skipped == 1
    assert [r["run_id"] for r in eligible] == ["ok-1", "ok-2"]


def test_select_sample_clamps_to_max_calls_first_mode():
    records = [_shadow_record(run_id=f"r{i}") for i in range(5)]
    sample = vac.select_sample(records, max_calls=2, mode="first")
    assert [r["run_id"] for r in sample] == ["r0", "r1"]


def test_select_sample_random_mode_is_seed_reproducible():
    records = [_shadow_record(run_id=f"r{i}") for i in range(10)]
    sample_1 = vac.select_sample(records, max_calls=3, mode="random", seed=42)
    sample_2 = vac.select_sample(records, max_calls=3, mode="random", seed=42)
    assert [r["run_id"] for r in sample_1] == [r["run_id"] for r in sample_2]
    assert len(sample_1) == 3


# ---------------------------------------------------------------------------
# run_verification: budget-cap abort (never calls the fake transport)
# ---------------------------------------------------------------------------


def test_run_verification_aborts_over_hard_ceiling_without_any_call():
    records = [_shadow_record(run_id="r0")]
    fake = FakeRpcClient()
    with pytest.raises(vac.VerifyArbplanError, match="hard ceiling"):
        vac.run_verification(
            records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=fake,
            max_calls=vac.HARD_MAX_CALLS + 1, dry_run=False,
        )
    assert fake.calls == []


def test_run_verification_respects_max_calls_below_hard_ceiling():
    """max_calls itself under the hard ceiling, but this run's eligible
    record count is smaller -- projected count is len(eligible), never
    len(max_calls); the run must proceed normally (no abort) and send
    exactly that many calls."""
    records = [_shadow_record(run_id=f"r{i}") for i in range(3)]
    fake = FakeRpcClient(responses=[{"ok": True, "result": "0x"} for _ in range(3)])
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=fake,
        max_calls=10, dry_run=False,
    )
    assert outcome["projected_request_count"] == 3
    assert outcome["n_calls_sent"] == 3
    assert len(fake.calls) == 3


def test_run_verification_only_samples_up_to_max_calls():
    records = [_shadow_record(run_id=f"r{i}") for i in range(5)]
    fake = FakeRpcClient(responses=[{"ok": True, "result": "0x"} for _ in range(2)])
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=fake,
        max_calls=2, dry_run=False,
    )
    assert outcome["projected_request_count"] == 2
    assert len(fake.calls) == 2
    not_sampled = [r for r in outcome["results"] if r["rpc_class"] == "NOT_SAMPLED"]
    assert len(not_sampled) == 3


# ---------------------------------------------------------------------------
# run_verification: dry-run sends nothing
# ---------------------------------------------------------------------------


def test_run_verification_dry_run_never_calls_the_transport():
    records = [_shadow_record(run_id=f"r{i}") for i in range(3)]
    fake = FakeRpcClient()
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=fake,
        max_calls=3, dry_run=True,
    )
    assert fake.calls == []
    assert outcome["n_calls_sent"] == 0
    for r in outcome["results"]:
        assert r["rpc_class"] == "DRY_RUN_NOT_SENT"
        assert r["dry_run_request"]["method"] == "eth_call"


def test_run_verification_dry_run_accepts_none_rpc_client():
    """dry_run=True must not even require a real client object -- main()
    relies on this to skip load_provider_config() entirely."""
    records = [_shadow_record()]
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=None,
        max_calls=1, dry_run=True,
    )
    assert outcome["n_calls_sent"] == 0
    assert outcome["results"][0]["rpc_class"] == "DRY_RUN_NOT_SENT"


# ---------------------------------------------------------------------------
# BudgetExhaustedError propagation through the real precedent-reused wrapper
# ---------------------------------------------------------------------------


def test_run_verification_reports_budget_exhausted_from_wrapped_client_as_rpc_error():
    records = [_shadow_record(run_id=f"r{i}") for i in range(2)]
    fake = FakeRpcClient(responses=[{"ok": True, "result": "0x"}])
    wrapped = BudgetedRpcClient(fake, max_calls=1)  # allows exactly 1 call, then raises
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=wrapped,
        max_calls=2, dry_run=False,
    )
    classes = [r["rpc_class"] for r in outcome["results"]]
    assert classes.count("OK_PROFIT") == 1
    assert classes.count("RPC_ERROR") == 1
    assert any("BudgetExhaustedError" in r["rpc_detail"] for r in outcome["results"] if r["rpc_class"] == "RPC_ERROR")


class _UnexpectedlyBrokenRpcClient:
    """Simulates the one failure mode tools.shadow.provider.JsonRpcHttpClient
    itself does NOT catch (e.g. a json.JSONDecodeError from a 200-status
    response body that is not valid JSON, from a misbehaving proxy) -- an
    exception that is neither BudgetExhaustedError nor a value call_raw
    normally returns."""

    def __init__(self, n_ok_before_break: int = 0):
        self.calls: List[Dict[str, Any]] = []
        self._n_ok_before_break = n_ok_before_break

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        self.calls.append({"method": method, "params": params})
        if len(self.calls) <= self._n_ok_before_break:
            return {"ok": True, "result": "0x"}
        raise ValueError("Expecting value: line 1 column 1 (char 0)")


def test_run_verification_survives_unclassified_exception_at_call_site():
    """A single unexpected exception raised directly by call_raw (not
    BudgetExhaustedError, and not one of the {"ok": False, "error": ...}
    shapes classify_rpc_error handles) must NOT crash the whole run and
    silently discard every record already processed -- it must be recorded
    as RPC_ERROR (never REVERT_OTHER/REVERT_MIN_PROFIT/REVERT_MAX_BLOCK,
    since it is not a contract revert), and the loop must continue on to
    any remaining sampled records."""
    records = [_shadow_record(run_id=f"r{i}") for i in range(3)]
    broken = _UnexpectedlyBrokenRpcClient(n_ok_before_break=1)
    outcome = vac.run_verification(
        records=records, runtime_bytecode=RUNTIME_BYTECODE_FIXTURE, rpc_client=broken,
        max_calls=3, dry_run=False,
    )
    classes = [r["rpc_class"] for r in outcome["results"]]
    assert classes.count("OK_PROFIT") == 1
    assert classes.count("RPC_ERROR") == 2
    broken_entries = [r for r in outcome["results"] if r["rpc_class"] == "RPC_ERROR"]
    assert all("UNEXPECTED_TRANSPORT_ERROR: ValueError" in r["rpc_detail"] for r in broken_entries)
    # All 3 records got a final verdict -- nothing silently dropped.
    assert len(outcome["results"]) == 3


# ---------------------------------------------------------------------------
# URL redaction (tools.shadow.provider.load_provider_config / ProviderConfig)
# ---------------------------------------------------------------------------


SECRET_URL_SENTINEL = "https://example-provider.invalid/v2/super-secret-alchemy-key-do-not-leak"


def test_provider_config_repr_never_reveals_the_url():
    config = ProviderConfig(http_url=SECRET_URL_SENTINEL, ws_url=SECRET_URL_SENTINEL)
    assert SECRET_URL_SENTINEL not in repr(config)
    assert SECRET_URL_SENTINEL not in str(config)


def test_main_dry_run_never_reads_rpc_url_env_var(tmp_path: Path, monkeypatch):
    """--dry-run must succeed even with NO RPC url env var configured at all
    -- the strongest possible proof that dry-run never attempts to send
    anything (it cannot have sent anything without ever resolving an
    endpoint)."""
    monkeypatch.delenv("RH_SHADOW_RPC_HTTP_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_RPC_WS_URL", raising=False)
    monkeypatch.delenv("RH_SHADOW_SECRETS_FILE", raising=False)

    session_dir = tmp_path / "session"
    session_dir.mkdir()
    record = _shadow_record()
    with open(session_dir / "shadow_orders.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")

    bytecode_file = tmp_path / "ArbExecutorV1.bin-runtime.hex"
    bytecode_file.write_text(RUNTIME_BYTECODE_FIXTURE, encoding="utf-8")

    rc = vac.main(
        [
            "--session-dir", str(session_dir),
            "--runtime-bytecode", str(bytecode_file),
            "--max-calls", "1",
            "--dry-run",
        ]
    )
    assert rc == 0
    out_jsonl = session_dir / "arbplan_verify.jsonl"
    out_md = session_dir / "ARBPLAN_VERIFY.md"
    assert out_jsonl.exists()
    assert out_md.exists()
    written = out_jsonl.read_text(encoding="utf-8")
    assert '"rpc_class":"DRY_RUN_NOT_SENT"' in written.replace(" ", "")


def test_main_no_leak_of_secret_url_into_output_files_on_transport_failure(tmp_path: Path, monkeypatch):
    """Even on a real (non-dry-run) attempt that fails at the transport
    layer, the secret URL must never appear in the JSONL/markdown outputs --
    JsonRpcHttpClient's error strings are transport-shaped ("HTTP nnn",
    "connection error (...)"), never the URL itself."""
    monkeypatch.setenv("RH_SHADOW_RPC_HTTP_URL", SECRET_URL_SENTINEL)

    session_dir = tmp_path / "session"
    session_dir.mkdir()
    record = _shadow_record()
    with open(session_dir / "shadow_orders.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")

    bytecode_file = tmp_path / "ArbExecutorV1.bin-runtime.hex"
    bytecode_file.write_text(RUNTIME_BYTECODE_FIXTURE, encoding="utf-8")

    # Real network access is never attempted in this test/sandbox; instead
    # this only exercises the ProviderConfig construction + main() wiring
    # path by monkeypatching load_provider_config to return the sentinel
    # config, and JsonRpcHttpClient.call_raw to fail exactly like a real
    # unreachable host would (never touching a socket).
    def _fake_call_raw(self, method, params):
        return {"ok": False, "error": "connection error (ConnectionRefusedError)"}

    monkeypatch.setattr(vac.JsonRpcHttpClient, "call_raw", _fake_call_raw)

    rc = vac.main(
        [
            "--session-dir", str(session_dir),
            "--runtime-bytecode", str(bytecode_file),
            "--max-calls", "1",
        ]
    )
    assert rc == 0
    out_jsonl = (session_dir / "arbplan_verify.jsonl").read_text(encoding="utf-8")
    out_md = (session_dir / "ARBPLAN_VERIFY.md").read_text(encoding="utf-8")
    assert SECRET_URL_SENTINEL not in out_jsonl
    assert SECRET_URL_SENTINEL not in out_md
    assert '"rpc_class":"RPC_ERROR"' in out_jsonl.replace(" ", "")


# ---------------------------------------------------------------------------
# main(): budget-cap abort before touching the provider/session at all
# ---------------------------------------------------------------------------


def test_main_max_calls_over_hard_ceiling_aborts_before_touching_provider(tmp_path: Path, monkeypatch):
    def _boom():
        raise AssertionError("load_provider_config must not be called when --max-calls exceeds the hard ceiling")

    monkeypatch.setattr(vac, "load_provider_config", _boom)

    rc = vac.main(
        [
            "--session-dir", str(tmp_path),  # never read -- aborts before that too
            "--runtime-bytecode", str(tmp_path / "missing.hex"),
            "--max-calls", str(vac.HARD_MAX_CALLS + 1),
        ]
    )
    assert rc == 2


def test_main_missing_runtime_bytecode_file_fails_clearly(tmp_path: Path):
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    with open(session_dir / "shadow_orders.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps(_shadow_record()) + "\n")

    rc = vac.main(
        [
            "--session-dir", str(session_dir),
            "--runtime-bytecode", str(tmp_path / "does_not_exist.hex"),
            "--dry-run",
        ]
    )
    assert rc == 2


def test_main_missing_session_dir_fails_clearly(tmp_path: Path):
    bytecode_file = tmp_path / "ArbExecutorV1.bin-runtime.hex"
    bytecode_file.write_text(RUNTIME_BYTECODE_FIXTURE, encoding="utf-8")

    rc = vac.main(
        [
            "--session-dir", str(tmp_path / "no_such_session_dir"),
            "--runtime-bytecode", str(bytecode_file),
            "--dry-run",
        ]
    )
    assert rc == 2


def test_main_session_dir_with_no_order_files_fails_clearly(tmp_path: Path):
    session_dir = tmp_path / "empty_session"
    session_dir.mkdir()
    bytecode_file = tmp_path / "ArbExecutorV1.bin-runtime.hex"
    bytecode_file.write_text(RUNTIME_BYTECODE_FIXTURE, encoding="utf-8")

    rc = vac.main(
        [
            "--session-dir", str(session_dir),
            "--runtime-bytecode", str(bytecode_file),
            "--dry-run",
        ]
    )
    assert rc == 2
