from __future__ import annotations

import sys
import unittest
from pathlib import Path

SENDER_DIR = Path(__file__).resolve().parent
if str(SENDER_DIR) not in sys.path:
    sys.path.insert(0, str(SENDER_DIR))

from deploy_s1 import MORPHO_SELECTOR
from eth_utils import keccak


class DeploySelectorTests(unittest.TestCase):
    def test_morpho_getter_selector_matches_keccak_signature(self) -> None:
        self.assertEqual(MORPHO_SELECTOR, "0x" + keccak(text="morpho()")[:4].hex())
        self.assertEqual(MORPHO_SELECTOR, "0xd8fbc833")


if __name__ == "__main__":
    unittest.main()
