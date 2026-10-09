import json
import math
import os
import subprocess
import sys
import time
import pytest
from bot.liq_wsnet.traffic_monitor import (
    DEFAULT_WINDOW_SECONDS,
    TARGET_MARKET_ID,
    extract_real_liquidations_6h,
    extract_wsnet_metrics,
    is_valid_finite_number,
    read_file_stabilized,
    take_traffic_snapshot,
    take_onchain_traffic_snapshot,
)

VALID_TX_1 = "0x" + "a" * 64
VALID_TX_2 = "0x" + "b" * 64
NOT_A_HASH = "not-a-hash"
APPROX_PREFIX_MARKET = "0xaa586d2600000000000000000000000000000000000000000000000000000000"
CALLER = "0x" + "c" * 40
BORROWER_1 = "0x" + "d" * 40
BORROWER_2 = "0x" + "e" * 40


def t8_event(now_ts, *, borrower=BORROWER_1, tx=VALID_TX_1, tx_index=5, **extra):
    """Mirror the fields emitted by tools/onchain_research/t8_shadow.py events()."""
    row = {
        "block": 84180000,
        "ts": now_ts - 100,
        "tx": tx,
        "txIndex": tx_index,
        "market": TARGET_MARKET_ID,
        "caller": CALLER,
        "borrower": borrower,
        "repaid": 1_000_000,
        "seized": 2_000_000,
        "bad": 3_000_000,
    }
    row.update(extra)
    return row


def test_counterexample_approx_prefix_prediction_and_bad_hash(tmp_path):
    """Counterexample 1:

    Approx prefix (0xaa586d26...) + kind=prediction + tx=not-a-hash was previously miscounted as 1.
    Must be strictly rejected (observed_count == 0).
    """
    events_path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    # Bad record that previously slipped through prefix-only match and missing tx validation
    bad_record = {
        "market": APPROX_PREFIX_MARKET,
        "kind": "prediction",
        "tx": NOT_A_HASH,
        "ts": w_start + 1000,
        "ratio_now": 1.05,
        "debt_usd": 1200.0,
    }
    with open(events_path, "w") as f:
        f.write(json.dumps(bad_record) + "\n")

    res = extract_real_liquidations_6h(
        events_path=events_path,
        now_ts=now_ts,
    )
    assert res["observed_count"] == 0
    assert len(res["events_in_window"]) == 0
    # Must also report UNKNOWN for onchain actual because source has no valid target coverage
    assert res["actual_liquidations_6h"] == "UNKNOWN"


def test_counterexample_duplicate_tx_and_log_index(tmp_path):
    """Counterexample 2:

    Duplicate (tx, log_index) was previously counted twice.
    Must be deduplicated on (txhash, log_index) -> observed_count == 1.
    """
    events_path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    record_1 = t8_event(now_ts, tx_index=5, logIndex=12, ts=w_start + 1000)
    # Exact duplicate record
    record_duplicate = dict(record_1)

    # Different event in same block
    record_2 = t8_event(now_ts, tx=VALID_TX_2, tx_index=6, logIndex=13, ts=w_start + 1050, repaid=2_000_000)

    with open(events_path, "w") as f:
        f.write(json.dumps(record_1) + "\n")
        f.write(json.dumps(record_duplicate) + "\n")  # duplicate
        f.write(json.dumps(record_2) + "\n")

    res = extract_real_liquidations_6h(
        events_path=events_path,
        now_ts=now_ts,
    )
    # 3 lines written, but record_1 and its duplicate have the same true log identity.
    assert res["observed_count"] == 2
    assert res["deduped_total_target_events"] == 2


def test_t8_same_transaction_distinct_borrowers_and_fingerprint_ambiguity(tmp_path):
    """T8 has transactionIndex, not logIndex: borrower fingerprints preserve distinct logs."""
    path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    first = t8_event(now_ts, borrower=BORROWER_1)
    second = t8_event(now_ts, borrower=BORROWER_2)
    with open(path, "w") as f:
        f.write(json.dumps(first) + "\n")
        f.write(json.dumps(second) + "\n")
        f.write(json.dumps(first) + "\n")
    res = extract_real_liquidations_6h(path, now_ts=now_ts)
    assert res["observed_count"] == 2
    assert res["event_identity_ambiguous"] is True
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert any("ambiguous identity" in gap for gap in res["gaps"])


