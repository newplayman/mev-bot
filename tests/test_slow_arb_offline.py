"""
tests/test_slow_arb_offline.py -- Comprehensive Hermetic Offline Tests for L2 Slow Arb.

Guarantees:
- Zero active network requests, zero RPC connections, zero file deletions.
- Tests dynamic Keccak selector generation and bytecode verification.
- Tests FakeRpcTransport EVM revert on invalid selector.
- Tests source manifest hash provenance and token-native decimal accounting.
- Tests V4 native currency address(0) normalization and V2 unverified fee blocking.
- Tests UNKNOWN net USD when real ETH price is absent.
- Tests attribution strict UNKNOWN on missing logs and coverage gap tracking.
- Tests shared rate limiter (default 0.2 rps, zero burst) and single 429 accounting.
- Tests transport read-only allowlist and forbidden node protection.
- Tests duration hard deadline and disk/log safety guards.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.slow_arb.attribution import AttributionVerdict, OpportunityTracker
from bot.slow_arb.build_whitelist import build_whitelist_records
from bot.slow_arb.quoter import (
    PrecisionQuoter,
    RawQuoteResult,
    SELECTOR_QUOTE_RT,
    compute_keccak_selector,
    CANONICAL_QUOTE_SIGNATURE,
)
from bot.slow_arb.rate_limiter import RpcRateLimiter
from bot.slow_arb.shadow_poller import (
    FakeRpcTransport,
    RealHttpJsonRpcTransport,
    SlowArbShadowPoller,
)

TMPDIR_BASE = Path(os.getenv("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp"))


def test_keccak_selector_dynamic_generation_and_bytecode_match() -> None:
    """Verifies that selector is dynamically generated via Keccak and matches runtime bytecode."""
    computed_sel = compute_keccak_selector(CANONICAL_QUOTE_SIGNATURE)
    assert computed_sel == "0x2abd0d64", f"Expected 0x2abd0d64, got {computed_sel}"
    assert SELECTOR_QUOTE_RT == "0x2abd0d64"

    quoter = PrecisionQuoter()
    # Verification in bytecode must succeed
    assert quoter.verify_selector_in_bytecode("0x2abd0d64") is True

    # Bad selector (e.g. legacy typo 0xdfac877e) must be rejected
    with pytest.raises(RuntimeError, match="Selector verification failed"):
        quoter.verify_selector_in_bytecode("0xdfac877e")


def test_fake_transport_reverts_unknown_selector() -> None:
    """Verifies FakeRpcTransport simulates EVM revert on unknown selector."""
    transport = FakeRpcTransport()

    # Valid calldata with 0x2abd0d64
    valid_calldata = "0x2abd0d64" + "00" * 224
    res = transport.eth_call(to="0x0000000000000000000000000000000000009001", data=valid_calldata, block="0x1")
    assert res.startswith("0x")

    # Invalid calldata with bad selector (e.g. 0xdfac877e)
    invalid_calldata = "0xdfac877e" + "00" * 224
    with pytest.raises(RuntimeError, match="invalid function selector '0xdfac877e'"):
        transport.eth_call(to="0x0000000000000000000000000000000000009001", data=invalid_calldata, block="0x1")


def test_whitelist_provenance_and_native_amounts() -> None:
    """Verifies pinned source hashes, token-native amounts, V4 native0, and V2 unverified fee blocking."""
    data = build_whitelist_records()
    manifest = data["source_manifest_hashes"]

    # Source manifest must be pinned and non-empty
    assert "b_classified.json" in manifest
    assert len(manifest["b_classified.json"]) == 64
    assert manifest["b_classified.json"] == "10bd98da185a924a77488821e0c1b635c953af37925ffbad4bd0271c32df2f88"

    assert data["included_real_count"] == 37
    assert data["insufficient_evidence_cache_only_count"] == 5

    # Check rank 4 (WETH, V4 native0)
    rank4 = next(e for e in data["entries"] if e["rank"] == 4)
    assert rank4["quote_symbol"] == "WETH"
    assert rank4["quote_decimals"] == 18
    assert rank4["is_cache_only"] is True
    assert rank4["executable_eligible"] is False
    # V4 native0 currency0 must be address(0)
    assert rank4["pool_a_meta"]["currency0"] == "0x0000000000000000000000000000000000000000"
    # Raw amounts must be in wei (> 10^14)
    assert all(a > 10**14 for a in rank4["raw_amounts_in"])

    # Check V2 unverified fee blocking (rank 25 and 53)
    rank25 = next(e for e in data["entries"] if e["rank"] == 25)
    assert rank25["can_quote"] is False
    assert "unverified fee source: ASSUMED30" in rank25["quote_block_reason"]

    rank53 = next(e for e in data["entries"] if e["rank"] == 53)
    assert rank53["can_quote"] is False
    assert "unverified fee source: ASSUMED30" in rank53["quote_block_reason"]


def test_quoter_unknown_cost_native_and_model_valuation() -> None:
    """Positive gross remains ineligible when fee data is incomplete or gas use is modeled."""
    quoter = PrecisionQuoter()
    raw_weth = RawQuoteResult(
        size_raw=37_000_000_000_000_000, direction=1, leg1_out=100_000_000,
        leg2_out=37_120_000_000_000_000, gross_profit_raw=120_000_000_000_000,
        model_family_a=1, model_family_b=3, raw_hex_response="0x",
    )
    unknown = quoter.evaluate_quote(raw_weth, quote_symbol="WETH", quote_decimals=18)
    assert unknown.gross_profit_token == pytest.approx(0.00012)
    assert unknown.model_net_native_low is None
    assert unknown.net_profit_status == "UNKNOWN_GASPRICE"
    assert unknown.eligible is False

    priced = quoter.evaluate_quote(raw_weth, quote_symbol="WETH", quote_decimals=18, gas_price_wei=1_000_000_000)
    assert priced.gas_price_wei == 1_000_000_000
    assert priced.model_net_native_low == pytest.approx(-0.00008)
    assert priced.model_net_native_high == pytest.approx(-0.00003)
    assert "MODEL_GAS_USED_RANGE:150000-200000" in priced.gas_source
    assert priced.eligible is False

    raw_usdg = RawQuoteResult(10_000_000, 1, 11_000_000, 10_100_000, 100_000, 1, 3, "0x")
    model = quoter.evaluate_quote(
        raw_usdg, quote_symbol="USDG", quote_decimals=6, gas_price_wei=1_000_000_000,
        eth_price_usd=2500.0, eth_price_source="cli:eth-price-file#sha256=abc",
        usdg_price_usd=1.0, usdg_price_source="explicit-peg-model",
    )
    assert model.model_net_profit_usd_low is not None
    assert model.model_net_profit_usd_high is not None
    assert model.net_profit_usd is None
    assert "MODEL_USDG_USD:explicit-peg-model" in model.valuation_source
    assert model.eligible is False


def test_attribution_strict_unknown_and_gap_tracking() -> None:
    """Verifies attribution returns UNKNOWN without receipt evidence, and tracks coverage gaps."""
    tracker = OpportunityTracker(
        opportunity_id="rank15_SPY_V3/V3",
        token_symbol="SPY",
        quote_symbol="USDG",
        pool_a="0x1111",
        pool_b="0x2222",
        first_seen_block=100,
        last_positive_block=100,
    )

    # 1. Consecutive block (101) -> increment
    tracker.record_positive_block(block_number=101, gross_profit_usd=1.0, net_profit_usd=1.0, size_usd=100.0)
    assert tracker.consecutive_positive_blocks == 2
    assert len(tracker.coverage_gaps) == 0

    # 2. Duplicate block (101 again) -> no increment
    tracker.record_positive_block(block_number=101, gross_profit_usd=1.0, net_profit_usd=1.0, size_usd=100.0)
    assert tracker.consecutive_positive_blocks == 2
    assert tracker.duplicate_block_samples == 1

    # 3. Gap jump (block 105, missing 102, 103, 104) -> record gap and reset consecutive to 1
    tracker.record_positive_block(block_number=105, gross_profit_usd=1.0, net_profit_usd=1.0, size_usd=100.0)
    assert tracker.consecutive_positive_blocks == 1
    assert len(tracker.coverage_gaps) == 1
    assert tracker.coverage_gaps[0] == (102, 104)

    # 4. Disappearance with negative quote BUT NO log evidence -> verdict must strictly be UNKNOWN
    verdict = tracker.close_with_attribution(
        current_block=106,
        pool_events_in_gap=[],
        has_negative_quote=True,
        exhaustive_receipts_checked=False,
    )
    assert verdict == AttributionVerdict.UNKNOWN
    assert "No on-chain swap receipt or event logs observed" in tracker.attribution_reason

    # 5. Disappearance with verified competitor swap -> TAKEN_BY_OTHER
    tracker_b = OpportunityTracker(
        opportunity_id="rank16",
        token_symbol="T",
        quote_symbol="USDG",
        pool_a="0xaaaa",
        pool_b="0xbbbb",
        first_seen_block=200,
        last_positive_block=200,
    )
    verdict_b = tracker_b.close_with_attribution(
        current_block=201,
        pool_events_in_gap=[{"is_swap": True, "pool": "0xaaaa", "tx_hash": "0xcompetitor_hash"}],
    )
    assert verdict_b == AttributionVerdict.TAKEN_BY_OTHER


def test_rate_limiter_shared_instance_and_zero_burst() -> None:
    """Verifies default 0.2 rps zero-burst rate limiter and single 429 accounting."""
    limiter = RpcRateLimiter(max_rps=0.2)
    assert limiter.max_rps == 0.2
    assert limiter.min_interval == pytest.approx(5.0)

    # Spacing enforcement: second acquire must wait min_interval
    sleep1 = limiter.acquire(mock_time=1000.0)
    assert sleep1 == 0.0

    sleep2 = limiter.acquire(mock_time=1001.0)
    assert sleep2 == pytest.approx(4.0)

    # 429 backoff
    d1 = limiter.handle_rate_limit_error("HTTP 429", timestamp=1004.0)
    assert d1 == 1.0
    assert limiter.stats.total_429_hits == 1

    # Success resets consecutive count
    limiter.handle_success()
    assert limiter.stats.consecutive_backoffs == 0


def test_rate_limiter_real_clock_records_post_sleep_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real-clock waits are counted once, preserving the configured 5s cadence."""
    clock = {"now": 100.0, "sleeps": []}

    def fake_time() -> float:
        return clock["now"]

    def fake_sleep(seconds: float) -> None:
        clock["sleeps"].append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr("bot.slow_arb.rate_limiter.time.time", fake_time)
    monkeypatch.setattr("bot.slow_arb.rate_limiter.time.sleep", fake_sleep)
    limiter = RpcRateLimiter(max_rps=0.2)

    assert limiter.acquire() == 0.0
    assert limiter.acquire() == pytest.approx(5.0)
    assert limiter.last_request_time == pytest.approx(105.0)
    assert limiter.acquire() == pytest.approx(5.0)
    assert clock["sleeps"] == pytest.approx([5.0, 5.0])


