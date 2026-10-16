from pathlib import Path
import subprocess,time,json,datetime
base=Path(__file__).parent;pid=89566
cmd=['ps','-p',str(pid),'-o','lstart=,comm='];original=subprocess.run(cmd,capture_output=True,text=True).stdout.strip()
(base/'monitor-guard.pid').open('x').write(str(__import__('os').getpid())+'\n')
while original:
 time.sleep(30)
 current=subprocess.run(cmd,capture_output=True,text=True).stdout.strip()
 if current!=original:
  (base/'MONITOR-EXIT-OBSERVED.json').open('x').write(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'known_monitor_pid':pid,'original':original,'current':current,'shadow_not_restarted':True},indent=2))
  subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[ESCALATE] T398 v31c监护89566已退出，需核monitor.log与实盘2370921；未自动重启影子。证'+str(base)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  break