def test_old_row_plus_in_window_row_never_proves_full_coverage(tmp_path):
    path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    old = t8_event(now_ts, ts=now_ts - DEFAULT_WINDOW_SECONDS - 60)
    recent = t8_event(now_ts, tx=VALID_TX_2, ts=now_ts - 10)
    path_obj = __import__("pathlib").Path(path)
    path_obj.write_text(json.dumps(old) + "\n" + json.dumps(recent) + "\n")
    res = extract_real_liquidations_6h(path, now_ts=now_ts)
    assert res["observed_count"] == 1
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert res["coverage_status"] == "UNKNOWN_NO_SCAN_PROOF"


def test_counterexample_aux_missing_market_rejected(tmp_path):
    """Counterexample 3:

    Aux file containing only {ts, description} with NO market was previously miscounted as 1.
    Aux missing market MUST be rejected!
    """
    events_path = str(tmp_path / "empty_events.jsonl")
    aux_path = str(tmp_path / "aux_events.json")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    # Create empty primary events
    open(events_path, "w").close()

    # Create aux file with missing market
    aux_data = [
        {
            "ts": w_start + 500,
            "description": "Historical liquidation on unspecified market",
            "tx": VALID_TX_1,
        },
        {
            "ts": w_start + 600,
            "market": None,
            "tx": VALID_TX_2,
        },
    ]
    with open(aux_path, "w") as f:
        json.dump(aux_data, f)

    res = extract_real_liquidations_6h(
        events_path=events_path,
        aux_events_path=aux_path,
        now_ts=now_ts,
    )
    assert res["observed_count"] == 0
    assert len(res["events_in_window"]) == 0
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert len(res["gaps"]) > 0


def test_missing_and_empty_source_separation(tmp_path):
    """Counterexample 4 & Rule 2:

    Missing or empty source MUST NOT produce actual_liquidations_6h=0 and gaps=[].
    Separation of observed_count (0) and actual_liquidations_6h ("UNKNOWN").
    """
    # 1. Non-existent file
    non_existent = str(tmp_path / "does_not_exist.jsonl")
    res1 = extract_real_liquidations_6h(events_path=non_existent, now_ts=1791550000)
    assert res1["observed_count"] == 0
    assert res1["actual_liquidations_6h"] == "UNKNOWN"
    assert res1["coverage_status"] == "SOURCE_MISSING"
    assert len(res1["gaps"]) > 0

    # 2. Empty file (size 0)
    empty_file = str(tmp_path / "empty.jsonl")
    open(empty_file, "w").close()
    res2 = extract_real_liquidations_6h(events_path=empty_file, now_ts=1791550000)
    assert res2["observed_count"] == 0
    assert res2["actual_liquidations_6h"] == "UNKNOWN"
    assert res2["coverage_status"] == "SOURCE_EMPTY"
    assert len(res2["gaps"]) > 0


def test_numeric_validation_bool_nan_inf_rejected(tmp_path):
    """Rule 3:

    Numeric validation must strictly reject bool (True/False), NaN, Inf, and out-of-range values.
    """
    assert not is_valid_finite_number(True)
    assert not is_valid_finite_number(False)
    assert not is_valid_finite_number(float("nan"))
    assert not is_valid_finite_number(float("inf"))
    assert not is_valid_finite_number(float("-inf"))
    assert is_valid_finite_number(0.724)
    assert is_valid_finite_number(0)

    p_file = str(tmp_path / "bad_numeric_pred.jsonl")
    # Case with bool values disguised as numbers
    lines = [
        {
            "market": TARGET_MARKET_ID,
            "rate_apr": True,  # in Python, isinstance(True, int) is True!
            "util": False,
            "t": 1791550000,
            "kind": "ws",
        }
    ]
    with open(p_file, "w") as f:
        for it in lines:
            f.write(json.dumps(it) + "\n")

    metrics = extract_wsnet_metrics(p_file, now_ts=1791550010)
    assert metrics["borrow_apr"] == "UNKNOWN"
    assert metrics["borrow_apr_pct"] == "UNKNOWN"
    assert metrics["utilization"] == "UNKNOWN"
    assert metrics["utilization_pct"] == "UNKNOWN"
    assert any("rate_apr" in g for g in metrics["gaps"])
    assert any("util" in g for g in metrics["gaps"])


def test_timestamp_validation_future_cannot_clamp_to_zero(tmp_path):
    """Rule 3:

    Future timestamp must NOT be clamped to age=0.
    Must be detected and rejected / marked as UNKNOWN.
    """
    p_file = str(tmp_path / "future_ts.jsonl")
    now_ts = 1791550000
    future_ts = now_ts + 3600  # 1 hour into the future!

    with open(p_file, "w") as f:
        f.write(
            json.dumps({
                "market": TARGET_MARKET_ID,
                "rate_apr": 0.72,
                "util": 0.90,
                "t": future_ts,
                "kind": "ws",
            })
            + "\n"
        )

    metrics = extract_wsnet_metrics(p_file, now_ts=now_ts)
    assert metrics["source_observed_utc"] == "UNKNOWN"
    assert metrics["source_age_seconds"] == "UNKNOWN"
    assert any("future timestamp" in g for g in metrics["gaps"])


