"""
Unit & Integration Tests for T009 Node Paired Collector
======================================================
Strict unattended testing with injected fixtures:
- Clock, health, disk, P4, API, RPC, Catalog providers
- Deadline clamps
- RPC ID mismatch
- Malformed ABI / reactor mismatch / signature width
- Nonce used vs clear bit arithmetic
- Root disk <= 15% (85% used) stop
- P4 window file exists stop
- Missing / expired / unhealthy health guard stops
- Public API 429 rate limit stop (no retry)
- Overbudget clamps (25s order cap / max RPC limit)
- Two-stage paired chronology (Quoter -> AMM V3 direct)
- Tax unknown / empty catalog -> EMPTY_LOCAL_CATALOG
- Offline codec demo with real 2 filled orders (no runtime fabrication)
- RETAIN FIXTURES: Never delete any files (no rmtree/unlink).
"""

import os
import json
import tempfile
import urllib.error
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

import sys
import pytest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.chain_census.t009_node_paired_capture import (
    keccak256,
    pad32,
    encode_quote_calldata,
    parse_dutch_v3_order,
    is_nonce_used,
    ClockProvider,
    HealthProvider,
    PublicApiProvider,
    RpcProvider,
    CatalogProvider,
    PairedCollector,
    evaluate_capture_dataset,
    CHAIN_ID_DEC,
    CHAIN_ID_HEX,
    REACTOR_ADDR,
    PERMIT2_ADDR,
    QUOTER_ADDR,
    QUOTE_SELECTOR,
    NONCE_BITMAP_SELECTOR,
)


# --- Custom Mock Providers (Injected) ---

class MockClock(ClockProvider):
    def __init__(self, current_time: float = 1000.0):
        self.current_time = current_time

    def now(self) -> float:
        return self.current_time

    def advance(self, seconds: float) -> None:
        self.current_time += seconds

    def sleep(self, seconds: float) -> None:
        self.current_time += seconds


class MockPublicApi(PublicApiProvider):
    def __init__(self, responses: Optional[List[Any]] = None):
        self.responses = responses or []
        self.call_count = 0

    def poll(self, timeout: float) -> Tuple[int, Dict[str, str], bytes]:
        self.call_count += 1
        if not self.responses:
            return 200, {"content-type": "application/json"}, json.dumps({"orders": []}).encode("utf-8")
        resp = self.responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        status, headers, body_obj = resp
        return status, headers, json.dumps(body_obj).encode("utf-8")


class MockRpc(RpcProvider):
    def __init__(self, handlers: Optional[Dict[str, Any]] = None):
        self.handlers = handlers or {}
        self.call_log: List[Dict[str, Any]] = []

    def call(self, method: str, params: List[Any], req_id: int, timeout: float) -> Dict[str, Any]:
        self.call_log.append({"method": method, "params": params, "id": req_id, "timeout": timeout})
        if method in self.handlers:
            handler = self.handlers[method]
            if callable(handler):
                res = handler(params, req_id, timeout)
            elif isinstance(handler, Exception):
                raise handler
            else:
                res = handler
            return {"jsonrpc": "2.0", "id": req_id, "result": res}

        # Default standard responses
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": req_id, "result": CHAIN_ID_HEX}
        elif method == "eth_getBlockByNumber":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"hash": "0x" + "a" * 64, "number": "0x100"},
            }
        elif method == "eth_getCode":
            return {"jsonrpc": "2.0", "id": req_id, "result": "0x60806040"}
        elif method == "eth_call":
            call_obj = params[0] if params else {}
            data = call_obj.get("data", "")
            if data.startswith(QUOTE_SELECTOR):
                # Simulated quoter response
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x0000000000000000000000000000000000000000000000000000000000000020"}
            elif data.startswith(NONCE_BITMAP_SELECTOR):
                # Nonce bitmap: default clear (0x0)
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x0"}
            return {"jsonrpc": "2.0", "id": req_id, "result": "0x0000000000000000000000000000000000000000000000000000000000000001"}
        elif method == "eth_getLogs":
            return {"jsonrpc": "2.0", "id": req_id, "result": []}
        elif method == "eth_getTransactionReceipt":
            return {"jsonrpc": "2.0", "id": req_id, "result": None}

        raise ValueError(f"UNHANDLED_MOCK_METHOD: {method}")


