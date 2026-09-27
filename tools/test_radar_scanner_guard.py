# TEST_FIXTURE_ONLY
"""
tools/test_radar_scanner_guard.py

Unit and regression tests for R14-SCANGUARD:
1. Preflight check:
   - Fails immediately before any RPC and lists ALL missing required inputs at once.
   - Gracefully reports degraded optional inputs when optional incumbent is omitted.
2. Incremental checkpointing and resume:
   - execute_precision_quotes writes <output>.partial.jsonl atomically at checkpoint intervals.
   - Resuming with --resume-partial skips already quoted episodes by episode_id without duplicate quoting.
   - Partial file is preserved upon completion.
3. Extrapolation exception resilience:
   - Any exception during extrapolation (e.g. missing integrity file) does NOT lose quote details.
   - Quotes are written to disk before extrapolation.
   - Final report records extrapolation_status=FAILED and the exception details.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from tools.radar_full_scanner import (
    PreflightError,
    ResumeMismatchError,
    preflight_check,
    write_checkpoint_atomic,
    load_resume_partial,
    execute_precision_quotes,
    run_full_radar,
    QUOTER_SOL_FILE,
)
from tools.conftest import requires_solc

ROOT = Path(__file__).resolve().parent.parent


class MockAlchemyClient:
    """Zero-network mock client for testing precision quoting and checkpointing."""

    def __init__(self):
        self.lane_cu_consumed = 0
        self.eth_call_count = 0
        self.call_raw_count = 0
        self.get_block_count = 0

    def get_block_by_number(self, block_number: int):
        self.get_block_count += 1
        return {
            "hash": "0x0000000000000000000000000000000000000000000000000000000000000001",
            "baseFeePerGas": "0x7",
        }

    def eth_call(self, to_addr: str, data: str, block_param=None):
        self.eth_call_count += 1
        # Mock slot0 for WETH/USDG price resolution: sqrtPriceX96 giving ~2750 USDG
        return {
            "ok": True,
            "result": "0x0000000000000000000000000000000000000000000010000000000000000000",
        }

    def call_raw(self, method: str, params: list):
        self.call_raw_count += 1
        self.lane_cu_consumed += 25

        # R15-TAXV34: this fixture's two pools are both is_v3=True, so as of the V3/V4
        # transfer-tax probe extension they now ALSO get a real
        # probe_storage_slot()/test_transfer_tax() call each (tools/r13h4_exec_sim.py) --
        # previously an uncovered gap for V3 legs, not exercised by this fixture at all.
        # This test suite is about checkpointing/resume/CU plumbing, not tax behavior, so
        # simulate a clean 0%-tax response for both calls (slot 0, sent==received) rather
        # than letting them fall through to the roundtrip-quoter's unrelated fixed
        # response below, which would misparse into a false TAX_PROBE_FAILED/
        # UNSUPPORTED_TRANSFER_TAX and silently change what this suite is testing.
        if method == "eth_call" and params:
            call_obj = params[0] if len(params) >= 1 else {}
            data_norm = str(call_obj.get("data", "")).lower()
            override = params[2] if len(params) >= 3 else None
            to_norm = str(call_obj.get("to", "")).lower()
            if data_norm.startswith("0x70a08231") and override and to_norm in override:
                # balanceOf(target) under a slot-0 state override (probe_storage_slot's
                # own first/standard slot guess) -- echo the overridden value back so
                # slot discovery succeeds immediately at slot 0.
                state_diff = override[to_norm].get("stateDiff", {})
                addr_hex = "0x" + data_norm[-40:]
                addr_b = bytes.fromhex(addr_hex[2:].zfill(40)).rjust(32, b"\x00")
                slot_b = (0).to_bytes(32, "big")
                # keccak256 -- mirrors probe_storage_slot's own slot-0 key derivation.
                from Crypto.Hash import keccak as _keccak
                k = _keccak.new(digest_bits=256)
                k.update(addr_b + slot_b)
                expected_key = "0x" + k.hexdigest()
                for key, val_hex in state_diff.items():
                    if key.lower() == expected_key:
                        return {"ok": True, "result": val_hex}
                return {"ok": True, "result": "0x" + "00" * 32}
            if data_norm.startswith("0xd48dba97") and override:
                # ExecSimArb.probeTransfer(token, recipient, amount) -> (sent, received),
                # simulated as a clean 0% tax: received == sent == the probed amount.
                body = data_norm[10:]
                amount = int(body[128:192], 16)
                return {"ok": True, "result": "0x" + hex(amount)[2:].zfill(64) + hex(amount)[2:].zfill(64)}

        # Mock successful 5-tuple output from UniversalOpportunityQuoter
        # amount_in, direction, leg1_out, leg2_out, gross_profit
        # (100000000, 0, 50000000000000000, 105000000, 5000000)
        ret_words = [
            "0000000000000000000000000000000000000000000000000000000005f5e100",  # amt_in: 100 * 1e6
            "0000000000000000000000000000000000000000000000000000000000000000",  # direction: 0
            "00000000000000000000000000000000000000000000000000b1a2bc2ec50000",  # leg1_out
            "0000000000000000000000000000000000000000000000000000000006422b40",  # leg2_out: 105 * 1e6
            "00000000000000000000000000000000000000000000000000000000004c4b40",  # gross: 5 * 1e6 USDG
        ]
        return {"ok": True, "result": "0x" + "".join(ret_words)}


def create_mock_candidate(ep_idx: int) -> dict:
    return {
        "episode_id": f"test_ep_{ep_idx}",
        "open_block": 70000000 + ep_idx,
        "pair": "WETH/USDG",
        "type": "CROSS_POOL",
        "pool_a": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "pool_b": "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        "tokens": [
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        ],
        "stratum": "tail",
        "peak_excess_bps": 150.0 - ep_idx,
        "gap_bps": 180.0,
        "excess_bps": 150.0 - ep_idx,
    }


def get_test_resolved_pools() -> dict:
    return {
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca": {
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 500,
            "is_v3": True,
            "status": "RESOLVED",
        },
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a": {
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 3000,
            "is_v3": True,
            "status": "RESOLVED",
        },
    }


def test_preflight_check_lists_all_missing_items_at_once(tmp_path: Path):
    """Verifies that preflight check detects and lists ALL missing inputs at once."""
    missing_reg = tmp_path / "nonexistent_registry.json"
    missing_integrity = tmp_path / "nonexistent_integrity.json"
    missing_quoter = tmp_path / "nonexistent_quoter.sol"
    empty_raw_dir = tmp_path / "empty_raw_capture"
    empty_raw_dir.mkdir()
    missing_incumbent = tmp_path / "nonexistent_incumbent.json"

    with pytest.raises(PreflightError) as exc_info:
        preflight_check(
            registry_file=missing_reg,
            integrity_file=missing_integrity,
            quoter_sol_file=missing_quoter,
            raw_dir=empty_raw_dir,
            incumbent_file=missing_incumbent,
        )

    err = exc_info.value
    err_msg = str(err)

    # Must list all 5 missing inputs in a single preflight invocation
    assert any("REGISTRY_FILE" in item for item in err.missing_items)
    assert any("INTEGRITY_FILE" in item for item in err.missing_items)
    assert any("QUOTER_SOL_FILE" in item for item in err.missing_items)
    assert any("raw_dir" in item for item in err.missing_items)
    assert any("INCUMBENT_FILE" in item for item in err.missing_items)

    assert "REGISTRY_FILE missing" in err_msg
    assert "INTEGRITY_FILE missing" in err_msg
    assert "QUOTER_SOL_FILE missing" in err_msg
    assert "raw_dir contains zero sealed segments" in err_msg
    assert "INCUMBENT_FILE missing" in err_msg


@requires_solc
def test_preflight_check_degrades_optional_inputs(tmp_path: Path):
    """Verifies preflight check passes when required inputs are present and notes optional degradations."""
    # Prepare dummy required inputs
    dummy_reg = tmp_path / "reg.json"
    dummy_reg.write_text("{}", encoding="utf-8")

    dummy_integrity = tmp_path / "integrity.json"
    dummy_integrity.write_text("{}", encoding="utf-8")

    dummy_raw = tmp_path / "raw"
    dummy_raw.mkdir()
    (dummy_raw / "segment_001.jsonl").write_text("", encoding="utf-8")

    res = preflight_check(
        registry_file=dummy_reg,
        integrity_file=dummy_integrity,
        quoter_sol_file=QUOTER_SOL_FILE,
        raw_dir=dummy_raw,
        incumbent_file=None,  # Not used / omitted
    )

    assert res["status"] == "PASSED"
    assert len(res["missing_required"]) == 0
    assert len(res["degraded_inputs"]) > 0
    assert any("INCUMBENT_FILE" in d for d in res["degraded_inputs"])


@requires_solc
def test_incremental_checkpoint_writing(tmp_path: Path):
    """Verifies execute_precision_quotes writes atomic checkpoints every checkpoint_every quotes."""
    client = MockAlchemyClient()
    candidates = [create_mock_candidate(i) for i in range(5)]
    resolved_pools = get_test_resolved_pools()

    checkpoint_file = tmp_path / "test_run.json.partial.jsonl"
    checkpoint_every = 2

    quoted_results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
        checkpoint_every=checkpoint_every,
        checkpoint_path=checkpoint_file,
    )

    assert len(quoted_results) == 5
    assert checkpoint_file.exists()

    # Read back lines from checkpoint file
    lines = [json.loads(l) for l in checkpoint_file.read_text(encoding="utf-8").strip().split("\n")]
    assert len(lines) == 5
    for idx, line in enumerate(lines):
        assert line["episode_id"] == f"test_ep_{idx}"
        assert line["status"] == "QUOTED"

    assert stats["newly_quoted_count"] == 5
    assert stats["resumed_count"] == 0


@requires_solc
def test_resume_partial_skips_already_quoted_episodes(tmp_path: Path):
    """Verifies that resuming from a partial file skips already quoted episodes without duplicate RPC."""
    client = MockAlchemyClient()
    candidates = [create_mock_candidate(i) for i in range(5)]
    resolved_pools = get_test_resolved_pools()

    # Pre-populate partial file with 2 already quoted episodes (ep_0, ep_1)
    partial_file = tmp_path / "resume_run.json.partial.jsonl"
    prequoted = [
        {
            "episode_id": "test_ep_0",
            "status": "QUOTED",
            "net_profit_usdg": 4.5,
            "is_net_positive": True,
        },
        {
            "episode_id": "test_ep_1",
            "status": "QUOTED",
            "net_profit_usdg": 3.8,
            "is_net_positive": True,
        },
    ]
    write_checkpoint_atomic(partial_file, prequoted)

    resumed_lookup = load_resume_partial(partial_file)
    assert len(resumed_lookup) == 2

    # Execute with resume
    quoted_results, stats = execute_precision_quotes(
        client=client,
        sampled_candidates=candidates,
        resolved_pools=resolved_pools,
        checkpoint_every=2,
        checkpoint_path=partial_file,
        resumed_lookup=resumed_lookup,
    )

    # Total results must be all 5
    assert len(quoted_results) == 5

    # Exactly 3 newly quoted (ep_2, ep_3, ep_4); ep_0 and ep_1 were skipped!
    assert stats["newly_quoted_count"] == 3
    assert stats["resumed_count"] == 2
    # R15-TAXV34: get_test_resolved_pools()'s two pools are both is_v3=True with the same
    # (WETH, USDG) token pair, so as of the V3 transfer-tax probe extension each NEWLY
    # quoted candidate now also spends real probe_storage_slot()/test_transfer_tax() calls
    # for both legs before ever reaching the 1 roundtrip-quoter call this test previously
    # counted alone -- the resume-skip behavior under test (ep_0/ep_1 never re-probed) is
    # unaffected; only the per-newly-quoted-candidate RPC count grew. Value measured
    # empirically from this exact fixture/mock (not hand-derived): 9 calls for 3 newly
    # quoted candidates, still ZERO calls attributable to the 2 resumed/skipped episodes.
    assert client.call_raw_count == 9

    # Partial file must be preserved and now contain all 5
    assert partial_file.exists()
    final_lines = [json.loads(l) for l in partial_file.read_text(encoding="utf-8").strip().split("\n")]
    assert len(final_lines) == 5
    ep_ids = [l["episode_id"] for l in final_lines]
    assert ep_ids == ["test_ep_0", "test_ep_1", "test_ep_2", "test_ep_3", "test_ep_4"]


@requires_solc
def test_extrapolation_exception_preserves_quotes_and_records_failure(tmp_path: Path):
    """Verifies that an extrapolation exception records extrapolation_status=FAILED and preserves quotes."""
    client = MockAlchemyClient()

    output_report = tmp_path / "RADAR_TEST_REPORT.json"
    dummy_integrity = tmp_path / "corrupt_integrity.json"
    # Write invalid json or empty file to trigger extrapolation crash
    dummy_integrity.write_text("{invalid json", encoding="utf-8")

    # Sealed: use a tmp_path fixture, never the real (untracked) data/pool_registry.json.
    dummy_registry = tmp_path / "registry.json"
    dummy_registry.write_text("{}", encoding="utf-8")

    dummy_raw = tmp_path / "raw"
    dummy_raw.mkdir()
    (dummy_raw / "segment_001.jsonl").write_text("", encoding="utf-8")

    # Mock scan_episodes and stratified_sample_neyman to return a controlled candidate list
    mock_ep = create_mock_candidate(0)
    mock_strata = [
        {
            "stratum": "tail",
            "total_episodes_N_i": 1,
            "sampled_episodes_n_i": 1,
            "extrapolation_factor": 1.0,
        }
    ]

    with patch("tools.radar_full_scanner.scan_episodes") as mock_scan, \
         patch("tools.radar_full_scanner.stratified_sample_neyman") as mock_sample:
        mock_scan.return_value = ([mock_ep], 1, 0, {}, {"WETH/USDG": 1})
        mock_sample.return_value = ([mock_ep], mock_strata)

        report = run_full_radar(
            raw_dir=dummy_raw,
            output_report=output_report,
            registry_file=dummy_registry,
            integrity_file=dummy_integrity,
            client=client,
            tail_count=1,
            body_strata_count=0,
            samples_per_stratum=1,
        )

    # Must complete without unhandled crash
    assert report is not None
    assert output_report.exists()

    with open(output_report, "r", encoding="utf-8") as f:
        disk_report = json.load(f)

    # Extrapolation failure recorded cleanly
    assert disk_report["extrapolation_status"] == "FAILED"
    assert disk_report["extrapolation_error"] is not None
    assert "JSONDecodeError" in disk_report["extrapolation_error"]

    # Quotes are NOT lost!
    assert len(disk_report["sampled_episodes"]) == 1
    assert disk_report["sampled_episodes"][0]["episode_id"] == "test_ep_0"
    assert disk_report["sampled_episodes"][0]["status"] == "QUOTED"

    # Partial file is preserved
    partial_path = Path(f"{output_report}.partial.jsonl")
    assert partial_path.exists()
    partial_lines = [json.loads(l) for l in partial_path.read_text(encoding="utf-8").strip().split("\n")]
    assert len(partial_lines) == 1
    assert partial_lines[0]["episode_id"] == "test_ep_0"


def _run_two_episode_radar(tmp_path: Path, output_report: Path, client, **run_kwargs):
    """Helper: runs run_full_radar against a fixed 2-episode mock universe."""
    # Sealed: use a tmp_path fixture, never the real (untracked) data/pool_registry.json.
    dummy_registry = tmp_path / "registry.json"
    if not dummy_registry.exists():
        dummy_registry.write_text("{}", encoding="utf-8")

    dummy_integrity = tmp_path / "integrity.json"
    if not dummy_integrity.exists():
        dummy_integrity.write_text("{}", encoding="utf-8")

    dummy_raw = tmp_path / "raw"
    dummy_raw.mkdir(exist_ok=True)
    (dummy_raw / "segment_001.jsonl").write_text("", encoding="utf-8")

    mock_eps = [create_mock_candidate(0), create_mock_candidate(1)]
    mock_strata = [
        {
            "stratum": "tail",
            "total_episodes_N_i": 2,
            "sampled_episodes_n_i": 2,
            "extrapolation_factor": 1.0,
        }
    ]

    kwargs = dict(
        raw_dir=dummy_raw,
        output_report=output_report,
        registry_file=dummy_registry,
        integrity_file=dummy_integrity,
        client=client,
        tail_count=2,
        body_strata_count=0,
        samples_per_stratum=1,
        random_seed=42,
    )
    kwargs.update(run_kwargs)

    with patch("tools.radar_full_scanner.scan_episodes") as mock_scan, \
         patch("tools.radar_full_scanner.stratified_sample_neyman") as mock_sample:
        mock_scan.return_value = (mock_eps, 2, 0, {}, {"WETH/USDG": 2})
        mock_sample.return_value = (mock_eps, mock_strata)
        return run_full_radar(**kwargs)


@requires_solc
def test_resume_consistency_matching_params_skips_rpc_and_succeeds(tmp_path: Path):
    """A resume with IDENTICAL seed/sampling parameters must be accepted and must
    issue zero new RPC calls for the already-quoted episodes."""
    output_report = tmp_path / "RADAR_TEST_REPORT.json"

    first_client = MockAlchemyClient()
    _run_two_episode_radar(tmp_path, output_report, first_client)

    partial_path = Path(f"{output_report}.partial.jsonl")
    assert partial_path.exists()
    meta_path = tmp_path / "RADAR_TEST_REPORT.sampling_meta.json"
    assert meta_path.exists()

    # Second invocation: identical seed/sampling params, resuming from the same partial file.
    second_client = MockAlchemyClient()
    report = _run_two_episode_radar(
        tmp_path, output_report, second_client, resume_partial=partial_path
    )

    assert report is not None
    # Both episodes were already quoted -> zero new RPC calls on resume.
    assert second_client.call_raw_count == 0
    assert len(report["sampled_episodes"]) == 2


@requires_solc
def test_resume_consistency_seed_mismatch_is_rejected(tmp_path: Path):
    """Resuming with a DIFFERENT --seed than the run that produced the partial file
    must be refused (ResumeMismatchError), never silently mixed."""
    output_report = tmp_path / "RADAR_TEST_REPORT.json"

    first_client = MockAlchemyClient()
    _run_two_episode_radar(tmp_path, output_report, first_client, random_seed=42)

    partial_path = Path(f"{output_report}.partial.jsonl")
    assert partial_path.exists()

    second_client = MockAlchemyClient()
    with pytest.raises(ResumeMismatchError) as exc_info:
        _run_two_episode_radar(
            tmp_path, output_report, second_client, random_seed=999, resume_partial=partial_path
        )

    assert "random_seed" in str(exc_info.value)
    # Refusal must happen before any RPC is issued.
    assert second_client.call_raw_count == 0
    assert second_client.get_block_count == 0


@requires_solc
def test_resume_consistency_missing_sidecar_is_rejected(tmp_path: Path):
    """If a .partial.jsonl exists but its sampling-metadata sidecar is missing (e.g. a
    partial file produced before this guard existed), resuming must be refused rather
    than assumed consistent."""
    output_report = tmp_path / "RADAR_TEST_REPORT.json"
    partial_path = Path(f"{output_report}.partial.jsonl")
    partial_path.parent.mkdir(parents=True, exist_ok=True)
    write_checkpoint_atomic(
        partial_path,
        [{"episode_id": "test_ep_0", "status": "QUOTED", "net_profit_usdg": 1.0}],
    )
    # Deliberately no sampling_meta.json sidecar written.

    client = MockAlchemyClient()
    with pytest.raises(ResumeMismatchError) as exc_info:
        _run_two_episode_radar(tmp_path, output_report, client, resume_partial=partial_path)

    assert "sampling metadata sidecar not found" in str(exc_info.value)
    assert client.call_raw_count == 0
