import os,stat,fcntl,json,hashlib,tarfile,io
ROOT='/data2/liq-t640-source143-custom-trace-20261016T225217Z'
rows=[];blobs={};missing=[]
def read_regular(path,cap):
 parents=path.split('/')[:-1];cur='/'
 for part in parents:
  if not part:continue
  cur=os.path.join(cur,part)
  if os.path.islink(cur):raise RuntimeError('symlink_parent')
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
 try:
  a=os.fstat(fd)
  if not stat.S_ISREG(a.st_mode) or a.st_size>cap:raise RuntimeError('not_regular_or_cap')
  b=b''
  while len(b)<a.st_size:
   z=os.read(fd,a.st_size-len(b))
   if not z:raise RuntimeError('partial_read')
   b+=z
  f=os.fstat(fd)
  if (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns)!=(f.st_dev,f.st_ino,f.st_size,f.st_mtime_ns):raise RuntimeError('changed')
  return b
 finally:os.close(fd)
for seq,ident,method in [(5687,6310,'eth_chainId'),(5688,6311,'eth_getBlockByNumber'),(5689,6312,'eth_syncing'),(5690,6313,'debug_traceCall'),(5691,6314,'eth_getBlockByNumber')]:
 for kind in ['requests','responses']:
  n='raw/'+kind+'/'+str(seq)+'-'+str(ident)+'-'+method+'.json'
  try:b=read_regular(ROOT+'/'+n,16*1024*1024)
  except FileNotFoundError:missing.append(n);continue
  blobs[n]=b
lf=os.open('/data2/liq-research-scope/carry.lock',os.O_RDONLY|os.O_NOFOLLOW)
try:
 if not stat.S_ISREG(os.fstat(lf).st_mode):raise RuntimeError('lock_not_regular')
 fcntl.flock(lf,fcntl.LOCK_SH|fcntl.LOCK_NB)
 blobs['carry-after.jsonl']=read_regular('/data2/liq-research-scope/carry.jsonl',1048576)
finally:os.close(lf)
blobs['approval.json']=read_regular('/data2/liq-research-scope/approvals/T640-execution-approval.json',3359)
if hashlib.sha256(blobs['approval.json']).hexdigest()!='3dd766534a0882438ca9aa0c4da626f41d7651cc0b08e8065ad9897a048806fe':raise RuntimeError('approval_sha')
for name,b in blobs.items():rows.append({'path':name,'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()})
meta={'files':rows,'missing_unattempted_or_not_written':missing,'carry_rows':len(blobs['carry-after.jsonl'].splitlines()),'read_only_no_RPC':True}
blobs['READBACK-MANIFEST.json']=(json.dumps(meta,sort_keys=True,indent=2)+'\n').encode()
import sys
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',format=tarfile.USTAR_FORMAT) as t:
 for name,b in blobs.items():
  q=tarfile.TarInfo(name);q.size=len(b);q.mode=0o600;t.addfile(q,io.BytesIO(b))
