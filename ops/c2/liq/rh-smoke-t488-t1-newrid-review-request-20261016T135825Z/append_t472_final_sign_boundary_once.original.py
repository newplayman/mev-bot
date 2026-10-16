"""Frozen, one-RID T472 appender. The CLI is approval-gated and never auto-run."""
from __future__ import annotations
import argparse, json, os, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path
import native_wei as nw

LEDGER=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')
LOCK=Path('/home/ubuntu/ohio_research/probe-wallet.lock')
EVIDENCE_DIR=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence-t472-final-sign-boundary')
LIVE_OUT=Path(nw.T472_LIVE_OUT_DIR)
FAILURE=Path(__file__).resolve().parent/'input-fixture/t464-live-rpc42/verification/T464-live.stdout'
FAILURE_SHA256='89c1e146a7ceba7018bce1789c7e10e5dd43c5eb122b235a435c44de8a399eea'
RPC_URL='http://172.31.20.134:8547'
class Stop(RuntimeError): pass

def _rpc(method,params,ident):
    """Production transport. Tests inject a fake callable and never invoke this."""
    payload={'jsonrpc':'2.0','id':ident,'method':method,'params':params}
    request=urllib.request.Request(RPC_URL,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=10) as response:
            raw=response.read().decode('utf-8')
            return payload,raw,response.status
    except urllib.error.HTTPError as exc:
        return payload,exc.read().decode('utf-8',errors='replace'),exc.code

def _utc_now(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')
def _write(path:Path,raw:bytes):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o400)
    with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())

