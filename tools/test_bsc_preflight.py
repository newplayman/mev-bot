#!/usr/bin/env python3
"""
Zero-network unit test for BSC MEV Radar Phase 0.
Conforms to Audit 12 Section 1.1:
- Zero external network requests.
- Uses ATS_TEST_FAKE_KEY_BSC placeholder.
- Verifies fail-closed behavior when environment variable is missing.
"""

import os
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_preflight import get_bsc_alchemy_key


class TestBscPreflight(unittest.TestCase):
    def test_key_retrieval_offline(self):
        os.environ["ATS_TEST_MODE"] = "1"
        # Temporarily clear key
        old_k2 = os.environ.pop("ATS_ALCHEMY_KEY2", None)
        old_bsc = os.environ.pop("ATS_ALCHEMY_BSC_KEY", None)

        try:
            key = get_bsc_alchemy_key(allow_fake_in_test=True)
            self.assertEqual(key, "ATS_TEST_FAKE_KEY_BSC")
        finally:
            if old_k2:
                os.environ["ATS_ALCHEMY_KEY2"] = old_k2
            if old_bsc:
                os.environ["ATS_ALCHEMY_BSC_KEY"] = old_bsc

    def test_fail_closed_without_test_flag(self):
        old_test_mode = os.environ.pop("ATS_TEST_MODE", None)
        old_k2 = os.environ.pop("ATS_ALCHEMY_KEY2", None)
        old_bsc = os.environ.pop("ATS_ALCHEMY_BSC_KEY", None)

        try:
            with self.assertRaises(RuntimeError):
                get_bsc_alchemy_key(allow_fake_in_test=False)
        finally:
            if old_test_mode:
                os.environ["ATS_TEST_MODE"] = old_test_mode
            if old_k2:
                os.environ["ATS_ALCHEMY_KEY2"] = old_k2
            if old_bsc:
                os.environ["ATS_ALCHEMY_BSC_KEY"] = old_bsc


if __name__ == "__main__":
    unittest.main()
