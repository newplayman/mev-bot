import datetime
import json
import multiprocessing
import os
import sqlite3
import sys
import time
import urllib.error
import uuid
from unittest.mock import MagicMock, patch

import pytest

# Ensure tools/onchain_research is on path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "onchain_research"))

import gen_rh_rpc_pool as pool_module
from gen_rh_rpc_pool import (
    ALLOWED_METHODS,
    DEFAULT_CONFIG_PATH,
    AllEndpointsInCooldownError,
    EndpointPacer,
    NoCapableEndpointError,
    PacerError,
    RhRpcPool,
    redact_secret_url,
    sanitize_exception,
)

# Dedicated external test directories (never deleted/cleaned up per safety requirements)
EXTERNAL_TEST_BASE = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/fix1/test_runs"


def create_dedicated_test_dir(prefix: str) -> str:
    """Create a dedicated unique external directory without deleting existing artifacts."""
    unique_name = f"{prefix}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    dir_path = os.path.join(EXTERNAL_TEST_BASE, unique_name)
    os.makedirs(dir_path, exist_ok=True)
    return dir_path


def test_pool_json_structure_and_chain_id():
    """Verify rh_rpc_pool.json loads with correct RH chain ID, defaults, and no secrets."""
    assert os.path.exists(DEFAULT_CONFIG_PATH)
    with open(DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["chain_id"] == 4663
    assert data["chain_id_hex"].lower() == "0x1237"
    assert data["defaults"]["hard_cap_rps"] <= 5.0
    assert data["defaults"]["default_rps"] <= 2.0

    # Ensure no API keys or token strings in URLs
    for ep in data["endpoints"]:
        url = ep.get("url", "")
        assert "key=" not in url.lower()
        assert "token=" not in url.lower()
        assert "secret=" not in url.lower()

    # Explicit fallback permission does not enable Alchemy without runtime credentials/probes.
    alchemy = next(ep for ep in data["endpoints"] if ep.get("tier") == 2)
    assert alchemy.get("opt_in") is True
    assert alchemy.get("status") == "DOCUMENTED_SUPPORT_RUNTIME_UNVERIFIED"
    assert "key_file_ref" not in alchemy


def test_method_allowlist():
    """Verify method allowlist accepts safe read-only methods and rejects non-whitelisted."""
    pool = RhRpcPool(pacing_db=None)

    for method in ["eth_blockNumber", "eth_call", "eth_getCode", "eth_getLogs", "eth_chainId", "eth_getBlockByNumber"]:
        assert pool.is_method_allowed(method) is True

    disallowed = ["eth_sendRawTransaction", "personal_sign", "debug_traceTransaction", "admin_nodeInfo"]
    for method in disallowed:
        assert pool.is_method_allowed(method) is False
        with pytest.raises(ValueError, match="not in allowed read-only RPC methods"):
            pool.request(method)


def test_capability_filtering_and_priority():
    """Verify routing matches capabilities (archive vs head vs log span) and priority."""
    pool = RhRpcPool(pacing_db=None)

    # 1. Historical request must filter to archive-capable endpoints (Pocket, dRPC)
    capable_hist, active_hist = pool.get_candidate_endpoints("eth_call", block_param=hex(83000000))
    hist_aliases = [ep["alias"] for ep in active_hist]
    assert "rh_pocket" in hist_aliases
    assert "rh_drpc" in hist_aliases
    assert "rh_official" not in hist_aliases
    assert "rh_blxr" not in hist_aliases
    assert hist_aliases.index("rh_pocket") < hist_aliases.index("rh_drpc")

    # 1b. A receipt block header at an explicit height requires archive capability.
    _, header_hist = pool.get_candidate_endpoints("eth_getBlockByNumber", params=[hex(83000000), False])
    header_hist_aliases = [ep["alias"] for ep in header_hist]
    assert "rh_pocket" in header_hist_aliases
    assert "rh_drpc" in header_hist_aliases
    assert "rh_official" not in header_hist_aliases
    assert "rh_blxr" not in header_hist_aliases

    # A current header can use ordinary head-capable endpoints.
    _, header_head = pool.get_candidate_endpoints("eth_getBlockByNumber", params=["latest", False])
    header_head_aliases = [ep["alias"] for ep in header_head]
    assert "rh_official" in header_head_aliases
    assert "rh_blxr" in header_head_aliases

    # 2. Latest head request allows official and blxr
    capable_head, active_head = pool.get_candidate_endpoints("eth_blockNumber")
    head_aliases = [ep["alias"] for ep in active_head]
    assert "rh_pocket" in head_aliases
    assert "rh_drpc" in head_aliases
    assert "rh_official" in head_aliases
    assert "rh_blxr" in head_aliases
    # Research priority: non-official before official
    assert head_aliases.index("rh_pocket") < head_aliases.index("rh_official")
    assert head_aliases.index("rh_drpc") < head_aliases.index("rh_official")

    # 3. Log span of 500 blocks filters out dRPC (free limit <= 100) and blxr (no getLogs)
    capable_logs, active_logs = pool.get_candidate_endpoints("eth_getLogs", span_blocks=500)
    log_aliases = [ep["alias"] for ep in active_logs]
    assert "rh_pocket" in log_aliases
    assert "rh_official" in log_aliases
    assert "rh_drpc" not in log_aliases
    assert "rh_blxr" not in log_aliases


def test_no_capable_endpoint_raises_without_rpc():
    """Verify request raises NoCapableEndpointError immediately if capabilities mismatch."""
    pool = RhRpcPool(pacing_db=None)

    # Disable pocket and drpc, leaving only head-only endpoints (official, blxr)
    for ep in pool.endpoints:
        if ep["alias"] in ("rh_pocket", "rh_drpc"):
            ep["enabled"] = False

    # Historical call should raise NoCapableEndpointError without attempting any RPC
    with patch("urllib.request.urlopen") as mock_url:
        with pytest.raises(NoCapableEndpointError, match="archive_state or getLogs span mismatch"):
            pool.request("eth_call", block_param=hex(83000000))
        with pytest.raises(NoCapableEndpointError, match="archive_state or getLogs span mismatch"):
            pool.request("eth_getBlockByNumber", [hex(83000000), False])
        assert mock_url.call_count == 0


def test_all_endpoints_in_cooldown_raises_or_waits():
    """Verify pool raises AllEndpointsInCooldownError or waits if configured."""
    pool = RhRpcPool(pacing_db=None, wait_for_cooldown=False)

    # Put all endpoints in cooldown
    future_time = time.time() + 15.0
    for ep in pool.endpoints:
        pool.pacer._in_process_cooldown[ep["alias"]] = future_time

    with patch("urllib.request.urlopen") as mock_url:
        with pytest.raises(AllEndpointsInCooldownError, match="currently in cooldown"):
            pool.request("eth_blockNumber")
        assert mock_url.call_count == 0

    # With wait_for_cooldown=True and short wait, it waits and succeeds
    pool_wait = RhRpcPool(pacing_db=None, wait_for_cooldown=True, max_cooldown_wait_s=2.0)
    now = time.time()
    for ep in pool_wait.endpoints:
        pool_wait.pacer._in_process_cooldown[ep["alias"]] = now + 0.15

    mock_resp = MagicMock()
    mock_resp.read.return_value = b'{"jsonrpc": "2.0", "id": 1, "result": "0x502d000"}'
    mock_resp.__enter__.return_value = mock_resp

    with patch("urllib.request.urlopen", return_value=mock_resp):
        t0 = time.time()
        res = pool_wait.request("eth_blockNumber")
        elapsed = time.time() - t0
        assert elapsed >= 0.14
        assert res["result"] == "0x502d000"


def _worker_pace(db_path: str, alias: str, target_rps: float, result_queue: multiprocessing.Queue):
    """Subprocess worker function for multiprocess pacing test."""
    pacer = EndpointPacer(db_path=db_path, hard_cap_rps=5.0)
    scheduled_ts = pacer.wait_and_mark(alias, target_rps)
    actual_ts = time.time()
    result_queue.put((scheduled_ts, actual_ts))


def test_multiprocess_actual_spacing():
    """Verify that multiple processes sharing SQLite DB strictly enforce global request gap."""
    test_dir = create_dedicated_test_dir("multiprocess_spacing")
    db_path = os.path.join(test_dir, "shared_pacer.db")

    alias = "shared_multiprocess_endpoint"
    target_rps = 4.0  # gap = 0.25s
    num_processes = 4

    q = multiprocessing.Queue()
    processes = []
    for _ in range(num_processes):
        p = multiprocessing.Process(target=_worker_pace, args=(db_path, alias, target_rps, q))
        processes.append(p)

    # Launch all concurrently
    for p in processes:
        p.start()

    for p in processes:
        p.join(timeout=10.0)

    results = [q.get(timeout=5.0) for _ in range(num_processes)]

    assert len(results) == num_processes, f"Expected {num_processes} results, got {len(results)}"
    assert all(p.exitcode == 0 for p in processes)

    # Check actual inter-process handoff times, not only reserved timestamps.
    results.sort(key=lambda x: x[1])

    # Check spacing between consecutive executions
    expected_gap = 1.0 / target_rps  # 0.25s
    for i in range(len(results) - 1):
        diff = results[i + 1][1] - results[i][1]
        # Should be at least expected_gap (allowing small floating point epsilon)
        assert diff >= expected_gap - 0.03, f"Gap between process {i} and {i+1} was {diff:.4f}s < {expected_gap}s"


def test_forced_db_lock_failure_fail_closed():
    """Verify pacer fails closed with PacerError when SQLite lock cannot be acquired."""
    test_dir = create_dedicated_test_dir("lock_failure")
    db_path = os.path.join(test_dir, "locked_pacer.db")

    # Initialize pacer with very short timeout
    pacer = EndpointPacer(db_path=db_path, hard_cap_rps=5.0, timeout_s=0.2)

    # In a separate connection, hold an exclusive transaction lock
    blocker_conn = sqlite3.connect(db_path)
    blocker_conn.isolation_level = None
    blocker_conn.execute("BEGIN EXCLUSIVE")

    try:
        # Pacer must fail closed by raising PacerError, NOT fall back to in-process memory
        with pytest.raises(PacerError, match="fail-closed"):
            pacer.wait_and_mark("test_endpoint", target_rps=2.0)
    finally:
        blocker_conn.execute("ROLLBACK")
        blocker_conn.close()


def _worker_record_429(db_path: str, alias: str, result_queue: multiprocessing.Queue):
    """Subprocess worker that triggers a 429 on the shared SQLite database."""
    pacer = EndpointPacer(db_path=db_path, timeout_s=5.0)
    until = pacer.record_cooldown(alias, base_s=5.0, multiplier=2.0, is_429=True)
    result_queue.put(until)


def _worker_record_cooldowns(db_path: str, aliases: list, result_queue: multiprocessing.Queue):
    """Subprocess that records shared cooldowns after a caller selected candidates."""
    pacer = EndpointPacer(db_path=db_path, timeout_s=5.0)
    expirations = [pacer.record_cooldown(alias, is_429=True) for alias in aliases]
    result_queue.put(max(expirations))


def test_cross_process_cooldown_during_pacing_prevents_rpc():
    """A candidate cooled by another process during pacing must not reach urlopen."""
    test_dir = create_dedicated_test_dir("cooldown_during_pacing")
    db_path = os.path.join(test_dir, "shared_cooldown.db")
    pool = RhRpcPool(pacing_db=db_path)
    _, initial_candidates = pool.get_candidate_endpoints("eth_blockNumber")
    assert initial_candidates

    original_wait = pool.pacer.wait_and_mark
    race_started = False

    def wait_after_cross_process_cooldown(alias: str, target_rps: float):
        nonlocal race_started
        if not race_started:
            race_started = True
            q = multiprocessing.Queue()
            aliases = [ep["alias"] for ep in pool.endpoints if ep.get("enabled", True)]
            worker = multiprocessing.Process(
                target=_worker_record_cooldowns, args=(db_path, aliases, q)
            )
            worker.start()
            worker.join(timeout=10.0)
            assert worker.exitcode == 0
            assert q.get(timeout=5.0) > time.time()
        return original_wait(alias, target_rps)

    pool.pacer.wait_and_mark = wait_after_cross_process_cooldown
    with patch("urllib.request.urlopen") as mock_url:
        with pytest.raises(AllEndpointsInCooldownError, match="entered cooldown before request"):
            pool.request("eth_blockNumber")
        assert mock_url.call_count == 0


def test_cross_process_429_exponential_progression():
    """Verify 429 exponential cooldown increases consecutively across distinct processes."""
    test_dir = create_dedicated_test_dir("cooldown_progression")
    db_path = os.path.join(test_dir, "cooldown_shared.db")

    alias = "shared_429_endpoint"
    q = multiprocessing.Queue()

    # Step 1: Process 1 encounters 429 (error count 1 -> backoff = max(5 * 2^0, 10.0) = 10s)
    p1 = multiprocessing.Process(target=_worker_record_429, args=(db_path, alias, q))
    p1.start()
    p1.join(timeout=5.0)
    until_1 = q.get()

    # Step 2: Process 2 encounters 429 (error count 2 -> backoff = max(5 * 2^1, 10.0) = 10s or 20s if multiplier applies)
    p2 = multiprocessing.Process(target=_worker_record_429, args=(db_path, alias, q))
    p2.start()
    p2.join(timeout=5.0)
    until_2 = q.get()

    # Step 3: Process 3 encounters 429 (error count 3 -> backoff = 5 * 2^2 = 20s or 40s)
    p3 = multiprocessing.Process(target=_worker_record_429, args=(db_path, alias, q))
    p3.start()
    p3.join(timeout=5.0)
    until_3 = q.get()

    # Verify consecutive error count and increasing cooldown duration across processes
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT consecutive_errors FROM endpoint_state WHERE alias = ?", (alias,))
        err_count = cursor.fetchone()[0]
        assert err_count == 3

    assert until_2 > until_1
    assert until_3 > until_2


def test_secret_url_failure_sanitization():
    """Verify secret URLs and credentials are never exposed in exceptions, stats, or logs."""
    secret_key = "SECRET_KEY_NEVER_LEAK_12345"
    secret_url = f"https://rpc.example.com/v2/{secret_key}?apiKey=TOP_SECRET_TOKEN_999"

    # 1. URL redaction utility
    redacted = redact_secret_url(secret_url)
    assert secret_key not in redacted
    assert "TOP_SECRET_TOKEN_999" not in redacted
    assert "<REDACTED>" in redacted

    # 2. Pool execution failure with secret URL
    config = {
        "chain_id": 4663,
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [
            {
                "alias": "secret_ep",
                "url": secret_url,
                "tier": 0,
                "priority": 1,
                "enabled": True,
                "capabilities": {"head_state": True},
            }
        ],
    }

    pool = RhRpcPool(config_dict=config, pacing_db=None)

    def mock_urlopen_secret(req, timeout=10.0):
        # Simulate URLError containing the full URL
        raise urllib.error.URLError(f"Connection refused to {secret_url}")

    with patch("urllib.request.urlopen", side_effect=mock_urlopen_secret):
        with pytest.raises(RuntimeError) as exc_info:
            pool.request("eth_blockNumber")

        err_str = str(exc_info.value)
        assert secret_key not in err_str
        assert "TOP_SECRET_TOKEN_999" not in err_str
        assert "secret_ep" in err_str

    # 3. Verify stats do not contain secrets
    for reason in pool.stats["fallback_reasons"]:
        assert secret_key not in reason

    # Provider JSON errors can echo the credential URL too; expose only code/alias.
    provider_message = f"request to {secret_url} failed"
    mock_error_resp = MagicMock()
    mock_error_resp.read.return_value = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32000, "message": provider_message},
    }).encode("utf-8")
    mock_error_resp.__enter__.return_value = mock_error_resp
    pool.pacer._in_process_cooldown.clear()
    with patch("urllib.request.urlopen", return_value=mock_error_resp):
        with pytest.raises(RuntimeError) as provider_exc:
            pool.request("eth_blockNumber")
    assert secret_key not in str(provider_exc.value)
    assert "TOP_SECRET_TOKEN_999" not in str(provider_exc.value)
    assert "-32000" in str(provider_exc.value)

    # Malformed provider error codes are not trusted as output text either.
    mock_error_resp.read.return_value = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": secret_url, "message": provider_message},
    }).encode("utf-8")
    pool.pacer._in_process_cooldown.clear()
    with patch("urllib.request.urlopen", return_value=mock_error_resp):
        with pytest.raises(RuntimeError) as malformed_code_exc:
            pool.request("eth_blockNumber")
    assert secret_key not in str(malformed_code_exc.value)
    assert "TOP_SECRET_TOKEN_999" not in str(malformed_code_exc.value)


