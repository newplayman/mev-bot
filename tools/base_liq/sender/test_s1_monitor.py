from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from s1_monitor import S1Monitor


class TestS1Monitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self.config_path = self.work_dir / "config.json"
        self.notifications: list[str] = []

        self.sample_config = {
            "s1_mode": True,
            "live": True,
            "chain_id": 8453,
            "hot_wallet": "0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3",
            "eth_usd": 2500.0,
            "work_dir": str(self.work_dir),
            "rpc_endpoints": ["https://mainnet.base.org"],
        }
        self.config_path.write_text(json.dumps(self.sample_config))

    def tearDown(self):
        self.tmp.cleanup()

    def mock_notifier(self, msg: str) -> None:
        self.notifications.append(msg)

    def test_process_liveness_check(self):
        monitor = S1Monitor(self.config_path, self.work_dir, notifier=self.mock_notifier)

        # No pid file -> not running
        res = monitor.check_process_liveness()
        self.assertFalse(res["running"])

        # Create pid file with current process pid
        pid_file = self.work_dir / "sender.pid"
        import os
        pid_file.write_text(str(os.getpid()))
        res = monitor.check_process_liveness()
        self.assertTrue(res["running"])
        self.assertEqual(res["pid"], os.getpid())

    def test_heartbeat_check(self):
        fixed_now = 100000.0
        monitor = S1Monitor(
            self.config_path,
            self.work_dir,
            notifier=self.mock_notifier,
            clock=lambda: fixed_now,
        )

        # No events file
        hb = monitor.check_heartbeat(max_lag_s=120)
        self.assertFalse(hb["alive"])

        # Fresh events file
        events_file = self.work_dir / "events.jsonl"
        events_file.write_text(json.dumps({"event": "tx", "utc_ns": int((fixed_now - 30) * 1e9)}) + "\n")
        hb = monitor.check_heartbeat(max_lag_s=120)
        self.assertTrue(hb["alive"])
        self.assertAlmostEqual(hb["lag_s"], 30.0)

        # Stale events file
        events_file.write_text(json.dumps({"event": "tx", "utc_ns": int((fixed_now - 300) * 1e9)}) + "\n")
        hb = monitor.check_heartbeat(max_lag_s=120)
        self.assertFalse(hb["alive"])
        self.assertAlmostEqual(hb["lag_s"], 300.0)

    def test_circuit_breaker_and_crash_gate(self):
        monitor = S1Monitor(self.config_path, self.work_dir, notifier=self.mock_notifier)

        # Initially clean
        self.assertFalse(monitor.check_circuit_breaker()["latched"])
        self.assertFalse(monitor.check_crash_gate()["paused"])

        # Latch circuit breaker
        cb_file = self.work_dir / "circuit_breaker.json"
        cb_file.write_text(json.dumps({"reason": "3 consecutive reverts"}))
        self.assertTrue(monitor.check_circuit_breaker()["latched"])

        # Pause crash gate
        cg_file = self.work_dir / "morpho_crash_state.json"
        cg_file.write_text(json.dumps({"paused": True, "reason": "burst liquidations"}))
        self.assertTrue(monitor.check_crash_gate()["paused"])

    def test_hot_wallet_balance_thresholds(self):
        # 1 ETH = $2500 -> OK
        # 0.017 ETH = $42.50 -> WARNING
        # 0.015 ETH = $37.50 -> HALTED
        responses = {
            "0xde0b6b3a7640000": "OK",       # 1.0 ETH (~$2500)
            "0x3c713b5ee0c000": "WARNING",   # 0.017 ETH (~$42.50)
            "0x354a6ba7a18000": "HALTED",    # 0.015 ETH (~$37.50)
        }

        for hex_bal, expected_status in responses.items():
            mock_rpc = MagicMock(return_value=hex_bal)
            monitor = S1Monitor(
                self.config_path,
                self.work_dir,
                notifier=self.mock_notifier,
                rpc_client=mock_rpc,
            )
            res = monitor.check_hot_wallet_balance()
            self.assertEqual(res["status"], expected_status)

    def test_daily_gas_and_attempts(self):
        monitor = S1Monitor(self.config_path, self.work_dir, notifier=self.mock_notifier)
        today = "2026-10-13"

        # Write fees.jsonl: total $50.01
        fees_file = self.work_dir / "fees.jsonl"
        fees_file.write_text(
            json.dumps({"utc_day": today, "cost_usd": 25.00}) + "\n"
            + json.dumps({"utc_day": today, "cost_usd": 25.01}) + "\n"
            + json.dumps({"utc_day": "2026-10-12", "cost_usd": 10.00}) + "\n"
        )

        # Write attempts.jsonl: 21 attempts, 1 early revert
        attempts_file = self.work_dir / "attempts.jsonl"
        lines = []
        for i in range(21):
            lines.append(json.dumps({"kind": "attempt", "utc_day": today, "tx_hash": f"0x{i:04x}"}))
        # 1 early revert
        lines.append(json.dumps({"kind": "outcome", "utc_day": today, "tx_hash": "0x0000", "early_health_check_revert": True}))
        attempts_file.write_text("\n".join(lines) + "\n")

        res = monitor.check_daily_gas_and_attempts(today_str=today)
        self.assertAlmostEqual(res["daily_gas_usd"], 50.01)
        self.assertTrue(res["gas_exceeded"])
        # 21 - 1 = 20 attempts
        self.assertEqual(res["daily_attempts"], 20)
        self.assertTrue(res["attempts_exceeded"])

    def test_run_check_cycle_alerts(self):
        # Trigger an alert cycle
        mock_rpc = MagicMock(return_value="0x354a6ba7a18000")  # <$40
        monitor = S1Monitor(
            self.config_path,
            self.work_dir,
            notifier=self.mock_notifier,
            rpc_client=mock_rpc,
        )
        res = monitor.run_check_cycle()
        self.assertEqual(res["status"], "ALERT")
        self.assertTrue(len(self.notifications) >= 1)
        self.assertIn("Wallet balance", self.notifications[0])

    def test_daily_reconcile_and_notify(self):
        monitor = S1Monitor(self.config_path, self.work_dir, notifier=self.mock_notifier)
        mock_script = self.work_dir / "mock_reconcile.sh"
        mock_script.write_text("#!/bin/sh\necho '{\"reconciled\": true, \"net_pnl_usd\": 12.34}'\nexit 0\n")
        mock_script.chmod(0o755)

        res = monitor.run_daily_reconcile_and_notify(script_path=mock_script)
        self.assertEqual(res["status"], "SUCCESS")
        self.assertEqual(res["rc"], 0)
        self.assertTrue(len(self.notifications) >= 1)
        self.assertIn("[DONE] S1 Daily Reconcile", self.notifications[-1])


if __name__ == "__main__":
    unittest.main()