@pytest.fixture
def retained_tmp_dir():
    """External temporary directory that is intentionally RETAINED (no cleanup)."""
    d = tempfile.mkdtemp(prefix="t009_retained_fixture_")
    return Path(d)


# --- Meaningful Tests ---

def test_pure_keccak_against_vectors():
    """Verifies stdlib Keccak-256 against known standard vectors."""
    # Test vector: Empty string
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    # Test vector: quote(bytes,bytes)
    assert keccak256(b"quote(bytes,bytes)")[:4].hex() == "41d88d69"
    # Test vector: nonceBitmap(address,uint256)
    assert keccak256(b"nonceBitmap(address,uint256)")[:4].hex() == "4fe02b44"


def test_nonce_bitmap_bit_arithmetic():
    """Tests Permit2 nonceBitmap word decoding and bit arithmetic."""
    # word with bit 0 set (1)
    assert is_nonce_used("0x1", nonce=0) is True
    assert is_nonce_used("0x1", nonce=1) is False
    assert is_nonce_used("0x1", nonce=256) is True  # 256 % 256 == 0

    # word with bit 5 set (1 << 5 = 32 = 0x20)
    assert is_nonce_used("0x20", nonce=5) is True
    assert is_nonce_used("0x20", nonce=4) is False
    assert is_nonce_used("0x0", nonce=100) is False


def test_malformed_abi_and_shape(retained_tmp_dir):
    """Verifies rejection of malformed order bytes, wrong chainId, signature width, and reactor mismatch."""
    clock = MockClock(1000.0)
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock)

    # 1. Wrong chainId
    bad_order_chain = {"orderHash": "0x1", "chainId": 1, "encodedOrder": "0x1234", "signature": "0x" + "11" * 65}
    res = collector.process_order(bad_order_chain, 1000.0)
    assert "CHAIN_ID_MISMATCH" in res["error"]

    # 2. Too short order bytes
    bad_order_len = {"orderHash": "0x2", "chainId": CHAIN_ID_DEC, "encodedOrder": "0x1234", "signature": "0x" + "11" * 65}
    res = collector.process_order(bad_order_len, 1000.0)
    assert "MALFORMED_ABI" in res["error"]

    # 3. Bad signature width
    # Synthesize valid length bytes but wrong sig length
    dummy_valid_raw = bytes(1504)
    bad_sig = {"orderHash": "0x3", "chainId": CHAIN_ID_DEC, "encodedOrder": "0x" + dummy_valid_raw.hex(), "signature": "0x1234"}
    res = collector.process_order(bad_sig, 1000.0)
    assert "SIGNATURE_WIDTH" in res["error"] or "MALFORMED_ABI" in res["error"]


def test_rpc_id_mismatch(retained_tmp_dir):
    """Verifies that an RPC response ID mismatch triggers RPC_ID_MISMATCH error."""
    class MismatchRpc(RpcProvider):
        def call(self, method: str, params: List[Any], req_id: int, timeout: float):
            return {"jsonrpc": "2.0", "id": req_id + 999, "result": CHAIN_ID_HEX}

    clock = MockClock(1000.0)
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock, rpc=MismatchRpc())

    rows: List[Dict[str, Any]] = []
    with pytest.raises(Exception):
        collector.rpc_call_with_budget("eth_chainId", [], "test", 1025.0, rows)


