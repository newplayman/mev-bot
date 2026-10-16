import os,socket,json,subprocess
from pathlib import Path
pid=2370921;inodes=set()
for p in Path('/proc/'+str(pid)+'/fd').iterdir():
 try:t=os.readlink(p)
 except OSError:continue
 if t.startswith('socket:['):inodes.add(t[8:-1])
rows=[]
for family in ['tcp','tcp6']:
 for line in Path('/proc/'+str(pid)+'/net/'+family).read_text().splitlines()[1:]:
  q=line.split()
  if q[9]not in inodes:continue
  def addr(s):
   h,port=s.split(':')
   if family=='tcp':ip=socket.inet_ntop(socket.AF_INET,bytes.fromhex(h)[::-1])
   else:ip=socket.inet_ntop(socket.AF_INET6,b''.join(bytes.fromhex(h[i:i+8])[::-1]for i in range(0,32,8)))
   return {'ip':ip,'port':int(port,16)}
  rows.append({'local':addr(q[1]),'peer':addr(q[2]),'state_hex':q[3]})
allowed=all(x['peer']['ip']=='172.31.20.134'and x['peer']['port']in[8547,8548,9642]for x in rows)
print(json.dumps({'pid':pid,'owned_tcp':rows,'allowed_only':allowed,'key_content_read':False,'scope':'known-PID socket inode metadata only; no cmdline/environ/regular fd target emitted'}))
