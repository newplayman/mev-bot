#!/usr/bin/env python3
"""Fail-closed gen worker launcher and local-chain guardian (Linux)."""
import argparse, contextlib, fcntl, json, os, pathlib, resource, signal, subprocess, sys, time, urllib.request

BASE=pathlib.Path('/home/d3/mev-research'); GEN=BASE/'gen'; STATE=GEN/'node-load-guard'; REG=STATE/'registry.json'
RPC='http://127.0.0.1:8547'; MAX_THREADS=16; MAX_RSS=8*1024**3; JOB_RSS=4*1024**3; ME=os.getpid()

def under(path, root):
    try: pathlib.Path(path).resolve().relative_to(pathlib.Path(root).resolve()); return True
    except (ValueError,OSError): return False

def proc(pid):
    p=pathlib.Path('/proc')/str(pid)
    try:
        st=(p/'stat').read_text(); tail=st[st.rfind(')')+2:].split(); status=(p/'status').read_text()
        val=lambda key:int(next(x.split()[1] for x in status.splitlines() if x.startswith(key+':')))
        return {'pid':pid,'state':tail[0],'start':int(tail[19]),'ppid':int(tail[1]),'threads':val('Threads'),'rss':val('VmRSS')*1024,
                'uid':val('Uid'),'cwd':str((p/'cwd').resolve()),'comm':(p/'comm').read_text().strip(),'nice':os.getpriority(os.PRIO_PROCESS,pid)}
    except (OSError,ValueError,StopIteration,IndexError,ProcessLookupError): return None

def identity(x,j):
    if not x or x['state'] in ('Z','X') or x['start']!=j.get('start') or x['uid']!=os.getuid(): return False
    if x['cwd']!=j.get('cwd') or x['comm']!=j.get('comm') or not under(x['cwd'],str(GEN)): return False
    return x['comm'].lower() not in {'nitro','node','nodejs','reth','geth'}

def read_registry():
    try:
        r=json.loads(REG.read_text())
        if not isinstance(r,dict) or not isinstance(r.get('jobs'),list): raise ValueError('invalid registry')
        return r
    except (OSError,json.JSONDecodeError,ValueError) as e: raise RuntimeError('registry unavailable or invalid') from e

def write_registry(r):
    STATE.mkdir(parents=True,exist_ok=True); tmp=STATE/'registry.tmp'; tmp.write_text(json.dumps(r)); os.replace(tmp,REG)

@contextlib.contextmanager
def state_lock():
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/'registry.lock').open('a+') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(f,fcntl.LOCK_UN)

def rpc(method, params):
    req=urllib.request.Request(RPC,data=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode(),headers={'content-type':'application/json'})
    with urllib.request.urlopen(req,timeout=2) as res: data=json.loads(res.read())
    if 'error' in data or 'result' not in data: raise RuntimeError('rpc-error')
    return data['result']

def check_freshness(call=rpc, wall_clock=None):
    try:
        if pathlib.Path('/data/census_work/P4_WINDOW').exists(): return False,'P4_WINDOW'
        if int(call('eth_chainId',[]),16)!=4663: return False,'wrong-chain'
        if pathlib.Path('/data/census_work/P4_WINDOW').exists(): return False,'P4_WINDOW'
        if call('eth_syncing',[]) is not False: return False,'syncing'
        if pathlib.Path('/data/census_work/P4_WINDOW').exists(): return False,'P4_WINDOW'
        block=call('eth_getBlockByNumber',['latest',False])
        if not isinstance(block,dict) or 'timestamp' not in block: return False,'missing-time'
        ts=int(block['timestamp'],16)
        # Sample after the latest-block response arrives; never accept a caller's stale "now".
        age=(time.time() if wall_clock is None else wall_clock())-ts
        if age<0 or age>10: return False,'block-age'
        return True,'pass'
    except Exception: return False,'rpc-error'

def all_research():
    out=[]
    guardian_pid=-1
    try:
        saved=json.loads((STATE/'guardian.json').read_text()); candidate=proc(int(saved['pid']))
        if candidate and candidate['state'] not in ('Z','X') and candidate['start']==int(saved['start']) and candidate['uid']==int(saved['uid']) and candidate['comm']==saved['comm'] and candidate['cwd']==saved['cwd']==str(STATE): guardian_pid=candidate['pid']
    except (OSError,ValueError,KeyError,TypeError,json.JSONDecodeError): pass
    for ent in pathlib.Path('/proc').iterdir():
        if ent.name.isdigit():
            x=proc(int(ent.name))
            if x and x['pid'] not in (ME,guardian_pid) and x['state'] not in ('Z','X') and under(x['cwd'],str(BASE)) and x['comm'].lower() not in {'nitro','node','nodejs','reth','geth'}: out.append(x)
    return out