def test_transport_security_and_readonly_allowlist() -> None:
    """Verifies forbidden node blocking and read-only allowlist enforcement."""
    limiter = RpcRateLimiter(max_rps=0.2)

    # Forbidden IP blocklist
    with pytest.raises(PermissionError, match="Target RPC URL contains forbidden host"):
        RealHttpJsonRpcTransport(rpc_url="http://18.191.158.48:8545", rate_limiter=limiter)

    # Allowed safe URL
    transport = RealHttpJsonRpcTransport(rpc_url="https://rpc.mainnet.chain.robinhood.com", rate_limiter=limiter)

    # Disallowed method must be rejected before any network call
    with pytest.raises(PermissionError, match="not in read-only allowlist"):
        transport._post("eth_sendRawTransaction", ["0x1234"])


def test_duration_and_disk_guards() -> None:
    """Verifies duration expiration check and disk/log threshold guard."""
    TMPDIR_BASE.mkdir(parents=True, exist_ok=True)
    test_dir = TMPDIR_BASE / f"test_guard_{os.getpid()}_{time.time_ns()}"
    test_dir.mkdir(parents=True, exist_ok=True)

    whitelist_path = ROOT / "bot" / "slow_arb" / "whitelist.json"
    transport = FakeRpcTransport()

    # Duration expired check
    poller = SlowArbShadowPoller(
        whitelist_path=whitelist_path,
        output_dir=test_dir,
        transport=transport,
        duration_seconds=1,  # 1 second
    )
    poller.start_time = time.time() - 5  # simulate 5 seconds passed
    assert poller.is_duration_expired() is True

    # Disk / log guard check
    poller.max_log_bytes = 100  # tiny 100-byte limit
    with open(poller.observations_log, "w") as f:
        f.write("A" * 200)  # exceed limit
    assert poller.check_disk_and_log_guard() is False
    assert poller.disk_guard_tripped is True



