"""Targeted unit and integration tests for G-009 RPC rate limit backoff and error classification.

All tests operate offline with synthetic mock fixtures (NOT live RPC calls)
to prevent any live network interaction or process disturbance.
"""
from __future__ import annotations

import io
import json
import sqlite3
import time
import urllib.error
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from tools.onchain_research.gen_g009_multichain import (
    CHAINS_CONFIG,
    MultichainRpcClient,
    RpcRateLimitError,
    SharedEndpointPacer,
    collect_slices,
    get_uncovered_gaps,
    is_query_size_exceeded_error,
    is_rpc_rate_limit_error,
)


class MockHttpResponse:
    """Synthetic HTTP response mock simulating node responses (offline synthetic replay)."""

    def __init__(self, body_bytes: bytes, status: int = 200):
        self._body = body_bytes
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


def test_is_rpc_rate_limit_error_boundaries():
    """Verify exact rate limit word boundaries and negative exclusions."""
    # Positive cases (rate limited)
    assert is_rpc_rate_limit_error({"code": -32005, "message": "rate limited"}) is True
    assert is_rpc_rate_limit_error({"code": -32005, "message": "Rate limited"}) is True
    assert is_rpc_rate_limit_error({"code": -32005, "message": "rate limit exceeded"}) is True
    assert is_rpc_rate_limit_error({"code": -32005, "message": "too many requests"}) is True
    assert is_rpc_rate_limit_error({"code": -32005, "message": "request rate exceeded"}) is True
    assert is_rpc_rate_limit_error({"code": -32005, "message": "request rate limit reached"}) is True
    assert is_rpc_rate_limit_error({"code": 429, "message": "Too Many Requests"}) is True
    assert is_rpc_rate_limit_error("rate limited") is True

    # Negative exclusions: query-size / block range limits with -32005
    assert is_rpc_rate_limit_error({"code": -32005, "message": "query returned more than 10000 results"}) is False
    assert is_rpc_rate_limit_error({"code": -32005, "message": "block range limit exceeded"}) is False
    assert is_rpc_rate_limit_error({"code": -32005, "message": "response size exceeded 150MB"}) is False
    assert is_rpc_rate_limit_error({"code": -32005, "message": "too many results"}) is False

    # Negative exclusions: standard RPC errors, timeouts, and auth
    assert is_rpc_rate_limit_error({"code": -32602, "message": "invalid params"}) is False
    assert is_rpc_rate_limit_error({"code": -32000, "message": "unauthorized"}) is False
    assert is_rpc_rate_limit_error({"code": -32000, "message": "request timed out"}) is False
    assert is_rpc_rate_limit_error({"code": -32000, "message": "execution reverted"}) is False
    assert is_rpc_rate_limit_error(None) is False


def test_is_query_size_exceeded_error_strictly_excludes_rate_limits():
    """Verify is_query_size_exceeded_error does not classify rate limits as query range errors."""
    # Positive query size errors
    assert is_query_size_exceeded_error("query returned more than 10000 results") is True
    assert is_query_size_exceeded_error("block range limit exceeded") is True
    assert is_query_size_exceeded_error("response size exceeded limit") is True
    assert is_query_size_exceeded_error("too many results returned") is True

    # Negative exclusions: rate limit errors MUST NOT be classified as query size errors (prevents splitting)
    assert is_query_size_exceeded_error("{'code': -32005, 'message': 'rate limited'}") is False
    assert is_query_size_exceeded_error("{'code': -32005, 'message': 'rate limit exceeded'}") is False
    assert is_query_size_exceeded_error("too many requests") is False
    assert is_query_size_exceeded_error("request rate exceeded") is False
    assert is_query_size_exceeded_error("429 Too Many Requests") is False


def test_multichain_rpc_client_http200_rate_limit_retry_and_pacer_cooldown(tmp_path: Path):
    """Test HTTP 200 -32005 rate limit triggers shared pacer cooldown and succeeds within bounded retries."""
    pacing_db = str(tmp_path / "pacing.db")
    pacer = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)
    client = MultichainRpcClient("hyperevm", pacer)

    # Synthetic mock responses: 2 rate limits followed by 1 success
    rate_limit_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32005, "message": "rate limited"}
    }).encode("utf-8")
    success_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "result": [{"topics": ["0xddf252ad"]}]
    }).encode("utf-8")

    call_count = 0

    def mock_urlopen(req, timeout=10):
        nonlocal call_count
        call_count += 1
        if call_count <= 2:
            return MockHttpResponse(rate_limit_payload)
        return MockHttpResponse(success_payload)

    with patch("urllib.request.urlopen", side_effect=mock_urlopen), \
         patch("time.sleep", return_value=None):  # Fast test execution
        res = client.call("eth_getLogs", [], max_retries=3)

    assert call_count == 3
    assert res["payload"]["result"] == [{"topics": ["0xddf252ad"]}]

    # Verify pacer recorded 2 consecutive errors and set cooldown_until
    with sqlite3.connect(pacing_db) as conn:
        row = conn.execute("SELECT consecutive_errors, cooldown_until FROM endpoint_state WHERE alias = ?",
                           (client.alias,)).fetchone()
        assert row is not None
        consecutive_errs, cooldown_until = row
        assert consecutive_errs == 2
        assert cooldown_until > time.time() - 1.0


