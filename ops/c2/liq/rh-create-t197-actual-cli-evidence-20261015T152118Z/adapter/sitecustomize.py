import os, sys, json, pathlib, fcntl, atexit, runpy
G=pathlib.Path(os.environ['GUARD_LOG']); S={'key_read_attempts':0,'socket_attempts':0,'flock_attempts':0}
def log(event,**k):
 with G.open('a') as f:f.write(json.dumps({'event':event,**k},sort_keys=True)+'\n')
def audit(event,args):
 if event.startswith('socket.'):
  S['socket_attempts']+=1;log('NETWORK_DENIED',event_name=event);raise PermissionError('NETWORK_DENIED')
 if event=='open' and isinstance(args[0],(str,bytes,os.PathLike)):
  p=os.fsdecode(args[0]); mode=args[1]; flags=args[2] if len(args)>2 else 0
  if '/secrets/' in p or '/.secrets/' in p or p.endswith('.pem'):
   S['key_read_attempts']+=1;log('KEY_READ_DENIED');raise PermissionError('KEY_READ_DENIED')
  if p in ('/home/ubuntu/ohio_research/probe-wallet.lock','/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl'):raise PermissionError('PRODUCTION_LOCK_OR_LEDGER_DENIED')
  write=(isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND))
  if write and not any(pathlib.Path(p).resolve().is_relative_to(x) for x in (G.parent,G.parent.parent/'execution')):raise PermissionError('WRITE_OUTSIDE_NEW_VERIFICATION_ROOT_DENIED')
def noflock(*a,**k):
 S['flock_attempts']+=1;log('FLOCK_DENIED');raise PermissionError('FLOCK_DENIED')
def finish():log('guard_summary',**S,new_chain_rpc=0)
sys.addaudithook(audit);fcntl.flock=noflock;atexit.register(finish)
log('guard_active',argv=sys.argv,cwd=os.getcwd(),executable=sys.executable)
runpy.run_path(str(pathlib.Path(__file__).with_name('worker_adapter.py')))
