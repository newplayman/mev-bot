#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_incumbent_fetch_receipts.py

Hermetic unit tests for tools/incumbent_fetch_receipts.py:
1. Candidate hash extraction from various JSON schemas.
2. Missing receipt identification against rpc_raw cache.
3. Offline fetch and cache simulation adhering to SHA-256 naming rules.
4. Dry-run mode safety (zero RPC calls).
5. Respecting max-calls parameter and skipping already-cached transactions.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import pytest

_DIR = Path(__file__).resolve().parent
_REPO = _DIR.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))
if str(_DIR) not in sys.path:
    sys.path.insert(0, str(_DIR))

from incumbent_fetch_receipts import (
    load_candidate_hashes,
    identify_missing_receipts,
    fetch_and_cache_receipt,
    run_fetch_missing_receipts,
    DEFAULT_CANDIDATES_FILE,
)
from incumbent_reaccount import build_receipt_cache


def test_load_candidate_hashes(tmp_path: Path):
    # Schema 1: analyzed_txs list
    f1 = tmp_path / "cand1.json"
    with open(f1, "w", encoding="utf-8") as f:
        json.dump({"analyzed_txs": [{"tx_hash": "0xABC123"}, {"tx_hash": "0xdef456"}]}, f)
    h1 = load_candidate_hashes(f1)
    assert h1 == ["0xabc123", "0xdef456"]

    # Schema 2: candidates list
    f2 = tmp_path / "cand2.json"
    with open(f2, "w", encoding="utf-8") as f:
        json.dump({"candidates": [{"tx_hash": "0x111111"}]}, f)
    h2 = load_candidate_hashes(f2)
    assert h2 == ["0x111111"]

    # Schema 3: plain list of strings or dicts
    f3 = tmp_path / "cand3.json"
    with open(f3, "w", encoding="utf-8") as f:
        json.dump(["0x222222", {"tx_hash": "0x333333"}], f)
    h3 = load_candidate_hashes(f3)
    assert h3 == ["0x222222", "0x333333"]


def test_identify_missing_receipts(tmp_path: Path):
    rpc_dir = tmp_path / "rpc_raw"
    rpc_dir.mkdir()

    # Create dummy cached receipt conforming to tools/alchemy_audit_client.py:177-181
    tx1 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    receipt_obj = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "transactionHash": tx1,
            "status": "0x1",
            "blockNumber": "0x100",
        },
    }
    raw_bytes = json.dumps(receipt_obj, separators=(",", ":")).encode("utf-8")
    resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    with open(rpc_dir / f"{resp_sha256}.json", "wb") as f:
        f.write(raw_bytes)

    candidates = [
        tx1,
        "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    ]
    missing = identify_missing_receipts(candidates, rpc_dir=rpc_dir)
    assert len(missing) == 1
    assert missing[0] == "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


class MockAuditClient:
    def __init__(self, responses: dict[str, dict]):
        self.responses = responses
        self.req_counter = 0
        self.call_history = []

    def call_raw(self, method: str, params: list, timeout: float = 15.0):
        self.req_counter += 1
        self.call_history.append((method, params))
        tx_h = params[0].lower()
        if tx_h in self.responses:
            return {
                "ok": True,
                "http_status": 200,
                "latency_ms": 12.5,
                "result": self.responses[tx_h],
                "error": None,
            }
        return {
            "ok": False,
            "http_status": 404,
            "latency_ms": 10.0,
            "result": None,
            "error": "Not Found",
        }


def test_fetch_and_cache_receipt_naming_and_retrieval(tmp_path: Path):
    rpc_dir = tmp_path / "rpc_raw"
    tx_hash = "0xcccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    mock_receipt = {
        "transactionHash": tx_hash,
        "blockNumber": "0x200",
        "gasUsed": "0x5208",
        "status": "0x1",
    }
    client = MockAuditClient({tx_hash: mock_receipt})

    res = fetch_and_cache_receipt(client, tx_hash, rpc_dir=rpc_dir)
    assert res["status"] == "CACHED"
    cached_file = Path(res["cached_file"])
    assert cached_file.exists()

    # Verify naming matches SHA-256 of response
    with open(cached_file, "rb") as f:
        file_bytes = f.read()
    expected_sha256 = hashlib.sha256(file_bytes).hexdigest()
    assert cached_file.name == f"{expected_sha256}.json"
    assert res["sha256"] == expected_sha256

    # Verify retrieval via tools/incumbent_reaccount.py:64-85 build_receipt_cache
    cache = build_receipt_cache(rpc_dir)
    assert tx_hash in cache
    assert cache[tx_hash]["blockNumber"] == "0x200"


def test_run_fetch_missing_receipts_dry_run(tmp_path: Path):
    cands_file = tmp_path / "candidates.json"
    tx1 = "0x1111111111111111111111111111111111111111111111111111111111111111"
    tx2 = "0x2222222222222222222222222222222222222222222222222222222222222222"
    with open(cands_file, "w", encoding="utf-8") as f:
        json.dump([tx1, tx2], f)

    rpc_dir = tmp_path / "rpc_raw"
    summary = run_fetch_missing_receipts(
        candidates_path=cands_file,
        rpc_dir=rpc_dir,
        max_calls=500,
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert summary["total_candidates"] == 2
    assert summary["missing_receipt_count"] == 2
    assert summary["planned_calls_count"] == 2
    assert summary["fetched_success_count"] == 0
    assert not rpc_dir.exists()


def test_run_fetch_missing_receipts_max_calls_limit(tmp_path: Path):
    cands_file = tmp_path / "candidates.json"
    txs = [f"0x{i:064x}" for i in range(10)]
    with open(cands_file, "w", encoding="utf-8") as f:
        json.dump(txs, f)

    rpc_dir = tmp_path / "rpc_raw"
    responses = {tx: {"transactionHash": tx, "status": "0x1"} for tx in txs}
    mock_client = MockAuditClient(responses)

    # Limit to 3 calls
    summary = run_fetch_missing_receipts(
        candidates_path=cands_file,
        rpc_dir=rpc_dir,
        max_calls=3,
        dry_run=False,
        client=mock_client,
    )
    assert summary["planned_calls_count"] == 3
    assert summary["skipped_beyond_limit_count"] == 7
    assert summary["fetched_success_count"] == 3
    assert len(mock_client.call_history) == 3

    # Run again with remaining: already cached should be 3, missing 7
    summary2 = run_fetch_missing_receipts(
        candidates_path=cands_file,
        rpc_dir=rpc_dir,
        max_calls=5,
        dry_run=False,
        client=mock_client,
    )
    assert summary2["already_cached_count"] == 3
    assert summary2["missing_receipt_count"] == 7
    assert summary2["planned_calls_count"] == 5
    assert summary2["fetched_success_count"] == 5
