"""Reviewer-2 counterexamples: F5 drift between pre-sign gate and signing inside the full mock-live lifecycle; F2 strict equality in readonly+live."""
import sys,unittest,json
from unittest.mock import patch
import test_early_smoke as T
import early_smoke as es, native_wei as nw

STATE={'mode':None,'signed':0,'factory':0}
class DriftRpc(T.FakeRpc):
    def call(self,method,params):
        r=super().call(method,params)
        if STATE['factory'] and STATE['mode']:
            m=STATE['mode']
            if m=='nonce' and method=='eth_getTransactionCount':return hex(self.nonce+1)
            if m=='balance' and method=='eth_getBalance':return hex(self.balance-1)
            if m=='head31' and method=='eth_getBlockByNumber' and params[0]=='latest':return {**r,'number':hex(int(r['number'],16)+31)}
            if m=='head2' and method=='eth_getBlockByNumber' and params[0]=='latest':return {**r,'number':hex(int(r['number'],16)+2)}
            if m=='age6' and method=='eth_getBlockByNumber' and params[0]=='latest':return {**r,'timestamp':hex(int(r['timestamp'],16)-6)}
            if m=='basefee_high' and method=='eth_getBlockByNumber' and params[0]=='latest':return {**r,'baseFeePerGas':hex(T.EGP+1)}
        return r
class CountSigner(T.FakeSigner):
    def __init__(self):STATE['factory']+=1
    def sign_transaction(self,tx):STATE['signed']+=1;return super().sign_transaction(tx)

class F5(unittest.TestCase):
    def run_mode(self,mode):
        STATE.update(mode=mode,signed=0,factory=0)
        t=T.EarlySmokeTests('test_full_mock_early_revert_lifecycle_completes_with_verified_node_interface_abi')
        err=None
        with patch.object(T,'FakeRpc',DriftRpc),patch.object(T,'FakeSigner',CountSigner):
            try:t.test_full_mock_early_revert_lifecycle_completes_with_verified_node_interface_abi()
            except Exception as e:err=e
        return err
    def test_control_no_drift_signs(self):
        err=self.run_mode(None)
        self.assertIsNone(err,repr(err));self.assertGreaterEqual(STATE['signed'],1)
    def test_head_plus2_signs(self):
        err=self.run_mode('head2');print('head2 err=',repr(err)[:200],'signed=',STATE['signed'])
    def _blocked(self,mode,reason):
        err=self.run_mode(mode)
        print(mode,'err=',repr(err)[:260],'signed=',STATE['signed'])
        self.assertIsNotNone(err);self.assertIn(reason,str(err));self.assertEqual(STATE['signed'],0)
    def test_nonce_drift(self):self._blocked('nonce','FINAL_SIGN_NONCE_DRIFT')
    def test_balance_drift(self):self._blocked('balance','FINAL_SIGN_BALANCE_DRIFT')
    def test_head31(self):self._blocked('head31','FINAL_SIGN_HEAD_ADVANCED_OVER_30_BLOCKS')
    def test_age6(self):self._blocked('age6','FINAL_SIGN_HEADER_OVER_5S_OLD')
    def test_basefee_high(self):self._blocked('basefee_high','FINAL_SIGN')

class F2(unittest.TestCase):
    def test_strict_equality_matrix(self):
        import tempfile
        from pathlib import Path
        d=Path(tempfile.mkdtemp(prefix='r2-f2-',dir=T.TEST_ROOT));led=nw.NativeWeiLedger(d/'l.jsonl')
        first=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'',0,(),{},'2026-10-15',100,1000,10**18,318,None,nw.REBUILD_PROGRAM_SHA,True)
        led.initialize(first,now_utc='2026-10-15T01:00:00Z',latest=318,pending=318,lock_token=T.FakeLock())
        for cov,ok in ((321,False),(319,False),(320,True)):
            p=nw.BootstrapProof('b'*64,'2026-10-16T00:00:00Z',318,'',0,(),{},'2026-10-16',200,1200,10**18,cov,'a'*64,nw.REBUILD_PROGRAM_SHA,True)
            try:
                led.evaluate(today='2026-10-16',observed_latest=320,observed_pending=320,stage='smoke',new_cost=1000,balance=10**18,daily_proof=p);got=True
            except nw.GateError as e:got=False;print('cov',cov,'->',e)
            self.assertEqual(got,ok,cov)
if __name__=='__main__':unittest.main(verbosity=2)
