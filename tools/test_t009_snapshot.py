"""Focused offline invariants for the captured T009 snapshot."""
import json
import unittest
from pathlib import Path

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')


class SnapshotInvariantTests(unittest.TestCase):
    def test_pagination_count_and_unique_ids(self):
        pages = []
        ids = []
        for name in ('positions_unhealthy_page_000.json', 'positions_unhealthy_page_100.json'):
            body = json.loads((DATA / 'raw' / name).read_text())
            node = body['data']['marketPositions']
            rows = node['items']
            info = node['pageInfo']
            self.assertEqual(int(info['count']), len(rows))
            self.assertEqual(int(info['countTotal']), 183)
            pages.append((int(info['skip']), len(rows)))
            ids.extend(row['id'] for row in rows)
        self.assertEqual(pages, [(0, 100), (100, 83)])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 183)
        self.assertTrue(all(float(row['healthFactor']) < 1 for name in (
            'positions_unhealthy_page_000.json', 'positions_unhealthy_page_100.json')
            for row in json.loads((DATA / 'raw' / name).read_text())['data']['marketPositions']['items']))

    def test_chain_header_and_future_last_update_guards(self):
        chain = json.loads((DATA / 'meta' / 'chain_checks.json').read_text())
        header = json.loads((DATA / 'raw' / 'current_head_header.json').read_text())['result']
        head = int(json.loads((DATA / 'raw' / 'current_head_check.json').read_text())['result'], 16)
        timestamp = int(header['timestamp'], 16)
        self.assertEqual(int(header['number'], 16), head)
        self.assertEqual(chain['head'], head)
        self.assertEqual(chain['header_timestamp'], timestamp)
        self.assertTrue(all(int(x['market_last_update']) <= timestamp for x in chain['checks']
                            if x.get('market_last_update') is not None))
        self.assertEqual(chain['failed_candidates'], 1)
        self.assertEqual(sum(x.get('status') == 'incomplete_chain_check' for x in chain['checks']), 1)


if __name__ == '__main__':
    unittest.main()
