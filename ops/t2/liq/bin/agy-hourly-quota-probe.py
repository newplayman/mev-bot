#!/usr/bin/env python3
"""Hourly <=10s quota-only probe authorized by tier1 2026-10-11T01:45Z."""
import argparse,datetime,fcntl,json,os,signal,subprocess,time
from pathlib import Path

def next_hour(now):
 return now.replace(minute=0,second=0,microsecond=0)+datetime.timedelta(hours=1)

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--out',type=Path,required=True);ap.add_argument('--notify',required=True);ap.add_argument('--max-probes',type=int,default=12);a=ap.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 lock=(a.out/'scheduler.lock').open('a')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:return
 cwd=a.out/'probe-cwd';cwd.mkdir(exist_ok=True)
 now=datetime.datetime.now(datetime.timezone.utc);due=next_hour(now)
 meta={'pid':os.getpid(),'started_utc':now.isoformat(),'next_probe_utc':due.isoformat(),'max_probes':a.max_probes,'call_timeout_seconds':10,'status':'WAITING','authorization':'tier1 INBOX01:45Z'}
 def save(): (a.out/'scheduler_state.json').write_text(json.dumps(meta,indent=2)+'\n')
 def notify(message):
  try:subprocess.run([a.notify,message],timeout=20,check=False)
  except subprocess.TimeoutExpired:pass
 save()
 for index in range(a.max_probes):
  while datetime.datetime.now(datetime.timezone.utc)<due:
   time.sleep(min(30,max(.1,(due-datetime.datetime.now(datetime.timezone.utc)).total_seconds())))
  started=datetime.datetime.now(datetime.timezone.utc);stamp=due.strftime('%Y%m%dT%H%M%SZ');t0=time.monotonic();timed_out=False
  prompt='unattended, do not ask Proceed. This is a quota-only probe, not a task. Reply exactly AGY_QUOTA_PROBE_OK. Do not use tools, read files, write files, or perform any work.'
  with (a.out/(stamp+'.log')).open('w') as log:
   child=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-medium','-p',prompt],cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'TMPDIR':str(a.out),'PYTHONDONTWRITEBYTECODE':'1'})
   try:rc=child.wait(timeout=9)
   except subprocess.TimeoutExpired:
    timed_out=True
    try:os.killpg(child.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    rc=child.wait(timeout=1)
  raw=(a.out/(stamp+'.log')).read_text(errors='replace');quota=('RESOURCE_EXHAUSTED' in raw or 'quota reached' in raw or 'QUOTA_EXHAUSTED' in raw or 'model_cooldown' in raw);recovered=rc==0 and not timed_out and not quota and 'AGY_QUOTA_PROBE_OK' in raw
  row={'scheduled_utc':due.isoformat(),'started_utc':started.isoformat(),'exit_code':rc,'duration_seconds':time.monotonic()-t0,'timed_out':timed_out,'quota_error':quota,'recovered':recovered,'model':'gemini-3.8-flash-medium','is_actual_task':False}
  with (a.out/'probe_ledger.jsonl').open('a') as ledger:ledger.write(json.dumps(row)+'\n');ledger.flush();os.fsync(ledger.fileno())
  meta.update({'completed_probes':index+1,'last_probe':row,'status':'RECOVERED' if recovered else 'WAITING'})
  if recovered:
   save();notify('[DONE] t2-liq整点最小agy探测成功，恢复后新任务回flash-medium；进行中luna按原预算完成，不自动重派。本条脚本状态。');return
  notify('[STATUS] t2-liq整点agy额度探测未恢复；只做一次<=10s调用，无实际任务，继续一级临时luna安排。本条脚本状态。')
  due=next_hour(datetime.datetime.now(datetime.timezone.utc));meta['next_probe_utc']=due.isoformat();save()
 meta['status']='WINDOW_ENDED';save();notify('[STATUS] t2-liq整点额度探测12轮窗口结束，未恢复，后续需更新观察窗口。本条脚本状态。')
if __name__=='__main__':main()