def test_alchemy_opt_in_and_unsupported_chain_gating():
    """Verify Alchemy endpoint requires explicit opt-in and chainId verification."""
    # Case A: Explicitly configured opt-in still stays disabled when env credentials are absent.
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": ""}):
        pool = RhRpcPool(pacing_db=None)
        alchemy_ep = next(ep for ep in pool.endpoints if ep.get("tier") == 2)
        assert alchemy_ep.get("enabled") is False
        assert alchemy_ep.get("status") == "UNKNOWN"

    # Case B: opt_in is True, but endpoint returns unsupported chain (e.g. Ethereum 0x1) -> must NOT enable
    mock_wrong_chain_resp = MagicMock()
    mock_wrong_chain_resp.read.return_value = b'{"jsonrpc": "2.0", "id": 1, "result": "0x1"}'
    mock_wrong_chain_resp.__enter__.return_value = mock_wrong_chain_resp

    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.com/mock-alchemy"}):
        with patch("urllib.request.urlopen", return_value=mock_wrong_chain_resp):
            pool_optin = RhRpcPool(pacing_db=None, opt_in_alchemy=True)
            alchemy_ep = next(ep for ep in pool_optin.endpoints if ep.get("tier") == 2)
            assert alchemy_ep.get("enabled") is False
            assert alchemy_ep.get("status") == "UNKNOWN"

    # Case C: identity alone is insufficient; an actual head read is required.
    mock_right_chain_resp = MagicMock()
    mock_right_chain_resp.read.return_value = b'{"jsonrpc": "2.0", "id": 1, "result": "0x1237"}'
    mock_right_chain_resp.__enter__.return_value = mock_right_chain_resp
    mock_head_resp = MagicMock()
    mock_head_resp.read.return_value = b'{"jsonrpc": "2.0", "id": 1, "result": "0x502d000"}'
    mock_head_resp.__enter__.return_value = mock_head_resp

    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.com/mock-alchemy"}):
        with patch("urllib.request.urlopen", side_effect=[mock_right_chain_resp, mock_head_resp]):
            pool_verified = RhRpcPool(pacing_db=None, opt_in_alchemy=True)
            alchemy_ep = next(ep for ep in pool_verified.endpoints if ep.get("tier") == 2)
            assert alchemy_ep.get("enabled") is True
            assert alchemy_ep.get("status") == "HEAD_VERIFIED"
            assert alchemy_ep["capabilities"]["head_state"] is True
            assert alchemy_ep["capabilities"]["archive_state"] is False
            assert alchemy_ep["capabilities"]["eth_call"] is False
            assert alchemy_ep["capabilities"]["eth_getLogs"] is False
            assert pool_verified.stats["alchemy_probe_attempts"] == 2
            assert pool_verified.stats["alchemy_probe_successes"] == 2
            assert pool_verified.stats["alchemy_probe_reasons"] == {
                "startup_capability_probe:eth_chainId": 1,
                "startup_capability_probe:eth_blockNumber": 1,
            }
            _, head_candidates = pool_verified.get_candidate_endpoints("eth_blockNumber")
            assert alchemy_ep in head_candidates
            _, history_candidates = pool_verified.get_candidate_endpoints("eth_call", block_param="0x1")
            assert alchemy_ep not in history_candidates
            _, log_candidates = pool_verified.get_candidate_endpoints("eth_getLogs", span_blocks=1)
            assert alchemy_ep not in log_candidates
            _, receipt_candidates = pool_verified.get_candidate_endpoints("eth_getTransactionReceipt")
            assert alchemy_ep not in receipt_candidates


