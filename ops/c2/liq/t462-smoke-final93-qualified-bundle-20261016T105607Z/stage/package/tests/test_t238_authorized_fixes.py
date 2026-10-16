import tempfile
import time
import unittest
from pathlib import Path

import early_smoke as es
import native_wei as nw


class TestLock:
    held = True
    test_only = True


class HeadRpc:
    def __init__(self, *, head=100, nonce=318, balance=2_000_000_000_000_000_000,
                 timestamp=None, base_fee=100_000_000):
        self.head = head
        self.nonce = nonce
        self.balance = balance
        self.timestamp = int(time.time()) if timestamp is None else timestamp
        self.base_fee = base_fee

    def call(self, method, params):
        if method == 'eth_getBlockByNumber':
            number = self.head if params[0] == 'latest' else int(params[0], 16)
            return {'number': hex(number), 'hash': '0x' + 'ab' * 32,
                    'baseFeePerGas': hex(self.base_fee), 'timestamp': hex(self.timestamp)}
        if method == 'eth_getTransactionCount':
            return hex(self.nonce)
        if method == 'eth_getBalance':
            return hex(self.balance)
        raise AssertionError('unexpected offline RPC method: ' + method)


def final_gate_result():
    return {'block_number': 100, 'block_hash': '0x' + 'ab' * 32,
            'nonce_latest': 318, 'native_balance_wei': 2_000_000_000_000_000_000,
            'prepared_max_fee_per_gas_wei': 300_000_000,
            'gas': {'gas_limit': 100_000, 'cost_cap_wei': 30_000_000_000_000}}


class T238NativeWeiProofEqualityTests(unittest.TestCase):
    def test_daily_proof_nonce_must_equal_observed_latest(self):
        root = Path(__file__).resolve().parents[1] / 'test-artifacts'
        root.mkdir(exist_ok=True)
        d = Path(tempfile.mkdtemp(prefix='t238-proof-equality-', dir=root))
        ledger = nw.NativeWeiLedger(d / 'ledger.jsonl')
        first = nw.BootstrapProof('a' * 64, '2026-10-15T00:00:00Z', 318, '', 0, (), {},
                                  '2026-10-15', 100, 1000, 10**18, 318, None,
                                  nw.REBUILD_PROGRAM_SHA, True)
        ledger.initialize(first, now_utc='2026-10-15T01:00:00Z', latest=318,
                          pending=318, lock_token=TestLock())
        ahead = nw.BootstrapProof('b' * 64, '2026-10-16T00:00:00Z', 318, '', 0, (), {},
                                  '2026-10-16', 200, 1200, 10**18, 321, 'a' * 64,
                                  nw.REBUILD_PROGRAM_SHA, True)
        with self.assertRaisesRegex(nw.GateError, 'EXTERNAL_EOA_NONCE_UNACCOUNTED_UNKNOWN'):
            ledger.evaluate(today='2026-10-16', observed_latest=320, observed_pending=320,
                            stage='create', new_cost=1000, balance=10**18,
                            daily_proof=ahead)
        exact = nw.BootstrapProof('c' * 64, '2026-10-16T00:00:00Z', 318, '', 0, (), {},
                                  '2026-10-16', 200, 1200, 10**18, 320, 'a' * 64,
                                  nw.REBUILD_PROGRAM_SHA, True)
        decision = ledger.evaluate(today='2026-10-16', observed_latest=320, observed_pending=320,
                                   stage='create', new_cost=1000, balance=10**18,
                                   daily_proof=exact)
        self.assertEqual(decision['next_nonce'], 318)


class T238FinalSignFreshnessTests(unittest.TestCase):
    def coordinator(self, rpc):
        c = es.EarlySmokeCoordinator.__new__(es.EarlySmokeCoordinator)
        c.rpc = rpc
        c.now = lambda: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        return c

    def test_final_gate_accepts_small_head_progress(self):
        rpc = HeadRpc(head=100)
        first = rpc.call('eth_getBlockByNumber', ['latest', False])
        self.assertEqual(int(first['number'], 16), 100)
        rpc.head = 102
        c = self.coordinator(rpc)
        result = final_gate_result()
        got = c._final_sign_gate(result, {})
        self.assertEqual(got['head_gap_from_prepared'], 2)
        self.assertIn('monotonic_ns', got['final_sign_sample_clock'])

    def test_final_gate_rejects_head_31_blocks_ahead(self):
        rpc = HeadRpc(head=100)
        rpc.call('eth_getBlockByNumber', ['latest', False])
        rpc.head = 131
        c = self.coordinator(rpc)
        with self.assertRaisesRegex(es.SmokeBlocked, 'FINAL_SIGN_HEAD_ADVANCED_OVER_30_BLOCKS'):
            c._final_sign_gate(final_gate_result(), {})

    def test_final_gate_rejects_head_over_five_utc_seconds_old(self):
        rpc = HeadRpc(timestamp=int(time.time()))
        first = rpc.call('eth_getBlockByNumber', ['latest', False])
        self.assertLessEqual(int(time.time()) - int(first['timestamp'], 16), 1)
        rpc.timestamp -= 6
        c = self.coordinator(rpc)
        with self.assertRaisesRegex(es.SmokeBlocked, 'FINAL_SIGN_HEADER_OVER_5S_OLD'):
            c._final_sign_gate(final_gate_result(), {})

    def test_final_gate_rejects_nonce_and_balance_drift(self):
        for rpc, reason in ((HeadRpc(nonce=319), 'FINAL_SIGN_NONCE_DRIFT'),
                            (HeadRpc(balance=1_999_999_999_999_999_999), 'FINAL_SIGN_BALANCE_DRIFT')):
            with self.subTest(reason=reason), self.assertRaisesRegex(es.SmokeBlocked, reason):
                self.coordinator(rpc)._final_sign_gate(final_gate_result(), {})


if __name__ == '__main__':
    unittest.main(verbosity=2)