def test_stale_metric_keeps_asof_values_but_not_current_values(tmp_path):
    p_file = str(tmp_path / "stale_pred.jsonl")
    with open(p_file, "w") as f:
        f.write(json.dumps({"market": TARGET_MARKET_ID, "rate_apr": 0.73, "util": 0.92, "t": 1791540000, "kind": "ws"}) + "\n")
    metrics = extract_wsnet_metrics(p_file, now_ts=1791550000)
    assert metrics["metrics_status"] == "STALE"
    assert metrics["borrow_apr"] == metrics["utilization"] == "UNKNOWN"
    assert metrics["borrow_apr_asof"] == 0.73
    assert metrics["utilization_asof"] == 0.92


def test_strict_market_hash_exact_equality(tmp_path):
    """Rule 1:

    Strict exact 66-character equality on TARGET_MARKET_ID.
    Prefix matching is strictly forbidden.
    """
    p_file = str(tmp_path / "prefix_spoof_pred.jsonl")
    lines = [
        # Similar prefix but spoofed / different full hash
        {
            "market": APPROX_PREFIX_MARKET,
            "rate_apr": 0.1111,
            "util": 0.2222,
            "t": 1791550000,
            "kind": "ws",
        },
        # PONS market
        {
            "market": "0xaba3ac501ce4c6b80c08ed0dba19e1ac0de495f17af3ed692a38e92d176a6c9e",
            "rate_apr": 0.05,
            "util": 0.50,
            "t": 1791550001,
            "kind": "pons",
        },
        # True wsNET market
        {
            "market": TARGET_MARKET_ID,
            "rate_apr": 0.724,
            "util": 0.9229,
            "t": 1791550002,
            "kind": "ws",
        },
    ]
    with open(p_file, "w") as f:
        for it in lines:
            f.write(json.dumps(it) + "\n")

    metrics = extract_wsnet_metrics(p_file, now_ts=1791550010)
    assert metrics["matched_market"] == TARGET_MARKET_ID
    assert metrics["borrow_apr"] == 0.724
    assert metrics["borrow_apr_pct"] == "72.40%"
    assert metrics["utilization"] == 0.9229
    assert metrics["utilization_pct"] == "92.29%"


def test_stabilized_read_and_sha_binding(tmp_path):
    """Rule 3:

    Stabilized read correctly binds SHA256 and size to the exact bytes read.
    """
    test_file = str(tmp_path / "stable_test.txt")
    data = b"hello wsnet traffic monitor\n"
    with open(test_file, "wb") as f:
        f.write(data)

    content, sha, size, is_stable = read_file_stabilized(test_file)
    assert is_stable is True
    assert size == len(data)
    assert content == data
    assert sha is not None


def test_full_snapshot_status_and_gaps(tmp_path):
    """Rule 4 & 5:

    Take snapshot with empty events file -> status must be PARTIAL_EVENTS_UNKNOWN,
    observed_count=0, actual_liquidations_6h="UNKNOWN", and gaps must NOT be empty.
    """
    p_path = str(tmp_path / "pred.jsonl")
    e_path = str(tmp_path / "evt.jsonl")
    hb_path = str(tmp_path / "hb.json")

    with open(p_path, "w") as f:
        f.write(
            json.dumps({
                "market": TARGET_MARKET_ID,
                "rate_apr": 0.724,
                "util": 0.9229,
                "t": 1791550000,
                "kind": "ws",
            })
            + "\n"
        )
    # Empty events file
    open(e_path, "w").close()

    with open(hb_path, "w") as f:
        json.dump({"pid": 24301, "t": 1791550000, "loops": 182}, f)

    snap = take_traffic_snapshot(
        predictions_path=p_path,
        events_path=e_path,
        heartbeat_path=hb_path,
        now_ts=1791550010,
    )

    assert snap["status"] == "PARTIAL_EVENTS_UNKNOWN"
    assert snap["metrics"]["borrow_apr"] == 0.724
    assert snap["metrics"]["borrow_apr_pct"] == "72.40%"
    assert snap["metrics"]["utilization"] == 0.9229
    assert snap["metrics"]["utilization_pct"] == "92.29%"
    assert snap["metrics"]["observed_count"] == 0
    assert snap["metrics"]["actual_liquidations_6h"] == "UNKNOWN"
    assert len(snap["data_gaps"]) > 0
    assert "source_paths" in snap
    assert snap["source_paths"]["predictions_jsonl"]["sha256"] is not None
    assert "heartbeat_liveness_statement" in snap


