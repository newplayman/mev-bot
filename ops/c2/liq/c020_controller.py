#!/usr/bin/env python3
"""C020 offline orchestration for one accepted R046 feed source and immutable R028 runner."""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, time, importlib.util
import queue, threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[3]
APPROVED = ROOT / "ops/c2/liq/c020_approved_v2"
ACCEPTED_RUNNER_SHA256 = "99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef"
V2_SHAS = {
 "feed_conn_guard.py":"fe7d9e35aa1845a1d33c9da940c6c884efdcc0e74d25d0aee898cf0ee4a439a6",
 "feed_spill_queue.py":"9c9c8de1c1321d3765a3b25c4c2e18fe5ebda333a43111fc9cbc841519e3dacd",
 "r028_feed_provider.py":"210568effea4a3d04ed6bd19220357ec59950cb9f67fe87b6a6dc3479fc40dc5",
 "r040_sidecar_provider.py":"f0f4cc44d8168e270e0a13b038c7366dcb050a4fd82ea632b8b49d08d3ac3151",
 "r046_recorder.py":"0bf21cb6add351f048a1a067177ba0b4b63a5bca2cb5252528e82853094e1e60",
 "r046_runtime.py":"95d2f868205e7107531f1ce0161aef9fcff415c5680e7fb7b8c1a3c22380838c",
 "r046_triggered_mode.py":"f365828d31d8404c6b33ff54f58535e8d4e886c019102ab5ca4d1cbb77d67123"}
BATCHES = (
 {"id":"batch1","n":20,"routes":["rh_official"]*20,"delays_ms":[0]*20},
 {"id":"batch2a","n":20,"routes":["rh_official","blockrazor_us","rh_official","blockrazor_us"]*5,"delays_ms":[0,0,8,8]*5},
 {"id":"batch2b","n":20,"routes":["rh_official","blockrazor_us","rh_official","blockrazor_us"]*5,"delays_ms":[0,0,8,8]*5},
)

class C020Blocked(RuntimeError): pass

def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()

def verify_v2(directory: Path=APPROVED) -> dict:
    actual={name:sha256(directory/name) for name in V2_SHAS if (directory/name).is_file()}
    if set(actual)!=set(V2_SHAS) or actual!=V2_SHAS:
        raise C020Blocked('approved-v2 source missing or SHA mismatch')
    return actual

def verify_accepted_runner(path: Path) -> str:
    actual=sha256(path)
    if actual != ACCEPTED_RUNNER_SHA256: raise C020Blocked('immutable accepted runner SHA mismatch')
    return actual

def build_accepted_runner(path: Path, batch: dict, *, config: dict, target_pool, adapter, trigger_source, journal):
    """Instantiate, without running, the SHA-pinned production fund runner API for one 20-item subrun."""
    verify_accepted_runner(path)
    module_name=f'_c020_accepted_runner_{os.getpid()}'
    accepted_root=str(path.resolve().parents[2])
    if accepted_root not in sys.path: sys.path.insert(0,accepted_root)
    spec=importlib.util.spec_from_file_location(module_name,path)
    if spec is None or spec.loader is None: raise C020Blocked('accepted runner cannot be imported')
    module=importlib.util.module_from_spec(spec); sys.modules[module_name]=module
    try: spec.loader.exec_module(module)
    except Exception as exc: raise C020Blocked(f'accepted runner import failed: {type(exc).__name__}') from None
    run_config=dict(config)
    run_config.update({'route_arms':list(batch['routes']),'delay_arms_ms':list(batch['delays_ms']),'trigger_source':'feed'})
    return module.R028TriggerRunner(run_config,target_pool,adapter,trigger_source,journal,max_triggers=batch['n'])

def accepted_trigger_matcher(runner, target_pool, trusted_router_selectors):
    """Use the immutable runner's calldata/pool validation API for feed-trigger selection."""
    module=sys.modules.get(type(runner).__module__)
    validate=getattr(module,'validate_trigger',None) if module else None
    if validate is None: raise C020Blocked('accepted trigger validator unavailable')
    def matches(event):
        try: validate(event,target_pool,trusted_router_selectors); return True
        except Exception: return False
    return matches

def parse_unattended_count(stdout: str, returncode: int) -> int:
    """Require exactly one decimal count from pgrep -c; unknown/errors fail closed."""
    if returncode not in (0,1) or not isinstance(stdout,str): raise C020Blocked('unattended process gate unknown')
    lines=stdout.strip().splitlines()
    if len(lines)!=1 or not lines[0].isdigit(): raise C020Blocked('unattended process count malformed')
    count=int(lines[0])
    if count != 0: raise C020Blocked(f'unattended package process gate busy: {count}')
    return count

def check_unattended_gate(command=subprocess.run) -> dict:
    # This is invoked by root on the target host before any feed connection and hourly.
    try:
        p=command(['pgrep','-c','unattended|dpkg|apt'],capture_output=True,text=True,check=False)
    except Exception as exc: raise C020Blocked(f'unattended process gate unavailable: {type(exc).__name__}') from None
    count=parse_unattended_count(p.stdout,p.returncode)
    return {'status':'PASS','count':count,'command':'pgrep -c unattended|dpkg|apt'}

