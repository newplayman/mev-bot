import json
import pathlib
import shutil
import tempfile
import unittest

from tools.onchain_research.gen_gaq_historical_cash_quote import (
    OUT, audit, decode_words, validate_binding, validate_rpc_evidence,
)


class HistoricalCashQuoteAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = OUT / 'final-repair-out'
        if not (cls.evidence / 'quotes.json').exists():
            raise RuntimeError('external final-repair-out evidence fixture missing')

    def _copy_fixture(self):
        temp = tempfile.TemporaryDirectory(dir=OUT.parent)
        dst = pathlib.Path(temp.name) / 'evidence'
        shutil.copytree(self.evidence, dst)
        self.addCleanup(temp.cleanup)
        return dst

    def _resign_quotes(self, root):
        quotes = (root / 'quotes.json').read_bytes()
        manifest_path = root / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        import hashlib
        manifest['output_sha256']['quotes.json'] = hashlib.sha256(quotes).hexdigest()
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')

    def test_frozen_raw_evidence_audits(self):
        result = audit(self.evidence)
        self.assertEqual(result['status'], 'OFFLINE_AUDIT_OK')
        self.assertEqual(result['rpc_requests'], 23)
        self.assertEqual(result['actual_calls'], 23)
        self.assertEqual(result['size_placeholders'], 6)
        self.assertEqual(result['successful_size_quotes'], 0)

    def test_wrong_id_rejected(self):
        row={'request_id':'r1','reservation_id':'r1','method':'eth_call','params':[{},'0x1'],'request_body_sha256':'a'}
        journal={'request_id':'r1','request_body_sha256':'a'}
        with self.assertRaisesRegex(ValueError,'id mismatch'):
            validate_rpc_evidence({'id':'wrong','method':'eth_call','params':[{},'0x1']},{'id':'wrong'},journal,row)

    def test_wrong_block_and_token_rejected(self):
        with self.assertRaisesRegex(ValueError,'block mismatch'):
            validate_binding(expected_block=10,actual_block=11,expected_token='0x01',actual_token='0x01',raw='0x'+'00'*32,expected_words=1)
        with self.assertRaisesRegex(ValueError,'token mismatch'):
            validate_binding(expected_block=10,actual_block=10,expected_token='0x01',actual_token='0x02',raw='0x'+'00'*32,expected_words=1)

    def test_wrong_abi_and_truncation_rejected(self):
        with self.assertRaisesRegex(ValueError,'ABI return length'):
            decode_words('0x'+'00'*31,1)
        with self.assertRaisesRegex(ValueError,'ABI return length'):
            decode_words('0x'+'00'*64,4)

    def test_orphan_budget_rejected(self):
        row={'request_id':'r1','reservation_id':'r1','method':'eth_call','params':[],'request_body_sha256':'a'}
        with self.assertRaisesRegex(ValueError,'orphan'):
            validate_rpc_evidence({'id':'r1','method':'eth_call','params':[]},{'id':'r1'},{'request_id':'else','request_body_sha256':'a'},row)

    def test_signed_false_proven_revert_is_rejected(self):
        root=self._copy_fixture(); data=json.loads((root/'quotes.json').read_text())
        q=data['blocks'][0]['pt_to_sy_quotes'][0]
        q.update({'status':'PROVEN_VIEW_QUOTE','amount_out_raw':'123456789','output_token':'0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48'})
        (root/'quotes.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); self._resign_quotes(root)
        with self.assertRaises(ValueError): audit(root)

    def test_signed_output_field_tampering_is_rejected(self):
        mutations=(
            lambda q:q.update({'amount_in_raw':'1'}),
            lambda q:q.update({'input_token':'0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48'}),
            lambda q:q.update({'fee_raw':'1'}),
            lambda q:q.update({'input_decimals':18}),
            lambda q:q.update({'output_decimals':6}),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                root=self._copy_fixture(); data=json.loads((root/'quotes.json').read_text()); mutate(data['blocks'][0]['pt_to_sy_quotes'][0])
                (root/'quotes.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); self._resign_quotes(root)
                with self.assertRaises(ValueError): audit(root)

    def test_signed_missing_scenario_is_rejected(self):
        root=self._copy_fixture(); data=json.loads((root/'quotes.json').read_text()); data['blocks'][0]['pt_to_sy_quotes'].pop()
        (root/'quotes.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); self._resign_quotes(root)
        with self.assertRaisesRegex(ValueError,'scenario coverage'):
            audit(root)

    def test_signed_smoke_and_historical_code_tampering_is_rejected(self):
        for field,value in (('amount_out_raw','123'),('fee_raw','999')):
            with self.subTest(field=field):
                root=self._copy_fixture(); data=json.loads((root/'quotes.json').read_text()); data['blocks'][0]['smoke_quote'][field]=value
                (root/'quotes.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); self._resign_quotes(root)
                with self.assertRaisesRegex(ValueError,'smoke four-word'):
                    audit(root)
        root=self._copy_fixture(); data=json.loads((root/'quotes.json').read_text()); data['blocks'][0]['router_code_sha256']='0'*64
        (root/'quotes.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); self._resign_quotes(root)
        with self.assertRaisesRegex(ValueError,'router code SHA'):
            audit(root)


if __name__ == '__main__':
    unittest.main()