def members_for(j):
    root=proc(j['pid'])
    root_ok=identity(root,j); allp=all_research(); children=j.setdefault('children',[])
    if root_ok:
        parents={j['pid']}; found=[]; changed=True
        while changed:
            changed=False
            for x in allp:
                if x['ppid'] in parents and x['uid']==os.getuid() and under(x['cwd'],str(GEN)) and x['state'] not in ('Z','X') and x['comm'].lower() not in {'nitro','node','nodejs','reth','geth'} and x['pid'] not in parents:
                    parents.add(x['pid']); found.append(x); changed=True
        known={(c['pid'],c['start']) for c in children}
        for x in found:
            if (x['pid'],x['start']) not in known: children.append({'pid':x['pid'],'start':x['start'],'cwd':x['cwd'],'comm':x['comm']})
    members=[root] if root_ok else []
    for child in children:
        x=proc(child['pid'])
        if identity(x,child): members.append(x)
    return members

def eligible_registration(pid):
    x=proc(pid)
    return x if x and x['state'] not in ('Z','X') and x['uid']==os.getuid() and under(x['cwd'],str(GEN)) and x['nice']==10 and x['comm'].lower() not in {'nitro','node','nodejs','reth','geth'} else None

def set_worker_limits():
    os.setpriority(os.PRIO_PROCESS,0,10)
    resource.setrlimit(resource.RLIMIT_AS,(JOB_RSS,JOB_RSS))

def safe_launch_args(argv):
    forbidden={'nitro','node','nodejs','reth','geth','rh'}
    for arg in argv:
        normalized=arg.replace('\\','/').lower(); name=pathlib.PurePosixPath(normalized).name
        if name in forbidden or 'nitro' in normalized or '/rh/' in normalized: return False
    return True

def notify(msg):
    try: subprocess.run(['t2-notify',msg],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3,check=False)
    except (OSError,subprocess.TimeoutExpired): pass

def alert(reason):
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/'alerts.jsonl').open('a') as f: f.write(json.dumps({'ts':time.time(),'reason':reason})+'\n')
    notify('[ALERT] gen node-load-guard '+reason)

def budget():
    ps=all_research(); return sum(x['threads'] for x in ps),sum(x['rss'] for x in ps),ps

def budget_reasons(threads,rss,nices):
    out=[]
    if threads>MAX_THREADS: out.append('global-threads')
    if rss>MAX_RSS: out.append('global-rss')
    if any(n!=10 for n in nices): out.append('nice-mismatch')
    return out

def job_budget_reasons(threads,rss,nices):
    out=[]
    if threads>MAX_THREADS: out.append('job-threads')
    if rss>JOB_RSS: out.append('job-rss')
    if any(n!=10 for n in nices): out.append('nice-mismatch')
    return out

def resume_allowed(guard_stopped, matching_identity, consecutive_passes):
    return bool(guard_stopped and matching_identity and consecutive_passes>=2)

def tick():
  with state_lock():
    r=read_registry(); jobs=[]
    # Empty registry is deliberately a zero-RPC idle state.
    if not r['jobs']:
        write_registry({'jobs':[]}); result={'status':'IDLE','jobs':0,'threads':0,'rss':0,'rpc_count':0}; heartbeat(result); return result
    threads,rss,ps=budget(); p4=pathlib.Path('/data/census_work/P4_WINDOW').exists()
    reasons=[]; tracked=[]
    if p4: reasons.append('P4_WINDOW')
    if threads>MAX_THREADS: reasons.append('global-threads')
    if rss>MAX_RSS: reasons.append('global-rss')
    if any(x['nice']!=10 for x in ps if under(x['cwd'],str(GEN)) and x['pid']!=ME): reasons.append('nice-mismatch')
    for j in r['jobs']:
        ms=members_for(j)
        if not ms: continue
        tracked.append((j,ms))
        local_threads=sum(x['threads'] for x in ms); local_rss=sum(x['rss'] for x in ms)
        reasons.extend(job_budget_reasons(local_threads,local_rss,[x['nice'] for x in ms]))
    fresh,why=(False,'P4_WINDOW') if p4 else check_freshness()
    if not fresh and not p4: reasons.append(why)
    reasons=sorted(set(reasons)); passed=not reasons
    try: old=json.loads((STATE/'heartbeat.json').read_text())
    except (OSError,json.JSONDecodeError): old={}
    gate_status='TEST' if passed and why=='TEST' else ('PASS' if passed else 'PAUSED')
    continuous=passed and old.get('status')==gate_status and time.time()-float(old.get('ts',0))<=10
    passes=(old.get('consecutive_passes',0)+1) if continuous else (1 if passed else 0)
    newly_stopped=False
    for j,ms in tracked:
        bad=list(reasons)
        if bad:
            if not j.get('guard_stopped'):
                stopped=[]
                for x in reversed(ms):
                    if x['state']!='T':
                        try: os.kill(x['pid'],signal.SIGSTOP); stopped.append({'pid':x['pid'],'start':x['start']})
                        except OSError: pass
                j['guard_stopped']=bool(stopped); j['stopped_pids']=stopped; j['clear_count']=0; newly_stopped|=bool(stopped)
            j['reason']=sorted(set(bad))
        elif j.get('guard_stopped'):
            j['clear_count']=passes
            if passes>=2:
                current={x['pid']:x for x in members_for(j)}
                for item in j.get('stopped_pids',[]):
                    x=current.get(item['pid'])
                    if x and x['start']==item['start'] and x['state']=='T':
                        try: os.kill(x['pid'],signal.SIGCONT)
                        except OSError: pass
                j['guard_stopped']=False; j['stopped_pids']=[]; j['clear_count']=0
        jobs.append(j)
    write_registry({'jobs':jobs})
    result={'status':gate_status,'source':why if why=='TEST' else 'RPC','reasons':sorted(set(reasons)),'jobs':len(jobs),'threads':threads,'rss':rss,'rpc_count':0 if p4 or why=='TEST' else 3,'consecutive_passes':passes}
    if not passed and (newly_stopped or reasons!=old.get('reasons',[])): alert('paused:'+','.join(reasons))
    heartbeat(result); return result

