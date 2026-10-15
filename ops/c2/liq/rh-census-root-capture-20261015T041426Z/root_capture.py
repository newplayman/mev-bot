#!/usr/bin/env python3
"""ROOT capture-only adapter: R2 had no __main__. No decoded-profit verdicts."""
import os,sys,time,json,hashlib,signal,sqlite3,shutil,resource,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parent
RUN=ROOT.parent/'run'
RUN.mkdir(exist_ok=False)
os.environ['TMPDIR']=str(RUN/'tmp');(RUN/'tmp').mkdir()
os.environ['PYTHONDONTWRITEBYTECODE']='1'
meta=json.loads((ROOT/'root-manifest.json').read_text())
for name,d in meta['files'].items():
 assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==d['sha256'],name
assert str(ROOT).startswith('/data2/liq-rh-census-')
mem={r.split(':',1)[0]:int(r.split()[1]) for r in Path('/proc/meminfo').read_text().splitlines() if len(r.split())>=2 and r.split()[1].isdigit()}
assert mem['MemAvailable']>=4*1024*1024,mem.get('MemAvailable')
assert shutil.disk_usage(ROOT).used/shutil.disk_usage(ROOT).total<.85
resource.setrlimit(resource.RLIMIT_AS,(4*1024**3,4*1024**3))
os.nice(10)
Path('/proc/self/oom_score_adj').write_text('1000')
assert Path('/proc/self/oom_score_adj').read_text().strip()=='1000'
identity={'pid':os.getpid(),'ppid':os.getppid(),'startticks':Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19],'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'utc':time.time(),'manifest_sha256':hashlib.sha256((ROOT/'root-manifest.json').read_bytes()).hexdigest(),'RLIMIT_AS':resource.getrlimit(resource.RLIMIT_AS),'nice':os.nice(0),'oom_score_adj':1000}
(RUN/'identity.json').write_text(json.dumps(identity,indent=2))
# Preserve SQLite journals; never auto-remove them during research commits.
_original_connect=sqlite3.connect
def persistent_connect(*args,**kwargs):
 c=_original_connect(*args,**kwargs);c.execute('PRAGMA journal_mode=PERSIST');return c
sqlite3.connect=persistent_connect
import safe_rpc_client as rpcmod
import rh_census_engine as engmod
class CaptureStop(BaseException):pass
class RestrictedClient(rpcmod.SafeRpcClient):
 def call(self,method,params,timeout=30):
  if time.time()>=self.deadline_ts:raise CaptureStop('ABSOLUTE_DEADLINE')
  du=shutil.disk_usage(RUN)
  if du.used/du.total>=.85:raise CaptureStop('DISK_85_PERCENT')
  if method not in {'eth_chainId','eth_syncing','eth_blockNumber','eth_getBlockByNumber','eth_getLogs','eth_getBlockReceipts'}:raise CaptureStop('METHOD_OUTSIDE_CAPTURE_STAGE')
  try:
   result=super().call(method,params,timeout=min(timeout,max(.1,self.deadline_ts-time.time())))
   if method in {'eth_getLogs','eth_getBlockReceipts'} and not isinstance(result,list):raise ValueError('EXPECTED_LIST')
   if method=='eth_getLogs':
    lo=int(params[0]['fromBlock'],16);hi=int(params[0]['toBlock'],16)
    for log in result:
     assert isinstance(log,dict) and log.get('removed') is False,'LOG_REMOVED_OR_UNKNOWN'
     for k,size in [('blockHash',66),('transactionHash',66),('address',42)]:assert isinstance(log.get(k),str) and len(log[k])==size,k
     for k in ['blockNumber','transactionIndex','logIndex']:assert isinstance(log.get(k),str) and log[k].startswith('0x'),k
     assert lo<=int(log['blockNumber'],16)<=hi,'LOG_OUTSIDE_RANGE'
     assert log.get('topics') and log['topics'][0].lower() in engmod.ALL_SWAP_TOPICS,'TOPIC'
   return result
  except rpcmod.ResponseBodyLimitExceeded:raise
  except Exception as e:raise CaptureStop(type(e).__name__+':'+str(e)) from e
engmod.SafeRpcClient=RestrictedClient
end=rpcmod.ABSOLUTE_DEADLINE_TS
def stop(sig,frame):raise CaptureStop('WALL_OR_EXTERNAL_STOP')
signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGALRM,stop)
engine=None;rc=1;stage='INIT';reason=None
try:
 engine=engmod.SafeCensusEngine(str(RUN),registry_file=str(ROOT/'native40_registry_subset.json'))
 # Override engine's soft handlers with a hard absolute wall bound; finally always snapshots.
 signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop);signal.setitimer(signal.ITIMER_REAL,max(.001,end-time.time()))
 stage='LOCATE_24H';a,b,st,et=engine.locate_window(24)
 db=sqlite3.connect(engine.db_path);w=db.execute('SELECT target_start_ts,prev_ts,start_ts FROM scan_window_meta WHERE id=1').fetchone();db.close();assert w[1]<w[0]<=w[2],('WINDOW_BOUNDARY',w)
 stage='LOG_SCAN';engine.scan_logs(a,b,chunk_size=500)
 assert not engine.find_scan_holes(a,b),'UNSCANNED_HOLES'
 stage='CANDIDATE_AGGREGATE';engine.aggregate_candidates();engine.emit_snapshot()
 # Capture full receipts and headers per candidate block. Analysis is a separate offline job.
 db=sqlite3.connect(engine.db_path);db.execute('CREATE TABLE IF NOT EXISTS root_receipt_capture(block_number INTEGER PRIMARY KEY, block_hash TEXT, receipt_count INTEGER, captured_ts REAL)');db.commit()
 blocks=db.execute('SELECT DISTINCT block_number FROM candidates ORDER BY block_number').fetchall()
 for (n,) in blocks:
  stage='RECEIPT_CAPTURE';engine.check_safety_fuses();engine._maybe_emit_snapshot()
  head=engine.rpc.call('eth_getBlockByNumber',[hex(n),False]);assert int(head['number'],16)==n
  receipts=engine.rpc.call('eth_getBlockReceipts',[hex(n)])
  hashes=head['transactions'];assert len(receipts)==len(hashes),'INCOMPLETE_BLOCK_RECEIPTS'
  seen=set()
  for r in receipts:
   assert int(r['blockNumber'],16)==n and r['blockHash'].lower()==head['hash'].lower(),'RECEIPT_BLOCK'
   idx=int(r['transactionIndex'],16);assert idx not in seen and 0<=idx<len(hashes);seen.add(idx)
   assert r['transactionHash'].lower()==hashes[idx].lower(),'RECEIPT_TX'
  db.execute('INSERT INTO root_receipt_capture VALUES(?,?,?,?)',(n,head['hash'],len(receipts),time.time()));db.commit()
 db.close();stage='RAW_CAPTURE_COMPLETE_OFFLINE_ANALYSIS_PENDING';rc=0
except BaseException as e:
 reason=type(e).__name__+':'+str(e);traceback.print_exc();rc=2
finally:
 signal.setitimer(signal.ITIMER_REAL,0)
 if engine:
  try:engine.emit_snapshot()
  except Exception:traceback.print_exc()
  engine.close()
 final={'stage':stage,'returncode':rc,'reason':reason,'time':time.time(),'offline_analysis':'PENDING','complete_census':False}
 (RUN/'root-capture-final.json').write_text(json.dumps(final,indent=2));(RUN/'root-capture.exit').write_text(str(rc)+'\n');print(json.dumps(final),flush=True)
sys.exit(rc)
