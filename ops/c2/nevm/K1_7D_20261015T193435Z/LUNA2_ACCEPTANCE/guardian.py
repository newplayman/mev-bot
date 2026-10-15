import datetime, os, resource, signal, sys, time
LUNA=os.path.dirname(os.path.abspath(__file__))
DEADLINE_TS=1792136075
TARGET_SUBSTR=LUNA+"/queue.py"
pid=int(sys.argv[1]); expected_start=int(sys.argv[2])
os.nice(10)
resource.setrlimit(resource.RLIMIT_AS,(4*1024*1024*1024,4*1024*1024*1024))
with open(LUNA+"/guard.pid","x") as f:f.write(str(os.getpid())+"\n");f.flush();os.fsync(f.fileno())
log=open(LUNA+"/logs/guardian.log","a",buffering=1)
def exact_live():
 try:
  cmd=open("/proc/%d/cmdline"%pid,"rb").read().replace(b"\0",b" ").decode(errors="replace")
  st=open("/proc/%d/stat"%pid).read();tail=st[st.rfind(")")+2:].split()
  start=int(tail[19])
  return start==expected_start and TARGET_SUBSTR in cmd,cmd,start
 except Exception:return False,"",None
while True:
 live,cmd,start=exact_live()
 if not live:
  log.write("target exited or identity changed; no signal sent\n");log.flush();os.fsync(log.fileno());break
 if time.time()>=DEADLINE_TS:
  live,cmd,start=exact_live()
  if live and start==expected_start and TARGET_SUBSTR in cmd:
   os.kill(pid,signal.SIGTERM)
   log.write("deadline reached; SIGTERM sent only to exact luna1 queue PID=%s start=%s\n"%(pid,start))
   log.flush();os.fsync(log.fileno())
  break
 time.sleep(15)
