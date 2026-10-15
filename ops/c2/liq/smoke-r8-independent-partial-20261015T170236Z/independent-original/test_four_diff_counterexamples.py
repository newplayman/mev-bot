import os, sys, json, tempfile, unittest
from pathlib import Path

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-smoke-four-diff-nonauthor-high-connection-retry-20261015T165010Z/evidence-20261015T165010Z")
CANDIDATE_COPY = OUT_DIR / "candidate_copy"
sys.path.insert(0, str(CANDIDATE_COPY))
sys.path.insert(0, str(CANDIDATE_COPY / "tests"))

import early_smoke as es
import native_wei as nw
import create_entrypoint as ce
from test_early_smoke import write_gas_plan, ROOT, CONTRACT, GAS_USED

class TestFourDiffCounterexamples(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="four-diff-test-", dir=OUT_DIR))

    # ① gasplan: dynamic calldata, adjacent N / N+1, regression / skip blocks, caps, bad legs calls
    def test_diff1_adjacent_block_n_and_n_plus_1(self):
        cd_n = es.encode_smoke_calldata(timestamp=1792000000, block_number=100)
        cd_n1 = es.encode_smoke_calldata(timestamp=1792000001, block_number=101)
        self.assertNotEqual(cd_n, cd_n1)

        dec_n = es.decode_smoke_calldata(cd_n)
        dec_n1 = es.decode_smoke_calldata(cd_n1)
        self.assertEqual(dec_n['max_block_number'], 101)
        self.assertEqual(dec_n1['max_block_number'], 102)

    def test_diff1_tampered_calldata_failclosed(self):
        # legs != 0
        raw_cd = es.encode_smoke_calldata(timestamp=1792000000, block_number=100)
        # Modify selector or body
        bad_cd = raw_cd[:10] + "00" * 32 + raw_cd[74:]
        with self.assertRaises(es.SmokeBlocked):
            es.decode_smoke_calldata(bad_cd)

    def test_diff1_wei_caps_and_calls_count(self):
        self.assertEqual(es.MAX_SMOKE, 30_000_000_000_000)
        self.assertEqual(nw.CREATE_CAP, 300_000_000_000_000)
        self.assertEqual(nw.DAY_CAP, 1_000_000_000_000_000)
        self.assertEqual(nw.ENVELOPE_CAP, 2_000_000_000_000_000)
        self.assertEqual(nw.NATIVE_FLOOR, 400_000_000_000_000)
        self.assertEqual(nw.CHAIN_ID, 4663)
        self.assertEqual(nw.EOA.lower(), "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a".lower())

        # Trace with calls > 0
        bad_trace = {'revertReason': 'BAD_LEG_COUNT', 'calls': [{'to': '0x123'}], 'gasUsed': 30000}
        extracted = es.extract_trace(bad_trace)
        self.assertEqual(extracted['calls'], 1)
        # GasPlan evaluation must fail if calls != 0
        gp_file = self.tmp / "gp.json"
        cd = es.encode_smoke_calldata(timestamp=1792000000, block_number=100)
        plan = write_gas_plan(self.tmp, cd)
        gp_file.write_text(json.dumps(plan))
        with self.assertRaises(es.SmokeBlocked):
            es.GasPlan(gp_file).evaluate(
                plan, block_number=100, block_hash="0x" + "aa"*32, timestamp=1792000000,
                base_fee=1000, to=CONTRACT, calldata=cd, trace=extracted,
                ni={'l1_gas_units': 1000, 'base_fee': 1000, 'abi_verified': True},
                estimate_error={'reason': 'BAD_LEG_COUNT'}, allow_mock_review=True
            )

    # ② cross-sender: rules SHA, dynamic proof, sources, budget, failclosed
    def test_diff2_cross_sender_rules_and_dynamic_proof(self):
        rules_sha = es.cross_sender_rules_sha()
        self.assertEqual(rules_sha, "837af2fa2e1858febe0e6d7ba030f9458cb8dc15463f86da13fd657855b1a3a2")

        # Dynamic header does not invalidate rules
        src = self.tmp / "source.json"
        src.write_text(json.dumps({'provenance_class': 'sender_fresh_rpc', 'logical_rpc_count': 2, 'budget_scope': 'sender_shared_46'}))
        cross_path = self.tmp / "cross.json"
        cross_path.write_text(json.dumps({
            'schema': 'rh-cross-sender-ledger-reconcile/v1', 'chain_id': nw.CHAIN_ID, 'deployer': nw.EOA,
            'open_intents': 0, 'unknown_unresolved': 0, 'uncovered_nonces': 0, 'verdict': 'RECONCILED',
            'source_files': [{'path': src.name, 'sha256': es.hash_file(src), 'source_class': 'sender_fresh_rpc', 'logical_rpc_count': 2, 'budget_scope': 'sender_shared_46'}]
        }))
        proof = es.CrossSenderLedger(cross_path).verify(block_number=200, block_hash="0x" + "bb"*32, nonce=318, nonce_pending=318)
        self.assertEqual(proof['block_number'], 200)
        self.assertEqual(proof['state'], 'RECONCILED')
        self.assertEqual(proof['sender_rpc_count'], 2)

        # Budget exceeded (>46)
        src_over = self.tmp / "source_over.json"
        src_over.write_text(json.dumps({'provenance_class': 'sender_fresh_rpc', 'logical_rpc_count': 47, 'budget_scope': 'sender_shared_46'}))
        cross_over = self.tmp / "cross_over.json"
        cross_over.write_text(json.dumps({
            'schema': 'rh-cross-sender-ledger-reconcile/v1', 'chain_id': nw.CHAIN_ID, 'deployer': nw.EOA,
            'open_intents': 0, 'unknown_unresolved': 0, 'uncovered_nonces': 0, 'verdict': 'RECONCILED',
            'source_files': [{'path': src_over.name, 'sha256': es.hash_file(src_over), 'source_class': 'sender_fresh_rpc', 'logical_rpc_count': 47, 'budget_scope': 'sender_shared_46'}]
        }))
        with self.assertRaises(es.SmokeBlocked):
            es.CrossSenderLedger(cross_over).verify(block_number=200, block_hash="0x" + "bb"*32, nonce=318, nonce_pending=318)

    # ③ SmokeQualification: two distinct roles, non-author, provenance chain, trust root fixed
    def test_diff3_smoke_qualification_roles_and_author_rejection(self):
        trust = self.tmp / "trust.md"
        trust.write_text("accepted standing root")
        trust_sha = es.hash_file(trust)

        rev_indep = self.tmp / "rev_indep.json"
        rev_indep.write_text(json.dumps({'verdict': 'ACCEPT', 'reviewer_uuid': 'reviewer-A'}))
        rev_level1 = self.tmp / "rev_level1.json"
        rev_level1.write_text(json.dumps({'verdict': 'ACCEPT', 'reviewer_uuid': 'reviewer-B'}))

        # Author cannot be reviewer
        rev_author = self.tmp / "rev_author.json"
        rev_author.write_text(json.dumps({'verdict': 'ACCEPT', 'reviewer_uuid': es.AUTHOR}))

        # Missing level1 role
        q_missing_l1 = self.tmp / "q_missing_l1.json"
        q_missing_l1.write_text(json.dumps({
            'stage': 'smoke', 'trusted_root_path': trust.name, 'trusted_root_sha256': trust_sha,
            'artifacts': [{'role': 'independent_review', 'path': rev_indep.name, 'sha256': es.hash_file(rev_indep), 'reviewer_uuid': 'reviewer-A', 'verdict': 'ACCEPT'}]
        }))
        res = es.SmokeQualification(q_missing_l1, {}, trusted_root_path=trust, trusted_root_sha256=trust_sha).check()
        self.assertIn('QUALIFICATION_ROLE_MISSING:level1_review', res['reasons'])

        # Same reviewer for both roles
        q_same = self.tmp / "q_same.json"
        q_same.write_text(json.dumps({
            'stage': 'smoke', 'trusted_root_path': trust.name, 'trusted_root_sha256': trust_sha,
            'artifacts': [
                {'role': 'independent_review', 'path': rev_indep.name, 'sha256': es.hash_file(rev_indep), 'reviewer_uuid': 'reviewer-A', 'verdict': 'ACCEPT'},
                {'role': 'level1_review', 'path': rev_indep.name, 'sha256': es.hash_file(rev_indep), 'reviewer_uuid': 'reviewer-A', 'verdict': 'ACCEPT'}
            ]
        }))
        res = es.SmokeQualification(q_same, {}, trusted_root_path=trust, trusted_root_sha256=trust_sha).check()
        self.assertIn('QUALIFICATION_REVIEWERS_NOT_DISTINCT', res['reasons'])

        # Author used as reviewer
        q_author = self.tmp / "q_author.json"
        q_author.write_text(json.dumps({
            'stage': 'smoke', 'trusted_root_path': trust.name, 'trusted_root_sha256': trust_sha,
            'artifacts': [
                {'role': 'independent_review', 'path': rev_author.name, 'sha256': es.hash_file(rev_author), 'reviewer_uuid': es.AUTHOR, 'verdict': 'ACCEPT'},
                {'role': 'level1_review', 'path': rev_level1.name, 'sha256': es.hash_file(rev_level1), 'reviewer_uuid': 'reviewer-B', 'verdict': 'ACCEPT'}
            ]
        }))
        res = es.SmokeQualification(q_author, {}, trusted_root_path=trust, trusted_root_sha256=trust_sha).check()
        self.assertTrue(any('REVIEWER_INVALID' in r for r in res['reasons']))

        # Trust root mismatch
        res = es.SmokeQualification(q_missing_l1, {}, trusted_root_path=trust, trusted_root_sha256="0"*64).check()
        self.assertIn('TRUST_ROOT_FILE_SHA_MISMATCH', res['reasons'])

    # ④ CLI --ledger / --lock options and production protection
    def test_diff4_cli_ledger_lock_production_guard(self):
        base_args = [
            '--out', str(self.tmp / "out"), '--gas-plan', str(self.tmp / "g"),
            '--asset-plan', str(self.tmp / "a"), '--deployment-evidence', str(self.tmp / "d"),
            '--cross-sender-ledger', str(self.tmp / "c")
        ]
        # In readonly mode, passing PRODUCTION_LEDGER is forbidden
        ret = es.main(['--mode', 'readonly', *base_args, '--ledger', str(es.PRODUCTION_LEDGER), '--lock', str(self.tmp / "t.lock")])
        self.assertEqual(ret, 2)

        # In readonly mode, passing PRODUCTION_LOCK is forbidden
        ret = es.main(['--mode', 'readonly', *base_args, '--ledger', str(self.tmp / "t.ledger"), '--lock', str(es.PRODUCTION_LOCK)])
        self.assertEqual(ret, 2)

        # In live mode without PRODUCTION_LEDGER, rejected
        ret = es.main(['--mode', 'live', '--enable-live', *base_args,
                       '--qualification', str(self.tmp / "q"), '--authorization', str(self.tmp / "auth"),
                       '--key-file', str(self.tmp / "key"),
                       '--ledger', str(self.tmp / "t.ledger"), '--lock', str(es.PRODUCTION_LOCK)])
        self.assertEqual(ret, 2)

        # In live mode without --enable-live, rejected
        ret = es.main(['--mode', 'live', *base_args,
                       '--qualification', str(self.tmp / "q"), '--authorization', str(self.tmp / "auth"),
                       '--key-file', str(self.tmp / "key"),
                       '--ledger', str(es.PRODUCTION_LEDGER), '--lock', str(es.PRODUCTION_LOCK)])
        self.assertEqual(ret, 2)

if __name__ == '__main__':
    unittest.main()