def test_unknown_string_capabilities_fail_closed():
    """UNKNOWN strings are data and cannot pass archive/log capability gates."""
    config = {
        "chain_id": 4663,
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [{
            "alias": "unknown_caps", "tier": 0, "priority": 1, "enabled": True,
            "capabilities": {
                "head_state": True, "eth_call": True, "archive_state": "UNKNOWN",
                "eth_getLogs": "UNKNOWN", "max_getlogs_span": 5000,
            },
        }],
    }
    pool = RhRpcPool(config_dict=config, pacing_db=None)
    _, history = pool.get_candidate_endpoints("eth_call", block_param="0x123")
    _, logs = pool.get_candidate_endpoints("eth_getLogs", span_blocks=1)
    assert history == []
    assert logs == []


def test_alchemy_metrics_count_only_actual_alchemy_use():
    """Generic public failures do not inflate Alchemy attempts or its share."""
    config = {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0, "max_retries": 0},
        "endpoints": [
            {"alias": "public_primary", "url": "https://public.example", "tier": 0,
             "priority": 1, "rps": 5, "enabled": True,
             "capabilities": {"head_state": True, "eth_chainId": True}},
            {"alias": "rh_alchemy_lastresort", "url": "https://alchemy.example", "tier": 2,
             "priority": 99, "rps": 5, "enabled": True,
             "capabilities": {"head_state": True, "eth_chainId": True}},
        ],
    }
    fail = urllib.error.URLError("public provider unavailable")
    ok = MagicMock()
    ok.read.return_value = b'{"jsonrpc":"2.0","id":1,"result":"0x1237"}'
    ok.__enter__.return_value = ok
    head = MagicMock()
    head.read.return_value = b'{"jsonrpc":"2.0","id":1,"result":"0x502d000"}'
    head.__enter__.return_value = head
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://alchemy.example"}):
        with patch("urllib.request.urlopen", side_effect=[ok, head, fail, ok]):
            pool = RhRpcPool(config_dict=config, pacing_db=None, opt_in_alchemy=True)
            result = pool.request("eth_chainId")
    assert result["result"] == "0x1237"
    assert pool.stats["fallback_events"] == 1
    assert pool.stats["alchemy_attempts"] == 1
    assert pool.stats["alchemy_successes"] == 1
    assert pool.stats["alchemy_attempt_reasons"] == {"after_URLError_str:public_primary": 1}
    assert pool.get_alchemy_attempt_share() == 1.0

    # A request that fails before Alchemy is reached counts only as a generic failure.
    pool2 = RhRpcPool(config_dict={**config, "endpoints": [config["endpoints"][0]]}, pacing_db=None)
    with patch("urllib.request.urlopen", side_effect=fail):
        with pytest.raises(RuntimeError):
            pool2.request("eth_chainId")
    assert pool2.stats["fallback_events"] == 1
    assert pool2.stats["alchemy_attempts"] == 0
    assert pool2.get_alchemy_attempt_share() == 0.0


