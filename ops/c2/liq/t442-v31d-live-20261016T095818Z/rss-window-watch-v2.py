from pathlib import Path
import datetime, json, math, os, statistics, subprocess, time

r = Path(__file__).resolve().parent
run = json.loads((r/'RUN.json').read_text())
ssh = ['ssh','-i',str(Path('~/.ssh/aws-rh.pem').expanduser()),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@18.188.1.151']
notify_path = '/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
samples = [json.loads(l) for l in (r/'RSS-SAMPLES-20S.jsonl').read_text().splitlines()]
reported = set()
tight = False
(r/'rss-window-watch-v2.pid').open('x').write(str(os.getpid())+'\n')

def notify(s):
    subprocess.run([notify_path,s],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def slope(lo,hi):
    pts = [s for s in samples if lo <= s['elapsed_s'] <= hi]
    n = len(pts)
    if n < 2:
        return {'n':n,'ols_mib_per_min':None}
    xm = statistics.mean(p['elapsed_s'] for p in pts)
    ym = statistics.mean(p['rss_mib'] for p in pts)
    den = sum((p['elapsed_s']-xm)**2 for p in pts)
    return {'n':n,'first':pts[0],'last':pts[-1], 'ols_mib_per_min':60*sum((p['elapsed_s']-xm)*(p['rss_mib']-ym) for p in pts)/den if den else None}

code = '''from pathlib import Path
import json,time,os
p=Path('/proc/PID/status');v={}
if p.exists():
 for l in p.read_text().splitlines():
  k=l.split(':',1)[0]
  if k in ['Name','State','VmRSS','VmHWM']:v[k]=l.split(':',1)[1].strip()
print(json.dumps({'epoch':time.time(),'alive':bool(v) and not v.get('State','').startswith('Z'),'name':v.get('Name'),'rss_kb':int(v['VmRSS'].split()[0]) if 'VmRSS' in v else None,'hwm_kb':int(v['VmHWM'].split()[0]) if 'VmHWM' in v else None,'load1':os.getloadavg()[0]}))
'''.replace('PID',str(run['pid']))
next_target = run['start_epoch'] + math.ceil((time.time()-run['start_epoch'])/20)*20
while True:
    time.sleep(max(0,next_target-time.time()))
    next_target += 20
    try:
        p = subprocess.run(ssh+['python3 -'],input=code,text=True,capture_output=True,timeout=15)
        if p.returncode:
            raise RuntimeError('SSH rc='+str(p.returncode))
        z = json.loads(p.stdout)
    except Exception as e:
        with (r/'rss-window-v2-errors.jsonl').open('a') as f:
            f.write(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'error_type':type(e).__name__})+'\n')
        continue
    if not z['alive'] or z['name'] != 'g2-live-shadow':
        notify('[DONE] T442 RSS v2已知PID停止/身份不符，终止仅此监护，不重启影子；'+str(r))
        break
    elapsed = z['epoch']-run['start_epoch']
    sample={'elapsed_s':elapsed,'utc':datetime.datetime.fromtimestamp(z['epoch'],datetime.timezone.utc).isoformat(),'rss_mib':z['rss_kb']/1024,'kernel_hwm_mib':z['hwm_kb']/1024 if z['hwm_kb'] is not None else None,'load1':z['load1'],'source':'scheduled20s_v2'}
    samples.append(sample)
    with (r/'RSS-SAMPLES-SCHEDULED20S-v2.jsonl').open('a') as f:
        f.write(json.dumps(sample)+'\n')
    for minute in [30,60]:
        if elapsed >= minute*60 and minute not in reported:
            reported.add(minute)
            report={'observed':sample,'minute':minute,'whole_window':slope(0,minute*60),'post_warmup_window':slope(600,minute*60),'specified_30_60_window':slope(1800,3600) if minute == 60 else None,'no_restart':True,'source_note':'startup samples actual cadence~24s retained; v2 schedules requests at absolute20s boundaries; actual timestamps used'}
            if minute == 60:
                value = report['specified_30_60_window']['ols_mib_per_min']
                tight = value is not None and value > 1
                report['rss800_stop_latched'] = tight
            path = r/('RSS-TPLUS'+str(minute)+'MIN.json')
            path.open('x').write(json.dumps(report,indent=2)+'\n')
            notify('[ESCALATE] T442 T+'+str(minute)+'min RSS窗口实测已出 '+str(path)+'；30-60窗>1MiB/min后RSS>=800停线='+str(tight)+'，不重启。')
    if tight and sample['rss_mib'] >= 800:
        stopcode="from pathlib import Path; import subprocess; p=subprocess.run(['ps','-p',"+repr(str(run['pid']))+",'-o','comm='],capture_output=True,text=True); assert p.stdout.strip()=='g2-live-shadow'; Path("+repr(run['workdir']+'/STOP')+").touch(exist_ok=True)"
        p = subprocess.run(ssh+['python3 -'],input=stopcode,text=True,capture_output=True,timeout=15)
        record={'reason':'T1J10:10_30to60OLS_gt1_and_RSS_ge800','sample':sample,'rc':p.returncode,'no_restart':True}
        with (r/'rss800-stops.jsonl').open('a') as f:
            f.write(json.dumps(record)+'\n')
        notify('[ESCALATE] T442触新增RSS800停线，STOP仅本run rc='+str(p.returncode)+'；不重启；'+str(r))
        break
