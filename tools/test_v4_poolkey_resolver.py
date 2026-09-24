# TEST_FIXTURE_ONLY
"""
Unit and regression tests for Uniswap V4 PoolKey Resolver (R14-V4KEY Round 2).
Strictly zero network, fully mocked RPC, no hardcoded host paths.
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Sealed test fixtures (tracked in git; never read ROOT/data or ROOT/reports production
# artifacts, which are untracked, worktree-local run output). See
# tools/fixtures/v4key/PROVENANCE.md for exact source, extraction rule, and hashes.
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "v4key"
RESOLVED_V4_POOLS_FIXTURE = FIXTURES_DIR / "resolved_v4_pools.json"

from tools.pool_registry import compute_pool_id, encode_pool_key
from tools.robinhood_audit_client import (
    AUDIT_LOG_FILE,
    DEFAULT_RATE_LIMIT_INTERVAL_SEC,
    OFFICIAL_RH_ALLOWED_HOST,
    RobinhoodAuditClient,
    validate_endpoint_host,
)
from tools.v4_poolkey_resolver import (
    HARD_CAP_MAX_CALLS,
    INITIALIZE_EVENT_SIG,
    POOLKEYS_FUNC_SIG,
    POSITION_MANAGER_METHOD_A_NOTE_MSG,
    V4PoolKeyResolver,
    apply_poolkeys_to_registry,
    build_dynamic_conclusion,
    build_poolkeys_calldata,
    compute_activity_brackets,
    compute_event_topic0,
    compute_function_selector,
    decode_initialize_log,
    decode_poolkeys_return,
    load_checkpoint,
    load_existing_poolkeys,
    pool_id_to_bytes25,
    save_checkpoint,
    save_poolkeys_incremental,
    select_unresolved_v4_pools,
    verify_pool_key,
)


class MockRobinhoodClient:
    """Mock RobinhoodAuditClient with zero network calls and deterministic call telemetry."""

    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.responses = responses or {}
        self.call_history: List[Dict[str, Any]] = []
        self.total_requests = 0

    def call_raw(self, method: str, params: List[Any], timeout: float = 30.0) -> Dict[str, Any]:
        self.call_history.append({"method": method, "params": params})
        self.total_requests += 1

        key = f"{method}:{json.dumps(params, sort_keys=True)}"
        if key in self.responses:
            res_val = self.responses[key]
        elif method in self.responses:
            res_val = self.responses[method]
        else:
            res_val = {"ok": True, "result": [], "cu_cost": 60 if method == "eth_getLogs" else 10}

        if callable(res_val):
            return res_val(method, params)
        return res_val


def make_mock_initialize_log(
    currency0: str,
    currency1: str,
    fee: int,
    tick_spacing: int,
    hooks: str,
    block_number: int = 1000,
    tx_hash: str = "0x" + ("ab" * 32),
    corrupt_pool_id: bool = False,
) -> Dict[str, Any]:
    """Generates an authentic mock PoolManager Initialize log entry."""
    c0 = currency0.lower()
    c1 = currency1.lower()
    pid = compute_pool_id(c0, c1, fee, tick_spacing, hooks).lower()
    if corrupt_pool_id:
        pid = "0x" + ("ff" * 32)

    topic0 = compute_event_topic0(INITIALIZE_EVENT_SIG)
    topic1 = pid
    topic2 = "0x" + ("0" * 24) + c0[2:]
    topic3 = "0x" + ("0" * 24) + c1[2:]

    fee_bytes = fee.to_bytes(32, "big", signed=False)
    ts_bytes = tick_spacing.to_bytes(32, "big", signed=True)
    hooks_bytes = bytes.fromhex("0" * 24 + hooks.lower().replace("0x", ""))
    sqrt_price_bytes = (1 << 96).to_bytes(32, "big", signed=False)
    tick_bytes = (0).to_bytes(32, "big", signed=True)
    data_bytes = fee_bytes + ts_bytes + hooks_bytes + sqrt_price_bytes + tick_bytes

    return {
        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "topics": [topic0, topic1, topic2, topic3],
        "data": "0x" + data_bytes.hex(),
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
    }


def test_regression_431_resolved_pools():
    """
    Validates poolId computation across every resolved V4 pool in the sealed fixture
    tools/fixtures/v4key/resolved_v4_pools.json, which was extracted verbatim from a real
    production pool_registry.json using the identical filter predicate this test used to
    inline against the untracked, worktree-local ROOT/data/pool_registry.json (see
    tools/fixtures/v4key/PROVENANCE.md for source path, sha256, extraction rule/time, and
    record count). Verifies 100% agreement between keccak256(abi.encode(PoolKey)) and the
    fixture's own poolId for every record; the pass/fail counts are derived from the fixture
    at import/run time, not a second hardcoded literal.
    """
    assert RESOLVED_V4_POOLS_FIXTURE.exists(), f"Fixture missing: {RESOLVED_V4_POOLS_FIXTURE}"

    with open(RESOLVED_V4_POOLS_FIXTURE, "r", encoding="utf-8") as f:
        resolved_v4_by_key = json.load(f)

    resolved_v4 = list(resolved_v4_by_key.values())
    expected_count = len(resolved_v4)
    assert expected_count > 0, f"Fixture {RESOLVED_V4_POOLS_FIXTURE} contains zero records"

    # Sanity-check the fixture itself still matches the documented extraction predicate
    # (guards against the fixture being hand-edited to include non-matching records).
    for p in resolved_v4:
        assert (p.get("is_v4") or p.get("venue") == "uniswap_v4") and p.get("status") == "RESOLVED", (
            f"Fixture record does not satisfy the resolved-V4 predicate: {p}"
        )

    passed = 0
    mismatches: List[str] = []

    for p in resolved_v4:
        expected_pid = p["pool"].lower()
        c0 = p["token0"]
        c1 = p["token1"]
        fee = int(p["fee"])
        tick_spacing = int(p["tickSpacing"])
        hooks = p["hooks"]

        computed = compute_pool_id(c0, c1, fee, tick_spacing, hooks).lower()
        if computed == expected_pid:
            passed += 1
        else:
            mismatches.append(f"pool={expected_pid} computed={computed}")

    assert passed == expected_count, (
        f"poolId agreement {passed}/{expected_count}; mismatches={mismatches}"
    )
    assert len(mismatches) == 0


def test_bytes25_slicing_and_calldata():
    """
    Tests bytes25 truncation, dynamic selector computation, and ABI calldata generation.
    """
    selector = compute_function_selector(POOLKEYS_FUNC_SIG)
    assert len(selector) == 4
    assert selector.hex() == "86b6be7d"

    c0 = "0x" + ("1" * 40)
    c1 = "0x" + ("2" * 40)
    fee = 3000
    ts = 60
    hooks = "0x" + ("0" * 40)
    pid = compute_pool_id(c0, c1, fee, ts, hooks)

    b25 = pool_id_to_bytes25(pid)
    assert len(b25) == 25
    clean_pid_bytes = bytes.fromhex(pid[2:])
    assert b25 == clean_pid_bytes[:25]

    calldata = build_poolkeys_calldata(pid)
    assert calldata.startswith("0x")
    raw_calldata = bytes.fromhex(calldata[2:])
    assert len(raw_calldata) == 36
    assert raw_calldata[:4] == selector
    assert raw_calldata[4:29] == b25
    assert raw_calldata[29:36] == b"\x00" * 7

    with pytest.raises(ValueError):
        pool_id_to_bytes25("0x1234")


def test_adaptive_window_halving_on_error(tmp_path):
    """
    Tests that when official RPC eth_getLogs encounters an error (range too wide, timeout, etc.),
    the window span is halved (AIMD multiplicative decrease) and the same range is retried.
    """
    calls_recorded: List[Dict[str, Any]] = []

    def mock_call(method: str, params: List[Any]) -> Dict[str, Any]:
        if method == "eth_blockNumber":
            return {"ok": True, "result": hex(2_000_000)}
        if method == "eth_getLogs":
            filter_param = params[0]
            from_b = int(filter_param["fromBlock"], 16)
            to_b = int(filter_param["toBlock"], 16)
            span = to_b - from_b + 1
            calls_recorded.append({"from": from_b, "to": to_b, "span": span})
            # Fail the first call (span 1,000,000)
            if len(calls_recorded) == 1:
                return {
                    "ok": False,
                    "error": {"code": -32000, "message": "Query timed out or log range too large"},
                }
            # Succeed subsequent calls
            return {"ok": True, "result": []}
        return {"ok": True, "result": []}

    client = MockRobinhoodClient()
    client.call_raw = mock_call

    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        logs_span=1_000_000,
        max_logs_span=4_000_000,
        from_block=0,
        to_block=1_500_000,
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=tmp_path / "keys.json",
        report_path=tmp_path / "rep.json",
    )

    report = resolver.resolve(candidates=[], all_unresolved=[])

    # First call failed with span 1,000,000 (0..999,999)
    assert calls_recorded[0]["span"] == 1_000_000
    assert calls_recorded[0]["from"] == 0

    # Second call retried at block 0 with halved span 500,000 (0..499,999)
    assert calls_recorded[1]["span"] == 500_000
    assert calls_recorded[1]["from"] == 0

    # Call 1 (1M fail) -> Call 2 (500k ok) -> Call 3 (500k ok, doubles back to 1M) -> Call 4 (1M ok)
    assert resolver.calls_by_window_size[1_000_000] == 2
    assert resolver.calls_by_window_size[500_000] == 2
    assert report["resolution_summary"]["failure_distribution"]["RPC_ERROR"] == 1


def test_adaptive_window_doubling_on_success(tmp_path):
    """
    Tests that consecutive successful queries trigger window doubling (AIMD)
    up to the max ceiling of 4,000,000.
    """
    calls_recorded: List[Dict[str, Any]] = []

    def mock_call(method: str, params: List[Any]) -> Dict[str, Any]:
        if method == "eth_blockNumber":
            return {"ok": True, "result": hex(10_000_000)}
        if method == "eth_getLogs":
            filter_param = params[0]
            from_b = int(filter_param["fromBlock"], 16)
            to_b = int(filter_param["toBlock"], 16)
            span = to_b - from_b + 1
            calls_recorded.append({"from": from_b, "to": to_b, "span": span})
            return {"ok": True, "result": []}
        return {"ok": True, "result": []}

    client = MockRobinhoodClient()
    client.call_raw = mock_call

    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        logs_span=1_000_000,
        max_logs_span=4_000_000,
        from_block=0,
        to_block=7_000_000,
        consecutive_success_threshold=2,
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=tmp_path / "keys.json",
        report_path=tmp_path / "rep.json",
    )

    report = resolver.resolve(candidates=[], all_unresolved=[])

    # Call 1: 0..999,999 (span 1,000,000)
    assert calls_recorded[0]["span"] == 1_000_000
    # Call 2: 1,000,000..1,999,999 (span 1,000,000)
    assert calls_recorded[1]["span"] == 1_000_000
    # Consecutive success reached 2 -> window doubles to 2,000,000
    # Call 3: 2,000,000..3,999,999 (span 2,000,000)
    assert calls_recorded[2]["span"] == 2_000_000
    # Call 4: 4,000,000..5,999,999 (span 2,000,000)
    assert calls_recorded[3]["span"] == 2_000_000
    # Consecutive success reached 2 -> window doubles to 4,000,000
    # Call 5: 6,000,000..7,000,000 (span capped by to_block, span requested 4,000,000)
    assert resolver.calls_by_window_size[1_000_000] == 2
    assert resolver.calls_by_window_size[2_000_000] == 2
    assert resolver.calls_by_window_size[4_000_000] == 1


def test_adaptive_window_capped_at_max(tmp_path):
    """
    Tests that window expansion strictly caps at --max-logs-span (4,000,000)
    and never exceeds it regardless of consecutive successes.
    """
    spans_requested: List[int] = []

    def mock_call(method: str, params: List[Any]) -> Dict[str, Any]:
        if method == "eth_blockNumber":
            return {"ok": True, "result": hex(30_000_000)}
        if method == "eth_getLogs":
            filter_param = params[0]
            from_b = int(filter_param["fromBlock"], 16)
            to_b = int(filter_param["toBlock"], 16)
            spans_requested.append(to_b - from_b + 1)
            return {"ok": True, "result": []}
        return {"ok": True, "result": []}

    client = MockRobinhoodClient()
    client.call_raw = mock_call

    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        logs_span=1_000_000,
        max_logs_span=4_000_000,
        from_block=0,
        to_block=25_000_000,
        consecutive_success_threshold=1,  # Double on every success to quickly hit cap
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=tmp_path / "keys.json",
        report_path=tmp_path / "rep.json",
    )

    resolver.resolve(candidates=[], all_unresolved=[])

    # Ensure no window size ever exceeded 4,000,000
    for span in resolver.calls_by_window_size.keys():
        assert span <= 4_000_000, f"Span {span} exceeded max ceiling 4,000,000"


def test_full_keys_written_not_just_candidates(tmp_path):
    """
    Tests that Method C writes ALL decoded & verified PoolKeys to data/v4_poolkeys.json,
    not just candidate pools.
    """
    c0_cand = "0x" + ("11" * 20)
    c1_cand = "0x" + ("22" * 20)
    pid_cand = compute_pool_id(c0_cand, c1_cand, 3000, 60, "0x" + ("00" * 20))

    c0_non_cand = "0x" + ("33" * 20)
    c1_non_cand = "0x" + ("44" * 20)
    pid_non_cand = compute_pool_id(c0_non_cand, c1_non_cand, 500, 10, "0x" + ("00" * 20))

    candidates = [{"pool": pid_cand, "activity_score": 100}]

    log_cand = make_mock_initialize_log(c0_cand, c1_cand, 3000, 60, "0x" + ("00" * 20), block_number=100)
    log_non_cand = make_mock_initialize_log(c0_non_cand, c1_non_cand, 500, 10, "0x" + ("00" * 20), block_number=101)

    client = MockRobinhoodClient({
        "eth_blockNumber": {"ok": True, "result": hex(1000)},
        "eth_getLogs": {"ok": True, "result": [log_cand, log_non_cand]},
    })

    keys_file = tmp_path / "v4_poolkeys.json"
    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        logs_span=1_000_000,
        from_block=0,
        to_block=1000,
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=keys_file,
        report_path=tmp_path / "rep.json",
    )

    report = resolver.resolve(candidates=candidates, all_unresolved=candidates)

    stored_keys = load_existing_poolkeys(keys_file)
    assert pid_cand.lower() in stored_keys
    assert pid_non_cand.lower() in stored_keys
    assert stored_keys[pid_cand.lower()]["verified"] is True
    assert stored_keys[pid_non_cand.lower()]["verified"] is True
    assert report["resolution_summary"]["candidates_resolved"] == 1
    assert report["resolution_summary"]["total_verified_in_poolkeys_store"] == 2


def test_key_mismatch_discarded(tmp_path):
    """
    Tests that any Initialize log failing cryptographic verification
    keccak256(abi.encode(key)) == poolId is flagged as KEY_MISMATCH and discarded.
    """
    c0 = "0x" + ("11" * 20)
    c1 = "0x" + ("22" * 20)
    corrupted_log = make_mock_initialize_log(
        c0, c1, 3000, 60, "0x" + ("00" * 20), block_number=200, corrupt_pool_id=True
    )

    client = MockRobinhoodClient({
        "eth_blockNumber": {"ok": True, "result": hex(1000)},
        "eth_getLogs": {"ok": True, "result": [corrupted_log]},
    })

    keys_file = tmp_path / "v4_poolkeys.json"
    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        logs_span=1_000_000,
        from_block=0,
        to_block=1000,
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=keys_file,
        report_path=tmp_path / "rep.json",
    )

    report = resolver.resolve(candidates=[], all_unresolved=[])

    assert resolver.failure_counts["KEY_MISMATCH"] == 1
    stored = load_existing_poolkeys(keys_file)
    assert len(stored) == 0


def test_rate_limit_interval_and_host_validation(tmp_path):
    """
    Tests RobinhoodAuditClient:
    1. Default rate limit interval >= 10.0 seconds (rate <= 0.1 calls/sec).
    2. Enforces allowed host rpc.mainnet.chain.robinhood.com.
    3. Correct audit log entry formatting adhering to AlchemyAuditClient structure.
    """
    assert DEFAULT_RATE_LIMIT_INTERVAL_SEC >= 10.0

    # Host validation tests
    validate_endpoint_host("https://rpc.mainnet.chain.robinhood.com")
    with pytest.raises(ValueError):
        validate_endpoint_host("https://malicious-rpc.example.com", allow_test_override=False)

    # Audit logging test
    audit_file = tmp_path / "RPC_REQUEST_AUDIT.jsonl"
    raw_dir = tmp_path / "rpc_raw"

    client = RobinhoodAuditClient(
        url="https://rpc.mainnet.chain.robinhood.com",
        rate_limit_interval_sec=0.0,  # Zero sleep in test
        audit_log_file=audit_file,
        raw_storage_dir=raw_dir,
    )

    mock_resp_data = {"jsonrpc": "2.0", "id": 1, "result": "0x1237"}
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_cm = MagicMock()
        mock_cm.status = 200
        mock_cm.read.return_value = json.dumps(mock_resp_data).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_cm

        res = client.call_raw("eth_chainId", [])
        assert res["ok"] is True
        assert res["result"] == "0x1237"

    assert audit_file.exists()
    with open(audit_file, "r", encoding="utf-8") as f:
        lines = f.readlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["endpoint_alias"] == "robinhood-rpc-primary"
    assert entry["method"] == "eth_chainId"
    assert "response_sha256" in entry
    assert entry["http_status"] == 200


def test_method_a_disabled_by_default(tmp_path):
    """
    Tests that Method A (PositionManager calls) is disabled by default,
    dispatches zero eth_call requests, and logs POSITION_MANAGER_METHOD_A_NOTE_MSG
    (the honest runtime note: address comes from config's uniswap_v4.position_manager,
    no independent selector re-verification is performed by this tool).
    """
    client = MockRobinhoodClient({
        "eth_blockNumber": {"ok": True, "result": hex(1000)},
        "eth_getLogs": {"ok": True, "result": []},
    })

    cand = [{"pool": "0x" + ("aa" * 32), "activity_score": 50}]
    resolver = V4PoolKeyResolver(
        client=client,
        position_manager="0x73991a25c818bf1f1128deaab1492d45638de0d3",
        pool_manager="0x8366a39cc670b4001a1121b8f6a443a643e40951",
        enable_position_manager=False,
        checkpoint_path=tmp_path / "chk.json",
        poolkeys_path=tmp_path / "keys.json",
        report_path=tmp_path / "rep.json",
    )

    report = resolver.resolve(candidates=cand, all_unresolved=cand)

    # Verify no eth_call was made for PositionManager
    eth_calls = [c for c in client.call_history if c["method"] == "eth_call"]
    assert len(eth_calls) == 0

    # Verify audit record reflects that Method A is disabled and not independently
    # re-verified at runtime by this tool (it does not claim the address itself is invalid)
    pm_audit = report.get("position_manager_audit", {})
    assert pm_audit.get("enabled") is False
    assert pm_audit.get("selector_verified") is False
    assert POSITION_MANAGER_METHOD_A_NOTE_MSG in pm_audit.get("status_message", "")


def test_apply_to_registry_copy_protection(tmp_path):
    """
    Ensures apply_poolkeys_to_registry strictly forbids overwriting source pool_registry.json.
    """
    reg_src = tmp_path / "pool_registry.json"
    reg_src.write_text(json.dumps({"pools": {}}), encoding="utf-8")
    keys_file = tmp_path / "v4_poolkeys.json"
    keys_file.write_text(json.dumps({"pools": {}}), encoding="utf-8")

    with pytest.raises(ValueError, match="Refusing to overwrite"):
        apply_poolkeys_to_registry(reg_src, keys_file, reg_src)


def test_activity_brackets_and_degenerate():
    """
    Validates Anti-Fabrication Rule 3: small sample brackets (n < 5) are marked DEGENERATE.
    """
    c0 = "0x" + ("11" * 20)
    c1 = "0x" + ("22" * 20)
    pid_res = compute_pool_id(c0, c1, 3000, 60, "0x" + ("00" * 20)).lower()

    pools = [
        {"pool": pid_res, "activity_score": 1500},
        {"pool": "0x" + ("22" * 32), "activity_score": 1200},
    ]

    res = compute_activity_brackets(pools, {pid_res})
    ge_1000 = res["brackets"]["swaps_ge_1000"]
    # n=2 < 5 -> DEGENERATE
    assert ge_1000["total_pools"] == 2
    assert ge_1000["judgment_status"] == "DEGENERATE"
    assert ge_1000["resolution_rate_pct"] is None
