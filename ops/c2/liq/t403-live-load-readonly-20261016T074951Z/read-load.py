from pathlib import Path
import subprocess,json,time,shutil,os
pids=[3696337,2348048,2348045,2370921];out={'utc':time.strftime('%FT%TZ',time.gmtime()),'known_pid_sources':{'3696337':'GEN board S0','2348048':'GEN board observer','2348045':'GEN board WATCH','2370921':'T398 stopped shadow'},'samples':[],'history':{}}
for sample in range(3):
 z={'mono_ns':time.monotonic_ns(),'loadavg':Path('/proc/loadavg').read_text().strip(),'cpu_stat':Path('/proc/stat').read_text().splitlines()[0],'pressure':{},'known_pids':{}}
 for k in ['cpu','io','memory']:
  q=Path('/proc/pressure')/k
  z['pressure'][k]=q.read_text()if q.exists()else None
 r=subprocess.run(['ps','-p',','.join(map(str,pids)),'-o','pid=,ppid=,stat=,comm=,pcpu=,pmem=,rss=,etime='],capture_output=True,text=True);z['known_safe_ps']={'rc':r.returncode,'stdout':r.stdout}
 for pid in pids:
  q=Path('/proc')/str(pid)
  if q.exists():
   d={}
   try:
    for line in (q/'io').read_text().splitlines():
     key,val=line.split(':',1);d[key]=int(val.strip())
    st=(q/'stat').read_text();parts=st[st.rfind(')')+2:].split();d['utime_ticks']=int(parts[11]);d['stime_ticks']=int(parts[12]);d['starttime_ticks']=int(parts[19])
   except Exception as e:d['read_error_type']=type(e).__name__
   z['known_pids'][str(pid)]=d
 out['samples'].append(z)
 if sample<2:time.sleep(1)
q=Path('/var/log/sysstat/sa16');out['history']['sar_binary']=shutil.which('sar');out['history']['sa16_exists']=q.exists()
if q.exists()and shutil.which('sar'):
 r=subprocess.run(['sar','-u','-q','-d','-f',str(q),'-s','07:38:00','-e','07:42:00'],capture_output=True,text=True,timeout=10)
 out['history']['sar']={'rc':r.returncode,'stdout':r.stdout[:65536],'stderr':r.stderr[:2000]}
out['clk_tck']=os.sysconf('SC_CLK_TCK');out['scope']='only explicitly known PIDs safe metadata; no process enumeration, args/cmdline/environ or broad journal';print(json.dumps(out))
