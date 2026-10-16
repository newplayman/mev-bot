import subprocess,json,datetime
units=['t578-fixed20-final-calldata-ethcall-20261016T190438Z.scope', 't569-fixed20-sim-start-path-only-20261016T184234Z-v3.scope']
results=[]
for unit in units:
 argv=['systemctl','--user','show',unit,'--property=LoadState','--property=ActiveState','--property=SubState','--property=MainPID','--no-pager']
 z=subprocess.run(argv,capture_output=True,text=True);results.append({'kind':'systemctl_user_show','argv':argv,'rc':z.returncode,'stdout':z.stdout,'stderr':z.stderr})
for pid in ['1985455','1856303']:
 argv=['/bin/ps','-p',pid,'-o','pid=,ppid=,stat=,comm=,lstart=']
 z=subprocess.run(argv,capture_output=True,text=True);results.append({'kind':'known_pid_ps','argv':argv,'rc':z.returncode,'stdout':z.stdout,'stderr':z.stderr})
print(json.dumps({'captured_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':results,'rpc_count':0,'writes':0,'no_service_lifecycle_action':True},ensure_ascii=False,sort_keys=True))