@pytest.mark.parametrize("rpc_429", [False, True], ids=["http-429", "rpc-429"])
def test_alchemy_startup_429_uses_shared_cooldown_across_clients(rpc_429):
    """A startup 429 cools the shared alias; another client does not issue HTTP."""
    test_dir = create_dedicated_test_dir("alchemy_startup_429")
    db_path = os.path.join(test_dir, "shared_pacer.db")
    config = {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {
            "hard_cap_rps": 5.0, "default_rps": 2.0,
            "cooldown_base_s": 0.01, "cooldown_multiplier": 2.0,
        },
        "endpoints": [{
            "alias": "rh_alchemy_lastresort", "tier": 2, "priority": 99,
            "env": "RPC_RH_ALCHEMY_HTTP", "opt_in": False, "enabled": False,
            "capabilities": {
                "head_state": "UNKNOWN", "archive_state": "UNKNOWN",
                "eth_call": "UNKNOWN", "eth_getLogs": "UNKNOWN",
            },
        }],
    }
    if rpc_429:
        response = MagicMock()
        response.read.return_value = b'{"jsonrpc":"2.0","id":1,"error":{"code":429,"message":"rate limited"}}'
        response.__enter__.return_value = response
        mocked_outcome = response
        expected_reason = "eth_chainId:rpc_error_429"
    else:
        mocked_outcome = urllib.error.HTTPError(
            "https://example.com/mock-alchemy", 429, "Too Many Requests", None, None
        )
        expected_reason = "eth_chainId:HTTPError_429"

    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.com/mock-alchemy"}):
        with patch("urllib.request.urlopen", side_effect=[mocked_outcome]) as mock_url:
            first = RhRpcPool(config_dict=config, pacing_db=db_path, opt_in_alchemy=True)
            first_ep = next(ep for ep in first.endpoints if ep["tier"] == 2)
            assert first_ep["enabled"] is False
            assert first.stats["alchemy_probe_failures"][expected_reason] == 1
            assert first.pacer.get_cooldown_until(first_ep["alias"]) > time.time()

            second = RhRpcPool(config_dict=config, pacing_db=db_path, opt_in_alchemy=True)
            second_ep = next(ep for ep in second.endpoints if ep["tier"] == 2)
            assert second_ep["enabled"] is False
            assert second.stats["alchemy_probe_attempts"] == 0
            assert second.stats["alchemy_probe_failures"]["shared_cooldown_skip"] == 1
            assert mock_url.call_count == 1