def test_cli_watch_interval_one_produces_two_bounded_snapshots(tmp_path):
    pred = tmp_path / "pred.jsonl"
    events = tmp_path / "events.jsonl"
    out = tmp_path / "watch.jsonl"
    now_ts = int(__import__("time").time())
    pred.write_text(json.dumps({"market": TARGET_MARKET_ID, "rate_apr": 0.73, "util": 0.92, "t": now_ts, "kind": "ws"}) + "\n")
    events.write_text("")
    cmd = [
        sys.executable, "-m", "bot.liq_wsnet.traffic_monitor",
        "--predictions", str(pred), "--events", str(events), "--heartbeat", "",
        "--aux-events", "", "--output", str(out), "--watch", "--interval", "1", "--max-iterations", "2",
    ]
    run = subprocess.run(cmd, text=True, capture_output=True, timeout=8)
    assert run.returncode == 0, run.stderr
    assert run.stdout.count("[Snapshot #") == 2
    snapshots = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(snapshots) == 2


from bot.liq_wsnet.traffic_monitor import (
    ProcessLock,
    RpcRateLimiter,
    OnchainRpcClient,
    load_verifiable_accounts,
    evaluate_r017_flow_status,
    fetch_onchain_liquidations,
    check_reorg,
    DEFAULT_HARD_CUTOFF_UTC,
)


def test_process_lock_mutual_exclusion(tmp_path):
    lock_file = str(tmp_path / "daemon.lock")
    lock1 = ProcessLock(lock_file)
    lock2 = ProcessLock(lock_file)

    assert lock1.acquire() is True
    # Second acquisition must fail
    assert lock2.acquire() is False

    lock1.release()
    # Now second can acquire
    assert lock2.acquire() is True
    lock2.release()


def test_load_verifiable_accounts_filtering_and_hash(tmp_path):
    accounts_file = tmp_path / "positions.json"
    dummy_t5 = {
        "fetched_at": 1791520000,
        "items": [
            {
                "market": {"marketId": TARGET_MARKET_ID},
                "user": {"address": "0x498752d5fa0600cbd613074c151abe15b3fec7cb"},
            },
            {
                "market": {"marketId": TARGET_MARKET_ID},
                "user": {"address": "0x4085da9f593034720d12bec6f37fe6b2c21860b7"},
            },
            {
                "market": {"marketId": "0x1111111111111111111111111111111111111111111111111111111111111111"},
                "user": {"address": "0x9999999999999999999999999999999999999999"},
            },
        ],
    }
    accounts_file.write_text(json.dumps(dummy_t5))

    accs, meta = load_verifiable_accounts(str(accounts_file))
    assert len(accs) == 2
    assert "0x498752d5fa0600cbd613074c151abe15b3fec7cb" in accs
    assert "0x4085da9f593034720d12bec6f37fe6b2c21860b7" in accs
    assert "0x9999999999999999999999999999999999999999" not in accs
    assert meta["status"] == "LOADED"
    assert meta["sha256"] is not None
    assert meta["total_accounts"] == 2


