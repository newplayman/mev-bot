"""Focused offline tests for Morpho rounding and pinned-header guards."""
import json
import unittest
from pathlib import Path

from tools.t009_analyze_snapshot import morpho_repay_seize_branches

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')


class SnapshotInvariantTests(unittest.TestCase):
    def test_dust_samm_uses_exact_branch_rounding(self):
        chain = json.loads((DATA / 'meta' / 'chain_checks.json').read_text())
        check = next(x for x in chain['checks'] if x['label'] == 'sAMM_USDC_cUSDO_T008_overlap')
        result = morpho_repay_seize_branches(DATA, check)
        self.assertEqual(result['collateral_input_branch']['repaid_assets_loan_raw'], '4')
        self.assertEqual(result['collateral_input_branch']['oracle_reward_estimate_loan_raw'], '0')
        self.assertEqual(result['repaid_shares_input_branch']['repaid_assets_loan_raw'], '3')
        self.assertEqual(result['repaid_shares_input_branch']['oracle_reward_estimate_loan_raw'], '1')
        self.assertTrue(result['collateral_input_branch']['valid'])
        self.assertTrue(result['repaid_shares_input_branch']['valid'])

    def test_chain_header_and_future_last_update_guard(self):
        chain = json.loads((DATA / 'meta' / 'chain_checks.json').read_text())
        header = json.loads((DATA / 'raw' / 'current_head_header.json').read_text())['result']
        head = int(json.loads((DATA / 'raw' / 'current_head_check.json').read_text())['result'], 16)
        timestamp = int(header['timestamp'], 16)
        self.assertEqual(int(header['number'], 16), head)
        self.assertEqual(chain['head'], head)
        self.assertEqual(chain['header_timestamp'], timestamp)
        self.assertTrue(all(int(x['market_last_update']) <= timestamp for x in chain['checks']
                            if x.get('market_last_update') is not None))
        check = next(x for x in chain['checks'] if x.get('chain_timestamp') is not None)
        future = dict(check, chain_timestamp=int(check['market_last_update']) - 1)
        with self.assertRaisesRegex(ValueError, 'later than pinned block timestamp'):
            morpho_repay_seize_branches(DATA, future)
        self.assertEqual(chain['failed_candidates'], 1)


if __name__ == '__main__':
    unittest.main()
