from pathlib import Path
import os,stat,fcntl,json,hashlib,base64,datetime
root=Path('/data2/liq-research-scope');fd=os.open(root/'carry.lock',os.O_RDONLY|os.O_NOFOLLOW)
with os.fdopen(fd,'rb') as lock:
 fcntl.flock(lock.fileno(),fcntl.LOCK_SH|fcntl.LOCK_NB)
 paths=['/data2/liq-t622-prepared-20261016T213730Z/bootstrap_first_init.py','/data2/liq-t622-prepared-20261016T213730Z/stage_payload.py','/data2/liq-t622-prepared-20261016T213730Z/research-payload.tar','/data2/liq-t600-source143-trace-20261016T204000Z/collector_t618.py','/data2/liq-t600-source143-trace-20261016T204000Z/request-package/REQUEST-INDEX.json','/data2/liq-t578-final-call-fixed20-20261016T190438Z/accounting.jsonl','/data2/liq-research-scope/proofs/t578-scope-inactive.json','/data2/liq-research-scope/carry.jsonl']
 files=[]
 for name in paths:
  p=Path(name);s=p.lstat()
  if not stat.S_ISREG(s.st_mode) or stat.S_ISLNK(s.st_mode):raise RuntimeError('STOP_NONREGULAR_OR_LINK:'+name)
  h=hashlib.sha256();data=b'';small=name in paths[-2:]
  if small and s.st_size>16384:raise RuntimeError('STOP_PROOF_OR_GENESIS_TOO_BIG')
  ffd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW)
  with os.fdopen(ffd,'rb') as f:
   for chunk in iter(lambda:f.read(65536),b''):
    h.update(chunk)
    if small:data+=chunk
  after=p.stat();d={'path':name,'mode':oct(stat.S_IMODE(s.st_mode)),'bytes':s.st_size,'sha256':h.hexdigest(),'stable_metadata':(s.st_ino,s.st_mtime_ns,s.st_size)==(after.st_ino,after.st_mtime_ns,after.st_size)}
  if small:d['raw_base64']=base64.b64encode(data).decode()
  files.append(d)
 print(json.dumps({'captured_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'files':files,'rpc_count':0,'writes':0,'scope_mode':oct(stat.S_IMODE(root.stat().st_mode)),'proof_dir_mode':oct(stat.S_IMODE((root/'proofs').stat().st_mode))},ensure_ascii=False,sort_keys=True))
