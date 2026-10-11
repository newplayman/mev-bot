import unittest
from decimal import Decimal

from tools.onchain_research.ne_hip4_volume import candle_close_notional, classify_window, unique_fill_notional


class VolumeLogicTests(unittest.TestCase):
    def test_threshold_boundary_flips(self):
        threshold = Decimal("3000000")
        self.assertEqual(classify_window(True, threshold - Decimal("0.01")), "ABANDON")
        self.assertEqual(classify_window(True, threshold), "CANDIDATE")

    def test_partial_lower_bound_can_only_trigger_at_or_above_threshold(self):
        threshold = Decimal("3000000")
        self.assertEqual(classify_window(False, threshold - 1), "PARTIAL_INSUFFICIENT")
        self.assertEqual(classify_window(False, threshold), "CANDIDATE_PARTIAL")

    def test_missing_coverage_is_unknown_not_zero(self):
        self.assertEqual(classify_window(False, None), "UNKNOWN")

    def test_close_times_base_volume_is_approximate_quote_notional(self):
        candles = [{"v": "10", "c": "0.5"}, {"v": "4", "c": "0.6"}]
        self.assertEqual(candle_close_notional(candles), Decimal("7.4"))

    def test_maker_taker_duplicate_tid_counts_once(self):
        rows = [
            {"tid": 7, "px": "0.5", "sz": "10", "role": "maker"},
            {"tid": 7, "px": "0.5", "sz": "10", "role": "taker"},
            {"tid": 8, "px": "0.4", "sz": "5", "role": "taker"},
        ]
        self.assertEqual(unique_fill_notional(rows), Decimal("7.0"))

    def test_cannot_silently_count_fill_without_identity(self):
        with self.assertRaises(ValueError):
            unique_fill_notional([{"px": "0.5", "sz": "2"}])


if __name__ == "__main__":
    unittest.main()
