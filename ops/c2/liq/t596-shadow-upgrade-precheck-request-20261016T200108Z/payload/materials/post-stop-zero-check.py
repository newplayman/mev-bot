import pathlib,json,os,sys
p=pathlib.Path('/proc/2463797');alive=p.exists();base=pathlib.Path('/proc/3696337');assert base.exists(),'BASE_PROCESS_MISSING'
rows=[]
for name in ('tcp','tcp6'):
 for s in pathlib.Path('/proc/net/'+name).read_text().splitlines()[1:]:
  x=s.split()
  if x[3]=='01' and int(x[2].split(':')[-1],16) in (9642,8548):rows.append({'remote':x[2],'inode':x[9]})
print(json.dumps({'old_pid_alive':alive,'base_pid_alive':True,'established_9642_8548':rows,'passed':not alive and not rows}));sys.exit(0 if not alive and not rows else 2)