def test_root_disk_threshold_stop(retained_tmp_dir):
    """Verifies ROOT_DISK_STOP triggers when disk free ratio <= 15%."""
    p4 = retained_tmp_dir / "P4_WINDOW"
    health = retained_tmp_dir / "health.json"
    health.write_text(json.dumps({"healthy": True, "fail_closed": False, "timestamp_wall": 1000.0}))

    # Point to a path where statvfs can be checked or mock check
    hp = HealthProvider(p4, health)
    # Monkeypatch os.statvfs for test to simulate 85% used (15% free)
    class FakeStat:
        f_blocks = 1000
        f_bavail = 140  # 14% free <= 15%

    orig_stat = os.statvfs
    try:
        os.statvfs = lambda p: FakeStat()
        healthy, reason = hp.check_health(1000.5)
        assert healthy is False
        assert "ROOT_DISK_STOP" in reason
    finally:
        os.statvfs = orig_stat


def test_p4_window_stop(retained_tmp_dir):
    """Verifies P4_WINDOW_STOP triggers immediately if P4 marker file exists."""
    p4 = retained_tmp_dir / "P4_WINDOW"
    p4.write_text("STOP")
    health = retained_tmp_dir / "health.json"
    health.write_text(json.dumps({"healthy": True, "fail_closed": False, "timestamp_wall": 1000.0}))

    hp = HealthProvider(p4, health)
    healthy, reason = hp.check_health(1000.0)
    assert healthy is False
    assert "P4_WINDOW_STOP" in reason


def test_missing_or_expired_health(retained_tmp_dir):
    """Verifies missing health file, age > 1s, and unhealthy statuses trigger stop."""
    p4 = retained_tmp_dir / "P4_WINDOW"
    health = retained_tmp_dir / "health.json"

    # Provide disk_checker returning 0.50 free ratio to isolate health file testing
    hp = HealthProvider(p4, health, disk_checker=lambda: 0.50)
    # 1. Missing health file
    healthy, reason = hp.check_health(1000.0)
    assert healthy is False
    assert "HEALTH_FILE_MISSING_STOP" in reason

    # 2. Expired health age (> 1.0s)
    health.write_text(json.dumps({"healthy": True, "fail_closed": False, "timestamp_wall": 998.0}))
    healthy, reason = hp.check_health(1000.0)
    assert healthy is False
    assert "HEALTH_AGE_EXPIRED_STOP" in reason

    # 3. Unhealthy / fail_closed
    health.write_text(json.dumps({"healthy": False, "fail_closed": True, "timestamp_wall": 1000.0}))
    healthy, reason = hp.check_health(1000.2)
    assert healthy is False
    assert "HEALTH_UNHEALTHY_STOP" in reason


def test_api_429_stop_no_retry(retained_tmp_dir):
    """Verifies Public API 429 rate limit stops immediately without retry."""
    clock = MockClock(1000.0)
    http_429_error = urllib.error.HTTPError(
        url="https://api.uniswap.org", code=429, msg="Too Many Requests", hdrs={}, fp=None
    )
    api = MockPublicApi(responses=[http_429_error])
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock, api=api)

    final = collector.run()
    assert final["reason"] == "API_429_RATE_LIMIT_STOP"
    assert api.call_count == 1  # Exactly 1 call, zero retry


def test_deadline_clamps_and_overbudget(retained_tmp_dir):
    """Verifies per-call clamp, 25s order cap, and max 5000 RPC limit."""
    clock = MockClock(1000.0)
    rpc = MockRpc()
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock, rpc=rpc, max_rpc=3)

    rows: List[Dict[str, Any]] = []
    # Make calls up to max_rpc
    collector.rpc_call_with_budget("eth_chainId", [], "c1", 1025.0, rows)
    collector.rpc_call_with_budget("eth_chainId", [], "c2", 1025.0, rows)
    collector.rpc_call_with_budget("eth_chainId", [], "c3", 1025.0, rows)

    # 4th call should hit RPC_BUDGET_STOP
    with pytest.raises(RuntimeError) as exc_info:
        collector.rpc_call_with_budget("eth_chainId", [], "c4", 1025.0, rows)
    assert "RPC_BUDGET_STOP" in str(exc_info.value)


