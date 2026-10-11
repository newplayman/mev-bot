import base64
import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

PATH = pathlib.Path(__file__).parents[1] / 'tools/onchain_research/gen_ga3_eth_wave.py'
spec = importlib.util.spec_from_file_location('ga3', PATH)
ga3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ga3)


class MatrixTests(unittest.TestCase):
    def test_frozen_census_and_canonical_source_pointers(self):
        events, meta = ga3.load_events()
        self.assertEqual(len(events), 36)
        self.assertEqual(sum(e['collateral_symbol'] == 'sNUSD' for e in events), 35)
        self.assertEqual(sum(e['collateral_symbol'] == 'AVLT' for e in events), 1)
        self.assertEqual(len({ga3.canonical_key(e) for e in events}), 36)
        for event in events:
            ptr = ga3.verify_pointer(event, meta['raw_pages'], meta['expected'])
            actual = (ptr['block'], ptr['tx_index'], ptr['log_index'], ptr['txhash'], ptr['market_id'].lower(), ptr['borrower'].lower())
            self.assertEqual(actual, ga3.canonical_key(event))

    def test_all_108_delta_targets_are_persisted_from_mocked_client(self):
        events, meta = ga3.load_events()
        records = [{'event': e, 'source_pointer': ga3.verify_pointer(e, meta['raw_pages'], meta['expected']),
                    'deltas': {str(d): {'status': 'UNKNOWN'} for d in (1, 2, 3)}} for e in events]

        def word(value): return f'{value:064x}'
        class MockClient:
            def __init__(self): self.n = 0
            def call(self, method, params):
                self.n += 1; rid = f'mock-{self.n}'
                if method == 'eth_getBlockByNumber':
                    block = int(params[0], 16)
                    return {'number': params[0], 'hash': '0x' + f'{block:064x}', 'timestamp': hex(ga3.START + 10)}, {'request_id': rid}
                target, data = params[0]['to'], params[0]['data']
                selector = data[:10]
                if selector == '0x5c60e39a': value = '0x' + ''.join(word(x) for x in [0, 0, 1000, 2000, ga3.START, 0])
                elif selector == '0x93c52062': value = '0x' + ''.join(word(x) for x in [0, 10, 20])
                elif selector == '0x2c3c9157':
                    e = next(x for x in events if data[10:].lower() == x['market_id'][2:].lower())
                    value = '0x' + ''.join(word(x) for x in [int(e['loan_asset'], 16), int(e['collateral_asset'], 16), int('0x' + '11' * 20, 16), int('0x' + '22' * 20, 16), 915 * 10**15])
                elif selector == '0xa035b1fe': value = '0x' + word(10**36)
                elif selector == '0x8c00bf6b': value = '0x' + word(0)
                else: raise AssertionError(selector)
                return value, {'request_id': rid}

        with tempfile.TemporaryDirectory() as td:
            ga3.collect_matrix(events, records, MockClient(), pathlib.Path(td))
            saved = json.loads((pathlib.Path(td) / 'state_36x3.json').read_text())['records']
        self.assertEqual(len(saved), 36)
        self.assertEqual(sum(len(x['deltas']) for x in saved), 108)
        self.assertTrue(all(d['status'] == 'VERIFIED' for r in saved for d in r['deltas'].values()))
        self.assertTrue(all(len(d['request_ids']) == 6 for r in saved for d in r['deltas'].values()))
        self.assertTrue(all(d['oracle_request_id'] == d['request_ids'][3] and d['irm_request_id'] == d['request_ids'][4] for r in saved for d in r['deltas'].values()))
        self.assertEqual({r['event']['collateral_symbol'] for r in saved}, {'sNUSD', 'AVLT'})
        cases = ga3.parent_review_cases(saved)
        self.assertEqual([x['asset_bucket'] for x in cases], ['sNUSD', 'AVLT'])
        self.assertTrue(all(len(x['deltas']) == 3 and all(d['status'] == 'VERIFIED' and len(d['request_ids']) == 6 for d in x['deltas'].values()) for x in cases))

    def test_invalid_tuple_is_unknown_not_zero(self):
        e = {'block': 7, 'market_id': '0x' + '11' * 32, 'borrower': '0x' + '22' * 20}
        block, selectors = ga3.state_plan(e, 2)
        self.assertEqual(block, 9)
        self.assertEqual([x[0] for x in selectors], ['market', 'position', 'params'])
        self.assertEqual(ga3.decode('0x'), [])
        with self.assertRaises(ValueError): ga3.state_plan(e, 0)

    def test_integer_math_and_hf_categories(self):
        self.assertEqual(ga3.mul_div_up(5, 3, 2), 8)
        self.assertEqual(ga3.taylor(10**16, 10), 105166666666666666)
        zero = ga3.calculate([0, 0, 10**18], [0, 0, 10**18, 10**18, 100, 0], [0, 0, 0, 0, 915*10**15], 10**36, 0, 100)
        self.assertEqual(zero['borrow_assets_raw'], '0')
        self.assertGreaterEqual(int(zero['hf_wad']), ga3.WAD)