def append_once(*,ledger:Path,lock_factory,evidence_dir:Path,live_out_dir:Path|None=None,
                rpc_call=None,failure_path:Path=FAILURE,stop_paths=None,clock=_utc_now)->dict:
    rpc_call=_rpc if rpc_call is None else rpc_call
    stop_paths=nw.STOP_SENTINELS if stop_paths is None else stop_paths
    live_out_dir=LIVE_OUT if live_out_dir is None else live_out_dir
    with lock_factory() as lock:
        if not getattr(lock,'held',False): raise Stop('T472_WALLET_LOCK_NOT_HELD')
        lock_acquired_utc=_utc_now();lock_acquired_monotonic_ns=time.monotonic_ns()
        lock_acquired_source='WalletLock.__enter__ returned held=True'
        test_only=bool(getattr(lock,'test_only',False))
        if not test_only:
            if ledger!=LEDGER or getattr(lock,'path',None)!=LOCK or evidence_dir!=EVIDENCE_DIR or live_out_dir!=LIVE_OUT or failure_path!=FAILURE:
                raise Stop('T472_PRODUCTION_PATH_BINDING_INVALID')
            if rpc_call is not _rpc: raise Stop('T472_PRODUCTION_RPC_CALLER_INVALID')
            if stop_paths is not nw.STOP_SENTINELS: raise Stop('T472_PRODUCTION_STOP_PATHS_INVALID')
        elif ledger==LEDGER or evidence_dir==EVIDENCE_DIR:
            raise Stop('T472_TEST_PATH_MUST_BE_ISOLATED')
        try:
            stop_union=nw.inspect_stop_union(stop_paths)
            if not isinstance(stop_union,dict) or stop_union.get('state')!='CLEAR': raise Stop('T472_STOP_UNION_NOT_CLEAR')
        except Stop: raise
        except Exception: raise Stop('T472_STOP_UNION_UNKNOWN') from None
        try:
            initial=ledger.read_bytes()
            if nw.sha256(initial)!=nw.T472_LEDGER_SHA256: raise Stop('T472_LEDGER_SHA_MISMATCH')
        except Stop: raise
        except Exception: raise Stop('T472_LEDGER_READ_FAILED') from None
        try: absence=nw._check_t472_live_out_absent(live_out_dir)
        except nw.GateError as exc: raise Stop(str(exc)) from None
        try:
            rows,state=nw.NativeWeiLedger(ledger)._load(allow_pending=True)
            if len(rows)!=8 or state['next_nonce']!=319 or state['unknown_reservations']!=[nw.T472_NOT_SUBMITTED_RESERVATION]: raise Stop('T472_LEDGER_STATE_MISMATCH')
        except Stop: raise
        except Exception: raise Stop('T472_LEDGER_READ_FAILED') from None
        try:
            failure_raw=failure_path.read_bytes()
            if FAILURE_SHA256 and nw.sha256(failure_raw)!=FAILURE_SHA256: raise Stop('T472_FAILURE_SHA_MISMATCH')
            if nw.T472_FAILURE.encode() not in failure_raw: raise Stop('T472_FAILURE_SOURCE_INVALID')
        except Stop: raise
        except Exception: raise Stop('T472_FAILURE_SOURCE_READ_FAILED') from None
        if evidence_dir.exists(): raise Stop('T472_EVIDENCE_DIRECTORY_EXISTS_OR_UNAVAILABLE')
        try:evidence_dir.mkdir(mode=0o700)
        except OSError:raise Stop('T472_EVIDENCE_DIRECTORY_EXISTS_OR_UNAVAILABLE') from None
        stop_raw=(json.dumps(stop_union,sort_keys=True,indent=2)+'\n').encode()
        _write(evidence_dir/'stop-union-observation.json',stop_raw)
        _write(evidence_dir/'original-failure-report.md',failure_raw)
        spec=[('eth_chainId',[], 'chainId'),('eth_getTransactionCount',[nw.EOA,'latest'],'nonce-latest'),
              ('eth_getTransactionCount',[nw.EOA,'pending'],'nonce-pending'),('eth_getBalance',[nw.EOA,'latest'],'balance')]
        expected={'chainId':'0x1237','nonce-latest':'0x13f','nonce-pending':'0x13f','balance':'0x6635a73c47c9b'}
        records={}; requests=[]
        try:
            for ident,(method,params,key) in enumerate(spec,1):
                if not getattr(lock,'held',False): raise Stop('T472_WALLET_LOCK_LOST_DURING_RPC')
                intended={'jsonrpc':'2.0','id':ident,'method':method,'params':params}
                basename={'chainId':'rpc-chainid','nonce-latest':'rpc-latest','nonce-pending':'rpc-pending','balance':'rpc-balance'}[key]
                _write(evidence_dir/(basename+'-request.json'),(json.dumps(intended,sort_keys=True)+'\n').encode())
                try:req,raw,status=rpc_call(method,params,ident)
                except Exception as exc:
                    _write(evidence_dir/(basename+'-response.raw'),('transport-error:'+type(exc).__name__+':'+str(exc)).encode())
                    _write(evidence_dir/(basename+'-http-status.txt'),b'0\n')
                    raise Stop('T472_RPC_READ_FAILED:'+key) from None
                _write(evidence_dir/(basename+'-response.raw'),str(raw).encode())
                _write(evidence_dir/(basename+'-http-status.txt'),(str(status)+'\n').encode())
                _write(evidence_dir/(basename+'-observed-request.json'),(json.dumps(req,sort_keys=True)+'\n').encode())
                if type(status) is not int or status!=200: raise Stop('T472_RPC_HTTP_STATUS_INVALID:'+key)
                if req!={'jsonrpc':'2.0','id':ident,'method':method,'params':params}: raise Stop('T472_RPC_REQUEST_BINDING_INVALID:'+key)
                response=json.loads(raw)
                if not isinstance(response,dict) or response.get('jsonrpc')!='2.0' or type(response.get('id')) is not int or response['id']!=ident or 'error' in response or response.get('result')!=expected[key]:
                    raise Stop('T472_RPC_RESPONSE_INVALID:'+key)
                proof_key={'chainId':'eth_chainId','nonce-latest':'eth_getTransactionCount','nonce-pending':'eth_getTransactionCountpending','balance':'eth_getBalance'}[key]
                records[proof_key]={'request':req,'response_raw':raw,'http_status':status}
                requests.append({'method':method,'params':params,'id':ident})
        except Stop: raise
        except Exception: raise Stop('T472_RPC_READ_FAILED') from None
        captured=clock()
        try:
            acquired=datetime.fromisoformat(str(lock_acquired_utc).replace('Z','+00:00'))
            captured_dt=datetime.fromisoformat(str(captured).replace('Z','+00:00'))
            if acquired.tzinfo is None or captured_dt.tzinfo is None or captured_dt.astimezone(timezone.utc)<=acquired.astimezone(timezone.utc): raise ValueError()
            def epoch_ns(dt):
                utc=dt.astimezone(timezone.utc)
                return int(utc.timestamp())*1_000_000_000+utc.microsecond*1_000
            acquired_ns=epoch_ns(acquired);captured_ns=epoch_ns(captured_dt)
            if captured_ns<=acquired_ns: raise ValueError()
            captured_monotonic_ns=time.monotonic_ns()
            if captured_monotonic_ns<=lock_acquired_monotonic_ns: raise ValueError()
            age=(captured_dt.astimezone(timezone.utc)-acquired.astimezone(timezone.utc)).total_seconds()
            if age>120: raise ValueError()
        except Exception: raise Stop('T472_CAPTURE_TIME_INVALID') from None
        try: absence=nw._check_t472_live_out_absent(live_out_dir)
        except nw.GateError as exc: raise Stop(str(exc)) from None
        absence_doc={'schema':nw.T472_LIVE_OUT_ABSENCE_SCHEMA,'authorized_live_out_dir':str(LIVE_OUT),'checked_live_out_dir':str(live_out_dir),
            'test_only':bool(getattr(lock,'test_only',False)),'observed_utc_ns':time.time_ns(),'filenames':['final-sign-gate.json','submit-audit.jsonl'],'results':absence}
        absence_raw=(json.dumps(absence_doc,sort_keys=True,indent=2)+'\n').encode();_write(evidence_dir/'live-out-absence-observation.json',absence_raw)
        recon={'captured_utc':captured,'captured_utc_ns':captured_ns,'captured_monotonic_ns':captured_monotonic_ns,
               'lock_acquired_utc':lock_acquired_utc,'lock_acquired_utc_ns':acquired_ns,
               'lock_acquired_monotonic_ns':lock_acquired_monotonic_ns,'lock_acquired_source':lock_acquired_source,
               'submit_audit_exists':False,'requests':requests,**records}
        recon_raw=(json.dumps(recon,sort_keys=True,indent=2)+'\n').encode();_write(evidence_dir/'readonly-reconciliation.json',recon_raw)
        artifacts={'failure':{'path':str((evidence_dir/'original-failure-report.md').resolve()),'sha256':nw.sha256(failure_raw)},
                   'readonly_reconcile':{'path':str((evidence_dir/'readonly-reconciliation.json').resolve()),'sha256':nw.sha256(recon_raw)},
                   'live_out_absence':{'path':str((evidence_dir/'live-out-absence-observation.json').resolve()),'sha256':nw.sha256(absence_raw)},
                   'stop_union':{'path':str((evidence_dir/'stop-union-observation.json').resolve()),'sha256':nw.sha256(stop_raw)}}
        proof={'schema':nw.T472_NOT_SUBMITTED_PROOF_SCHEMA,'test_only':bool(getattr(lock,'test_only',False)),
          'authorized_live_out_dir':str(LIVE_OUT),'checked_live_out_dir':str(live_out_dir),'reservation_id':nw.T472_NOT_SUBMITTED_RESERVATION,
          'nonce_latest':319,'nonce_pending':319,'balance_before_wei':1_798_090_000_727_195,'balance_after_wei':1_798_090_000_727_195,
          'signer_constructed':True,'key_read_state':True,'signing_invoked':False,'signed_transaction_returned':False,
          'submit_audit_present':False,'onchain_trace_present':False,'failure_code':nw.T472_FAILURE,
          'lock_acquired_utc':lock_acquired_utc,'lock_acquired_source':lock_acquired_source,'artifacts':artifacts}
        proof['evidence_sha256']=nw.sha256(nw.canonical_json(proof));_write(evidence_dir/'not-submitted-evidence.json',(json.dumps(proof,sort_keys=True,indent=2)+'\n').encode())
        if ledger.read_bytes()!=initial: raise Stop('T472_LEDGER_CHANGED_DURING_RECONCILIATION')
        try:nw._check_t472_live_out_absent(live_out_dir)
        except nw.GateError as exc:raise Stop(str(exc)) from None
        event=nw.NativeWeiLedger(ledger).append_t472_final_sign_boundary_once(proof,lock_token=lock,live_out_dir=live_out_dir)
        rows,state=nw.NativeWeiLedger(ledger)._load()
        if (len(rows),rows[-1]['seq'],rows[-1]['event'],state['next_nonce'],state['envelope_spent_wei'],state['unknown'])!=(9,8,'not_submitted',319,70_145_101_650_000,False): raise Stop('T472_POST_APPEND_STATE_MISMATCH')
        result={'event_sha256':event['event_sha256'],'post_state':{'next_nonce':state['next_nonce'],'envelope_spent_wei':state['envelope_spent_wei'],'unknown':state['unknown']}}
        _write(evidence_dir/'append-result.json',(json.dumps(result,sort_keys=True,indent=2)+'\n').encode());os.chmod(evidence_dir,0o500)
        return {'status':'APPENDED_ONCE','event_sha256':event['event_sha256'],'evidence_dir':str(evidence_dir)}

def main(argv=None)->int:
    p=argparse.ArgumentParser()
    p.add_argument('--i-have-current-t472-terminal-append-approval',action='store_true',required=True)
    a=p.parse_args(argv)
    try:
        result=append_once(ledger=LEDGER,lock_factory=lambda:nw.WalletLock(LOCK),evidence_dir=EVIDENCE_DIR)
        print(json.dumps(result,sort_keys=True));return 0
    except Exception as e: print('STOP:'+type(e).__name__+':'+str(e));return 2
if __name__=='__main__':raise SystemExit(main())