def check_c021_package_gate(*, run=subprocess.run, expected_exempt_comm='unattended-upgr', lock_path='/var/lib/dpkg/lock-frontend', lock_exists=Path.exists) -> dict:
    """PID 845 is the sole explicit exemption; verify its comm, all other package PIDs, and dpkg lock."""
    exempt=run(['ps','-p','845','-o','comm='],capture_output=True,text=True,check=False)
    if exempt.returncode not in (0,1): raise C020Blocked('C021 exempt PID identity unreadable')
    comm=exempt.stdout.strip()
    if exempt.returncode==0 and comm!=expected_exempt_comm: raise C020Blocked('C021 exempt PID identity mismatch')
    if exempt.returncode==1 and comm: raise C020Blocked('C021 exempt PID state malformed')
    found=[]
    # Linux TASK_COMM_LEN is 16 bytes including NUL: unattended-upgrade-shutdown
    # is exposed by pgrep/ps as the 15-byte value unattended-upgr. Query both
    # spellings so a replacement using the full name is also visible.
    for name in ('apt','apt-get','dpkg','unattended-upgr','unattended-upgrade-shutdown','unattended-upgrade'):
        p=run(['pgrep','-x',name],capture_output=True,text=True,check=False)
        if p.returncode not in (0,1): raise C020Blocked('C021 package process query failed')
        lines=[x for x in p.stdout.splitlines() if x.strip()]
        if any(not x.isdigit() for x in lines): raise C020Blocked('C021 package process output malformed')
        found.extend(int(x) for x in lines if int(x)!=845)
    if found: raise C020Blocked(f'C021 package process gate busy: {len(found)}')
    if not lock_exists(Path(lock_path)): raise C020Blocked('C021 dpkg lock-frontend path missing')
    owner=run(['fuser','-s',lock_path],capture_output=True,text=True,check=False)
    if owner.returncode!=1 or owner.stdout.strip(): raise C020Blocked('C021 dpkg lock-frontend is owned or unreadable')
    return {'status':'PASS','excluded_pid':845 if comm else None,'other_package_pids':0,'dpkg_lock_owner':False}

def build_plan() -> list[dict]:
    for b in BATCHES:
        if b['n']!=len(b['routes']) or b['n']!=len(b['delays_ms']): raise AssertionError('invalid batch')
    cells={(r,d):sum(1 for b in BATCHES for rr,dd in zip(b['routes'],b['delays_ms']) if (rr,dd)==(r,d)) for r in ('rh_official','blockrazor_us') for d in (0,8)}
    if cells != {('rh_official',0):30,('rh_official',8):10,('blockrazor_us',0):10,('blockrazor_us',8):10}:
        raise AssertionError(f'arm plan mismatch {cells}')
    return [dict(b) for b in BATCHES]

class Backend(Protocol):
    def check_feed_processes_and_lock(self): ...
    def check_unattended_gate(self): ...
    def check_probe_stop_and_budget(self): ...
    def start_single_feed_and_recorder(self, deadline_utc: str): ...
    def prepare_fund_subrun(self, batch: dict, *, feed): ...
    def execute_fund_subrun(self, runner, batch: dict, *, feed): ...
    def finish_fund_subrun(self, batch: dict, runner): ...
    def keep_recording_until(self, deadline_utc: str, *, feed, hourly_gate): ...
    def stop_owned_feed_through_gate(self, feed): ...
    def notify(self, event: dict): ...

class GuardedFundAdapter:
    """Wrap the accepted transaction adapter with per-key/sign/send STOP+budget checks."""
    def __init__(self, inner, gate): self._inner,self._gate=inner,gate
    def __getattr__(self,name): return getattr(self._inner,name)
    def load_signer(self): self._gate(); return self._inner.load_signer()
    def sign(self,*args,**kwargs): self._gate(); return self._inner.sign(*args,**kwargs)
    def send(self,*args,**kwargs): self._gate(); return self._inner.send(*args,**kwargs)