def test_stale_quote_and_partial_rpc_error_still_write_heartbeat() -> None:
    """Stale input is not positive coverage, and gas-price failure still emits heartbeat."""
    class StaleGasFailureTransport(FakeRpcTransport):
        def latest_block_metadata(self) -> Dict[str, Any]:
            self.call_count += 1
            return {"number": self.current_block, "hash": "0x" + format(self.current_block, "064x"), "timestamp": int(time.time()) - 240}

        def eth_gas_price_wei(self) -> int:
            self.call_count += 1
            raise RuntimeError("simulated gasPrice failure")

    TMPDIR_BASE.mkdir(parents=True, exist_ok=True)
    test_dir = TMPDIR_BASE / f"test_stale_partial_{os.getpid()}_{time.time_ns()}"
    test_dir.mkdir(parents=True, exist_ok=True)
    poller = SlowArbShadowPoller(
        whitelist_path=ROOT / "bot" / "slow_arb" / "whitelist.json",
        output_dir=test_dir,
        transport=StaleGasFailureTransport(),
        max_quote_age_seconds=180,
    )
    result = poller.poll_once()
    assert result["errors"] >= 1
    assert result["positive_count"] == 0
    assert poller.heartbeat_path.exists()
    with open(poller.observations_log, "r", encoding="utf-8") as f:
        record = json.loads(f.readline())
    assert record["block_hash"] is not None
    assert record["quote_records"][0]["rpc_block_identifier"]["blockHash"] == record["block_hash"]
    assert len(record["quote_records"][0]["raw_response_sha256"]) == 64
    assert record["coverage"]["sampled"] > 0
    assert record["coverage"]["errors"] > 0
    assert all(not quote["quote_fresh"] for quote in record["quote_records"])