def test_multichain_rpc_client_rate_limit_bounded_retries_exhausted_audit(tmp_path: Path):
    """Test bounded max_retries (3) exhaustion raises RpcRateLimitError with auditable metadata."""
    pacing_db = str(tmp_path / "pacing.db")
    pacer = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)
    client = MultichainRpcClient("hyperevm", pacer)

    rate_limit_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32005, "message": "rate limited"}
    }).encode("utf-8")

    call_count = 0

    def mock_urlopen(req, timeout=10):
        nonlocal call_count
        call_count += 1
        return MockHttpResponse(rate_limit_payload)

    with patch("urllib.request.urlopen", side_effect=mock_urlopen), \
         patch("time.sleep", return_value=None):
        with pytest.raises(RpcRateLimitError) as exc_info:
            client.call("eth_getLogs", [], max_retries=3)

    err = exc_info.value
    assert call_count == 3
    assert err.code == -32005
    assert err.rpc_message == "rate limited"
    assert err.attempt == 3
    assert err.max_retries == 3
    assert err.alias == "hyperevm_official"
    assert "rate limited" in err.raw_body
    assert err.response_utc is not None

    audit_dict = err.to_audit_dict()
    assert audit_dict["error_type"] == "RpcRateLimitError"
    assert audit_dict["code"] == -32005


def test_collect_slices_rate_limit_failure_gap_no_split(tmp_path: Path):
    """Test that rate limited error in collect_slices records failure, preserves gap, and does NOT split."""
    run_dir = tmp_path / "hyperevm"
    run_dir.mkdir(parents=True, exist_ok=True)
    window = {
        "start_block": 1000,
        "head_block": 1099,
        "chain": "hyperevm"
    }
    (run_dir / "window.json").write_text(json.dumps(window) + "\n")

    pacing_db = str(tmp_path / "pacing.db")
    pacer = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)
    client = MultichainRpcClient("hyperevm", pacer)

    rate_limit_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32005, "message": "rate limited"}
    }).encode("utf-8")

    with patch("urllib.request.urlopen", return_value=MockHttpResponse(rate_limit_payload)), \
         patch("time.sleep", return_value=None):
        collected = collect_slices("hyperevm", client, run_dir, [(1000, 1049)])

    # Exactly 1 manifest entry written, NOT split into sub-ranges
    assert len(collected) == 1
    assert collected[0]["ok"] is False
    assert collected[0]["leaf_success"] is False
    assert collected[0]["from_block"] == 1000
    assert collected[0]["to_block"] == 1049
    assert "rate limited" in collected[0]["error"]

    # Manifest file check
    manifest_rows = [json.loads(line) for line in (run_dir / "manifest.jsonl").read_text().splitlines()]
    assert len(manifest_rows) == 1
    assert manifest_rows[0]["leaf_success"] is False

    # Check that failed range remains uncovered gap
    gaps = get_uncovered_gaps(run_dir)
    assert gaps == [[1000, 1099]]  # entire range remains a gap


def test_query_range_error_triggers_split_without_pacer_rate_cooldown(tmp_path: Path):
    """Test that true query range limit error (-32005 block range) preserves split semantics."""
    run_dir = tmp_path / "hyperevm"
    run_dir.mkdir(parents=True, exist_ok=True)
    pacing_db = str(tmp_path / "pacing.db")
    pacer = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)
    client = MultichainRpcClient("hyperevm", pacer)

    # First call (span 50) returns block range limit exceeded -> should trigger binary split
    # Sub-ranges (span 25) return success
    range_limit_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32005, "message": "block range limit exceeded"}
    }).encode("utf-8")
    success_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "result": []
    }).encode("utf-8")

    call_index = 0

    def mock_urlopen(req, timeout=10):
        nonlocal call_index
        call_index += 1
        if call_index == 1:
            return MockHttpResponse(range_limit_payload)
        return MockHttpResponse(success_payload)

    with patch("urllib.request.urlopen", side_effect=mock_urlopen), \
         patch("time.sleep", return_value=None):
        collected = collect_slices("hyperevm", client, run_dir, [(1000, 1049)])

    # Should split into two halves: 1000-1024 and 1025-1049, both leaf_success=True
    assert len(collected) == 2
    assert all(c["leaf_success"] is True for c in collected)
    assert collected[0]["from_block"] == 1000
    assert collected[0]["to_block"] == 1024
    assert collected[1]["from_block"] == 1025
    assert collected[1]["to_block"] == 1049

    # Verify pacer did NOT record consecutive 429 rate limit errors for query size split
    with sqlite3.connect(pacing_db) as conn:
        row = conn.execute("SELECT consecutive_errors FROM endpoint_state WHERE alias = ?",
                           (client.alias,)).fetchone()
        assert row is None or row[0] == 0


def test_shared_cooldown_blocks_subsequent_batches(tmp_path: Path):
    """Test that shared cooldown persists across client instances for the same endpoint alias."""
    pacing_db = str(tmp_path / "pacing.db")
    pacer1 = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)
    pacer2 = SharedEndpointPacer(db_path=pacing_db, hard_cap_rps=2.0)

    alias = "hyperevm_official"

    # Simulate rate limit recorded by process 1
    pacer1.record_error(alias, is_429=True)

    with sqlite3.connect(pacing_db) as conn:
        row = conn.execute("SELECT cooldown_until FROM endpoint_state WHERE alias = ?", (alias,)).fetchone()
        cooldown_until = row[0]

    assert cooldown_until > time.time()

    # Process 2 wait_and_mark should respect the scheduled cooldown time
    scheduled = pacer2.wait_and_mark(alias, target_rps=1.8)
    assert scheduled >= cooldown_until
