import copy
import json
import unittest
from pathlib import Path

from tools.onchain_research.ghn_sample_net_audit import (
    DATA, RAW, audit_rpc_bundle, read_json, rebuild_source, verify_exact_block_headers,
    verify_final_document, verify_evidence_file,
)


FIXTURES = DATA / 'fixed_raw_counterexamples'


def immutable_fixture(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != body:
            raise AssertionError('fixed fixture path already contains different bytes')
    else:
        path.write_bytes(body)
    return str(path)


class RealRawAuditTests(unittest.TestCase):
    def test_real_rpc_and_source_raw_reconstruct_fixed_sample(self):
        evidence = read_json(DATA / 'rpc-evidence.json')
        _, rows = verify_evidence_file(DATA / 'rpc-evidence.json')
        self.assertEqual(len(rows), 26)
        self.assertEqual(evidence['chain_id_gate'], '0x1237')
        result = audit_rpc_bundle(DATA / 'rpc-evidence.json', DATA / 'rpc-header-evidence.json')
        self.assertEqual(len(result['cases']), 3)
        self.assertEqual(result['source_binding']['source_raw_references'], 9)
        self.assertEqual(result['source_binding']['unique_source_response_bodies'], 7)
        self.assertEqual(result['cash_conclusion'].startswith('Strict realized net USD UNKNOWN'), True)
        self.assertEqual(result['candidate_token_checks']['symbol_responses']['0x4ea005168d7f09a7a0ba9d1def21a479950e44c2']['decoded_hint'], 'COST')
        self.assertEqual(result['candidate_token_checks']['symbol_is_identity_evidence'], False)

    def test_raw_id_and_exact_block_hash_counterexamples_are_rejected(self):
        evidence = read_json(DATA / 'rpc-evidence.json')
        item = next(x for x in evidence['evidence'] if x['method'] == 'eth_chainId')
        rpc = json.loads(Path(item['raw_pointer']).read_bytes())
        rpc['id'] = 'wrong-id'
        bad = (json.dumps(rpc, separators=(',', ':')).encode())
        item['raw_pointer'] = immutable_fixture(FIXTURES / 'wrong-id.body', bad)
        item['body_sha256'] = __import__('hashlib').sha256(bad).hexdigest()
        item['response_bytes'] = len(bad)
        item['response_id'] = 'wrong-id'
        path = FIXTURES / 'wrong-id-evidence.json'
        immutable_fixture(path, (json.dumps(evidence, indent=2, sort_keys=True) + '\n').encode())
        with self.assertRaisesRegex(ValueError, 'JSON-RPC ID'):
            verify_evidence_file(path)

        headers = read_json(DATA / 'rpc-header-evidence.json')
        item = headers['evidence'][0]
        rpc = json.loads(Path(item['raw_pointer']).read_bytes())
        rpc['result']['hash'] = '0x' + '11' * 32
        bad = json.dumps(rpc, separators=(',', ':')).encode()
        item['raw_pointer'] = immutable_fixture(FIXTURES / 'wrong-block-hash.body', bad)
        item['body_sha256'] = __import__('hashlib').sha256(bad).hexdigest()
        item['response_bytes'] = len(bad)
        item['result'] = rpc['result']
        with self.assertRaisesRegex(ValueError, 'header hash disagrees'):
            verify_exact_block_headers(headers, rebuild_source(RAW))

        headers = read_json(DATA / 'rpc-header-evidence.json')
        item = headers['evidence'][0]
        rpc = json.loads(Path(item['raw_pointer']).read_bytes())
        rpc['result']['number'] = hex(int(rpc['result']['number'], 16) + 1)
        bad = json.dumps(rpc, separators=(',', ':')).encode()
        item['raw_pointer'] = immutable_fixture(FIXTURES / 'wrong-block-number.body', bad)
        item['body_sha256'] = __import__('hashlib').sha256(bad).hexdigest()
        item['response_bytes'] = len(bad)
        item['result'] = rpc['result']
        with self.assertRaisesRegex(ValueError, 'header block number'):
            verify_exact_block_headers(headers, rebuild_source(RAW))

    def test_resigned_summary_decimals_or_price_cannot_override_raw(self):
        evidence = read_json(DATA / 'rpc-evidence.json')
        item = next(x for x in evidence['evidence'] if x['method'] == 'eth_call' and x['params'][0]['data'] == '0x313ce567')
        item['result'] = '0x' + '0' * 63 + '6'
        path = FIXTURES / 'forged-decimals-summary.json'
        immutable_fixture(path, (json.dumps(evidence, indent=2, sort_keys=True) + '\n').encode())
        with self.assertRaisesRegex(ValueError, 'summary disagrees'):
            verify_evidence_file(path)

    def test_fixed_output_rejects_wrapped_double_count_third_party_merge_and_mtm_cash(self):
        expected = audit_rpc_bundle(DATA / 'rpc-evidence.json', DATA / 'rpc-header-evidence.json')
        for mutate in (
            lambda x: x['cases'][0]['from_assets_integer'].__setitem__('0x5fc5360d0400a0fd4f2af552add042d716f1d168', 999),
            lambda x: x['cases'][0].__setitem__('recipient_attribution', 'same bot'),
            lambda x: x['cases'][0].__setitem__('strict_realized_net_usd', 0),
            lambda x: x.__setitem__('cash_conclusion', 'MTM is realized cash'),
        ):
            altered = copy.deepcopy(expected)
            mutate(altered)
            with self.assertRaisesRegex(ValueError, 'does not match reconstruction'):
                verify_final_document(altered)


if __name__ == '__main__':
    unittest.main()