def test_gross_track_errors_stay_unknown_and_gaps_are_sample_spans() -> None:
    """RPC error preserves last gross-positive block; only fresh gross<=0 observes disappearance."""
    from eth_abi import encode

    class SequenceTransport(FakeRpcTransport):
        def __init__(self) -> None:
            super().__init__(start_block=100)
            self.index = 0
            self.blocks = [100, 105, 110]

        def latest_block_metadata(self) -> Dict[str, Any]:
            self.current_block = self.blocks[self.index]
            self.call_count += 1
            timestamp = int(time.time()) - 1
            return {"number": self.current_block, "hash": "0x" + format(self.current_block, "064x"), "timestamp": timestamp, "raw": {"number": hex(self.current_block), "hash": "0x" + format(self.current_block, "064x"), "timestamp": hex(timestamp)}}

        def eth_call(self, to: str, data: str, block: str, state_override: Dict[str, Any] | None = None) -> str:
            if self.index == 1:
                self.index += 1
                self.call_count += 1
                raise RuntimeError("fixture RPC timeout")
            if self.index == 2:
                self.index += 1
                self.call_count += 1
                return "0x" + encode(
                    ["uint256", "uint8", "uint256", "uint256", "int256", "uint8", "uint8"],
                    [1_000_000, 1, 1_010_000, 999_000, -1_000, 1, 3],
                ).hex()
            self.index += 1
            return super().eth_call(to, data, block, state_override)

    TMPDIR_BASE.mkdir(parents=True, exist_ok=True)
    test_dir = TMPDIR_BASE / f"test_gross_unknown_{os.getpid()}_{time.time_ns()}"
    test_dir.mkdir(parents=True, exist_ok=True)
    whitelist_path = test_dir / "whitelist.json"
    whitelist_path.write_text(json.dumps({"entries": [{
        "rank": 1, "token_symbol": "SPY", "pool_pair_type": "V3/V4", "venue_a": "v3", "venue_b": "v4",
        "pool_a": "0x1111111111111111111111111111111111111111", "pool_b": "0x2222222222222222222222222222222222222222",
        "quote_token": "0x3333333333333333333333333333333333333333", "base_token": "0x4444444444444444444444444444444444444444",
        "quote_symbol": "USDG", "quote_decimals": 6, "raw_amounts_in": [1_000_000], "can_quote": True,
        "is_cache_only": False, "tax_evidence_status": "CONFIRMED_REAL_PROBE",
    }]}), encoding="utf-8")
    transport = SequenceTransport()
    poller = SlowArbShadowPoller(whitelist_path=whitelist_path, output_dir=test_dir / "out", transport=transport)

    poller.poll_once()
    track = next(iter(poller.gross_positive_tracks.values()))
    assert track["last_positive_block"] == 100
    assert track["track_status"] == "GROSS_POSITIVE_OBSERVED"

    poller.poll_once()
    track = next(iter(poller.gross_positive_tracks.values()))
    assert track["track_status"] == "OBSERVATION_UNKNOWN"
    assert track["last_positive_block"] == 100
    assert "disappearance_observed_block" not in track

    poller.poll_once()
    track = next(iter(poller.gross_positive_tracks.values()))
    assert track["track_status"] == "OBSERVED_GROSS_NONPOSITIVE"
    assert track["last_positive_block"] == 100
    assert track["disappearance_observed_block"] == 110
    assert track["positive_sample_blocks"] == [100]
    assert track["successful_observed_blocks"] == [100, 110]
    assert track["sampled_block_gaps"] == [[101, 109]]

