#!/usr/bin/env python3
"""Offline by default. Explicit future --prepare-first-init uses fixed AMD probes and paths."""
import argparse, datetime, fcntl, hashlib, json, os, stat, subprocess, sys
from pathlib import Path
DATA2=Path('/data2')
ROOT=Path('/data2/liq-research-scope'); LEGACY=Path('/data2/liq-t578-final-call-fixed20-20261016T190438Z/accounting.jsonl')
ACCOUNTING_SHA='531942dcb1663a501eb3b742da52712892a658a7bb856382ea07ae932f71af57'
COUNTERS={'logical':6282,'raw_seq':5659,'payload_bytes':3571161}
SCOPES=('t578-fixed20-final-calldata-ethcall-20261016T190438Z.scope','t569-fixed20-sim-start-path-only-20261016T184234Z-v3.scope')
PIDS=('1985455','1856303')
def sha(b): return hashlib.sha256(b).hexdigest()
def canonical(x): return json.dumps(x,sort_keys=True,separators=(',',':')).encode()
def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def known_facts():
    """No provider/command CLI input. Production argv are fixed literals here."""
    scopes=[]
    for unit in SCOPES:
        r=subprocess.run(['systemctl','--user','show',unit,'--no-pager','--property=LoadState,ActiveState,SubState'],capture_output=True,text=True,check=False)
        scopes.append({'unit':unit,'rc':r.returncode,'stdout':r.stdout,'stderr':r.stderr})
    pids=[]
    for pid in PIDS:
        r=subprocess.run(['ps','-p',pid,'-o','pid='],capture_output=True,text=True,check=False)
        pids.append({'pid':pid,'rc':r.returncode,'stdout':r.stdout,'stderr':r.stderr})
    return {'observed_utc':now(),'scopes':scopes,'pids':pids}
def validate_facts(f):
    def scope_ok(x,u):
        props={}
        for line in x['stdout'].splitlines():
            if '=' not in line: raise RuntimeError('known_scope_property_parse_failed')
            k,v=line.split('=',1); props[k]=v
        return x['unit']==u and x['rc']==0 and x['stderr']=='' and props=={'LoadState':'not-found','ActiveState':'inactive','SubState':'dead'}
    if len(f['scopes'])!=2 or any(not scope_ok(x,u) for x,u in zip(f['scopes'],SCOPES)): raise RuntimeError('known_scope_not_closed')
    if len(f['pids'])!=2 or any(x['pid']!=p or x['rc']!=1 or x['stdout']!='' or x['stderr']!='' for x,p in zip(f['pids'],PIDS)): raise RuntimeError('known_pid_still_present_or_probe_failed')
def legacy_check(path):
    for parent in reversed(path.parents):
        if str(parent)=='/': continue
        if parent.is_symlink(): raise RuntimeError('legacy_parent_symlink_refused')
        if not parent.is_dir(): raise RuntimeError('legacy_parent_missing_or_not_directory')
    if path.is_symlink(): raise RuntimeError('legacy_symlink_refused')
    st=path.stat()
    if not stat.S_ISREG(st.st_mode): raise RuntimeError('legacy_not_regular')
    h=hashlib.sha256(); tail=b''
    with path.open('rb') as f:
        before=os.fstat(f.fileno())
        while True:
            b=f.read(1024*1024)
            if not b: break
            h.update(b); tail=b[-1:]
        after=os.fstat(f.fileno())
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns): raise RuntimeError('legacy_metadata_changed_during_read')
    if h.hexdigest()!=ACCOUNTING_SHA or tail!=b'\n': raise RuntimeError('legacy_sha_or_eof_advanced')
    return {'sha256':h.hexdigest(),'counters':dict(COUNTERS),'bytes':st.st_size}
def write_exclusive(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.fchmod(fd,0o600)
    with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
def prepare():
    """Production path has no facts/provider/paths parameters; tests patch module constants."""
    if DATA2.is_symlink() or not DATA2.is_dir(): raise RuntimeError('data2_parent_invalid')
    if ROOT.exists() or ROOT.is_symlink(): raise RuntimeError('scope_exists_refused')
    pre_old=legacy_check(LEGACY); pre=known_facts(); validate_facts(pre)
    if pre_old.get('sha256')!=ACCOUNTING_SHA or pre_old.get('counters')!=COUNTERS: raise RuntimeError('legacy_sha_or_counter_mismatch')
    ROOT.mkdir(mode=0o700)
    if stat.S_IMODE(ROOT.stat().st_mode)!=0o700: raise RuntimeError('scope_mode_wrong')
    lock=ROOT/'carry.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600); os.fchmod(fd,0o600)
    with os.fdopen(fd,'r+b') as lf:
        fcntl.flock(lf,fcntl.LOCK_EX|fcntl.LOCK_NB); lock_acquired=now()
        locked=known_facts(); lock_legacy=None; lock_error=None
        try: lock_legacy=legacy_check(LEGACY)
        except Exception as e: lock_error=str(e)
        observations={'schema':'T624-bootstrap-observations/v1','prelock':{'legacy':pre_old,'facts':pre},'lock_acquired_utc':lock_acquired,'locked':{'legacy':lock_legacy,'legacy_error':lock_error,'facts':locked}}
        write_exclusive(ROOT/'init-observations.json',canonical(observations)+b'\n')
        if lock_error: raise RuntimeError('legacy_changed_under_lock:'+lock_error)
        if lock_legacy!=pre_old or lock_legacy.get('sha256')!=ACCOUNTING_SHA or lock_legacy.get('counters')!=COUNTERS: raise RuntimeError('legacy_changed_under_lock')
        validate_facts(locked)
        proof={'schema':'T578-known-scope-inactive/v1','observed_utc':locked['observed_utc'],'lock_acquired_utc':lock_acquired,'observation_phase':'fresh_queries_taken_while_carry_lock_exclusive','authority_basis':'T1K: 本级此后未授权任何该历史scope写者','status':'INACTIVE','known_old_research_writers_stopped':True,'scope_evidence':locked['scopes'],'pid_evidence':locked['pids'],'accounting_sha256':lock_legacy['sha256'],'counters':lock_legacy['counters'],'scope_limit':'only the two named historical scopes; unknown writers not assessed'}
        proofdir=ROOT/'proofs'; proofdir.mkdir(mode=0o700)
        write_exclusive(proofdir/'t578-scope-inactive.json',canonical(proof)+b'\n')
        g={'kind':'genesis','prev_sha256':None,'source_accounting_sha256':lock_legacy['sha256'],'counters':lock_legacy['counters']}; g['row_sha256']=sha(canonical(g))
        carry=ROOT/'carry.jsonl'; write_exclusive(carry,canonical(g)+b'\n')
        if sha(carry.read_bytes().rstrip(b'\n'))!=sha(canonical(g)): raise RuntimeError('genesis_reread_mismatch')
        return {'proof_sha256':sha((proofdir/'t578-scope-inactive.json').read_bytes()),'genesis_row_sha256':g['row_sha256'],'old':lock_legacy,'lock_observed_utc':locked['observed_utc']}
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--prepare-first-init',action='store_true'); a=ap.parse_args()
    if not a.prepare_first_init: ap.print_help(); return 0
    try: print(json.dumps(prepare(),sort_keys=True)); return 0
    except Exception as e: print('STOP:'+str(e),file=sys.stderr); return 2
if __name__=='__main__': raise SystemExit(main())