def test_evaluate_r017_flow_status_anti_counterfeiting_rules():
    # Rule 1 & 2: Dynamic assembly with exact numbers and deltas; negative conclusion acceptable
    res_neg = evaluate_r017_flow_status(
        liquidations_24h=0,
        is_24h_full_coverage=True,
        observed_hf_lt1_count=0,
        twap_jump_detected=False,
        reappearance_detected=False,
        total_active_borrowers=50,
        liq_threshold=3,
    )
    assert res_neg["status_code"] == "NO_FLOW"
    assert res_neg["flow_alert_triggered"] is False
    assert res_neg["criterion_a"]["delta"] == -3
    assert "结论为负是可接受、甚至预期的结果" in res_neg["verdict"]
    assert "差值=-3" in res_neg["verdict"]

    # Inversion: Positive flow when liquidations >= 3
    res_pos1 = evaluate_r017_flow_status(
        liquidations_24h=4,
        is_24h_full_coverage=True,
        observed_hf_lt1_count=0,
        twap_jump_detected=False,
        reappearance_detected=False,
        total_active_borrowers=50,
        liq_threshold=3,
    )
    assert res_pos1["status_code"] == "FLOW_DETECTED"
    assert res_pos1["flow_alert_triggered"] is True
    assert res_pos1["criterion_a"]["delta"] == 1

    # Inversion: Positive flow when TWAP jump AND reappearance detected
    res_pos2 = evaluate_r017_flow_status(
        liquidations_24h=1,
        is_24h_full_coverage=True,
        observed_hf_lt1_count=2,
        twap_jump_detected=True,
        reappearance_detected=True,
        new_hf_users=["0x1111", "0x2222"],
        total_active_borrowers=50,
        liq_threshold=3,
    )
    assert res_pos2["status_code"] == "FLOW_DETECTED"
    assert res_pos2["flow_alert_triggered"] is True
    assert res_pos2["criterion_b"]["delta"] == 1

    # Rule 3: Degenerate criteria (denom = 0 or data unknown) marked DEGENERATE and excluded from main verdict
    res_degen1 = evaluate_r017_flow_status(
        liquidations_24h=0,
        is_24h_full_coverage=True,
        observed_hf_lt1_count=0,
        twap_jump_detected=False,
        reappearance_detected=False,
        total_active_borrowers=0,  # Denom near zero: criterion B degenerates and is excluded
        liq_threshold=3,
    )
    assert res_degen1["is_degenerate"] is True
    assert res_degen1["criterion_b"]["status"] == "DEGENERATE"
    assert res_degen1["flow_alert_triggered"] is False
    assert any("分母接近0" in f for f in res_degen1["degenerate_factors"])

    # Degenerate due to incomplete 24h coverage: criterion A degenerates
    res_degen2 = evaluate_r017_flow_status(
        liquidations_24h="UNKNOWN",
        is_24h_full_coverage=False,
        observed_hf_lt1_count=0,
        twap_jump_detected=False,
        reappearance_detected=False,
        total_active_borrowers=10,
        liq_threshold=3,
    )
    assert res_degen2["is_degenerate"] is True
    assert res_degen2["criterion_a"]["status"] == "DEGENERATE"
    assert any("24h 区块时间覆盖不足" in f for f in res_degen2["degenerate_factors"])

    # Both criteria degenerate -> overall status DEGENERATE
    res_all_degen = evaluate_r017_flow_status(
        liquidations_24h="UNKNOWN",
        is_24h_full_coverage=False,
        observed_hf_lt1_count=0,
        twap_jump_detected=False,
        reappearance_detected=False,
        total_active_borrowers=0,
        liq_threshold=3,
    )
    assert res_all_degen["status_code"] == "DEGENERATE"
    assert res_all_degen["is_degenerate"] is True
    assert res_all_degen["flow_alert_triggered"] is False


def test_fetch_onchain_liquidations_dedup_and_coverage():
    class MockRpc:
        def __init__(self):
            self.limiter = RpcRateLimiter(max_rps=100.0)

        def call_raw(self, method, params):
            if method == "eth_getLogs":
                return [
                    {
                        "blockNumber": "0x5000000",
                        "transactionHash": "0x" + "1" * 64,
                        "logIndex": "0x1",
                        "topics": [
                            "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41",
                            TARGET_MARKET_ID,
                            "0x000000000000000000000000498752d5fa0600cbd613074c151abe15b3fec7cb",
                            "0x0000000000000000000000003586aa1db9523bb223916b8ec0405261c8a625e1",
                        ],
                        "data": "0x" + "0" * 64 * 5,
                    },
                    # Duplicate
                    {
                        "blockNumber": "0x5000000",
                        "transactionHash": "0x" + "1" * 64,
                        "logIndex": "0x1",
                        "topics": [
                            "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41",
                            TARGET_MARKET_ID,
                            "0x000000000000000000000000498752d5fa0600cbd613074c151abe15b3fec7cb",
                            "0x0000000000000000000000003586aa1db9523bb223916b8ec0405261c8a625e1",
                        ],
                        "data": "0x" + "0" * 64 * 5,
                    },
                ]
            return None

    mock_client = MockRpc()
    events, meta = fetch_onchain_liquidations(mock_client, from_block=100, to_block=200, step_blocks=500)
    assert len(events) == 1
    assert meta["total_logs_fetched"] == 2
    assert meta["deduped_events_count"] == 1
    assert meta["full_coverage"] is True


