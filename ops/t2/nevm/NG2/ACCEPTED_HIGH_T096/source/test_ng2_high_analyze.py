"""Integrity checks against the actual one-shot high-pass raw cache."""
import hashlib,json,pathlib,unittest,sys
sys.path.insert(0,'tools/onchain_research')
from ng2_high_analyze import HIGH,read_manifest,views
from ng2_navi_analyze import parse_events

class HighPassRawTests(unittest.TestCase):
    def test_manifest_requests_and_responses_are_checksummed_and_bounded(self):
        rows=read_manifest()
        self.assertGreaterEqual(len(rows),3)
        self.assertTrue(all(r['request_sha256'] and r['response_sha256'] for r in rows))
        self.assertTrue(all(r['response_bytes'] <= (8<<20) for r in rows))
        self.assertTrue(all(len(r['_body']) == r['response_bytes'] for r in rows))
        self.assertTrue(all(hashlib.sha256(r['_body']).hexdigest()==r['response_sha256'] for r in rows))

    def test_full_frozen_events_match_transaction_effects(self):
        rows=read_manifest(); meta,prices,tx,types=views(rows); events=parse_events()
        digests={e['transaction']['digest'] for e in events}
        self.assertEqual(len(events),2242)
        self.assertEqual(len(digests),2236)
        self.assertTrue(digests.issubset(tx))
        self.assertTrue(all(tx[d]['effects']['gasEffects']['gasSummary']['computationCost'] is not None for d in digests))
        self.assertTrue(all(x in meta for x in range(32)))
        self.assertGreater(len(prices),0)

    def test_raw_source_samples_have_distinct_real_fields(self):
        rows=read_manifest(); meta,prices,tx,types=views(rows)
        sui=[r for r in rows if r['source']=='sui' and r['http_status']==200 and not r['error']]
        p=[r for r in rows if r['source']=='price' and r['http_status']==200 and not r['error']]
        self.assertGreaterEqual(len(sui),2)
        self.assertGreaterEqual(len(p),1)
        first=json.loads(sui[0]['_body']).get('data',{})
        self.assertIn('m0',first)
        self.assertTrue(any(v.get('effects',{}).get('gasEffects',{}).get('gasSummary') for v in tx.values()))
        self.assertTrue(any(v.get('price') is not None for _,v in prices.items()))

if __name__=='__main__': unittest.main(verbosity=2)