def test_alchemy_head_probe_failure_does_not_enable_capabilities():
    """A valid chain identity without a successful head probe leaves Alchemy disabled."""
    chain = MagicMock()
    chain.read.return_value = b'{"jsonrpc":"2.0","id":1,"result":"0x1237"}'
    chain.__enter__.return_value = chain
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.com/mock-alchemy"}):
        with patch("urllib.request.urlopen", side_effect=[chain, urllib.error.URLError("offline")]):
            pool = RhRpcPool(pacing_db=None, opt_in_alchemy=True)
    alchemy = next(ep for ep in pool.endpoints if ep["tier"] == 2)
    assert alchemy["enabled"] is False
    assert alchemy["status"] == "UNKNOWN"
    assert alchemy["capabilities"]["head_state"] == "UNKNOWN"
    assert pool.stats["alchemy_probe_failures"]["eth_blockNumber:URLError_str:rh_alchemy_lastresort"] == 1
    assert pool.pacer.get_cooldown_until(alchemy["alias"]) > time.time()


def test_alchemy_startup_probe_rechecks_cooldown_after_pacing():
    """A peer's cooldown recorded during slot wait prevents the startup HTTP call."""
    config = {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [{
            "alias": "rh_alchemy_lastresort", "tier": 2, "priority": 99,
            "env": "RPC_RH_ALCHEMY_HTTP", "opt_in": False, "enabled": False,
            "capabilities": {"head_state": "UNKNOWN"},
        }],
    }
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.com/mock-alchemy"}):
        pool = RhRpcPool(config_dict=config, pacing_db=None, opt_in_alchemy=False)
        original_wait = pool.pacer.wait_and_mark

        def wait_then_cool(alias, target_rps):
            original_wait(alias, target_rps)
            pool.pacer.record_cooldown(alias, is_429=True)

        pool.pacer.wait_and_mark = wait_then_cool
        with patch("urllib.request.urlopen") as mock_url:
            pool._init_alchemy_endpoint(opt_in=True)
            assert mock_url.call_count == 0
    alchemy = next(ep for ep in pool.endpoints if ep["tier"] == 2)
    assert alchemy["enabled"] is False
    assert pool.stats["alchemy_probe_attempts"] == 0
    assert pool.stats["alchemy_probe_failures"]["shared_cooldown_skip"] == 1


