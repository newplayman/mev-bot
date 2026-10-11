#!/usr/bin/env python3
"""Foreground, pinned, single-instance scheduler; root owns process lifetime."""
import argparse,datetime as dt,fcntl,hashlib,json,os,pathlib,subprocess,sys,time

def parse(s):
 x=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
 if x.utcoffset()!=dt.timedelta(0): raise ValueError('timestamps must be UTC')
 return x

def parse_window(start_text,end_text):
 start,end=parse(start_text),parse(end_text)
 if end<=start: raise ValueError('end must follow start')
 return start,end

def main():
 p=argparse.ArgumentParser(description=__doc__); p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--out',default='out/lb/weekend');p.add_argument('--observer',default='tools/lb_weekend_observer.py');p.add_argument('--interval',type=int,default=15);p.add_argument('--max-symbols',type=int,default=6);p.add_argument('--max-age-ms',type=float,default=15000);p.add_argument('--target-notional-usd',type=float);p.add_argument('--assets-file',default='out/lb/high-20261011/selected-assets.json');p.add_argument('--routes-file',default='out/lb/preflight/routes.json');p.add_argument('--gross-threshold-bps',type=float,default=0);p.add_argument('--net-threshold-bps',type=float,default=0);p.add_argument('--cost-threshold-bps',type=float,default=0);a=p.parse_args()
 try: start,end=parse(a.start),parse(a.end)
 except ValueError as e:p.error(str(e))
 if end<=start:p.error('end must follow start')
 if not 15<=a.interval<=20:p.error('interval must be within 15..20 seconds')
 if not 6<=a.max_symbols<=8:p.error('max-symbols must be within 6..8')
 out=pathlib.Path(a.out).resolve();out.mkdir(parents=True,exist_ok=True); lock=open(out/'run.lock','a+')
 try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:p.error('another controller owns run.lock')
 observer=pathlib.Path(a.observer).resolve(); assets=pathlib.Path(a.assets_file).resolve(); routes=pathlib.Path(a.routes_file).resolve(); sha=hashlib.sha256(observer.read_bytes()).hexdigest(); now=dt.datetime.now(dt.timezone.utc)
 if now>=end:p.error('window already ended; refusing expired launch')
 inputs_hashes={str(x):hashlib.sha256(x.read_bytes()).hexdigest() for x in (assets,routes) if x.exists()}
 plan={'inputs_sha256':inputs_hashes,'start_utc':start.isoformat(),'end_utc':end.isoformat(),'interval_seconds':a.interval,'observer_path':str(observer),'observer_sha256':sha,'assets_path':str(assets),'routes_path':str(routes),'mode':'foreground_read_only','controller_pid':os.getpid()};(out/'controller_plan.json').write_text(json.dumps(plan,indent=2)+'\n'); ev=out/'controller_events.jsonl'
 def event(x):
  x.update(pid=os.getpid(),utc=dt.datetime.now(dt.timezone.utc).isoformat());
  with ev.open('a') as f:f.write(json.dumps(x)+'\n')
 event({'event':'SCHEDULED','start_utc':start.isoformat(),'end_utc':end.isoformat(),'observer_sha256':sha});print(json.dumps({'event':'SCHEDULED','pid':os.getpid(),'start_utc':start.isoformat(),'end_utc':end.isoformat(),'observer_sha256':sha}),flush=True)
 while (now:=dt.datetime.now(dt.timezone.utc))<start:time.sleep(min(5,(start-now).total_seconds()))
 cmd=[sys.executable,str(observer),'--out',str(out),'--interval',str(a.interval),'--max-symbols',str(a.max_symbols),'--window-start',a.start,'--window-end',a.end,'--max-age-ms',str(a.max_age_ms),'--assets-file',str(assets),'--routes-file',str(routes),'--gross-threshold-bps',str(a.gross_threshold_bps),'--net-threshold-bps',str(a.net_threshold_bps),'--cost-threshold-bps',str(a.cost_threshold_bps)]
 if a.target_notional_usd is not None:cmd+=['--target-notional-usd',str(a.target_notional_usd)]
 if hashlib.sha256(observer.read_bytes()).hexdigest()!=sha: p.error('observer SHA changed after schedule pin')
 if any(not x.exists() or hashlib.sha256(x.read_bytes()).hexdigest()!=h for x,h in ((assets,inputs_hashes.get(str(assets))), (routes,inputs_hashes.get(str(routes))))): p.error('inputs SHA changed or missing after schedule pin')
 child=subprocess.Popen(cmd,close_fds=True);event({'event':'CHILD_STARTED','child_pid':child.pid,'observer_sha256':sha});print(json.dumps({'event':'CHILD_STARTED','child_pid':child.pid}),flush=True)
 while dt.datetime.now(dt.timezone.utc)<end and child.poll() is None:time.sleep(min(1,max(0,(end-dt.datetime.now(dt.timezone.utc)).total_seconds())))
 if child.poll() is None:
  child.terminate()
  try: code=child.wait(timeout=8)
  except subprocess.TimeoutExpired: child.kill();code=child.wait(timeout=2)
  event({'event':'WINDOW_END_TERMINATED','child_pid':child.pid,'exit_code':code,'wait_timeout_seconds':10})
 else: code=child.returncode;event({'event':'CHILD_EXITED','child_pid':child.pid,'exit_code':code})
 event({'event':'FINISHED','child_pid':child.pid,'exit_code':code,'child_exited':child.poll() is not None});print(json.dumps({'event':'FINISHED','child_pid':child.pid,'exit_code':code,'child_exited':child.poll() is not None}),flush=True);return code
if __name__=='__main__':raise SystemExit(main())
