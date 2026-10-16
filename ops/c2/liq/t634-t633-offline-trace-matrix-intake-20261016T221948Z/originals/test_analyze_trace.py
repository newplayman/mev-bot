import importlib.util, json, pathlib, socket, tempfile, unittest
ROOT=pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/evidence')
WT=pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
REQ=WT/'ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw/requests/5685-6308-debug_traceCall.json'
RESP=WT/'ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw/responses/5685-6308-debug_traceCall.json'
spec=importlib.util.spec_from_file_location('analyzer',ROOT/'analyze_trace.py'); a=importlib.util.module_from_spec(spec); spec.loader.exec_module(a)
class OfflineAnalysisTests(unittest.TestCase):
 def test_network_socket_is_forbidden_but_analysis_is_local(self):
  old=socket.socket
  def forbidden(*args,**kwargs): raise AssertionError('network socket attempted')
  socket.socket=forbidden
  try:
   result=a.analyze(REQ,RESP)
   self.assertEqual((result['frameCount'],result['externalBalanceOfStaticcallCount']),(61,17))
  finally: socket.socket=old
 def test_sha_mismatch_is_rejected(self):
  with tempfile.TemporaryDirectory(dir='/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/tmp') as td:
   bad=pathlib.Path(td)/'request.json'; bad.write_bytes(REQ.read_bytes()+b' ')
   with self.assertRaisesRegex(ValueError,'pinned input SHA mismatch'): a.analyze(bad,RESP)
 def test_delegatecall_is_not_a_second_transfer(self):
  result=a.analyze(REQ,RESP); byptr={f['pointer']:f for f in result['frames']}
  self.assertEqual(result['delegatecallCount'],19)
  for leg in result['balanceMatrix']:
   for t in leg['paymentAccount']['transferFrames']:
    self.assertEqual(byptr[t['pointer']]['type'],'CALL')
   for dp in t['delegateChildren']:
    self.assertEqual(byptr[dp]['type'],'DELEGATECALL')
    self.assertEqual(byptr[dp]['parentPointer'],t['pointer'])
   self.assertEqual(len({t['pointer'] for t in leg['paymentAccount']['transferFrames']}),len(leg['paymentAccount']['transferFrames']))
 def test_pool_input_pair_and_recipient_deltas_match_nominal(self):
  result=a.analyze(REQ,RESP)
  for leg in result['balanceMatrix']:
   self.assertEqual(leg['recipientBalance']['increment'],leg['swap']['nominalOutputFromSignedDelta'])
   self.assertEqual(leg['poolInputBalance']['delta'],leg['swap']['nominalInputFromSignedDelta'])
   self.assertIsNone(leg['poolOutputBalance']['delta'])
if __name__=='__main__': unittest.main(verbosity=2)
