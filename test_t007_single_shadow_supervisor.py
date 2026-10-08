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
        base_guard = {
            "timestamp_wall": now - 0.1,
            "healthy": True,
            "fail_closed": False,
            "status": "ALIGNED_HEALTHY",
            "raw_metrics": {
                "feed_seq_number": 100,
                "node_head_number": 100,
                "head_gap_blocks": 0,
                "oldest_unreached_wait_s": 0.0,
                "feed_age_s": 0.1,
                "node_age_s": 0.1,
            },
        }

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
        # Measured freshness: 2000.0 - 1998.9 = 1.1s > 1.0s
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(base_guard, timestamp_wall=now - 1.1), now, max_freshness_s=1.0)
        self.assertIn("GUARD_STALE_TIMESTAMP", str(ctx.exception))

    def test_guard_status_and_p4_fail_closed(self) -> None:
        """Validate fail-closed when guard status is unaligned or P4 detected."""
        now = 2000.0
        valid_guard = {
            "timestamp_wall": now - 0.2,
            "healthy": True,
            "fail_closed": False,
            "status": "ALIGNED_HEALTHY",
            "p4_pause_detected": False,
            "raw_metrics": {
                "feed_seq_number": 100,
                "node_head_number": 100,
                "head_gap_blocks": 0,
                "oldest_unreached_wait_s": 0.0,
                "feed_age_s": 0.2,
                "node_age_s": 0.2,
            },
        }

        # Non-ALIGNED_HEALTHY status
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, status="DEGENERATE"), now)
        self.assertIn("GUARD_STATUS_NOT_ALIGNED_HEALTHY_DEGENERATE", str(ctx.exception))

        # P4 pause detected
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, p4_pause_detected=True), now)
        self.assertIn("GUARD_P4_PAUSE_DETECTED_TRUE", str(ctx.exception))

        # Explicit P4 window present
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, p4_window_present=True), now)
        self.assertIn("GUARD_P4_WINDOW_PRESENT_EXPLICIT_TRUE", str(ctx.exception))

    def test_guard_raw_metrics_fail_closed(self) -> None:
        """Validate fail-closed when raw T069 metrics show head gap or unreached wait."""
        now = 2000.0
        valid_guard = {
            "timestamp_wall": now - 0.1,
            "healthy": True,
            "fail_closed": False,
            "status": "ALIGNED_HEALTHY",
            "raw_metrics": {
                "feed_seq_number": 100,
                "node_head_number": 100,
                "head_gap_blocks": 0,
                "oldest_unreached_wait_s": 0.0,
                "feed_age_s": 0.1,
                "node_age_s": 0.1,
            },
        }

        # Missing raw metrics
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(dict(valid_guard, raw_metrics=None), now)
        self.assertIn("GUARD_MISSING_RAW_METRICS_FAIL_CLOSED", str(ctx.exception))

        # Head gap > 0 (node behind)
        bad_gap = json.loads(json.dumps(valid_guard))
        bad_gap["raw_metrics"]["head_gap_blocks"] = 1
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_gap, now)
        self.assertIn("GUARD_HEAD_GAP_EXCEEDS_ALIGNED_BOUND_1", str(ctx.exception))

        # Oldest unreached wait > 0.0
        bad_wait = json.loads(json.dumps(valid_guard))
        bad_wait["raw_metrics"]["oldest_unreached_wait_s"] = 0.5
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_wait, now)
        self.assertIn("GUARD_UNREACHED_WAIT_NONZERO_0.5", str(ctx.exception))

        # Node log reports behind / backlog
        bad_log = json.loads(json.dumps(valid_guard))
        bad_log["optional_node_log"] = {
            "configured": True,
            "file_present": True,
            "parsed": True,
            "healthy": True,
            "latest_line": "WARN: node behind official feed by 5 blocks",
        }
        with self.assertRaises(RuntimeError) as ctx:
            validate_guard(bad_log, now)
        self.assertIn("GUARD_NODE_LOG_REPORTS_BEHIND_OR_BACKLOG", str(ctx.exception))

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
        # Script writes startup_ready marker to stdout and exits 0 after short delay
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

        # Mock guard file
        guard_file = self.test_dir / "guard.json"

        def write_fresh_guard() -> None:
            guard_file.write_text(
                json.dumps({
                    "timestamp_wall": time.time(),
                    "healthy": True,
                    "fail_closed": False,
                    "status": "ALIGNED_HEALTHY",
                    "raw_metrics": {
                        "feed_seq_number": 1,
                        "node_head_number": 1,
                        "head_gap_blocks": 0,
                        "oldest_unreached_wait_s": 0.0,
                        "feed_age_s": 0.01,
                        "node_age_s": 0.01,
                    },
                }),
                encoding="utf-8",
            )

        write_fresh_guard()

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


if __name__ == "__main__":
    unittest.main()
