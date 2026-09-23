#!/usr/bin/env python3
"""
Unit tests for Latency and Interval Probe (tools/probe_latency.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.probe_latency import percentile


class TestProbeLatency(unittest.TestCase):
    def test_percentile_empty(self):
        self.assertEqual(percentile([], 50), 0.0)

    def test_percentile_known_sequence(self):
        data = [float(x) for x in range(1, 101)]  # 1 to 100
        p50 = percentile(data, 50)
        p95 = percentile(data, 95)
        p99 = percentile(data, 99)
        self.assertIn(p50, [50.0, 51.0])
        self.assertAlmostEqual(p95, 95.0, delta=1.0)
        self.assertAlmostEqual(p99, 99.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
