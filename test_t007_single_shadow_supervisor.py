#!/usr/bin/env python3
"""test_t007_single_shadow_supervisor.py

Injected/fake subprocess tests for t007_single_shadow_supervisor.
Strictly offline, foreground only, no network/RPC/SSH.
Retains all test fixtures under external TMPDIR with mkdtemp without deletion.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

from ops.tri3.t007_single_shadow_supervisor import (
    ALLOWED_INPUT_PREFIX,
    BASELINE_INPUT_DIR,
    DEFAULT_RPC_URL,
    DEFAULT_WS_URL,
    PINNED_BLOCK_FINAL_BINARY_PATH,
    PINNED_BLOCK_FINAL_BINARY_SHA256,
    PINNED_BLOCK_FINAL_SOURCE_SHA,
    REQUIRED_INPUT_FILES,
    build_engine_argv,
    build_sim_argv,
    run_supervisor,
    validate_completion,
    validate_config,
    validate_guard,
)


def _spawn_fake_child(code: int, delay_s: float = 0.01) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time,sys; time.sleep(float(sys.argv[1])); sys.exit(int(sys.argv[2]))",
            str(delay_s),
            str(code),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _make_valid_t069_guard(now: float, status: str = "ALIGNED_HEALTHY") -> dict:
    is_aligned = (status == "ALIGNED_HEALTHY")
    return {
        "timestamp_wall": now - 0.1,
        "healthy": True,
        "fail_closed": False,
        "status": status,
        "p4_pause_detected": False,
        "degeneration": {
            "is_degenerate": False,
            "degenerate_reasons": [],
        },
        "optional_node_log": {
            "configured": True,
            "file_present": True,
            "parsed": True,
            "healthy": True,
            "age_s": 5.0,
            "latest_line": f'OK {{"matched_lines": 0, "source_error": false, "sampled_lines": 20, "observed_epoch": {now - 2.0}}}',
            "reason": "log_ok",
        },
        "raw_metrics": {
            "feed_seq_number": 82917955 if is_aligned else 82917957,
            "node_head_number": 82917956,
            "head_gap_blocks": -1 if is_aligned else 1,
            "oldest_unreached_head": None if is_aligned else 82917957,
            "oldest_unreached_wait_s": 0.0 if is_aligned else 0.109,
            "feed_age_s": 0.144,
            "node_age_s": 0.084,
        },
    }


class TestT007SingleShadowSupervisor(unittest.TestCase):
    def setUp(self) -> None:
        # Retain fixtures with mkdtemp under external TMPDIR; NEVER cleanup or remove files.
        tmp_parent = os.environ.get("TMPDIR")
        self.test_dir = pathlib.Path(tempfile.mkdtemp(prefix="t007_test_", dir=tmp_parent))

    def test_single_engine_argv_nice19_shadow_and_no_send(self) -> None:
        """Validate engine argv contains nice 19, shadow mode, block-final quote mode, loopback 18600/8548, and no send."""
        dummy_cfg = {
            "input_dir": BASELINE_INPUT_DIR,
            "input_sha256": {k: "0" * 64 for k in REQUIRED_INPUT_FILES},
            "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "binaries": {
                "block-final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "path": PINNED_BLOCK_FINAL_BINARY_PATH,
                    "sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
                }
            },
        }
        out_dir = self.test_dir / "out"
        bin_path = pathlib.Path(PINNED_BLOCK_FINAL_BINARY_PATH)

        engine_argv = build_engine_argv(dummy_cfg, out_dir, bin_path)

        # 1. nice 19 check
        self.assertEqual(engine_argv[0:3], ["nice", "-n", "19"])
        self.assertEqual(engine_argv[3], str(bin_path))

        # 2. mode shadow
        self.assertIn("--mode", engine_argv)
        self.assertEqual(engine_argv[engine_argv.index("--mode") + 1], "shadow")

        # 3. quote-mode block-final
        self.assertIn("--quote-mode", engine_argv)
        self.assertEqual(engine_argv[engine_argv.index("--quote-mode") + 1], "block-final")

        # 4. Loopback HTTP 18600 and WS 8548
        self.assertIn("--rpc-url", engine_argv)
        self.assertEqual(engine_argv[engine_argv.index("--rpc-url") + 1], DEFAULT_RPC_URL)
        self.assertIn("--node-ws", engine_argv)
        self.assertEqual(engine_argv[engine_argv.index("--node-ws") + 1], DEFAULT_WS_URL)

        # 5. Security audit: NO signing, sending, keys or state overrides
        disallowed_tokens = (
            "send",
            "broadcast",
            "signing",
            "private-key",
            "secret",
            "state-override",
        )
        for arg in engine_argv:
            for dis in disallowed_tokens:
                self.assertNotIn(dis, arg.lower())

    def test_finalsim_exit2_rejects(self) -> None:
        """Validate completion fail-closed when fillsim exits with code 2."""
        c_fail = {
            "block-final": _spawn_fake_child(0, 0.01),
            "fillsim": _spawn_fake_child(2, 0.02),
        }
        c_fail["block-final"].wait()
        c_fail["fillsim"].wait()

        ready = {"block-final": 0.0}
        ended = {"block-final": 3605.0, "fillsim": 3605.0}
        last_alive = {"block-final": 3602.0, "fillsim": 3602.0}

        with self.assertRaises(RuntimeError) as ctx:
            validate_completion(c_fail, ready, ended, 0.0, last_alive, required_valid_s=3600.0)

        self.assertIn("fillsim_NONZERO_EXIT_2", str(ctx.exception))

    def test_short_window_rejects(self) -> None:
        """Validate completion fail-closed when engine valid window is below 3600 seconds."""
        c_short = {
            "block-final": _spawn_fake_child(0, 0.01),
            "fillsim": _spawn_fake_child(0, 0.01),
        }
        c_short["block-final"].wait()
        c_short["fillsim"].wait()

        # Window is 3599.5 - 0.0 = 3599.5s < 3600s (deficit of 0.5s)
        ready = {"block-final": 0.0}
        ended = {"block-final": 3600.0, "fillsim": 3600.0}
        last_alive = {"block-final": 3599.5, "fillsim": 3599.5}

        with self.assertRaises(RuntimeError) as ctx:
            validate_completion(c_short, ready, ended, 0.0, last_alive, required_valid_s=3600.0)

        self.assertIn("block-final_ENDED_BEFORE_COMMON_60MIN", str(ctx.exception))

    def test_guard_missing_and_invalid_fail_closed(self) -> None:
        """Validate fail-closed on missing, corrupted, or non-dictionary guard payloads."""
        now = time.time()

        # Non-JSON string
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard("invalid{json", now)
        self.assertIn("GUARD_JSON_DECODE_ERROR", str(ctx.exception))

        # Payload is not a dict
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(["not", "dict"], now)
        self.assertIn("GUARD_INVALID_PAYLOAD_TYPE", str(ctx.exception))

        # Missing timestamp
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard({"healthy": True}, now)
        self.assertIn("GUARD_MISSING_TIMESTAMP", str(ctx.exception))

    def test_guard_timestamp_non_numeric_and_stale_fail_closed(self) -> None:
        """Validate fail-closed on boolean, non-finite, and stale (> 1.0s) timestamps."""
        now = 2000.0
        base_guard = _make_valid_t069_guard(now)

        # Boolean timestamp rejection
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(base_guard, timestamp_wall=True), now)
        self.assertIn("GUARD_TIMESTAMP_IS_BOOLEAN", str(ctx.exception))

        # String timestamp rejection
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(base_guard, timestamp_wall="2000.0"), now)
        self.assertIn("GUARD_TIMESTAMP_NOT_NUMERIC", str(ctx.exception))

        # Infinite timestamp rejection
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(base_guard, timestamp_wall=float("inf")), now)
        self.assertIn("GUARD_TIMESTAMP_NON_FINITE", str(ctx.exception))

        # Stale timestamp (> 1.0s freshness threshold)
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(base_guard, timestamp_wall=now - 1.1), now, max_freshness_s=1.0)
        self.assertIn("GUARD_STALE_TIMESTAMP", str(ctx.exception))

    def test_guard_status_and_p4_fail_closed(self) -> None:
        """Validate fail-closed when guard status is invalid or P4 detected/missing."""
        now = 2000.0
        valid_guard = _make_valid_t069_guard(now)

        # Status not accepted (e.g. DEGENERATE)
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, status="DEGENERATE"), now)
        self.assertIn("GUARD_STATUS_INVALID_OR_DEGENERATE_DEGENERATE", str(ctx.exception))

        # P4 pause detected is True
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, p4_pause_detected=True), now)
        self.assertIn("GUARD_P4_PAUSE_DETECTED_TRUE", str(ctx.exception))

        # Explicit P4 window present is True
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, p4_window_present=True), now)
        self.assertIn("GUARD_P4_WINDOW_PRESENT_EXPLICIT_TRUE", str(ctx.exception))

        # Missing p4_pause_detected fails closed
        missing_p4 = json.loads(json.dumps(valid_guard))
        del missing_p4["p4_pause_detected"]
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(missing_p4, now)
        self.assertIn("GUARD_UNKNOWN_MISSING_P4", str(ctx.exception))

        # p4_pause_detected is string 'false' instead of typed bool
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, p4_pause_detected="false"), now)
        self.assertIn("GUARD_P4_PAUSE_DETECTED_NOT_TYPED_BOOL", str(ctx.exception))

        # Missing degeneration dict fails closed
        missing_degen = json.loads(json.dumps(valid_guard))
        del missing_degen["degeneration"]
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(missing_degen, now)
        self.assertIn("GUARD_UNKNOWN_MISSING_DEGENERATION", str(ctx.exception))

    def test_guard_optional_node_log_fail_closed(self) -> None:
        """Validate fail-closed when optional_node_log is missing, malformed, unhealthy, or stale."""
        now = 2000.0
        valid_guard = _make_valid_t069_guard(now)

        # Missing optional_node_log
        missing_log = json.loads(json.dumps(valid_guard))
        del missing_log["optional_node_log"]
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(missing_log, now)
        self.assertIn("GUARD_UNKNOWN_MISSING_OPTIONAL_NODE_LOG", str(ctx.exception))

        # Any boolean flag not exactly True
        for key in ("configured", "file_present", "parsed", "healthy"):
            bad_flag = json.loads(json.dumps(valid_guard))
            bad_flag["optional_node_log"][key] = False
            with self.assertRaises(RuntimeError) as ctx:
                validate_guard(bad_flag, now)
            self.assertIn(f"GUARD_NODE_LOG_{key.upper()}_NOT_EXACTLY_TRUE", str(ctx.exception))

        # Log age > 20.0s
        bad_age = json.loads(json.dumps(valid_guard))
        bad_age["optional_node_log"]["age_s"] = 20.5
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_age, now)
        self.assertIn("GUARD_NODE_LOG_AGE_OUT_OF_BOUNDS", str(ctx.exception))

        # Non-JSON summary in latest_line
        bad_line = json.loads(json.dumps(valid_guard))
        bad_line["optional_node_log"]["latest_line"] = "ERROR: not json formatted"
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_line, now)
        self.assertIn("GUARD_NODE_LOG_LATEST_LINE_NOT_JSON_SUMMARY", str(ctx.exception))

        # source_error is True
        bad_src_err = json.loads(json.dumps(valid_guard))
        bad_src_err["optional_node_log"]["latest_line"] = (
            f'OK {{"matched_lines": 0, "source_error": true, "sampled_lines": 10, "observed_epoch": {now - 1.0}}}'
        )
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_src_err, now)
        self.assertIn("GUARD_NODE_LOG_SOURCE_ERROR_NOT_FALSE", str(ctx.exception))

        # matched_lines != 0
        bad_matched = json.loads(json.dumps(valid_guard))
        bad_matched["optional_node_log"]["latest_line"] = (
            f'OK {{"matched_lines": 3, "source_error": false, "sampled_lines": 10, "observed_epoch": {now - 1.0}}}'
        )
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_matched, now)
        self.assertIn("GUARD_NODE_LOG_MATCHED_LINES_NOT_INT_ZERO", str(ctx.exception))

        # observed_epoch stale (> 20.0s)
        stale_epoch = json.loads(json.dumps(valid_guard))
        stale_epoch["optional_node_log"]["latest_line"] = (
            f'OK {{"matched_lines": 0, "source_error": false, "sampled_lines": 10, "observed_epoch": {now - 25.0}}}'
        )
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(stale_epoch, now)
        self.assertIn("GUARD_NODE_LOG_OBSERVED_EPOCH_STALE", str(ctx.exception))

    def test_guard_raw_metrics_fail_closed(self) -> None:
        """Validate fail-closed when raw T069 metrics violate bounds or schema."""
        now = 2000.0
        valid_guard = _make_valid_t069_guard(now)

        # Missing raw metrics
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, raw_metrics=None), now)
        self.assertIn("GUARD_MISSING_RAW_METRICS_FAIL_CLOSED", str(ctx.exception))

        # feed_age_s > 3.0s (e.g. 1e9 or 3.1)
        bad_feed_age = json.loads(json.dumps(valid_guard))
        bad_feed_age["raw_metrics"]["feed_age_s"] = 1e9
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_feed_age, now)
        self.assertIn("GUARD_FEED_AGE_EXCEEDS_BOUND", str(ctx.exception))

        # node_age_s > 3.0s
        bad_node_age = json.loads(json.dumps(valid_guard))
        bad_node_age["raw_metrics"]["node_age_s"] = 3.5
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_node_age, now)
        self.assertIn("GUARD_NODE_AGE_EXCEEDS_BOUND", str(ctx.exception))

        # Negative oldest_unreached_wait_s
        neg_wait = json.loads(json.dumps(valid_guard))
        neg_wait["raw_metrics"]["oldest_unreached_wait_s"] = -0.1
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(neg_wait, now)
        self.assertIn("GUARD_NEGATIVE_OLDEST_UNREACHED_WAIT", str(ctx.exception))

        # Sustained lag > 1.0s
        sustained = json.loads(json.dumps(valid_guard))
        sustained["raw_metrics"]["oldest_unreached_wait_s"] = 1.05
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(sustained, now)
        self.assertIn("GUARD_SUSTAINED_LAG_EXCEEDS_1S", str(ctx.exception))

        # Under ALIGNED_HEALTHY: positive head gap rejects
        gap_aligned = json.loads(json.dumps(valid_guard))
        gap_aligned["raw_metrics"]["head_gap_blocks"] = 1
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(gap_aligned, now)
        self.assertIn("GUARD_ALIGNED_GAP_POSITIVE", str(ctx.exception))

        # Under ALIGNED_HEALTHY: non-zero wait rejects
        wait_aligned = json.loads(json.dumps(valid_guard))
        wait_aligned["raw_metrics"]["oldest_unreached_wait_s"] = 0.05
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(wait_aligned, now)
        self.assertIn("GUARD_ALIGNED_WAIT_NONZERO", str(ctx.exception))

    def test_guard_transient_lag_healthy_rules(self) -> None:
        """Validate TRANSIENT_LAG_HEALTHY rules: positive gap, 0 < wait <= 1.0, non-null head."""
        now = 2000.0
        # Valid transient lag passes
        trans_guard = _make_valid_t069_guard(now, status="TRANSIENT_LAG_HEALTHY")
        res = validate_guard(trans_guard, now)
        self.assertEqual(res["status"], "TRANSIENT_LAG_HEALTHY")
        self.assertEqual(res["head_gap_blocks"], 1)
        self.assertEqual(res["oldest_unreached_wait_s"], 0.109)

        # Gap <= 0 rejects under TRANSIENT_LAG_HEALTHY
        bad_gap = json.loads(json.dumps(trans_guard))
        bad_gap["raw_metrics"]["head_gap_blocks"] = 0
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_gap, now)
        self.assertIn("GUARD_TRANSIENT_LAG_GAP_NOT_POSITIVE", str(ctx.exception))

        # The real observer rounds sub-millisecond wait to 0.0.
        zero_wait = json.loads(json.dumps(trans_guard))
        zero_wait["raw_metrics"]["oldest_unreached_wait_s"] = 0.0
        self.assertEqual(validate_guard(zero_wait, now)["status"], "TRANSIENT_LAG_HEALTHY")

        # Missing unreached head rejects under TRANSIENT_LAG_HEALTHY
        no_head = json.loads(json.dumps(trans_guard))
        no_head["raw_metrics"]["oldest_unreached_head"] = None
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(no_head, now)
        self.assertIn("GUARD_TRANSIENT_LAG_INVALID_UNREACHED_HEAD", str(ctx.exception))

    def test_config_validation(self) -> None:
        """Validate supervisor configuration rules: pinned binary and input directory restrictions."""
        # Baseline path allowed
        cfg_baseline = {
            "input_dir": BASELINE_INPUT_DIR,
            "input_sha256": {k: "1" * 64 for k in REQUIRED_INPUT_FILES},
            "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "binaries": {
                "block-final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "path": PINNED_BLOCK_FINAL_BINARY_PATH,
                    "sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
                }
            },
        }
        validate_config(cfg_baseline, enforce_paths=True)

        # /home/ubuntu/hotpath/t007_census_ prefix allowed
        cfg_census = dict(cfg_baseline, input_dir="/home/ubuntu/hotpath/t007_census_groupA")
        validate_config(cfg_census, enforce_paths=True)

        # Arbitrary path rejected
        cfg_bad_dir = dict(cfg_baseline, input_dir="/tmp/arbitrary_dir")
        with self.assertRaises(ValueError) as ctx:
            validate_config(cfg_bad_dir, enforce_paths=True)
        self.assertIn("CONFIG_INPUT_DIR_NOT_ALLOWED", str(ctx.exception))

        # Binary sha mismatch rejected
        cfg_bad_bin = json.loads(json.dumps(cfg_baseline))
        cfg_bad_bin["binaries"]["block-final"]["source_sha"] = "0000000000000000000000000000000000000000"
        with self.assertRaises(ValueError) as ctx:
            validate_config(cfg_bad_bin, enforce_paths=True)
        self.assertIn("CONFIG_BLOCK_FINAL_SOURCE_SHA_MISMATCH", str(ctx.exception))

    def test_dummy_legacy_adapter_empty_not_measured(self) -> None:
        """Validate supervisor sets ADAPTER_EMPTY_NOT_MEASURED marker and actual schema footer in legacy stream."""
        out_dir = self.test_dir / "sim_results_adapter"
        mock_inputs = self.test_dir / "mock_inputs_adapter"
        mock_inputs.mkdir()

        input_shas = {}
        for name in REQUIRED_INPUT_FILES:
            f = mock_inputs / name
            content = f"dummy_{name}\n".encode()
            f.write_bytes(content)
            input_shas[name] = hashlib.sha256(content).hexdigest()

        mock_bin = self.test_dir / "mock_bin_adapter"
        mock_bin.write_text("#!/usr/bin/env python3\nimport sys; sys.exit(0)\n")
        mock_bin.chmod(0o755)
        bin_sha = hashlib.sha256(mock_bin.read_bytes()).hexdigest()

        mock_fillsim = self.test_dir / "mock_fillsim_adapter.py"
        mock_fillsim.write_text("#!/usr/bin/env python3\nimport sys; sys.exit(0)\n")
        mock_fillsim.chmod(0o755)

        guard_file = self.test_dir / "guard_adapter.json"
        guard_file.write_text(json.dumps(_make_valid_t069_guard(time.time())), encoding="utf-8")

        cfg = {
            "input_dir": str(mock_inputs),
            "input_sha256": input_shas,
            "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "p4_path": str(self.test_dir / "NO_P4"),
            "guard_path": str(guard_file),
            "binaries": {
                "block-final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "path": str(mock_bin),
                    "sha256": bin_sha,
                }
            },
        }
        cfg_path = self.test_dir / "config_adapter.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        # Run supervisor with small duration
        run_supervisor(
            config_path=cfg_path,
            out_dir=out_dir,
            fillsim_script_path=mock_fillsim,
            max_duration_s=5.0,
            engine_required_valid_s=0.0,
            startup_timeout_s=1.0,
            guard_loop_sleep_s=0.01,
            enforce_real_paths=False,
        )

        # Inspect metrics.json and legacy.log for frozen observer actual schema compatibility
        metrics_file = out_dir / "legacy" / "diag" / "metrics.json"
        self.assertTrue(metrics_file.exists())
        metrics_data = json.loads(metrics_file.read_text(encoding="utf-8"))
        self.assertEqual(metrics_data.get("stream_adapter"), "ADAPTER_EMPTY_NOT_MEASURED")
        self.assertEqual(metrics_data["shadow_candidate_observer"]["records_written"], 0)
        self.assertEqual(metrics_data["shadow_candidate_observer"]["records_dropped"], 0)

        legacy_log = out_dir / "legacy.log"
        self.assertTrue(legacy_log.exists())
        self.assertIn("[shadow-candidates] records_written=0 records_dropped=0 incomplete=false", legacy_log.read_text(encoding="utf-8"))

        final_json = json.loads((out_dir / "supervisor_final.json").read_text(encoding="utf-8"))
        self.assertEqual(final_json["stream_adapters"]["legacy"], "ADAPTER_EMPTY_NOT_MEASURED")
        self.assertEqual(final_json["stream_adapters"]["block-final"], "MEASURED_PHYSICAL")

    def test_rc0_and_complete_simulated_metadata_bounded_model(self) -> None:
        """Bounded model integration test with fake children exiting 0 and complete metadata."""
        out_dir = self.test_dir / "sim_results"
        mock_inputs = self.test_dir / "mock_inputs"
        mock_inputs.mkdir()

        input_shas = {}
        for name in REQUIRED_INPUT_FILES:
            f = mock_inputs / name
            content = f"dummy_{name}\n".encode()
            f.write_bytes(content)
            input_shas[name] = hashlib.sha256(content).hexdigest()

        # Create mock binary
        mock_bin = self.test_dir / "mock_rh_engine"
        mock_bin_script = (
            "#!/usr/bin/env python3\n"
            "import time, sys\n"
            "print('[block-final] startup_ready canonical catchup marker', flush=True)\n"
            "time.sleep(0.05)\n"
            "sys.exit(0)\n"
        )
        mock_bin.write_text(mock_bin_script)
        mock_bin.chmod(0o755)
        bin_sha = hashlib.sha256(mock_bin.read_bytes()).hexdigest()

        # Create mock fillsim
        mock_fillsim = self.test_dir / "mock_fillsim.py"
        mock_fillsim.write_text(
            "#!/usr/bin/env python3\n"
            "import time, sys\n"
            "time.sleep(0.08)\n"
            "sys.exit(0)\n"
        )
        mock_fillsim.chmod(0o755)

        # Mock guard file with valid full T069 schema
        guard_file = self.test_dir / "guard.json"
        guard_file.write_text(json.dumps(_make_valid_t069_guard(time.time())), encoding="utf-8")

        p4_file = self.test_dir / "P4_WINDOW"  # Not created

        cfg = {
            "input_dir": str(mock_inputs),
            "input_sha256": input_shas,
            "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "p4_path": str(p4_file),
            "guard_path": str(guard_file),
            "binaries": {
                "block-final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "path": str(mock_bin),
                    "sha256": bin_sha,
                }
            },
        }
        cfg_path = self.test_dir / "config.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        # Run supervisor with small valid window (0.01s)
        rc = run_supervisor(
            config_path=cfg_path,
            out_dir=out_dir,
            fillsim_script_path=mock_fillsim,
            max_duration_s=10.0,
            engine_required_valid_s=0.01,
            startup_timeout_s=5.0,
            guard_loop_sleep_s=0.02,
            enforce_real_paths=False,
        )

        self.assertEqual(rc, 0)
        final_meta = json.loads((out_dir / "supervisor_final.json").read_text(encoding="utf-8"))
        self.assertEqual(final_meta["status"], "COMPLETE")
        self.assertGreaterEqual(final_meta["engine_valid_lower_bound_s"], 0.01)
        self.assertEqual(final_meta["children"]["block-final"]["returncode"], 0)
        self.assertEqual(final_meta["children"]["fillsim"]["returncode"], 0)
        self.assertEqual(final_meta["stream_adapters"]["legacy"], "ADAPTER_EMPTY_NOT_MEASURED")


if __name__ == "__main__":
    unittest.main()


def test_primary_rounded_zero_transit_and_freshness_boundary():
    now=time.time()
    g=_make_valid_t069_guard(now, "TRANSIENT_LAG_HEALTHY")
    g['raw_metrics']['oldest_unreached_wait_s']=0.0
    g['raw_metrics']['oldest_unreached_head']=g['raw_metrics']['node_head_number']+1
    # Actual observer rounds this duration to three decimals; 0.0004 becomes 0.0.
    assert validate_guard(g,now)['status']=='TRANSIENT_LAG_HEALTHY'
    for bad in (True,float('nan'),float('inf'),2,0):
        try:validate_guard(g,now,max_freshness_s=bad)
        except RuntimeError:pass
        else:raise AssertionError('invalid bound accepted')
    g['raw_metrics']['oldest_unreached_head']=True
    try:validate_guard(g,now)
    except RuntimeError:pass
    else:raise AssertionError('bool unreached head accepted')