def test_invalid_alchemy_env_reference_is_disabled_without_secret_leak():
    """Malformed credential references fail closed and are absent from telemetry."""
    secret = "FAKE_RAW_CREDENTIAL_DO_NOT_LEAK"
    config = {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [{
            "alias": "rh_alchemy_lastresort", "tier": 2, "priority": 99,
            "env": "RPC_RH_ALCHEMY_HTTP", "opt_in": True, "enabled": False,
            "capabilities": {"head_state": "UNKNOWN"},
        }],
    }
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": secret}):
        with patch("urllib.request.Request", side_effect=ValueError(f"invalid URL: {secret}")):
            with patch("urllib.request.urlopen") as mock_url:
                pool = RhRpcPool(config_dict=config, pacing_db=None, opt_in_alchemy=True)
                assert mock_url.call_count == 0
    alchemy = next(ep for ep in pool.endpoints if ep["tier"] == 2)
    assert alchemy["enabled"] is False
    assert alchemy["status"] == "UNKNOWN"
    assert pool.stats["alchemy_probe_failures"]["eth_chainId:ValueError:rh_alchemy_lastresort"] == 1
    assert "ValueError:rh_alchemy_lastresort" in str(pool.stats["alchemy_probe_failures"])
    assert secret not in str(pool.stats)


def test_request_construction_failure_does_not_echo_endpoint_secret():
    """A malformed endpoint URL exception is sanitized through the normal request path."""
    secret = "FAKE_RAW_CREDENTIAL_DO_NOT_LEAK"
    config = {
        "chain_id": 4663,
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [{
            "alias": "bad_public_endpoint", "url": secret, "tier": 0,
            "priority": 1, "enabled": True, "capabilities": {"head_state": True},
        }],
    }
    pool = RhRpcPool(config_dict=config, pacing_db=None)
    with patch("urllib.request.Request", side_effect=ValueError(f"invalid URL: {secret}")):
        with patch("urllib.request.urlopen") as mock_url:
            with pytest.raises(RuntimeError) as exc:
                pool.request("eth_chainId")
            assert mock_url.call_count == 0
    assert secret not in str(exc.value)
    assert secret not in str(pool.stats)
    assert "ValueError:bad_public_endpoint" in str(pool.stats["fallback_reasons"])


def _alchemy_config(*, opted_in=False, capabilities=None):
    return {
        "chain_id": 4663,
        "chain_id_hex": "0x1237",
        "defaults": {"hard_cap_rps": 5.0, "default_rps": 2.0},
        "endpoints": [{
            "alias": "rh_alchemy_lastresort", "tier": 2, "priority": 99,
            "env": "RPC_RH_ALCHEMY_HTTP", "opt_in": opted_in, "enabled": False,
            "capabilities": capabilities or {
                "head_state": "UNKNOWN", "archive_state": "UNKNOWN",
                "eth_call": "UNKNOWN", "eth_getLogs": "UNKNOWN",
            },
        }],
    }


