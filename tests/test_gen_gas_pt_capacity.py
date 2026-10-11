import pathlib
import unittest

from tools.onchain_research import gen_gas_pt_capacity as task


class CapacityRawRegression(unittest.TestCase):
    def test_historical_large_size_raw_reverts_are_bound(self):
        chosen, _ = task.selected_inputs()
        self.assertEqual([x['state']['block_number'] for x in chosen], [25829908, 25829917])
        for item in chosen:
            self.assertGreater(item['upper_fail'], item['lower'])
            # selected_inputs decodes actual saved request/response bodies and
            # checks request id, exact block, market, selector and raw amount.
            self.assertTrue(item['quote']['pt_to_sy_quotes'])

    def test_new_capacity_rebuilds_from_raw(self):
        result = task.audit()
        self.assertEqual(result['status'], 'RAW_REBUILT')
        self.assertEqual(result['blocks'], 2)
        self.assertEqual(result['new_size_probes'], 24)
        self.assertEqual(result['total_rpc_requests'], 26)
        self.assertEqual(result['reserved_cu'], 676)

    def test_morpho_share_rounding_at_capacity(self):
        chosen, _ = task.selected_inputs()
        capacity = __import__('json').loads((task.DATA / 'capacity.json').read_text())
        for item, block in zip(chosen, capacity['blocks']):
            witness = task.max_shares_for_pt(item['state'], int(block['lower_success_pt_raw']))
            self.assertTrue(witness['share_rounding_checked'])
            self.assertLessEqual(int(witness['seized_pt_raw']), int(block['lower_success_pt_raw']))
            self.assertLessEqual(int(witness['seized_pt_raw']), int(witness['collateral_raw']))
            self.assertEqual(witness, block['morpho_capacity_shares'])


if __name__ == '__main__':
    unittest.main()