class SecurityAndBindingTests(unittest.TestCase):
    def test_raw_request_and_response_binding(self):
        req = {'jsonrpc': '2.0', 'id': 'r1', 'method': 'eth_call', 'params': [{'to': '0x1'}, '0x2']}
        rb = json.dumps(req, separators=(',', ':')).encode()
        resp = {'jsonrpc': '2.0', 'id': 'r1', 'result': '0x01'}
        sb = json.dumps(resp, separators=(',', ':')).encode()
        reservation = {'run': 'run', 'request_id': 'r1', 'method': 'eth_call', 'params': req['params'], 'request_body_sha256': hashlib.sha256(rb).hexdigest()}
        record = {'run_id': 'run', 'request_id': 'r1', 'reservation_id': 'r1', 'method': 'eth_call', 'params': req['params'], 'request_body': rb.decode(), 'request_body_sha256': hashlib.sha256(rb).hexdigest(), 'response_id': 'r1', 'response_body_b64': base64.b64encode(sb).decode(), 'response_body_sha256': hashlib.sha256(sb).hexdigest()}
        self.assertTrue(ga3.verify_record_binding(reservation, record))
        record['response_id'] = 'wrong'
        with self.assertRaises(ValueError): ga3.verify_record_binding(reservation, record)

    def test_secret_redaction_in_metadata_and_error_body(self):
        secret = 'SENTINEL_GA3_SECRET_6f91'
        value = {'endpoint': 'https://host/v2/' + secret, 'error': {'message': 'bad ' + secret}, 'payload': secret}
        self.assertNotIn(secret, str(ga3.clean(value, secret)))
        body, redacted = ga3.guard_response_body(('bad ' + secret).encode(), secret)
        self.assertTrue(redacted); self.assertEqual(body, b'')
        self.assertEqual(ga3.guard_response_body(b'clean response', secret), (b'clean response', False))

    def test_secret_in_rpc_body_is_never_persisted(self):
        secret = 'SENTINEL_GA3_RAW_SECRET_82ad'
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return ('unverifiable ' + secret).encode()
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td); budget = root / 'budget.jsonl'; budget.write_text('')
            client = ga3.Client('https://eth-mainnet.g.alchemy.com/v2/' + secret, secret, root / 'out', 'secret-test', budget)
            with patch('urllib.request.urlopen', return_value=Response()):
                with self.assertRaisesRegex(RuntimeError, 'SECRET_BODY_UNVERIFIABLE'):
                    client.call('eth_call', [{'to': '0x' + '11' * 20, 'data': '0x12345678'}, 'latest'])
            ledger = (root / 'out/rpc_ledger.jsonl').read_text()
            reservations = budget.read_text()
            self.assertNotIn(secret, ledger + reservations)
            row = json.loads(ledger)
            self.assertTrue(row['response_redacted_unverifiable'])
            self.assertIsNone(row['response_body'])

    def test_only_allowlisted_read_methods(self):
        self.assertEqual(set(ga3.COST), {'eth_call', 'eth_getLogs', 'eth_getBlockByNumber', 'eth_chainId', 'eth_getCode', 'eth_getTransactionReceipt'})
        self.assertNotIn('eth_sendRawTransaction', ga3.COST)
        with self.assertRaises(RuntimeError): ga3.Client.call(object(), 'eth_sendRawTransaction', [])


if __name__ == '__main__': unittest.main()