def heartbeat(result):
    STATE.mkdir(parents=True,exist_ok=True); (STATE/'heartbeat.json').write_text(json.dumps({'ts':time.time(),**result},sort_keys=True))

def guardian_status():
    try:
        saved=json.loads((STATE/'guardian.json').read_text()); hb=json.loads((STATE/'heartbeat.json').read_text())
        x=proc(int(saved['pid'])); max_age=40 if hb.get('status')=='IDLE' and hb.get('jobs')==0 else 12
        return bool(x and x['state'] not in ('Z','X','T') and x['start']==int(saved['start']) and x['uid']==os.getuid() and
                    x['comm']==saved['comm']=='python3' and x['cwd']==str(STATE) and x['nice']==10 and x['threads']==1 and
                    hb.get('status') in ('IDLE','PASS') and 0<=time.time()-float(hb['ts'])<=max_age)
    except (OSError,ValueError,KeyError,TypeError,json.JSONDecodeError): return False

def launch(argv):
    if not argv: raise SystemExit('worker command required')
    if not safe_launch_args(argv): raise SystemExit('refused: node/rh/nitro targets are not gen research workers')
    if pathlib.Path('/data/census_work/P4_WINDOW').exists(): alert('refused-start:P4_WINDOW'); raise SystemExit('P4_WINDOW')
    g=guardian_status()
    if not g: alert('refused-start:guardian-missing-or-stale'); raise SystemExit('guardian missing or heartbeat stale')
    with state_lock():
        threads,rss,ps=budget()
        if threads>=MAX_THREADS or rss>=MAX_RSS or any(x['nice']!=10 for x in ps if under(x['cwd'],str(GEN))):
            alert('refused-start:resource-or-nice'); raise SystemExit('resource gate failed')
        ok,why=check_freshness()
        if not ok: alert('refused-start:'+why); raise SystemExit('freshness gate failed:'+why)
        if pathlib.Path('/data/census_work/P4_WINDOW').exists(): alert('refused-start:P4_WINDOW'); raise SystemExit('P4_WINDOW')
        env=os.environ.copy(); env.update({k:'1' for k in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','RAYON_NUM_THREADS')})
        p=subprocess.Popen(argv,cwd=GEN,env=env,preexec_fn=set_worker_limits,start_new_session=True,stdin=subprocess.DEVNULL)
        time.sleep(.05); x=eligible_registration(p.pid)
        if not x:
            try: os.kill(p.pid,signal.SIGSTOP)
            except OSError: pass
            raise SystemExit('worker identity/nice registration failed')
        r=read_registry(); r['jobs'].append({'pid':p.pid,'start':x['start'],'cwd':x['cwd'],'comm':x['comm'],'children':[],'guard_stopped':False,'stopped_pids':[]}); write_registry(r)
    print(json.dumps(tick(),sort_keys=True)); return p.pid

def main():
    ap=argparse.ArgumentParser(); sp=ap.add_subparsers(dest='cmd',required=True); q=sp.add_parser('launch'); q.add_argument('command',nargs=argparse.REMAINDER); sp.add_parser('tick'); w=sp.add_parser('watch'); w.add_argument('--interval',type=int,choices=range(5,11),default=5)
    z=ap.parse_args()
    if z.cmd=='launch':
        cmd=z.command
        while cmd and cmd[0]=='--': cmd=cmd[1:]
        launch(cmd)
    elif z.cmd=='tick': print(json.dumps(tick(),sort_keys=True))
    else:
        os.setpriority(os.PRIO_PROCESS,0,10)
        x=proc(os.getpid()); (STATE/'guardian.json').write_text(json.dumps({'pid':os.getpid(),'start':x['start'],'uid':x['uid'],'comm':x['comm'],'cwd':x['cwd']}))
        while True:
            result=tick(); print(json.dumps(result,sort_keys=True),flush=True)
            time.sleep(max(z.interval,30) if result['status']=='IDLE' else z.interval)
if __name__=='__main__': main()
