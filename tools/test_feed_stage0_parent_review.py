"""Regression checks for acceptance failures found by the parent reviewer."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.feed_stage0_decoder import FeedStage0Decoder, run_decoder_pipeline


class ParentReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).parent / 'fixtures/seqfeed/rh_seq_feed_raw_2026-09-26T0714Z.jsonl'
        cls.frames = [json.loads(line) for line in path.read_text().splitlines()]

    def compare(self, frame, block_txs):
        # Temporary artifacts stay on the external workspace; no signing or RPC.
        directory = tempfile.mkdtemp(prefix='feed-review-', dir=os.environ['TMPDIR'])
        feed = Path(directory) / 'feed.jsonl'
        rpc = Path(directory) / 'rpc.jsonl'
        feed.write_text(json.dumps(frame) + '\n')
        rpc.write_text('\n'.join(json.dumps({'method': 'eth_getBlockByNumber',
                                             'response': {'result': block}})
                                 for block in block_txs) + '\n')
        return run_decoder_pipeline(str(feed), rpc_blocks_path=str(rpc))

    def test_multi_message_frame_keeps_each_sequence(self):
        frame = copy.deepcopy(self.frames[0])
        frame['messages'].extend(copy.deepcopy(self.frames[1]['messages']))
        blocks = []
        for msg in frame['messages']:
            result = FeedStage0Decoder.decode_frame_line(json.dumps({'messages': [msg]}))
            txs = [{'hash': tx.tx_hash, 'type': hex(tx.tx_type)} for tx in result.transactions]
            blocks.append({'number': hex(msg['sequenceNumber']), 'transactions': txs})
        result = self.compare(frame, blocks)
        self.assertEqual(result['comparison']['sample_blocks_count'], 2)
        self.assertEqual(result['comparison']['signed_user_exact_matches'], 2)
        self.assertEqual(result['comparison']['exact_matches'], 2)

    def test_missing_signed_transaction_fails_even_if_ordered_subset(self):
        frame = self.frames[0]
        decoded = FeedStage0Decoder.decode_frame_line(json.dumps(frame))
        txs = [{'hash': tx.tx_hash, 'type': hex(tx.tx_type)} for tx in decoded.transactions]
        txs += [{'hash': '0x' + 'ab' * 32, 'type': '0x2'}]
        block = {'number': hex(frame['messages'][0]['sequenceNumber']), 'transactions': txs}
        result = self.compare(frame, [block])
        self.assertEqual(result['comparison']['ordered_subsequence_diagnostics'], 1)
        self.assertEqual(result['comparison']['signed_user_exact_matches'], 0)
        self.assertEqual(result['comparison']['mismatches'], 1)

    def test_internal_transaction_is_explicit_full_block_difference(self):
        frame = self.frames[0]
        decoded = FeedStage0Decoder.decode_frame_line(json.dumps(frame))
        txs = [{'hash': '0x' + 'cd' * 32, 'type': '0x6a'}]
        txs += [{'hash': tx.tx_hash, 'type': hex(tx.tx_type)} for tx in decoded.transactions]
        block = {'number': hex(frame['messages'][0]['sequenceNumber']), 'transactions': txs}
        result = self.compare(frame, [block])
        self.assertEqual(result['comparison']['signed_user_exact_matches'], 1)
        self.assertEqual(result['comparison']['exact_matches'], 0)
        self.assertFalse(result['comparison']['stage0_200_block_gate'])

    def test_unsupported_payload_cannot_be_success_or_empty_subset_pass(self):
        frame = copy.deepcopy(self.frames[0])
        frame['messages'][0]['message']['message']['l2Msg'] = 'Bw=='
        block = {'number': hex(frame['messages'][0]['sequenceNumber']),
                 'transactions': [{'hash': '0x' + 'ef' * 32, 'type': '0x2'}]}
        result = self.compare(frame, [block])
        self.assertEqual(result['verdict_status'], 'PARTIAL')
        self.assertEqual(result['comparison']['signed_user_exact_matches'], 0)

    def test_noncanonical_integer_rlp_is_rejected(self):
        import rlp
        from tools.test_feed_stage0_decoder import REAL_LEGACY_TX
        from tools.feed_stage0_decoder import decode_raw_signed_transaction
        fields = rlp.decode(REAL_LEGACY_TX)
        fields[0] = b"\x00"  # Noncanonical integer zero, no transaction is signed.
        with self.assertRaises(ValueError):
            decode_raw_signed_transaction(rlp.encode(fields), 1, 0)

    def test_malformed_envelope_returns_error(self):
        for value in [[], {'messages': [None]}, {'messages': [{'sequenceNumber': True}]},
                      {'messages': [{'sequenceNumber': 1, 'message': None}]}]:
            self.assertEqual(FeedStage0Decoder.decode_frame_line(json.dumps(value)).status, 'ERROR')


if __name__ == '__main__':
    unittest.main()