def test_check_reorg_logic(tmp_path):
    class MockRpcReorg:
        def __init__(self, block_hash):
            self.block_hash = block_hash

        def call_raw(self, method, params):
            if method == "eth_getBlockByNumber":
                return {"number": params[0], "hash": self.block_hash}
            return None

    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps({
        "last_scanned_block": 1000,
        "last_block_hash": "0xaaaa",
    }))

    # Case 1: Hash matches -> no reorg
    rpc_ok = MockRpcReorg("0xaaaa")
    res_ok = check_reorg(rpc_ok, str(state_file))
    assert res_ok["reorg_detected"] is False

    # Case 2: Hash mismatch -> reorg detected
    rpc_mismatch = MockRpcReorg("0xbbbb")
    res_reorg = check_reorg(rpc_mismatch, str(state_file))
    assert res_reorg["reorg_detected"] is True
    assert "mismatch" in res_reorg["reason"]


def test_rpc_rate_limiter_and_http_4xx_halt():
    limiter = RpcRateLimiter(max_rps=100.0)
    assert limiter.max_rps == 100.0

    class DummyClient:
        def __init__(self, limiter):
            self.limiter = limiter

        def call_raw(self, method, params):
            raise urllib.error.HTTPError(
                url="http://mock",
                code=403,
                msg="Forbidden",
                hdrs={},
                fp=None,
            )

    client = DummyClient(limiter)
    # 4xx HTTPError must raise fatal error immediately
    import pytest
    with pytest.raises(Exception):
        OnchainRpcClient.call_raw(client, "eth_blockNumber", [])


from bot.liq_wsnet.traffic_monitor import evaluate_onchain_positions


def test_evaluate_onchain_positions_calculation():
    class MockPositionRpc:
        def __init__(self):
            self.limiter = RpcRateLimiter(max_rps=100.0)

        def call_raw(self, method, params):
            data = params[0].get("data", "")
            scale = 10**12
            if data.startswith("0x2c3c9157"):
                # idToMarketParams: loan, collateral, oracle, irm, lltv (0.625 wad)
                res = "0x" + "00" * 32 * 2 + "00" * 12 + "cde9599059f8ae6d6b9f33a0af7877827ec75f16" + "00" * 32 + f"{625000000000000000:064x}"
                return res
            elif data.startswith("0x5c60e39a"):
                # market: totalSupplyAssets, totalSupplyShares, totalBorrowAssets, totalBorrowShares, lastUpdate, fee
                res = "0x" + f"{2*scale:064x}" + f"{2*scale:064x}" + f"{scale:064x}" + f"{scale:064x}" + f"{100:064x}" + f"{0:064x}"
                return res
            elif data.startswith("0xa035b1fe"):
                # oracle price: 1e36
                return hex(10**36)
            elif data.startswith("0x93c52062"):
                # borrower 1: collateral=scale, borrowShares=scale -> debt=scale, max_borrow=0.625*scale -> HF < 1
                # borrower 2: collateral=2*scale, borrowShares=scale -> debt=scale, max_borrow=1.25*scale -> HF > 1
                # borrower 3: collateral=scale, borrowShares=0 -> inactive
                if "1111" in data:
                    return "0x" + f"{0:064x}" + f"{scale:064x}" + f"{scale:064x}"
                elif "2222" in data:
                    return "0x" + f"{0:064x}" + f"{scale:064x}" + f"{2*scale:064x}"
                else:
                    return "0x" + f"{0:064x}" + f"{0:064x}" + f"{scale:064x}"
            return "0x"

    rpc = MockPositionRpc()
    accounts = [
        "0x" + "1" * 40,
        "0x" + "2" * 40,
        "0x" + "3" * 40,
    ]
    res = evaluate_onchain_positions(rpc, accounts)
    assert res["status"] == "VALID"
    assert res["inventory_complete"] is False
    assert res["total_accounts_checked"] == 3
    assert res["active_borrowers"] == 2
    assert res["observed_hf_lt1_count"] == 1
    assert res["full_inventory_hf_lt1_count"] == "UNKNOWN"
    assert len(res["observed_hf_lt1_positions"]) == 1
    assert res["observed_hf_lt1_positions"][0]["user"] == "0x" + "1" * 40
    assert 0.62 <= res["observed_hf_lt1_positions"][0]["health_factor"] <= 0.63
    assert res["fee_free_read_evidence"]["gas_cost"] == 0