class SharedFeedAdapter:
    """One-reader fanout: every decoded feed item goes to recording; matches also reach runner.

    The caller supplies the accepted sidecar reader/decoder, accepted spill queue and recorder
    interfaces. Receive time is stamped before decoding. Slow disk recording is drained on its
    own worker; no second WebSocket or Rust sidecar is created here.
    """
    def __init__(self, spill_queue, trigger_queue, recorder_write, trigger_match, *, clock_ns=time.monotonic_ns):
        self.spill, self.triggers = spill_queue, trigger_queue
        self.recorder_write, self.trigger_match, self.clock_ns = recorder_write, trigger_match, clock_ns
        self.stop_event=threading.Event(); self.worker=None
        self.metrics={'received':0,'spilled':0,'dropped':0,'recorded':0,'trigger_matches':0,'trigger_dropped':0}
        self.sender_blocked=False
    def start_writer(self):
        if self.worker is not None: raise C020Blocked('record writer already started')
        self.worker=threading.Thread(target=self._drain,name='c020-record-spill-writer',daemon=False); self.worker.start()
    def _drain(self):
        while not self.stop_event.is_set() or not self.spill.empty():
            try: item=self.spill.get(timeout=.1)
            except queue.Empty: continue
            try: self.recorder_write(item); self.metrics['recorded']+=1
            finally: self.spill.task_done()
    def on_frame(self, raw_frame: bytes, decode):
        recv_ns=self.clock_ns()  # exact receive stamp before decode/RLP work
        decoded=decode(raw_frame,recv_ns)
        for row in decoded:
            row=dict(row); row.setdefault('recv_monotonic_ns',recv_ns)
            self.metrics['received']+=1
            ok=self.spill.put_nowait(row)
            sm=self.spill.metrics(); self.metrics.update(spilled=sm['spilled_messages'],dropped=sm['dropped_messages'])
            if self.trigger_match(row):
                self.metrics['trigger_matches']+=1
                accepted=self.triggers.put_nowait(row)
                tm=self.triggers.metrics()
                self.metrics['trigger_dropped']=tm['dropped_messages']
                if accepted is False or tm['dropped_messages']:
                    # Continue the sole feed reader/recording, but never send on an incomplete trigger stream.
                    self.sender_blocked=True
        return decoded
    def next_event(self, deadline: float):
        if self.sender_blocked: raise C020Blocked('trigger spill loss; fund sends fail closed while recording continues')
        try: return self.triggers.get(timeout=max(0,deadline-time.monotonic()))
        except queue.Empty: return None
    def close(self):
        self.stop_event.set()
        if self.worker:
            self.worker.join(timeout=5)
            if self.worker.is_alive(): raise C020Blocked('record writer did not drain before cleanup')

class TransientTriggerQueue:
    """Bounded RAM-only queue; a trigger drop blocks sends without spilling calldata to disk."""
    def __init__(self, size): self.queue=queue.Queue(maxsize=size); self.dropped=0
    def put_nowait(self,item):
        try: self.queue.put_nowait(item); return True
        except queue.Full: self.dropped+=1; return False
    def get(self,timeout=None): return self.queue.get(timeout=timeout)
    def metrics(self): return {'dropped_messages':self.dropped}
    def close(self): pass

class R046SharedTriggerSource:
    """Production feed source: one guarded R046 Rust sidecar; recorder and runner share its stream."""
    def __init__(self, runtime, args, *, target_pools, trusted_router_selectors, out, queue_size=4096):
        self.runtime,self.args=runtime,args; self.target_pools=sorted({str(x).lower() for x in target_pools})
        self.trusted={str(k).lower():{str(s).lower() for s in v} for k,v in trusted_router_selectors.items()}
        self.out=Path(out); self.out.mkdir(parents=True,exist_ok=True)
        from importlib.util import spec_from_file_location,module_from_spec
        spill_path=APPROVED/'feed_spill_queue.py'; sp=spec_from_file_location('_c020_spill_prod',spill_path); sm=module_from_spec(sp); sp.loader.exec_module(sm)
        rec_path=APPROVED/'r046_recorder.py'; rp=spec_from_file_location('_c020_recorder_prod',rec_path); rm=module_from_spec(rp); rp.loader.exec_module(rm)
        self.SpillQueue=sm.SpillQueue; self.recorder=rm.R046Recorder(self.out,queue_size=queue_size)
        self.triggers=TransientTriggerQueue(queue_size)
        self.segment=None; self.fd=None; self.worker=None; self.stop=threading.Event(); self.error=None
        self.stats={'feed_connections':0,'gap_count':0,'reconnect_count':0,'dropped_messages':0,'spilled_messages':0,'trigger_dropped':0,'unknown_transactions':0}
    def connect_once(self, lock_path):
        import fcntl
        if self.segment is not None: raise C020Blocked('C020 feed already connected')
        self.fd=os.open(str(lock_path),os.O_RDWR|os.O_CREAT,0o600)
        try:
            fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.segment=self.runtime._spawn_segment(self.args,self.out,1,self.fd,
                time.monotonic_ns()+int(self.args.duration_seconds*1e9))
        except BaseException:
            os.close(self.fd); self.fd=None; raise
        self.stats['feed_connections']=1
        self.worker=threading.Thread(target=self._dispatch,name='c020-r046-fanout',daemon=False); self.worker.start()
        return self
    def _dispatch(self):
        records=self.segment['records']
        try:
            while not self.stop.is_set():
                if self.segment['failure']: raise self.segment['failure'][0]
                if self.segment['child'].poll() is not None: raise C020Blocked('R046 sidecar exited; no reconnect')
                try: kind,seq,row=records.get(timeout=.2)
                except queue.Empty: continue
                try:
                    if kind=='heartbeat': self.recorder.heartbeat(seq); continue
                    if kind=='unknown':
                        self.recorder.record_unknown(row); self.stats['unknown_transactions']+=1; continue
                    event=dict(row); event.pop('kind',None); self.recorder.accept(event)
                    router=str(event.get('to','')).lower(); selector=str(event.get('selector','')).lower()
                    calldata=event.get('calldata')
                    if (router in self.trusted and selector in self.trusted[router] and isinstance(calldata,str)
                            and calldata[:10].lower()==selector):
                        digest=hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()
                        trigger={**event,'pool_address':'','candidate_pools':self.target_pools,
                          'swap_topic':'0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67',
                          'match_method':'router_selector_proxy','router_address':router,
                          'evidence_sha256':digest,'match_monotonic_ns':time.monotonic_ns()}
                        accepted=self.triggers.put_nowait(trigger)
                        self.stats['trigger_dropped']=self.triggers.metrics()['dropped_messages']
                        if accepted is False or self.stats['trigger_dropped']:
                            raise C020Blocked('trigger spill loss; sender must remain stopped')
                finally: records.task_done()
        except BaseException as exc:
            if not self.stop.is_set(): self.error=exc
    def next_event(self,deadline):
        while True:
            if self.error: raise C020Blocked(f'feed fanout UNKNOWN: {type(self.error).__name__}')
            remaining=deadline-time.monotonic()
            if remaining<=0: return None
            try: return self.triggers.get(timeout=min(.1,remaining))
            except queue.Empty: continue
    def close(self):
        if getattr(self, '_closed', False): return
        self._closed=True
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=5)
            if self.worker.is_alive(): raise C020Blocked('feed fanout worker did not stop')
        if self.segment:
            totals={}; self.runtime._close_segment(self.segment,totals); self.segment=None
            self.stats.update(totals)
        if self.fd is not None: os.close(self.fd); self.fd=None
        self.triggers.close(); self.recorder.close()

