"""One-shot, read-only reconciler and narrow terminal appender for T273."""
from __future__ import annotations
import hashlib, json, os, stat, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path
import native_wei as nw

ROOT=Path(__file__).resolve().parent
LEDGER=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')
LOCK=Path('/home/ubuntu/ohio_research/probe-wallet.lock')
EVIDENCE_DIR=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence')
LIVE_OUT=Path('/home/ubuntu/ohio_research/rh-smoke-t273-20261016T000000Z/execution/live-out-001')
FAILURE=ROOT/'test-fixtures/original-failure/REPORT-T273-LIVE-001.md'
FAILURE_SHA='b31e3a361b0421f377b49e5561c8684f36301d0c592aeeb4d6e3b9c39d6ed59f'
LEDGER_BEFORE_SHA='caece7c1b68b6c6aa73c36eb3b694822207d99c5154d7671960765a0b2fea234'
RPC_URL='http://172.31.20.134:8547'
USER_AGENT='rh-t273-terminal-reconcile/1.0'
METHODS=(('eth_chainId',[]),('eth_getTransactionCount',[nw.EOA,'latest']),
         ('eth_getTransactionCount',[nw.EOA,'pending']),('eth_getBalance',[nw.EOA,'latest']))

class Stop(RuntimeError): pass

def _write0400(path:Path,data:bytes)->None:
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o400)
    with os.fdopen(fd,'wb') as f:
        f.write(data);f.flush();os.fsync(f.fileno())
    os.chmod(path,0o400)

def _rpc(method:str,params:list,ident:int)->tuple[dict,str,int]:
    request={'jsonrpc':'2.0','id':ident,'method':method,'params':params}
    body=json.dumps(request,separators=(',',':')).encode()
    req=urllib.request.Request(RPC_URL,data=body,headers={'Content-Type':'application/json','User-Agent':USER_AGENT},method='POST')
    try:
        with urllib.request.urlopen(req,timeout=3) as response:return request,response.read(1024*1024+1).decode(),response.status
    except urllib.error.HTTPError as e:return request,e.read(1024*1024+1).decode(errors='replace'),e.code
    except Exception as e:raise Stop('READONLY_RPC_FAILED:'+type(e).__name__) from None

def _check_ledger(path:Path)->tuple[bytes,dict]:
    try:
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or path.is_symlink():raise Stop('LEDGER_NOT_REGULAR')
        raw=path.read_bytes()
    except OSError:raise Stop('LEDGER_READ_FAILED') from None
    if nw.sha256(raw)!=LEDGER_BEFORE_SHA:raise Stop('LEDGER_SHA_DRIFT')
    _,state=nw.NativeWeiLedger(path)._load(allow_pending=True)
    target=nw.NOT_SUBMITTED_RESERVATION
    if state['next_nonce']!=319 or state['envelope_spent_wei']!=79505101650000 or state['unknown_reservations']!=[target]:raise Stop('LEDGER_STATE_DRIFT')
    r=state['pending_reservations'].get(target)
    if not r or r.get('nonce')!=319 or r.get('max_cost_wei')!=9360000000000:raise Stop('TARGET_RESERVATION_DRIFT')
    return raw,state

def _read_call(rpc_call,method:str,params:list,ident:int,name:str,out:Path)->tuple[dict,dict]:
    request,raw,status=rpc_call(method,params,ident)
    _write0400(out/(name+'.request.json'),(json.dumps(request,sort_keys=True)+'\n').encode())
    _write0400(out/(name+'.response.raw'),raw.encode())
    try:response=json.loads(raw)
    except Exception:raise Stop('RPC_RESPONSE_JSON_INVALID:'+name) from None
    if status!=200 or response.get('id')!=ident or response.get('error') is not None or 'result' not in response:raise Stop('RPC_RESPONSE_INVALID:'+name)
    return request,{'request':request,'response_raw':raw,'http_status':status}