def test_shadow_poller_e2e_fake_transport() -> None:
    """Runs a 3-loop hermetic end-to-end poller with FakeRpcTransport, checking shared limiter and guards."""
    TMPDIR_BASE.mkdir(parents=True, exist_ok=True)
    test_dir = TMPDIR_BASE / f"test_poller_e2e_{os.getpid()}_{time.time_ns()}"
    test_dir.mkdir(parents=True, exist_ok=True)

    whitelist_path = ROOT / "bot" / "slow_arb" / "whitelist.json"
    transport = FakeRpcTransport(start_block=82100000)
    shared_limiter = RpcRateLimiter(max_rps=0.2)

    poller = SlowArbShadowPoller(
        whitelist_path=whitelist_path,
        output_dir=test_dir,
        transport=transport,
        rate_limiter=shared_limiter,
        max_rps=0.2,
    )

    # Loop 1
    res1 = poller.poll_once()
    assert res1["loop"] == 1
    assert res1["block"] == 82100000
    assert res1["skipped_unquotable_count"] >= 2  # unverified V2 pools skipped

    # Loop 2
    res2 = poller.poll_once()
    assert res2["loop"] == 2

    # Heartbeat verification
    with open(poller.heartbeat_path, "r", encoding="utf-8") as f:
        hb = json.load(f)
    assert hb["loops"] == 2
    assert hb["budget_rps"] == 0.2
    assert hb["rate_limiter_stats"]["max_rps"] == 0.2

    # Observations verification
    with open(poller.observations_log, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f]
    assert len(records) == 2
    for r in records:
        assert r["transport"] == "OFFLINE_TEST / FAKE_TRANSPORT"
        assert r["skipped_unquotable_count"] >= 2
        assert r["gross_positive_count"] > 0
        assert r["raw_block_response"]["hash"] == r["block_hash"]
        assert r["raw_gas_price_response"].startswith("0x")
        assert r["eligible_unknown_count"] == r["gross_positive_count"]
        assert all(q["eligible_status"] == "UNKNOWN_COSTS_MODEL_ONLY" for q in r["quote_records"] if q["gross_positive"] and not q["is_cache_only"])
        assert all(q["raw_response"].startswith("0x") for q in r["quote_records"] if q["raw_response"])
        assert all(q["raw_response_bytes"] == 224 and q["abi_decode_success"] for q in r["quote_records"] if q["raw_response"])
        assert all(track["attribution"] == "UNKNOWN" for track in r["gross_positive_track_summary"].values())
        assert all("positive_samples" in track and "last_sampled_block_gap" in track for track in r["gross_positive_track_summary"].values())
        assert all("positive_sample_blocks" not in track for track in r["gross_positive_track_summary"].values())