def test_counterexample_1_coverage_insufficient_window_rejected(tmp_path):
    """Counterexample 1 (Rule 1 & Rule 3):

    Old implementation falsely treated head-2000..head (duration ~2000s) as full 24h coverage
    and reported liquidations_24h=0.
    New implementation MUST report liquidations_24h='UNKNOWN' and window_full_24h_coverage=False
    until continuous 24h (86400s) is accumulated. Zero in incomplete window CANNOT be 24h=0.
    """
    class MockRpcCoverage:
        def __init__(self):
            self.limiter = RpcRateLimiter(max_rps=100.0)

        def call_raw(self, method, params):
            if method == "eth_blockNumber":
                return hex(100000)
            elif method == "eth_getBlockByNumber":
                blk_num = int(params[0], 16)
                # 2000 blocks with 1s block time = 2000 seconds (< 86400s)
                return {
                    "number": hex(blk_num),
                    "hash": f"0xhash{blk_num}",
                    "timestamp": hex(1700000000 + blk_num),
                }
            elif method == "eth_getLogs":
                return []
            elif method == "eth_call":
                data = params[0].get("data", "")
                if data.startswith("0x2c3c9157"):
                    return "0x" + "00" * 32 * 2 + "00" * 12 + "cde9599059f8ae6d6b9f33a0af7877827ec75f16" + "00" * 32 + f"{625000000000000000:064x}"
                elif data.startswith("0x5c60e39a"):
                    return "0x" + f"{10**12:064x}" * 4 + f"{100:064x}" + f"{0:064x}"
                elif data.startswith("0xa035b1fe"):
                    return hex(10**36)
                elif data.startswith("0x93c52062"):
                    return "0x" + "00" * 64 * 3
            return "0x"

    rpc = MockRpcCoverage()
    state_file = str(tmp_path / "state_cov.json")
    acc_file = str(tmp_path / "accs.json")
    with open(acc_file, "w") as f:
        json.dump(["0x" + "1" * 40], f)

    snapshot = take_onchain_traffic_snapshot(
        rpc_client=rpc,
        accounts_file=acc_file,
        state_file=state_file,
        step_blocks=2000,
    )

    cov = snapshot["events_coverage"]
    assert cov["window_full_24h_coverage"] is False
    assert cov["status"] == "INCOMPLETE_WINDOW"
    assert snapshot["onchain_liquidations"]["observed_in_window"] == "UNKNOWN"
    assert snapshot["flow_verdict"]["criterion_a"]["status"] == "DEGENERATE"
    assert "无法折算" in str(snapshot["flow_verdict"]["criterion_a"]["delta"])


def test_counterexample_2_hf_static_without_twap_does_not_trigger_alert():
    """Counterexample 2 (Rule 1 & Rule 2):

    Old implementation triggered alert whenever hf_less_than_1_count > 0.
    New implementation requires independent criteria:
    - Criterion A (24h liq >= 3): requires 24h full coverage
    - Criterion B (TWAP jump + HF<1 reappearance): requires confirmed TWAP jump AND new positions.
    Static observation of existing positions CANNOT trigger alert!
    """
    # Case: static HF<1 positions exist, but NO TWAP jump (twap_jump_detected=False)
    status_res = evaluate_r017_flow_status(
        liquidations_24h="UNKNOWN",
        is_24h_full_coverage=False,
        observed_hf_lt1_count=2,  # Static observation!
        twap_jump_detected=False,
        reappearance_detected=False,
        new_hf_users=[],
        total_active_borrowers=20,
    )
    # Old implementation would fail here because it alerted on hf_less_than_1_count > 0!
    assert status_res["flow_alert_triggered"] is False
    assert status_res["criterion_b"]["status"] == "NOT_TRIGGERED"
    assert "缺少 TWAP 跳变证据" in str(status_res["criterion_b"]["delta"])

    # Case: TWAP jump occurs, but positions were already known (no new users)
    status_no_new = evaluate_r017_flow_status(
        liquidations_24h=0,
        is_24h_full_coverage=True,
        observed_hf_lt1_count=2,
        twap_jump_detected=True,
        reappearance_detected=False,  # Already existed
        new_hf_users=[],
        total_active_borrowers=20,
    )
    assert status_no_new["flow_alert_triggered"] is False
    assert status_no_new["status_code"] == "NO_FLOW"


def test_counterexample_3_first_request_strict_interval_and_rps():
    """Counterexample 3:

    Old implementation allowed startup burst (first request t=0, second t=10 resulting in >0.1 rps).
    New RpcRateLimiter enforces virtual scheduling, guaranteed >= 10s between calls,
    and effective_mean_rps strictly <= max_rps.
    """
    limiter = RpcRateLimiter(max_rps=10.0)  # scale for fast unit test: min_interval = 0.1s
    assert limiter.min_interval == 0.1

    t0 = time.monotonic()
    limiter.wait_turn()
    rps_after_1 = limiter.effective_mean_rps()
    assert rps_after_1 <= 10.0  # Never exceeds ceiling

    limiter.wait_turn()
    t1 = time.monotonic()
    assert (t1 - t0) >= 0.095  # Strict interval maintained
    rps_after_2 = limiter.effective_mean_rps()
    assert rps_after_2 <= 10.0
    assert limiter.interval_violations_count == 0


