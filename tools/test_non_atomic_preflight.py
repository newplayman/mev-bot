#!/usr/bin/env python3
"""
Zero-network unit test for RH Non-Atomic Research Line.
Verifies configuration validity, safety invariants, and offline parsing.
"""

import os
import unittest
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parent.parent


class TestNonAtomicPreflight(unittest.TestCase):
    def test_config_parsing_and_safety_invariants(self):
        cfg_path = ROOT / "config" / "non_atomic.toml"
        self.assertTrue(cfg_path.exists(), "Missing config/non_atomic.toml")
        with open(cfg_path, "rb") as f:
            cfg = tomllib.load(f)

        self.assertEqual(cfg["project"], "RH_NONATOMIC_RADAR")
        self.assertEqual(cfg["mode"], "READONLY_RESEARCH")

        # Safety Invariants
        safety = cfg["safety"]
        self.assertFalse(safety["trading_enabled"], "Trading must be disabled")
        self.assertFalse(safety["signing_enabled"], "Signing must be disabled")
        self.assertFalse(safety["broadcast_enabled"], "Broadcast must be disabled")
        self.assertLessEqual(safety["max_requests_per_second"], 1.0)


if __name__ == "__main__":
    unittest.main()