@dataclass
class C020Controller:
    backend: Backend
    accepted_runner_path: Path
    deadline_utc: str='2026-10-13T01:15:00Z'
    batch_ids: tuple[str, ...] | None = None
    def run(self) -> dict:
        sources=verify_v2(); runner_sha=verify_accepted_runner(self.accepted_runner_path)
        plan=build_plan()
        if self.batch_ids is not None:
            allowed={b['id'] for b in plan}
            if (not self.batch_ids or len(set(self.batch_ids))!=len(self.batch_ids)
                    or any(batch_id not in allowed for batch_id in self.batch_ids)):
                raise C020Blocked('batch selection must contain unique accepted batch IDs')
            selected=set(self.batch_ids)
            plan=[b for b in plan if b['id'] in selected]
        # Guard exact own-process/lock state and C021 host package gate before first connection.
        self.backend.check_feed_processes_and_lock()
        self.backend.check_unattended_gate()
        self.backend.check_probe_stop_and_budget()
        feed=self.backend.start_single_feed_and_recorder(self.deadline_utc)
        done=[]
        try:
            for batch in plan:
                # Re-check every batch; a busy/unknown OS gate blocks further root activation.
                self.backend.check_unattended_gate()
                self.backend.check_probe_stop_and_budget()
                runner=None
                try:
                    prepared=self.backend.prepare_fund_subrun(batch,feed=feed)
                except BaseException:
                    # Preparation can fail before a runner exists; release only a lease
                    # for which no nonce has been reserved.
                    cleanup=getattr(self.backend,'abort_fund_preparation',None)
                    if cleanup: cleanup()
                    raise
                if not isinstance(prepared,dict) or not {'config','target_pool','adapter','journal'}.issubset(prepared):
                    cleanup=getattr(self.backend,'abort_fund_preparation',None)
                    if cleanup: cleanup()
                    raise C020Blocked('fund subrun preparation incomplete')
                guarded=GuardedFundAdapter(prepared['adapter'],self.backend.check_probe_stop_and_budget)
                try:
                    runner=build_accepted_runner(self.accepted_runner_path,batch,config=prepared['config'],
                        target_pool=prepared['target_pool'],adapter=guarded,
                        trigger_source=prepared.get('trigger_source',feed),journal=prepared['journal'])
                    receipt=self.backend.execute_fund_subrun(runner,batch,feed=feed)
                finally:
                    try: self.backend.finish_fund_subrun(batch,runner)
                    finally:
                        executor=getattr(runner,'executor',None)
                        if executor is not None: executor.shutdown(wait=True,cancel_futures=True)
                done.append({'batch':batch['id'],'receipt':receipt})
                self.backend.notify({'event':'C020_BATCH_COMPLETE','batch':batch['id'],'receipt':receipt})
            self.backend.keep_recording_until(self.deadline_utc,feed=feed,
                                              hourly_gate=self.backend.check_unattended_gate)
            self.backend.stop_owned_feed_through_gate(feed)
            return {'status':'COMPLETE','sender_status':'UNARMED_AFTER_BATCHES','feed_connections':1,
                    'runner_sha256':runner_sha,'v2_source_shas':sources,'batches':done,'deadline_utc':self.deadline_utc}
        except BaseException as exc:
            try: self.backend.notify({'event':'C020_BLOCKED','reason':type(exc).__name__})
            except Exception: pass
            self.backend.stop_owned_feed_through_gate(feed)
            raise