def test_counterexample_4_partial_accounts_inventory_incomplete_separation():
    """Counterexample 4:

    Old implementation claimed hf_inventory_status='CURRENT' on historical T5 snapshot.
    New implementation strictly separates observed_hf_lt1_count from full_inventory_hf_lt1_count,
    marking inventory_complete=False and full_inventory_hf_lt1_count='UNKNOWN'.
    """
    class MockAccRpc:
        def __init__(self):
            self.limiter = RpcRateLimiter(max_rps=100.0)

        def call_raw(self, method, params):
            scale = 10**12
            data = params[0].get("data", "")
            if data.startswith("0x2c3c9157"):
                return "0x" + "00" * 32 * 2 + "00" * 12 + "cde9599059f8ae6d6b9f33a0af7877827ec75f16" + "00" * 32 + f"{625000000000000000:064x}"
            elif data.startswith("0x5c60e39a"):
                return "0x" + f"{2*scale:064x}" * 4 + f"{100:064x}" + f"{0:064x}"
            elif data.startswith("0xa035b1fe"):
                return hex(10**36)
            elif data.startswith("0x93c52062"):
                return "0x" + "00" * 64 * 3
            return "0x"

    rpc = MockAccRpc()
    res = evaluate_onchain_positions(rpc, ["0x" + "9" * 40])
    assert res["inventory_complete"] is False
    assert res["inventory_status"] == "HISTORICAL_T5_SAMPLE_ONLY"
    assert res["full_inventory_hf_lt1_count"] == "UNKNOWN"
    assert "T5 historical positions sample" in res["inventory_reason"]


def test_counterexample_5_partial_multicall_failure_and_dust_strict_finite():
    """Counterexample 5:

    Old implementation:
    1. Ignored subcall failures with 'continue', masking missing accounts.
    2. Counted 1/2 wei dust debt as real HF<1 positions.
    3. Serialized float('inf') into JSON violating strict finite JSON.
    New implementation:
    1. Records failed_subcalls and reports PARTIAL_FAILURES.
    2. Classifies <=10000 wei debt as dust_positions and excludes from observed_hf_lt1_count.
    3. Passes json.dumps(..., allow_nan=False) without throwing ValueError.
    """
    class MockDustRpc:
        def __init__(self):
            self.limiter = RpcRateLimiter(max_rps=100.0)

        def call_raw(self, method, params):
            data = params[0].get("data", "")
            if data.startswith("0x2c3c9157"):
                return "0x" + "00" * 32 * 2 + "00" * 12 + "cde9599059f8ae6d6b9f33a0af7877827ec75f16" + "00" * 32 + f"{625000000000000000:064x}"
            elif data.startswith("0x5c60e39a"):
                return "0x" + f"{10**18:064x}" * 4 + f"{100:064x}" + f"{0:064x}"
            elif data.startswith("0xa035b1fe"):
                return hex(10**36)
            elif data.startswith("0x93c52062"):
                if "aaaa" in data:
                    # Dust debt: 2 wei borrow shares, 0 collateral -> d_now = 2 wei
                    return "0x" + f"{0:064x}" + f"{2:064x}" + f"{0:064x}"
                elif "bbbb" in data:
                    # Valid position with 0 debt (health_factor should be None, ratio=0.0)
                    return "0x" + f"{0:064x}" + f"{0:064x}" + f"{10**18:064x}"
                elif "cccc" in data:
                    # Subcall failure simulation: empty response
                    return "0x"
            return "0x"

    rpc = MockDustRpc()
    accounts = [
        "0x" + "a" * 40,
        "0x" + "b" * 40,
        "0x" + "c" * 40,
    ]
    res = evaluate_onchain_positions(rpc, accounts)

    # 1. Subcall failure reported
    assert res["status"] == "PARTIAL_FAILURES"
    assert res["failed_subcalls_count"] == 1
    assert res["failed_subcalls"][0]["user"] == "0x" + "c" * 40

    # 2. Dust filtering: 2 wei debt must be in dust_positions, NOT observed_hf_lt1
    assert res["dust_positions_count"] == 1
    assert res["observed_hf_lt1_count"] == 0
    assert res["dust_positions"][0]["user"] == "0x" + "a" * 40

    # 3. Strict finite JSON verification (raises ValueError if NaN or Inf present)
    json_str = json.dumps(res, allow_nan=False)
    assert "Infinity" not in json_str
    assert "NaN" not in json_str




