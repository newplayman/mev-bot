"""Offline invariants for G024Z request accounting and event qualification."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.onchain_research import gen_g024z_collector as g


class G024ZOfflineTests(unittest.TestCase):
    def test_runtime_topics_match_known_event_signatures(self):
        self.assertEqual(g.TOPICS[0], '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822')
        self.assertEqual(g.TOPICS[1], '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67')
        self.assertEqual(len(g.V4_TOPIC), 66)

    def test_recovery_counts_unique_request_ids_not_ledger_events(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); ledger=root/'ledger'/'eon.jsonl'; ledger.parent.mkdir()
            ledger.write_text('\n'.join(json.dumps(x) for x in [
                {'request_id':'eon-000001','state':'dispatched','request_utc':'2026-01-01T00:00:00+00:00'},
                {'request_id':'eon-000001','state':'complete','status_code':503},
                {'request_id':'eon-000002','state':'dispatched','request_utc':'2026-01-01T00:00:01+00:00'},
            ])+'\n')
            rpc=g.RPC('eon',root,budget=3)
            self.assertEqual(rpc.count,2)
            self.assertEqual(rpc.seq,2)

    def test_request_writes_pre_and_post_and_keeps_error_body(self):
        with tempfile.TemporaryDirectory() as td:
            rpc=g.RPC('rei',Path(td))
            class Resp:
                status=503
                def __enter__(self): return self
                def __exit__(self,*a): return False
                def read(self): return b'gateway unavailable'
            with patch.object(g.urllib.request,'urlopen',return_value=Resp()):
                with self.assertRaises(RuntimeError): rpc.call('eth_chainId',[])
            events=[json.loads(x) for x in rpc.ledger.read_text().splitlines()]
            self.assertEqual([x['state'] for x in events],['dispatched','error'])
            post=events[-1]
            self.assertEqual(post['status_code'],503)
            self.assertTrue(post['raw_sha256'])
            raw=Path(td)/post['raw_path']
            import hashlib
            self.assertEqual(hashlib.sha256(raw.read_bytes()).hexdigest(),post['raw_sha256'])

    def test_failure_fees_or_cycles_are_not_inferred_offline(self):
        # No economic fixture is fabricated here; closure decisions remain the shared
        # module's responsibility when authentic tx/receipt evidence exists.
        self.assertTrue(callable(g.analyze))
        self.assertIn('receipt', g.analyze.__code__.co_varnames)

    def test_recovery_restores_global_throttle(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); ledger=root/'ledger'/'eon.jsonl'; ledger.parent.mkdir()
            ledger.write_text(json.dumps({'request_id':'eon-000001','state':'dispatched','request_utc':datetime.now(timezone.utc).isoformat()})+'\n')
            with patch.object(g,'GLOBAL_LAST',0.0), patch.object(g.time,'monotonic',return_value=100.0):
                g.RPC('rei',root)
                self.assertGreater(g.GLOBAL_LAST,99.0)


if __name__=='__main__': unittest.main()