def load_approved_runtime():
    """Load only hash-pinned v2 Python modules under the import names expected by runtime."""
    import importlib.util
    import scripts.liq_wsnet as package
    modules={}
    for name in ('feed_conn_guard','feed_spill_queue','r046_recorder','r028_feed_provider'):
        path=APPROVED/f'{name}.py'; spec=importlib.util.spec_from_file_location(f'scripts.liq_wsnet.{name}',path)
        mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)
        setattr(package,name,mod); modules[name]=mod
    path=APPROVED/'r046_runtime.py'; spec=importlib.util.spec_from_file_location('_c020_approved_r046_runtime',path)
    mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)
    return mod,modules

class ProductionBackend:
    """Root activation backend: one R046 sidecar, shared spill/recorder/trigger source, shared C006 funds state."""
    def __init__(self, config: dict, *, command=subprocess.run, sleep=time.sleep, monotonic=time.monotonic):
        self.c=config; self.command=command; self.sleep=sleep; self.clock=monotonic
        self.runner_path=Path(config['runner_path']); self.feed=None; self._wallet_fd=None
        self._active=None; self._runtime=None; self._modules=None
    def check_unattended_gate(self): return check_c021_package_gate(run=self.command,lock_path=self.c.get('dpkg_lock_path','/var/lib/dpkg/lock-frontend'))
    def check_feed_processes_and_lock(self):
        p=self.command(['pgrep','-fc','[r]040-rust-feed'],capture_output=True,text=True,check=False)
        if p.returncode not in (0,1) or not p.stdout.strip().isdigit() or int(p.stdout.strip())!=0:
            raise C020Blocked('existing feed process count unknown or nonzero')
        path=Path(self.c['feed_lock_path']); path.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(str(path),os.O_RDWR|os.O_CREAT,0o600)
        import fcntl
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError: os.close(fd); raise C020Blocked('feed lock busy') from None
        os.close(fd)
    def check_probe_stop_and_budget(self):
        if Path(self.c['probe_stop_stat_path']).exists(): raise C020Blocked('PROBE_STOP present')
        if self.feed is not None and getattr(self.feed, 'error', None):
            raise C020Blocked('feed reader UNKNOWN before signer/send')
        module=(self._active or {}).get('runner_module')
        deadline=(self._active or {}).get('deadline_monotonic')
        if deadline is not None and self.clock()>deadline:
            raise C020Blocked('fund batch exceeded 1800-second deadline')
        if module is None:
            module=self._load_fund_runner()
        try:
            ledger=module.validate_budget_ledger(Path(self.c['shared_budget_ledger_path']),Path(self.c['shared_journal_path']))
            shared=module.summarize_r028_journal(Path(self.c['shared_journal_path']))
            ledger_doc=json.loads(Path(self.c['shared_budget_ledger_path']).read_text())
            carry_path=Path(ledger_doc['source_journal']['path'])
            carry_rows=[json.loads(line) for line in carry_path.read_text().splitlines() if line]
            shared_rows=[json.loads(line) for line in Path(self.c['shared_journal_path']).read_text().splitlines() if line]
            carry_settled={(r.get('task_run_id'),r.get('nonce')) for r in carry_rows if r.get('status')=='SETTLED'}
            shared_settled={(r.get('task_run_id'),r.get('nonce')) for r in shared_rows if r.get('status')=='SETTLED'}
            unresolved={}
            for row in shared_rows:
                key=(row.get('task_run_id'),row.get('nonce'))
                status=row.get('status')
                if status in {'SETTLED','CONFIRMED','NOT_SENT_DISCARDED'}: unresolved.pop(key,None)
                elif status in {'ARMED','INTENT','SIGNED','PENDING','SEND_START','UNKNOWN','CANONICAL_WINNER','RECEIPT','LOSS_ACK','INVALID'}:
                    unresolved[key]=status
        except Exception as exc:
            raise C020Blocked(f'shared C006/C020 budget or journal UNKNOWN: {type(exc).__name__}') from None
        active=self._active or {}
        allowed={(active.get('task_run_id'),nonce) for nonce in active.get('allowed_nonces',())} if active.get('nonce_reserved') else set()
        allowed_open={key for key,status in unresolved.items() if key in allowed and status in {'ARMED','INTENT','SIGNED','PENDING','SEND_START'}}
        if (len(unresolved)!=len(allowed_open) or carry_settled.intersection(shared_settled) or
                ledger['today_spent']+shared['today_spent']>__import__('decimal').Decimal('1') or
                ledger['cumulative_spent']+shared['cumulative_spent']>__import__('decimal').Decimal('3')):
            raise C020Blocked('shared C006/C020 spend exceeds hard cap or nonce state is UNKNOWN')
    def _load_fund_runner(self):
        spec=importlib.util.spec_from_file_location('_c020_accepted_for_backend',self.runner_path)
        if spec is None or spec.loader is None: raise C020Blocked('accepted runner cannot be loaded')
        runner=importlib.util.module_from_spec(spec); sys.modules[spec.name]=runner
        try: spec.loader.exec_module(runner)
        except Exception as exc: raise C020Blocked(f'accepted runner import failed: {type(exc).__name__}') from None
        return runner
    def start_single_feed_and_recorder(self, deadline_utc):
        self.check_feed_processes_and_lock(); self.check_unattended_gate()
        verify_v2(); binary=Path(self.c['sidecar_binary'])
        if sha256(binary)!=self.c['sidecar_sha256']: raise C020Blocked('R040 binary SHA mismatch')
        runtime,_=load_approved_runtime(); self._runtime=runtime
        import types
        registry_path=Path(self.c['registry_path'])
        if not registry_path.is_file(): raise C020Blocked('approved selector registry missing')
        args=types.SimpleNamespace(binary=str(binary),registry=str(registry_path),out=self.c['record_root'],
            lock_path=self.c['feed_lock_path'],feed_url_env=self.c.get('source_env_name','RUST_FEED_URL'),
            duration_seconds=86400,queue_size=int(self.c.get('queue_size',4096)),user_agent='rh-feed/1.0')
        from datetime import datetime,timezone,timedelta
        requested=datetime.fromisoformat(deadline_utc.replace('Z','+00:00'))
        self.record_until=max(requested,datetime.now(timezone.utc)+timedelta(hours=24)).isoformat().replace('+00:00','Z')
        evidence_path=Path(self.c['target_pool_evidence_path'])
        if not evidence_path.is_file(): raise C020Blocked('validated target-pool evidence missing')
        target=json.loads(evidence_path.read_text())
        pools=target.get('candidate_pools') or [target.get('target_pool') or target.get('pool_address')]
        registry=json.loads(Path(self.c['registry_path']).read_text())
        registry=registry.get('trusted_router_selectors',registry)
        src=R046SharedTriggerSource(runtime,args,target_pools=pools,trusted_router_selectors=registry,out=args.out,queue_size=args.queue_size)
        self.feed=src.connect_once(args.lock_path); return self.feed
    def prepare_fund_subrun(self,batch,*,feed):
        if feed is not self.feed: raise C020Blocked('fund runner feed identity mismatch')
        import fcntl, importlib.util
        lock=Path(self.c['wallet_lock_path']); lock.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(str(lock),os.O_RDWR|os.O_CREAT,0o600)
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError: os.close(fd); raise C020Blocked('shared wallet lease busy (C006 owns nonce)') from None
        self._wallet_fd=fd
        try:
            self.check_probe_stop_and_budget()
            runner=self._load_fund_runner()
            self._active={'runner_module':runner,'nonce_reserved':False,'task_run_id':self.c['task_run_id']}
            config_path=Path(self.c['fund_config_path'])
            if not config_path.is_file(): raise C020Blocked('root-staged reviewed fund config missing')
            cfg=json.loads(config_path.read_text())
            from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal
            journal=AppendOnlyJournal(Path(self.c['shared_journal_path']),self.c['task_run_id'])
            ledger=runner.validate_budget_ledger(Path(self.c['shared_budget_ledger_path']),Path(self.c['shared_journal_path']))
            own=runner.summarize_r028_journal(Path(self.c['shared_journal_path']))
            journal.ledger_ready=True; journal.cumulative_spent=ledger['cumulative_spent']+own['cumulative_spent']
            journal.today_trigger_count=own['today_trigger_count']; journal.prior_spent=ledger['today_spent']+own['today_spent']
            journal.clock_source_id='CLOCK_MONOTONIC'; journal.machine_id=os.uname().nodename
            journal=AsyncAppendOnlyJournal(journal)
            self._active['journal'] = journal
            pools=json.loads(Path(self.c['target_pool_evidence_path']).read_text()).get('candidate_pools')
            pools=pools or [cfg['target_pool']]
            if Path(cfg.get('target_pool_evidence_path','')).resolve()!=Path(self.c['target_pool_evidence_path']).resolve():
                raise C020Blocked('target-pool evidence path mismatch')
            if cfg.get('target_pool_evidence_sha256')!=runner._config_sha(Path(self.c['target_pool_evidence_path'])):
                raise C020Blocked('target-pool evidence SHA mismatch')
            runner.validate_live_config(cfg)
            batch_cfg=dict(cfg); batch_cfg['max_triggers']=batch['n']
            if batch_cfg['max_triggers']>20 or not 0<int(self.c.get('batch_deadline_seconds',0))<=1800:
                raise C020Blocked('batch max-triggers/deadline exceeds C020 bound')
            # Resolve a fresh nonce for each bounded subrun, then bind preflight to
            # that exact effective config. The immutable adapter still proves both
            # canonical latest and pending nonce before any key access.
            seed_adapter=runner.R011CProductionAdapter(cfg)
            latest_now=seed_adapter.latest_nonce(self.clock()+30)
            batch_cfg['starting_nonce']=latest_now
            self._active['allowed_nonces']=range(latest_now,latest_now+batch['n'])
            adapter=runner.R011CProductionAdapter(batch_cfg)
            # Canonical route/config/funds preflight is repeated before each key access.
            preflight=adapter.preflight()
            if preflight.get('status')!='READ_ONLY_PREFLIGHT' or preflight.get('key_opened') is not False:
                raise C020Blocked('fresh read-only fund preflight UNKNOWN')
            effective_config_sha=hashlib.sha256(json.dumps(batch_cfg,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()
            proof={'status':'PREFLIGHT_PASS','runner_sha256':verify_accepted_runner(self.runner_path),
                   'config_sha256':runner._config_sha(config_path),'effective_config_sha256':effective_config_sha,
                   'generated_utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
                   'key_opened':False,'chainId':preflight.get('chainId'),'nonce':preflight.get('nonce'),
                   'latest_nonce':preflight.get('latest_nonce'),'routes':preflight.get('routes')}
            if proof['nonce']!=proof['latest_nonce'] or proof['nonce']!=batch_cfg.get('starting_nonce'):
                raise C020Blocked('fresh preflight nonce mismatch')
            proof_path=Path(self.c['preflight_proof_path'])
            proof_path.parent.mkdir(parents=True,exist_ok=True)
            proof_path.write_text(json.dumps(proof,sort_keys=True)+'\n')
            evidence=json.loads(Path(self.c['target_pool_evidence_path']).read_text())
            if evidence.get('schema')=='r037-g018-router-selector-evidence-v1':
                proved_pools,proved_registry=runner._validate_r037_router_evidence(evidence)
                if proved_pools!=[str(x).lower() for x in cfg.get('candidate_pools',[])] or proved_registry!=cfg.get('trusted_router_selectors'):
                    raise C020Blocked('router/pool evidence does not bind to config')
                pools=proved_pools
            elif evidence.get('schema')=='r035-g018-calldata-pool-evidence-v1':
                proved_pool,proved_registry=runner._validate_g018_pool_evidence(evidence)
                if proved_pool.lower()!=str(cfg.get('target_pool','')).lower() or proved_registry!=cfg.get('trusted_router_selectors'):
                    raise C020Blocked('target-pool evidence does not bind to config')
                pools=[proved_pool]
            else: raise C020Blocked('unsupported target-pool evidence schema')
            return {'config':batch_cfg,'target_pool':pools,'adapter':adapter,'journal':journal,'trigger_source':feed}
        except BaseException:
            self.abort_fund_preparation()
            raise
    def execute_fund_subrun(self,runner,batch,*,feed):
        if feed is not self.feed: raise C020Blocked('feed changed across batches')
        proof_path=Path(self.c['preflight_proof_path'])
        try: proof=json.loads(proof_path.read_text())
        except Exception: raise C020Blocked('fresh preflight proof missing or malformed') from None
        if (proof.get('status')!='PREFLIGHT_PASS' or proof.get('key_opened') is not False or
                proof.get('runner_sha256')!=verify_accepted_runner(self.runner_path) or
                proof.get('config_sha256')!=self._load_fund_runner()._config_sha(Path(self.c['fund_config_path'])) or
                proof.get('nonce')!=runner.config.get('starting_nonce')):
            raise C020Blocked('fresh preflight proof does not bind to accepted runner/config/nonce')
        try:
            from datetime import datetime,timezone
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(proof['generated_utc'])).total_seconds()
        except Exception: raise C020Blocked('fresh preflight proof timestamp UNKNOWN') from None
        if age<0 or age>1800: raise C020Blocked('fresh preflight proof exceeds 1800-second bound')
        self._active['nonce_reserved']=True
        self._active['deadline_monotonic']=self.clock()+int(self.c['batch_deadline_seconds'])
        result=runner.run()
        if not isinstance(result,list) or len(result)!=batch['n']:
            raise C020Blocked('accepted runner did not settle the full batch')
        proof=self._confirm_canonical_batch(runner,batch)
        self._active['nonce_reserved']=False
        return {'rows':result,'canonical_confirmation':proof,'settled':len(result)}
    def _confirm_canonical_batch(self,runner,batch):
        # Observe only after the immutable runner returned a fully settled batch and
        # while the C006 wallet lock is still held.
        inner=getattr(runner.adapter,'_inner',runner.adapter)
        transport=inner.transport; canonical=inner.canonical; eoa=inner.eoa
        deadline=self.clock()+30
        latest=inner.latest_nonce(deadline)
        pending=__import__('scripts.liq_wsnet.r011_send_prepare',fromlist=['_strict_hex_int'])._strict_hex_int(
            transport.call(canonical,'eth_getTransactionCount',[eoa,'pending'],deadline=deadline),'pending nonce')
        expected=int(inner.config['starting_nonce'])+batch['n']
        if latest!=pending or latest!=expected:
            raise C020Blocked('post-batch canonical pending/nonce proof UNKNOWN')
        balance=transport.call(canonical,'eth_getBalance',[eoa,'latest'],deadline=deadline)
        try: balance_wei=int(balance,16) if isinstance(balance,str) else -1
        except ValueError: balance_wei=-1
        if balance_wei<0: raise C020Blocked('post-batch canonical balance proof UNKNOWN')
        estimated=inner.estimate_gas(deadline)
        if type(estimated) is not int or estimated<=0 or estimated>int(inner.config['gas_hard_limit']):
            raise C020Blocked('post-batch gas estimate exceeds hard limit or is UNKNOWN')
        self.check_probe_stop_and_budget()
        return {'latest_nonce':latest,'pending_nonce':pending,'balance_wei':str(balance_wei),'estimate_gas':estimated}
    def finish_fund_subrun(self,batch,runner):
        try:
            adapter=getattr(runner,'adapter',None)
            if adapter and hasattr(adapter,'close'): adapter.close()
            journal=getattr(runner,'journal',None)
            if journal and hasattr(journal,'close'): journal.close()
        finally:
            reserved=bool((self._active or {}).get('nonce_reserved'))
            if self._wallet_fd is not None and not reserved:
                import fcntl
                fcntl.flock(self._wallet_fd,fcntl.LOCK_UN); os.close(self._wallet_fd); self._wallet_fd=None
            self._active=None if not reserved else self._active
    def abort_fund_preparation(self):
        journal=(self._active or {}).get('journal')
        if journal is not None and not (self._active or {}).get('nonce_reserved'):
            journal.close()
        if self._wallet_fd is not None and not (self._active or {}).get('nonce_reserved'):
            import fcntl
            fcntl.flock(self._wallet_fd,fcntl.LOCK_UN); os.close(self._wallet_fd); self._wallet_fd=None
        if not (self._active or {}).get('nonce_reserved'): self._active=None
    def keep_recording_until(self,deadline_utc,*,feed,hourly_gate):
        from datetime import datetime
        end=datetime.fromisoformat(getattr(self,'record_until',deadline_utc).replace('Z','+00:00')).timestamp()
        while time.time()<end:
            self.check_probe_stop_and_budget()
            if feed is not self.feed or getattr(feed,'error',None):
                raise C020Blocked('recording reader UNKNOWN; stop before reconnect')
            hourly_gate(); self.sleep(min(2,max(.05,end-time.time())))
            if getattr(feed,'error',None): raise C020Blocked('recording reader UNKNOWN; stop before reconnect')
    def stop_owned_feed_through_gate(self,feed):
        if feed is self.feed: feed.close(); self.feed=None
    def notify(self,event):
        path=Path(self.c['notify_spool']); path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('a',encoding='utf-8') as f: f.write(json.dumps(event,sort_keys=True)+'\n')

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--verify-only',action='store_true')
    mode.add_argument('--activate',action='store_true',help='root-only authorized runtime; performs live feed and fund operations')
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--runner',type=Path,help='read-only runner override for verify-only')
    p.add_argument('--readiness-json',type=Path,help='root-captured pgrep result; offline validation only')
    a=p.parse_args(argv)
    config=json.loads(a.config.read_text())
    if config.get('schema')!='c020-production-config-v1': raise C020Blocked('C020 config schema invalid')
    runner_path=a.runner or Path(config['runner_path'])
    source_shas=verify_v2()
    runner_sha=verify_accepted_runner(runner_path)
    if runner_sha!=config.get('runner_sha256'): raise C020Blocked('runner/config SHA mismatch')
    if a.readiness_json:
        doc=json.loads(a.readiness_json.read_text())
        parse_unattended_count(doc.get('stdout'),doc.get('returncode',-1))
    if a.activate:
        if config.get('activation_mode')!='LIVE_ROOT_ONLY': raise C020Blocked('activation mode is not explicitly enabled')
        backend=ProductionBackend(config)
        result=C020Controller(backend,runner_path,config.get('deadline_utc','2026-10-13T01:15:00Z'),
                              tuple(config['batch_ids']) if 'batch_ids' in config else None).run()
        result.update({'mode':'ACTIVATED','network':True,'sender_status':'ARMED_THEN_STOPPED'})
    else:
        batch_ids=config.get('batch_ids')
        if batch_ids is not None and (not isinstance(batch_ids,list) or any(not isinstance(x,str) for x in batch_ids)):
            raise C020Blocked('batch_ids must be a list of accepted batch IDs')
        selected_plan=build_plan()
        if batch_ids is not None:
            allowed={b['id'] for b in selected_plan}
            if not batch_ids or len(set(batch_ids))!=len(batch_ids) or any(x not in allowed for x in batch_ids):
                raise C020Blocked('batch_ids must contain unique accepted batch IDs')
            selected=set(batch_ids); selected_plan=[b for b in selected_plan if b['id'] in selected]
        result={'mode':'OFFLINE_ONLY','status':'READY_FOR_ROOT_REVIEW','sender_status':'UNARMED',
                'network':False,'key_access':False,'signing':False,'broadcast':False,
                'runner_sha256':runner_sha,'source_shas':source_shas,
                'batches':[{'id':b['id'],'n':b['n'],'routes':b['routes'],'delays_ms':b['delays_ms']} for b in selected_plan]}
    print(json.dumps(result,sort_keys=True)); return 0
if __name__=='__main__':
    try: raise SystemExit(main())
    except C020Blocked as e: print(json.dumps({'status':'BLOCKED','reason':str(e),'sender_status':'UNARMED'})); raise SystemExit(2)