def reconcile_and_append_once(*,ledger:Path,lock_factory,rpc_call,evidence_dir:Path,
                              live_out:Path,failure:Path,expected_ledger_sha:str=LEDGER_BEFORE_SHA)->dict:
    with lock_factory() as lock:
        if not getattr(lock,'held',False):raise Stop('WALLET_LOCK_NOT_HELD')
        if ledger!=LEDGER:raise Stop('LEDGER_PATH_NOT_CANONICAL')
        if evidence_dir!=EVIDENCE_DIR:raise Stop('EVIDENCE_PATH_NOT_CANONICAL')
        if live_out!=LIVE_OUT:raise Stop('LIVE_OUT_PATH_NOT_CANONICAL')
        if nw.sha256(failure.read_bytes())!=FAILURE_SHA:raise Stop('FAILURE_EVIDENCE_SHA_DRIFT')
        try:
            out_stat=live_out.lstat()
            if not stat.S_ISDIR(out_stat.st_mode) or live_out.is_symlink():raise Stop('LIVE_OUT_NOT_REGULAR_DIRECTORY')
        except OSError:raise Stop('LIVE_OUT_MISSING_UNKNOWN') from None
        try:(live_out/'submit-audit.jsonl').lstat()
        except FileNotFoundError:pass
        except OSError:raise Stop('SUBMIT_AUDIT_STATE_UNKNOWN') from None
        else:raise Stop('SUBMIT_AUDIT_PRESENT')
        before,state=_check_ledger(ledger)
        if nw.sha256(before)!=expected_ledger_sha:raise Stop('LEDGER_SHA_DRIFT')
        try:evidence_dir.mkdir(mode=0o700)
        except OSError:raise Stop('EVIDENCE_DIRECTORY_EXISTS_OR_UNAVAILABLE') from None
        failure_copy=evidence_dir/'original-failure-report.md'
        try:
            failure_bytes=failure.read_bytes()
            if nw.sha256(failure_bytes)!=FAILURE_SHA:raise Stop('FAILURE_EVIDENCE_SHA_DRIFT')
            _write0400(failure_copy,failure_bytes)
            if nw.sha256(failure_copy.read_bytes())!=FAILURE_SHA:raise Stop('COPIED_FAILURE_EVIDENCE_SHA_MISMATCH')
        except OSError:raise Stop('FAILURE_EVIDENCE_COPY_FAILED') from None
        records={};ident=1
        for method,params in METHODS:
            name='rpc-%02d-%s'%(ident,method.replace('eth_',''))
            request,record=_read_call(rpc_call,method,params,ident,name,evidence_dir)
            records[method+('pending' if params and params[-1]=='pending' else '')]=record
            ident+=1
        try:
            chain=nw.parse_hex(json.loads(records['eth_chainId']['response_raw'])['result'])
            latest=nw.parse_hex(json.loads(records['eth_getTransactionCount']['response_raw'])['result'])
            pending=nw.parse_hex(json.loads(records['eth_getTransactionCountpending']['response_raw'])['result'])
            balance=nw.parse_hex(json.loads(records['eth_getBalance']['response_raw'])['result'])
        except Exception:raise Stop('RPC_RECONCILIATION_FIELDS_INVALID') from None
        if chain!=4663 or latest!=319 or pending!=latest or balance!=1798090000727195:raise Stop('LIVE_RECONCILIATION_MISMATCH')
        if latest!=state['next_nonce'] or pending!=state['next_nonce']:raise Stop('LEDGER_CHAIN_NONCE_MISMATCH')
        failure_text=failure.read_text()
        if 'SIGN_FAILED_REDACTED' not in failure_text or 'submit-audit.jsonl' not in failure_text:raise Stop('ORIGINAL_FAILURE_EVIDENCE_INVALID')
        summary={'schema':'rh-t273-readonly-reconciliation/v1','captured_utc':datetime.now(timezone.utc).isoformat(),
                 'chain_id':chain,'nonce_latest':latest,'nonce_pending':pending,'balance_wei':balance,
                 'submit_audit_exists':False,'reservation_id':nw.NOT_SUBMITTED_RESERVATION,
                 'prior_ledger_sha256':nw.sha256(before),**records}
        summary_path=evidence_dir/'readonly-reconciliation.json'
        _write0400(summary_path,(json.dumps(summary,sort_keys=True,indent=2)+'\n').encode())
        evidence={'schema':nw.NOT_SUBMITTED_PROOF_SCHEMA,'reservation_id':nw.NOT_SUBMITTED_RESERVATION,
                  'nonce_latest':latest,'nonce_pending':pending,'balance_before_wei':1798090000727195,
                  'balance_after_wei':balance,'submit_audit_present':False,'onchain_trace_present':False,
                  'failure_code':'SIGN_FAILED_REDACTED',
                  'artifacts':{'failure':{'path':str(failure_copy.resolve()),'sha256':FAILURE_SHA},
                               'readonly_reconcile':{'path':str(summary_path.resolve()),'sha256':nw.sha256(summary_path.read_bytes())}}}
        evidence['evidence_sha256']=nw.sha256(nw.canonical_json(evidence))
        proof_path=evidence_dir/'not-submitted-evidence.json'
        _write0400(proof_path,(json.dumps(evidence,sort_keys=True,indent=2)+'\n').encode())
        try:(live_out/'submit-audit.jsonl').lstat()
        except FileNotFoundError:pass
        except OSError:raise Stop('SUBMIT_AUDIT_STATE_UNKNOWN') from None
        else:raise Stop('SUBMIT_AUDIT_PRESENT')
        if nw.sha256(ledger.read_bytes())!=expected_ledger_sha:raise Stop('LEDGER_CHANGED_BEFORE_APPEND')
        event=nw.NativeWeiLedger(ledger).append_not_submitted(evidence,lock_token=lock)
        after=ledger.read_bytes()
        if not after.startswith(before) or after.count(b'\n')!=6:raise Stop('LEDGER_APPEND_NOT_SINGLE')
        events,final=nw.NativeWeiLedger(ledger)._load()
        if (final['next_nonce'],final['envelope_spent_wei'],final['day_spent_wei'].get('2026-10-16',0),
            final['unknown'],final['pending_reservations'],events[-1]['event'],events[-1]['seq'])!=(319,70145101650000,0,False,{},'not_submitted',5):
            raise Stop('LEDGER_POST_APPEND_ASSERTION_FAILED')
        os.chmod(evidence_dir,0o700)
        _write0400(evidence_dir/'append-result.json',(json.dumps({'event_sha256':event['event_sha256'],'post_state':{'next_nonce':319,'envelope_spent_wei':final['envelope_spent_wei'],'unknown':final['unknown']}},sort_keys=True,indent=2)+'\n').encode())
        os.chmod(evidence_dir,0o500)
        return {'status':'APPENDED_ONCE','event_sha256':event['event_sha256'],'evidence_dir':str(evidence_dir)}

def main()->int:
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--i-have-current-t273-terminal-append-approval',action='store_true',required=True)
    args=parser.parse_args()
    try:
        result=reconcile_and_append_once(ledger=LEDGER,lock_factory=lambda:nw.WalletLock(LOCK),rpc_call=_rpc,
            evidence_dir=EVIDENCE_DIR,live_out=LIVE_OUT,failure=FAILURE)
        print(json.dumps(result,sort_keys=True));return 0
    except Exception as e:
        print('STOP:'+str(e));return 2

if __name__=='__main__':raise SystemExit(main())