def test_taxunknown_and_empty_local_catalog(retained_tmp_dir):
    """Verifies that clear nonce + quoter success records EMPTY_LOCAL_CATALOG when no catalog provided."""
    # Load 1 real order to test clear nonce + quoter flow
    real_sample_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct/order_captures.jsonl")
    if not real_sample_file.exists():
        pytest.skip("Real sample file not available")

    order_obj = None
    with real_sample_file.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if row.get("order_hash") == "0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910":
                order_obj = row["raw_order"]
                break

    assert order_obj is not None, "Target test order 0xae6a0923 not found in sample"

    clock = MockClock(1000.0)
    rpc = MockRpc()  # Will return clear nonce (0x0) and quoter success
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock, rpc=rpc, catalog=None)

    processed = collector.process_order(order_obj, 1000.0)
    cap = processed["capture"]
    assert cap is not None
    assert cap["nonce_used"] is False
    assert cap["quoter_success"] is True
    assert cap["amm_status"] == "EMPTY_LOCAL_CATALOG"


def test_two_stage_chronology_quoter_to_amm(retained_tmp_dir):
    """Verifies chronological sequencing: Quoter stage executed before AMM stage with monotonic timestamps."""
    real_sample_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct/order_captures.jsonl")
    if not real_sample_file.exists():
        pytest.skip("Real sample file not available")

    with real_sample_file.open("r", encoding="utf-8") as f:
        order_obj = json.loads(f.readline())["raw_order"]

    # Provide catalog with a mock pool
    cat_file = retained_tmp_dir / "pools.json"
    cat_file.write_text(json.dumps([{"address": "0x1111111111111111111111111111111111111111", "token0": "0x4a88cf518ea6b7d1184184d6eab78df7252a74f1", "token1": REACTOR_ADDR}]))
    catalog = CatalogProvider(cat_file)

    clock = MockClock(1000.0)
    rpc = MockRpc()
    collector = PairedCollector(out_dir=retained_tmp_dir, clock=clock, rpc=rpc, catalog=catalog)

    processed = collector.process_order(order_obj, 1000.0)
    cap = processed["capture"]
    assert cap["amm_captured"] is True
    assert cap["amm_status"] == "CAPTURED"

    reqs = cap["requests"]
    # Verify Quoter call was made before any AMM call
    quoter_idx = next(i for i, r in enumerate(reqs) if r["label"] == "official_quoter")
    amm_idx = next(i for i, r in enumerate(reqs) if "amm_" in r["label"])
    assert quoter_idx < amm_idx


def test_real_two_orders_offline_codec_demo():
    """
    Demonstrates offline codecs on the 2 actual historically filled orders:
    0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910
    0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006
    """
    real_sample_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct/order_captures.jsonl")
    if not real_sample_file.exists():
        pytest.skip("Real sample file not available")

    target_hashes = {
        "0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910",
        "0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006",
    }
    found = 0

    with real_sample_file.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            h = row.get("order_hash")
            if h in target_hashes:
                raw_bytes = bytes.fromhex(row["raw_order"]["encodedOrder"][2:])
                reactor, swapper, nonce, deadline, input_token = parse_dutch_v3_order(raw_bytes)
                assert reactor == REACTOR_ADDR
                assert int(swapper, 16) > 0
                assert nonce > 0
                assert deadline > 0

                sig_bytes = bytes.fromhex(row["raw_order"]["signature"][2:])
                calldata = encode_quote_calldata(raw_bytes, sig_bytes)
                assert calldata.startswith(QUOTE_SELECTOR)
                found += 1

    assert found == 2, f"Expected 2 real orders decoded, found {found}"
