import os,json,stat,fcntl,hashlib,subprocess,datetime
from pathlib import Path
result={'schema':'T616-file-only-snapshot/v1','captured_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rpc_count':0,'mutations':0,'snapshot_is_not_execution_approval':True}
result['known_old_writer_ps']=subprocess.run(['/bin/ps','-p','1985455','-o','pid=,ppid=,stat=,comm=,lstart='],capture_output=True,text=True).stdout[:2000]
paths=['/data2/liq-t578-final-call-fixed20-20261016T190438Z/accounting.jsonl','/data2/liq-research-scope/carry.lock','/data2/liq-research-scope/carry.jsonl','/data2/liq-research-scope/proofs/t578-scope-inactive.json']
lock=None
try:
 try:
  lock=os.open(paths[1],os.O_RDONLY|os.O_NOFOLLOW);fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB);result['shared_read_lock']='HELD_EXISTING_ONLY'
 except FileNotFoundError:result['shared_read_lock']='MISSING_NOT_CREATED'
 except BlockingIOError:result['shared_read_lock']='BUSY_NO_WAIT'
 result['files']=[]
 for name in paths:
  p=Path(name);d={'path':name}
  try:
   st=p.lstat();d.update(mode=oct(stat.S_IMODE(st.st_mode)),uid=st.st_uid,bytes=st.st_size,mtime_ns=st.st_mtime_ns,regular=stat.S_ISREG(st.st_mode),symlink=stat.S_ISLNK(st.st_mode))
   if not d['regular'] or d['symlink']:d['decision']='STOP_UNSAFE_FILE'
   elif name.endswith('.jsonl') and result.get('shared_read_lock') not in ('BUSY_NO_WAIT',):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW);digest=hashlib.sha256();tail=b''
    with os.fdopen(fd,'rb') as f:
     while True:
      chunk=f.read(65536)
      if not chunk:break
      digest.update(chunk);tail=(tail+chunk)[-2048:]
    after=p.stat();d.update(sha256=digest.hexdigest(),tail_last2048=tail.decode('utf-8','replace'),complete_lf=tail.endswith(b'\n'),stable_metadata=(st.st_ino,st.st_size,st.st_mtime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns))
   elif name.endswith('.json') and st.st_size<=16384:
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:raw=f.read(16384)
    proof=json.loads(raw);d.update(sha256=hashlib.sha256(raw).hexdigest(),proof_fields={k:proof.get(k) for k in ('status','known_old_research_writers_stopped','accounting_sha256','counters','captured_utc')})
  except FileNotFoundError:d['status']='MISSING_NOT_EMPTY_NOT_INITIALIZED'
  result['files'].append(d)
 result['scope_limit']='Known PID absence and stable file hashes do not prove unknown writers stopped; latest carry/hash-chain and Tier1 prior-scope ownership must be independently confirmed. Missing lock/genesis/proof requires STOP, no automatic creation.'
 print(json.dumps(result,ensure_ascii=False,sort_keys=True))
finally:
 if lock is not None:os.close(lock)