def _alchemy_json_result(result):
    response = MagicMock()
    response.read.return_value = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
    response.__enter__.return_value = response
    return response


@pytest.mark.parametrize(
    ("initial_capability", "expected_capability"),
    [("UNKNOWN", False), (True, True)],
    ids=["unknown-fails-closed", "independently-verified-true-preserved"],
)
def test_alchemy_startup_preserves_only_literal_true_capabilities(
    initial_capability, expected_capability
):
    if initial_capability == "UNKNOWN":
        with open(DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as stream:
            config = json.load(stream)
    else:
        config = _alchemy_config(capabilities={
            "head_state": "UNKNOWN", "eth_chainId": "UNKNOWN",
            "archive_state": initial_capability, "eth_call": initial_capability,
            "eth_getLogs": initial_capability, "max_getlogs_span": 100,
        })
    with patch.dict(os.environ, {"RPC_RH_ALCHEMY_HTTP": "https://example.test/mock-rpc"}):
        with patch("urllib.request.urlopen", side_effect=[
            _alchemy_json_result("0x1237"), _alchemy_json_result("0x5049f6c")
        ]):
            pool = RhRpcPool(config_dict=config, pacing_db=None, opt_in_alchemy=True)

    endpoint = next(ep for ep in pool.endpoints if ep["alias"] == "rh_alchemy_lastresort")
    assert endpoint["capabilities"]["head_state"] is True
    assert endpoint["capabilities"]["eth_chainId"] is True
    assert endpoint["capabilities"]["archive_state"] is expected_capability
    assert endpoint["capabilities"]["eth_call"] is expected_capability
    assert endpoint["capabilities"]["eth_getLogs"] is expected_capability
    _, latest_calls = pool.get_candidate_endpoints("eth_call")
    _, historical_calls = pool.get_candidate_endpoints("eth_call", block_param="0x1")
    _, logs = pool.get_candidate_endpoints("eth_getLogs", span_blocks=1)
    if expected_capability:
        assert endpoint in latest_calls and endpoint in historical_calls and endpoint in logs
    else:
        assert endpoint not in latest_calls and endpoint not in historical_calls and endpoint not in logs


def test_alchemy_designated_env_file_uses_shared_pacer_and_head_only_caps(monkeypatch, capsys):
    test_dir = create_dedicated_test_dir("alchemy_env_file_success")
    env_file = os.path.join(test_dir, "rpc.env")
    db_path = os.path.join(test_dir, "shared_pacer.db")
    unrelated_value = "UNRELATED_FAKE_SECRET_SHOULD_NOT_APPEAR"
    endpoint_url = "https://example.test/fake-rpc-path"
    with open(env_file, "w", encoding="utf-8") as stream:
        stream.write(f"OTHER_RPC_TOKEN={unrelated_value}\n")
        stream.write(f"export RPC_RH_ALCHEMY_HTTP='{endpoint_url}'\n")
    monkeypatch.delenv("RPC_RH_ALCHEMY_HTTP", raising=False)

    config = _alchemy_config(opted_in=False, capabilities={
        "head_state": "UNKNOWN", "archive_state": "UNKNOWN",
        "eth_call": "UNKNOWN", "eth_getLogs": "UNKNOWN",
        "eth_chainId": "UNKNOWN",
    })
    config["endpoints"][0]["env_file"] = env_file
    with patch("urllib.request.urlopen", side_effect=[
        _alchemy_json_result("0x1237"), _alchemy_json_result("0x5049f6c")
    ]) as mock_url:
        pool = RhRpcPool(
            config_dict=config, pacing_db=db_path, opt_in_alchemy=True,
        )

    alchemy = pool.endpoints[0]
    assert mock_url.call_count == 2
    assert [call.args[0].full_url for call in mock_url.call_args_list] == [endpoint_url, endpoint_url]
    assert alchemy["enabled"] is True
    assert alchemy["status"] == "HEAD_VERIFIED"
    assert alchemy["capabilities"]["head_state"] is True
    assert alchemy["capabilities"]["eth_chainId"] is True
    assert alchemy["capabilities"]["archive_state"] is False
    assert alchemy["capabilities"]["eth_call"] is False
    assert alchemy["capabilities"]["eth_getLogs"] is False
    assert pool.stats["alchemy_probe_attempts"] == 2
    assert pool.stats["alchemy_attempts"] == 0
    assert pool.get_alchemy_attempt_share() == 0.0
    assert pool.pacer.get_cooldown_until(alchemy["alias"]) == 0.0
    with sqlite3.connect(db_path) as conn:
        last_request = conn.execute(
            "SELECT last_request_time FROM endpoint_state WHERE alias=?", (alchemy["alias"],)
        ).fetchone()[0]
    assert last_request > 0
    captured = capsys.readouterr()
    assert unrelated_value not in captured.out + captured.err + str(pool.stats)


def test_alchemy_environment_value_has_priority_over_env_file(monkeypatch):
    test_dir = create_dedicated_test_dir("alchemy_env_priority")
    env_file = os.path.join(test_dir, "rpc.env")
    env_url = "https://example.test/environment-value"
    file_url = "https://example.test/file-value"
    with open(env_file, "w", encoding="utf-8") as stream:
        stream.write(f"RPC_RH_ALCHEMY_HTTP={file_url}\n")
    monkeypatch.setenv("RPC_RH_ALCHEMY_HTTP", env_url)
    with patch("urllib.request.urlopen", side_effect=[
        _alchemy_json_result("0x1237"), _alchemy_json_result("0x123")
    ]) as mock_url:
        pool = RhRpcPool(
            config_dict=_alchemy_config(), pacing_db=None, opt_in_alchemy=True,
            alchemy_env_file=env_file,
        )
    assert pool.endpoints[0]["status"] == "HEAD_VERIFIED"
    assert all(call.args[0].full_url == env_url for call in mock_url.call_args_list)


@pytest.mark.parametrize(
    ("contents", "reason"),
    [
        (
            "RPC_RH_ALCHEMY_HTTP=https://example.test/FAKE_SECRET_ONE\n"
            "export RPC_RH_ALCHEMY_HTTP=https://example.test/FAKE_SECRET_TWO\n",
            "target_duplicate",
        ),
        (
            "RPC_RH_ALCHEMY_HTTP=\"https://example.test/FAKE_SECRET_MULTILINE\n"
            "continued\"\n",
            "target_value_ambiguous",
        ),
    ],
    ids=["duplicate-key", "multiline-target"],
)
def test_alchemy_env_file_ambiguity_fails_closed_without_secret_output(
    contents, reason, monkeypatch, capsys
):
    test_dir = create_dedicated_test_dir("alchemy_env_file_rejected")
    env_file = os.path.join(test_dir, "rpc.env")
    with open(env_file, "w", encoding="utf-8") as stream:
        stream.write(contents)
    monkeypatch.delenv("RPC_RH_ALCHEMY_HTTP", raising=False)
    with patch("urllib.request.urlopen") as mock_url:
        pool = RhRpcPool(
            config_dict=_alchemy_config(), pacing_db=None, opt_in_alchemy=True,
            alchemy_env_file=env_file,
        )
    captured = capsys.readouterr()
    alchemy = pool.endpoints[0]
    assert mock_url.call_count == 0
    assert alchemy["enabled"] is False
    assert alchemy["status"] == "UNKNOWN"
    assert pool.stats["alchemy_probe_attempts"] == 0
    assert pool.stats["alchemy_source_failures"] == {reason: 1}
    rendered = captured.out + captured.err + str(pool.stats)
    assert "FAKE_SECRET" not in rendered
    assert "example.test" not in rendered


def test_alchemy_disabled_optin_does_not_read_file_or_probe(monkeypatch):
    test_dir = create_dedicated_test_dir("alchemy_disabled_optin")
    env_file = os.path.join(test_dir, "rpc.env")
    with open(env_file, "w", encoding="utf-8") as stream:
        stream.write("RPC_RH_ALCHEMY_HTTP=https://example.test/no-probe\n")
    monkeypatch.delenv("RPC_RH_ALCHEMY_HTTP", raising=False)
    with patch.object(pool_module, "read_single_env_value") as mock_reader:
        with patch("urllib.request.urlopen") as mock_url:
            pool = RhRpcPool(
                config_dict=_alchemy_config(opted_in=False), pacing_db=None,
                opt_in_alchemy=False, alchemy_env_file=env_file,
            )
    assert mock_reader.call_count == 0
    assert mock_url.call_count == 0
    assert pool.stats["alchemy_probe_attempts"] == 0
    assert pool.stats["alchemy_attempts"] == 0
    assert pool.endpoints[0]["enabled"] is False


def test_alchemy_http_error_telemetry_never_contains_endpoint_url(monkeypatch):
    test_dir = create_dedicated_test_dir("alchemy_http_error_sanitized")
    env_file = os.path.join(test_dir, "rpc.env")
    fake_url = "https://example.test/FAKE_HTTP_SECRET"
    with open(env_file, "w", encoding="utf-8") as stream:
        stream.write(f"RPC_RH_ALCHEMY_HTTP=\"{fake_url}\"\n")
    monkeypatch.delenv("RPC_RH_ALCHEMY_HTTP", raising=False)
    failure = urllib.error.HTTPError(fake_url, 403, "Forbidden", None, None)
    with patch("urllib.request.urlopen", side_effect=failure):
        pool = RhRpcPool(
            config_dict=_alchemy_config(), pacing_db=None, opt_in_alchemy=True,
            alchemy_env_file=env_file,
        )
    rendered = str(pool.stats)
    assert pool.stats["alchemy_probe_attempts"] == 1
    assert pool.stats["alchemy_probe_failures"] == {"eth_chainId:HTTPError_403": 1}
    assert "FAKE_HTTP_SECRET" not in rendered
    assert "example.test" not in rendered


def test_bounded_live_smoke():
    """Fast bounded live smoke test against live public RH endpoints."""
    pool = RhRpcPool(pacing_db=None)
    res = pool.request("eth_chainId")
    assert res.get("result") == "0x1237"

    bn_res = pool.request("eth_blockNumber")
    bn = int(bn_res["result"], 16)
    assert bn > 80_000_000
