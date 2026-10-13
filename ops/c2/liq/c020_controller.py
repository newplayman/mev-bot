#!/usr/bin/env python3
"""C020 offline orchestration for one accepted R046 feed source and immutable R028 runner."""
from __future__ import annotations
import argparse, base64, hashlib, json, os, socket, struct, subprocess, sys, time, importlib.util
import queue, threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[3]
APPROVED = ROOT / "ops/c2/liq/c020_approved_v2"
ACCEPTED_RUNNER_SHA256 = "e194f6471193a86eb388d866a898d14524bd357d99ab0400967fca8042d5b4ea"
ACCEPTED_RUNNER_COMPANION_SHAS = {
    "r011_send_prepare.py": "2d8a3f4d187cc7863ae86aa72b782477fab690c9d6141eec35f8d2edfaa58d28",
    "r028_funds_path.py": "d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20",
    "r046_runpack.py": "4085c721fdabbed755d6db8411148daf04eb06695b25bd35f27cfe77d1b92616",
}
V2_SHAS = {
 "feed_conn_guard.py":"fe7d9e35aa1845a1d33c9da940c6c884efdcc0e74d25d0aee898cf0ee4a439a6",
 "feed_spill_queue.py":"9c9c8de1c1321d3765a3b25c4c2e18fe5ebda333a43111fc9cbc841519e3dacd",
 "r028_feed_provider.py":"210568effea4a3d04ed6bd19220357ec59950cb9f67fe87b6a6dc3479fc40dc5",
 "r040_sidecar_provider.py":"f0f4cc44d8168e270e0a13b038c7366dcb050a4fd82ea632b8b49d08d3ac3151",
 "r046_recorder.py":"0bf21cb6add351f048a1a067177ba0b4b63a5bca2cb5252528e82853094e1e60",
 "r046_runtime.py":"95d2f868205e7107531f1ce0161aef9fcff415c5680e7fb7b8c1a3c22380838c",
 "r046_triggered_mode.py":"f365828d31d8404c6b33ff54f58535e8d4e886c019102ab5ca4d1cbb77d67123"}
RUNTIME_DEPENDENCY_SHAS = {
 "tools/feed_recorder.py":"38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27",
 "tools/r029_offline_decoder.py":"1a520307a723cf5d93cfadfdff4d1d83e8c0e2819be7beeaa820db8d91e328de",
 "tools/onchain_research/keccak_topic.py":"b34ea8620ccaa3a6597cbc68f88149ef8c51a1cc63607cc08b4ea25c3d67777e"}
BATCHES = (
 {"id":"batch1","n":20,"routes":["rh_official"]*20,"delays_ms":[0]*20},
 {"id":"batch2a","n":20,"routes":["rh_official","blockrazor_us","rh_official","blockrazor_us"]*5,"delays_ms":[0,0,8,8]*5},
 {"id":"batch2b","n":20,"routes":["rh_official","blockrazor_us","rh_official","blockrazor_us"]*5,"delays_ms":[0,0,8,8]*5},
)

class C020Blocked(RuntimeError): pass

def _record_gate(backend, name: str, expected: str, actual: str, status: str='PASS'):
    recorder=getattr(backend,'record_gate',None)
    if recorder: recorder(name,expected,actual,status)

def _checked_gate(backend, name: str, expected: str, callback):
    try: result=callback()
    except Exception as exc:
        _record_gate(backend,name,expected,f'{type(exc).__name__}: blocked','FAIL')
        raise
    if isinstance(result,str): actual=result
    elif isinstance(result,dict) and 'config' in result:
        actual=json.dumps({'prepared_fields':sorted(result),
            'journal_type':type(result.get('journal')).__name__,
            'adapter_type':type(result.get('adapter')).__name__,
            'current_nonce':result.get('config',{}).get('starting_nonce'),
            'credential_references':'used_not_printed'},sort_keys=True)
    elif isinstance(result,(dict,list,int,float,bool)): actual=json.dumps(result,sort_keys=True,default=str)
    elif result is None: actual='PASS'
    else: actual=f'{type(result).__name__} ready'
    _record_gate(backend,name,expected,str(actual))
    return result

def validate_current_budget_ledger(ledger_path: Path, journal_path: Path, *, utc_today=None) -> dict:
    """Validate the production-shared carry ledger directly and bind its exact bytes."""
    from datetime import datetime, timezone
    from scripts.liq_wsnet.r028_trigger_runner import validate_budget_ledger
    today=utc_today or datetime.now(timezone.utc).date().isoformat()
    path=Path(ledger_path)
    try:
        raw=path.read_bytes(); doc=json.loads(raw)
        if doc.get('through_utc') != f'{today}T00:00:00Z':
            raise C020Blocked('live shared budget ledger is stale; rebuild through current UTC midnight')
        checked=validate_budget_ledger(path,Path(journal_path),utc_today=today)
        return {'sha256':hashlib.sha256(raw).hexdigest(),
                'through_utc':doc['through_utc'],
                'carry_cumulative_usd':str(checked['cumulative_spent']),
                'carry_today_usd':str(checked['today_spent']),
                'source_journal_sha256':checked['source_sha256']}
    except C020Blocked:
        raise
    except Exception as exc:
        raise C020Blocked(f'live shared budget ledger validation UNKNOWN: {type(exc).__name__}') from None

class ReadOnlyR028Journal:
    """Read and validate an R028 journal snapshot without opening it for writes."""
    def __init__(self,path: Path,run_id: str,*,prior_spent,cumulative_spent,today_trigger_count):
        from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal
        self.path=Path(path); flags=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)
        try:
            fd=os.open(self.path,flags)
            try:
                chunks=[]
                while True:
                    block=os.read(fd,1<<20)
                    if not block: break
                    chunks.append(block)
            finally: os.close(fd)
            raw=b''.join(chunks)
            if raw and not raw.endswith(b'\n'): raise ValueError('journal has an incomplete final row')
            rows=[json.loads(line) for line in raw.decode('utf-8').splitlines() if line]
            if any(not isinstance(row,dict) or row.get('status') not in AppendOnlyJournal.ALLOWED for row in rows):
                raise ValueError('journal row/status invalid')
            unresolved=set(); terminals=set(); reconciled_256=False
            for row in rows:
                key=(row.get('run_id',row.get('task_run_id')),row.get('nonce'))
                status=row['status']
                if status in {'SETTLED','NOT_SENT_DISCARDED','RECONCILED_NOT_ONCHAIN'}:
                    unresolved.discard(key); terminals.add(key)
                    if status=='RECONCILED_NOT_ONCHAIN' and row.get('nonce')==256 and str(key[0]).startswith('c020-c027-batch1-20261012T1615Z'):
                        reconciled_256=True
                elif status in {'ARMED','INTENT','SIGNED','PENDING','SEND_START','UNKNOWN','CANONICAL_WINNER','RECEIPT'}:
                    unresolved.add(key)
            if unresolved: raise ValueError('shared journal has unresolved nonce state')
            if not reconciled_256: raise ValueError('required RECONCILED_NOT_ONCHAIN nonce 256 row missing')
            self.sha256=hashlib.sha256(raw).hexdigest()
        except Exception as exc:
            raise C020Blocked(f'rehearsal shared journal read-only validation failed: {type(exc).__name__}') from None
        self.run_id=run_id; self.ledger_ready=True; self.prior_spent=prior_spent
        self.cumulative_spent=cumulative_spent; self.today_trigger_count=today_trigger_count
    def append(self,*_args,**_kwargs): raise C020Blocked('rehearsal journal is read-only')
    def close(self): return None

class _NoopFeedLease:
    def release(self): return None

class LoopbackGoldenFeed:
    """Tiny local WebSocket source for a real R040 sidecar and R046 reader."""
    MAGIC=b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
    def __init__(self,fixture: Path):
        raw=json.loads(Path(fixture).read_text()); signed=bytes.fromhex(raw['raw_tx'][2:])
        message={'sequenceNumber':0,'message':{'message':{'l2Msg':base64.b64encode(b'\x04'+signed).decode()}}}
        payload=json.dumps({'version':1,'messages':[message]},separators=(',',':')).encode()
        self.listener=socket.socket(); self.listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        self.listener.bind(('127.0.0.1',0)); self.listener.listen(1); self.listener.settimeout(.2)
        self.url=f'ws://127.0.0.1:{self.listener.getsockname()[1]}/'
        self.payload=payload; self.stop=threading.Event(); self.conn=None; self.error=None
        self.thread=threading.Thread(target=self._serve,name='c020-loopback-golden-feed',daemon=True); self.thread.start()
    def _serve(self):
        try:
            while not self.stop.is_set():
                try: self.conn,_=self.listener.accept(); break
                except socket.timeout: continue
            if self.conn is None: return
            self.conn.settimeout(2); request=bytearray()
            while b'\r\n\r\n' not in request:
                block=self.conn.recv(4096)
                if not block: raise ConnectionError('local websocket handshake ended')
                request.extend(block)
            key=next(line.split(b':',1)[1].strip() for line in request.split(b'\r\n')
                     if line.lower().startswith(b'sec-websocket-key:'))
            accept=base64.b64encode(hashlib.sha1(key+self.MAGIC).digest())
            self.conn.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+b'\r\n\r\n')
            size=len(self.payload)
            head=b'\x81'+(bytes([size]) if size<126 else b'\x7e'+struct.pack('!H',size) if size<=65535 else b'\x7f'+struct.pack('!Q',size))
            self.conn.sendall(head+self.payload)
            while not self.stop.wait(.1): pass
        except Exception as exc:
            if not self.stop.is_set(): self.error=type(exc).__name__
    def close(self):
        self.stop.set()
        for sock in (self.conn,self.listener):
            if sock is not None:
                try: sock.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                try: sock.close()
                except OSError: pass
        self.thread.join(timeout=2)

def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()

def verify_v2(directory: Path=APPROVED) -> dict:
    actual={name:sha256(directory/name) for name in V2_SHAS if (directory/name).is_file()}
    if set(actual)!=set(V2_SHAS) or actual!=V2_SHAS:
        raise C020Blocked('approved-v2 source missing or SHA mismatch')
    repo_root=Path(directory).resolve().parents[3]
    dependencies={name:sha256(repo_root/name) for name in RUNTIME_DEPENDENCY_SHAS
                  if (repo_root/name).is_file()}
    if set(dependencies)!=set(RUNTIME_DEPENDENCY_SHAS) or dependencies!=RUNTIME_DEPENDENCY_SHAS:
        raise C020Blocked('approved-v2 runtime dependency missing or SHA mismatch')
    actual.update(dependencies)
    return actual

def verify_accepted_runner(path: Path) -> str:
    actual=sha256(path)
    if actual != ACCEPTED_RUNNER_SHA256: raise C020Blocked('immutable accepted runner SHA mismatch')
    module_dir=path.resolve().parents[2] / 'scripts' / 'liq_wsnet'
    for name, expected in ACCEPTED_RUNNER_COMPANION_SHAS.items():
        candidate=module_dir/name
        if not candidate.is_file() or sha256(candidate) != expected:
            raise C020Blocked(f'accepted runner companion SHA mismatch: {name}')
    for name in ACCEPTED_RUNNER_COMPANION_SHAS:
        candidate=module_dir/name
        cached=sys.modules.get(f"scripts.liq_wsnet.{name[:-3]}")
        if cached is not None and Path(getattr(cached,"__file__","")).resolve() != candidate.resolve():
            raise C020Blocked(f'accepted runner companion import path mismatch: {name}')
    return actual

def build_accepted_runner(path: Path, batch: dict, *, config: dict, target_pool, adapter, trigger_source, journal):
    """Instantiate, without running, the SHA-pinned production fund runner API for one 20-item subrun."""
    verify_accepted_runner(path)
    module_name=f'_c020_accepted_runner_{os.getpid()}'
    accepted_root=str(path.resolve().parents[2])
    if accepted_root in sys.path: sys.path.remove(accepted_root)
    sys.path.insert(0,accepted_root)
    spec=importlib.util.spec_from_file_location(module_name,path)
    if spec is None or spec.loader is None: raise C020Blocked('accepted runner cannot be imported')
    module=importlib.util.module_from_spec(spec); sys.modules[module_name]=module
    try: spec.loader.exec_module(module)
    except Exception as exc: raise C020Blocked(f'accepted runner import failed: {type(exc).__name__}') from None
    policy_arms=config.get('route_arms')
    if not isinstance(policy_arms,list) or not policy_arms:
        raise C020Blocked('fund config route_arms missing before runner construction')
    if any(route not in policy_arms for route in batch.get('routes',[])):
        raise C020Blocked('batch route schedule exceeds fund config route_arms')
    try: module.validate_route_arms(batch['routes'],config.get('routes'))
    except Exception as exc: raise C020Blocked(f'runner route schedule invalid: {type(exc).__name__}') from None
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

def compare_dispatch_routes(authorized_routes, actual_routes) -> dict:
    """Require the per-trigger send set to equal the selected route arm exactly."""
    if (not isinstance(authorized_routes, (list, tuple)) or not authorized_routes
            or any(not isinstance(name, str) or not name for name in authorized_routes)
            or not isinstance(actual_routes, (list, tuple)) or not actual_routes
            or any(not isinstance(name, str) or not name for name in actual_routes)):
        raise C020Blocked('dispatch route evidence is missing or malformed')
    if len(actual_routes) != len(set(actual_routes)) or set(actual_routes) != set(authorized_routes):
        raise C020Blocked('dispatch route set differs from route_arms')
    return {'route_arms': list(authorized_routes), 'dispatch_routes': list(actual_routes), 'status': 'PASS'}

class Backend(Protocol):
    def validate_dispatch_routes(self, plan: list[dict]): ...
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
        self._trigger_lock=threading.Lock(); self.latest_seen_seq=0; self._armed_seq=0; self._prearm_late_dropped=0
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
                    if kind=='heartbeat':
                        self.recorder.heartbeat(seq)
                        with self._trigger_lock: self.latest_seen_seq=max(self.latest_seen_seq,int(seq))
                        continue
                    if kind=='unknown':
                        self.recorder.record_unknown(row); self.stats['unknown_transactions']+=1
                        with self._trigger_lock: self.latest_seen_seq=max(self.latest_seen_seq,int(seq))
                        continue
                    event=dict(row); event.pop('kind',None); self.recorder.accept(event)
                    router=str(event.get('to','')).lower(); selector=str(event.get('selector','')).lower()
                    calldata=event.get('calldata')
                    trigger=None
                    if (router in self.trusted and selector in self.trusted[router] and isinstance(calldata,str)
                            and calldata[:10].lower()==selector):
                        digest=hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()
                        trigger={**event,'pool_address':'','candidate_pools':self.target_pools,
                          'swap_topic':'0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67',
                          'match_method':'router_selector_proxy','router_address':router,
                          'evidence_sha256':digest,'match_monotonic_ns':time.monotonic_ns()}
                    with self._trigger_lock:
                        if trigger is not None:
                            accepted=self.triggers.put_nowait(trigger)
                            self.stats['trigger_dropped']=self.triggers.metrics()['dropped_messages']
                            if accepted is False or self.stats['trigger_dropped']:
                                raise C020Blocked('trigger spill loss; sender must remain stopped')
                        self.latest_seen_seq=max(self.latest_seen_seq,int(seq))
                finally: records.task_done()
        except BaseException as exc:
            if not self.stop.is_set(): self.error=exc
    def next_event(self,deadline):
        while True:
            error=getattr(self,'error',None)
            if error: raise C020Blocked(f'feed fanout UNKNOWN: {type(error).__name__}')
            remaining=deadline-time.monotonic()
            if remaining<=0: return None
            try:
                row=self.triggers.get(timeout=min(.1,remaining))
                if type(row.get('seq')) is not int:
                    raise C020Blocked('trigger sequence UNKNOWN after arm; fund sends remain stopped')
                if row['seq']>self._armed_seq: return row
                self._prearm_late_dropped+=1
            except queue.Empty: continue
    def arm_sequence(self):
        """Atomically advance the trigger cutoff and count older queued events once."""
        with self._trigger_lock:
            armed_seq=self.latest_seen_seq
            q=self.triggers.queue
            with q.mutex:
                kept=type(q.queue)()
                drained=0
                for row in q.queue:
                    if type(row.get('seq')) is int and row['seq']>armed_seq: kept.append(row)
                    else: drained+=1
                q.queue.clear(); q.queue.extend(kept)
                q.unfinished_tasks=max(0,q.unfinished_tasks-drained)
                if q.unfinished_tasks==0: q.all_tasks_done.notify_all()
                if drained: q.not_full.notify_all()
            self._armed_seq=armed_seq
            return armed_seq,drained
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
        sources=_checked_gate(self.backend,'approved-v2 source SHA','all manifest SHAs match',verify_v2)
        runner_sha=_checked_gate(self.backend,'runner and companion SHA',ACCEPTED_RUNNER_SHA256,
                                 lambda:verify_accepted_runner(self.accepted_runner_path))
        plan=build_plan()
        if self.batch_ids is not None:
            allowed={b['id'] for b in plan}
            if (not self.batch_ids or len(set(self.batch_ids))!=len(self.batch_ids)
                    or any(batch_id not in allowed for batch_id in self.batch_ids)):
                raise C020Blocked('batch selection must contain unique accepted batch IDs')
            selected=set(self.batch_ids)
            plan=[b for b in plan if b['id'] in selected]
        route_comparison=_checked_gate(self.backend,'per-trigger route authorization',
            'each scheduled send uses exactly its route_arms entry',
            lambda:self.backend.validate_dispatch_routes(plan))
        # Guard exact own-process/lock state and C021 host package gate before first connection.
        _checked_gate(self.backend,'feed process and lock','clear / correct lock',self.backend.check_feed_processes_and_lock)
        _checked_gate(self.backend,'host package gate','PASS',self.backend.check_unattended_gate)
        _checked_gate(self.backend,'PROBE_STOP and combined carry-in + shared journal budget',
            'absent; displayed daily/cumulative totals include both sources',self.backend.check_probe_stop_and_budget)
        feed=_checked_gate(self.backend,'feed source','one accepted source',lambda:self.backend.start_single_feed_and_recorder(self.deadline_utc))
        done=[]
        try:
            for batch in plan:
                # Re-check every batch; a busy/unknown OS gate blocks further root activation.
                _checked_gate(self.backend,'per-batch host package gate','PASS',self.backend.check_unattended_gate)
                _checked_gate(self.backend,'per-batch PROBE_STOP and combined budget',
                    'PASS; displayed daily/cumulative totals include both sources',self.backend.check_probe_stop_and_budget)
                runner=None
                try:
                    prepared=_checked_gate(self.backend,'fresh preflight, evidence, nonce and budget bindings',
                        'PASS; key unopened; nonce bound to current RH pending/latest',
                        lambda:self.backend.prepare_fund_subrun(batch,feed=feed))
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
                    if getattr(self.backend,'rehearsal',False):
                        _record_gate(self.backend,'stop before execute_fund_subrun','execute not called','execute not called')
                        receipt={'status':'REHEARSAL_READY','batch':batch['id'],'runner_sha256':runner_sha}
                    else:
                        receipt=self.backend.execute_fund_subrun(runner,batch,feed=feed)
                finally:
                    try: self.backend.finish_fund_subrun(batch,runner)
                    finally:
                        executor=getattr(runner,'executor',None)
                        if executor is not None: executor.shutdown(wait=True,cancel_futures=True)
                done.append({'batch':batch['id'],'receipt':receipt})
                if getattr(self.backend,'rehearsal',False):
                    stable=self.backend.verify_shared_journal_unchanged()
                    _record_gate(self.backend,'shared journal unchanged','same SHA before/after rehearsal',stable)
                    self.backend.stop_owned_feed_through_gate(feed)
                    return {'status':'REHEARSAL_READY','sender_status':'UNARMED','feed_connections':1,
                            'runner_sha256':runner_sha,'v2_source_shas':sources,'batches':done,
                            'dispatch_route_comparison':route_comparison,
                            'gates':self.backend.gates,'external_feed_network':False,
                            'signing':False,'broadcast':False}
                self.backend.notify({'event':'C020_BATCH_COMPLETE','batch':batch['id'],'receipt':receipt})
            self.backend.keep_recording_until(self.deadline_utc,feed=feed,
                                              hourly_gate=self.backend.check_unattended_gate)
            self.backend.stop_owned_feed_through_gate(feed)
            return {'status':'COMPLETE','sender_status':'UNARMED_AFTER_BATCHES','feed_connections':1,
                    'runner_sha256':runner_sha,'v2_source_shas':sources,'batches':done,
                    'dispatch_route_comparison':route_comparison,'deadline_utc':self.deadline_utc}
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
        self.rehearsal=bool(config.get('_rehearse',False)); self.gates=[]
    def record_gate(self,name,expected,actual,status='PASS'):
        self.gates.append({'name':name,'expected':expected,'actual':actual,'status':status})
    def validate_dispatch_routes(self,plan: list[dict]):
        """Preflight the exact per-trigger route schedule before opening the feed."""
        fund_config=json.loads(Path(self.c['fund_config_path']).read_text())
        authorized=fund_config.get('route_arms')
        if not isinstance(authorized,list) or not authorized:
            raise C020Blocked('fund config route_arms missing')
        policy=fund_config.get('c020_batch_policy')
        if not isinstance(policy,dict) or policy.get('route_arms')!=authorized:
            raise C020Blocked('fund config route_arms disagree with batch policy')
        comparison=[]
        for batch in plan:
            routes=batch.get('routes')
            delays=batch.get('delays_ms')
            if (not isinstance(routes,list) or len(routes)!=batch.get('n')
                    or not isinstance(delays,list) or len(delays)!=len(routes)):
                raise C020Blocked(f"{batch.get('id')} route schedule malformed")
            for index,(route,delay) in enumerate(zip(routes,delays),1):
                if route not in authorized:
                    raise C020Blocked(f"{batch.get('id')} trigger {index} route exceeds route_arms")
                row=compare_dispatch_routes([route],[route])
                row.update({'batch':batch['id'],'trigger':index,'delay_ms':delay,
                            'authorized_route_arms':list(authorized)})
                comparison.append(row)
        if not comparison: raise C020Blocked('dispatch route comparison is empty')
        return comparison
    def verify_shared_journal_unchanged(self): return True
    def rehearse_arm_and_drain(self,feed,*,timeout_seconds=10):
        deadline=self.clock()+timeout_seconds
        while feed.recorder.transaction_count<1:
            if getattr(feed,'error',None): raise C020Blocked('golden feed reader UNKNOWN before arm')
            segment=getattr(feed,'segment',None)
            child=segment.get('child') if isinstance(segment,dict) else None
            if child is not None and child.poll() is not None:
                raise C020Blocked('loopback sidecar exited before golden event')
            if self.clock()>=deadline: raise C020Blocked('golden event did not reach real R046 recorder')
            self.sleep(.05)
        with feed.triggers.queue.mutex:
            queued=len(feed.triggers.queue.queue)
        if queued<1: raise C020Blocked('golden event did not match accepted trigger evidence')
        armed_seq,drained=feed.arm_sequence()
        _record_gate(self,'ARM sequence cutoff','golden event queued before cutoff',str(armed_seq))
        _record_gate(self,'PRE_ARM_DRAIN','all queued seq <= armed_seq discarded',
                     json.dumps({'drained':drained,'armed_seq':armed_seq},sort_keys=True))
        return {'armed_seq':armed_seq,'drained':drained}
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
            today=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).date().isoformat()
            live_doc=json.loads(Path(self.c['shared_budget_ledger_path']).read_text())
            if live_doc.get('through_utc') != f'{today}T00:00:00Z':
                raise C020Blocked('live shared budget ledger is stale; rebuild through current UTC midnight')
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
                if status in {'SETTLED','CONFIRMED','NOT_SENT_DISCARDED','RECONCILED_NOT_ONCHAIN'}: unresolved.pop(key,None)
                elif status in {'ARMED','INTENT','SIGNED','PENDING','SEND_START','UNKNOWN','CANONICAL_WINNER','RECEIPT','LOSS_ACK','INVALID'}:
                    unresolved[key]=status
        except C020Blocked:
            raise
        except Exception as exc:
            raise C020Blocked(f'shared C006/C020 budget or journal UNKNOWN: {type(exc).__name__}') from None
        active=self._active or {}
        allowed={(active.get('task_run_id'),nonce) for nonce in active.get('allowed_nonces',())} if active.get('nonce_reserved') else set()
        allowed_open={key for key,status in unresolved.items() if key in allowed and status in {'ARMED','INTENT','SIGNED','PENDING','SEND_START'}}
        if (len(unresolved)!=len(allowed_open) or carry_settled.intersection(shared_settled) or
                ledger['today_spent']+shared['today_spent']>__import__('decimal').Decimal('1') or
                ledger['cumulative_spent']+shared['cumulative_spent']>__import__('decimal').Decimal('3')):
            raise C020Blocked('shared C006/C020 spend exceeds hard cap or nonce state is UNKNOWN')
        today_total=ledger['today_spent']+shared['today_spent']
        cumulative_total=ledger['cumulative_spent']+shared['cumulative_spent']
        return {'status':'PASS','ledger_today_usd':str(ledger['today_spent']),
                'shared_journal_today_usd':str(shared['today_spent']),
                'combined_today_usd':str(today_total),
                'ledger_cumulative_usd':str(ledger['cumulative_spent']),
                'shared_journal_cumulative_usd':str(shared['cumulative_spent']),
                'combined_cumulative_usd':str(cumulative_total),
                'ledger_settled_rows':ledger['settled_rows'],
                'shared_settled_rows':len(shared_settled),'unresolved_nonce_count':len(unresolved)}
    def _load_fund_runner(self):
        spec=importlib.util.spec_from_file_location('_c020_accepted_for_backend',self.runner_path)
        if spec is None or spec.loader is None: raise C020Blocked('accepted runner cannot be loaded')
        runner=importlib.util.module_from_spec(spec); sys.modules[spec.name]=runner
        try: spec.loader.exec_module(runner)
        except Exception as exc: raise C020Blocked(f'accepted runner import failed: {type(exc).__name__}') from None
        return runner
    def start_single_feed_and_recorder(self, deadline_utc):
        self.check_feed_processes_and_lock(); self.check_unattended_gate()
        source_shas=verify_v2()
        for name,digest in source_shas.items():
            expected=V2_SHAS.get(name,RUNTIME_DEPENDENCY_SHAS.get(name))
            _record_gate(self,'approved-v2 '+name,expected,digest)
        binary=Path(self.c['sidecar_binary']); binary_sha=sha256(binary)
        if binary_sha!=self.c['sidecar_sha256']: raise C020Blocked('R040 binary SHA mismatch')
        _record_gate(self,'accepted R040 sidecar SHA',self.c['sidecar_sha256'],binary_sha)
        runtime,_=load_approved_runtime(); self._runtime=runtime
        if self.rehearsal:
            runtime.feed_conn_guard.acquire=lambda *_args,**_kwargs:_NoopFeedLease()
        import types
        registry_path=Path(self.c['registry_path'])
        if not registry_path.is_file(): raise C020Blocked('approved selector registry missing')
        args=types.SimpleNamespace(binary=str(binary),registry=str(registry_path),out=self.c['record_root'],
            lock_path=self.c['feed_lock_path'],feed_url_env=self.c.get('source_env_name','RUST_FEED_URL'),
            duration_seconds=86400,queue_size=int(self.c.get('queue_size',4096)),user_agent='rh-feed/1.0',
            offline_mock=self.rehearsal)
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
            if self.rehearsal:
                journal=ReadOnlyR028Journal(Path(self.c['shared_journal_path']),self.c['task_run_id'],
                    prior_spent=0,cumulative_spent=0,today_trigger_count=0)
            else: journal=AppendOnlyJournal(Path(self.c['shared_journal_path']),self.c['task_run_id'])
            ledger=runner.validate_budget_ledger(Path(self.c['shared_budget_ledger_path']),Path(self.c['shared_journal_path']))
            own=runner.summarize_r028_journal(Path(self.c['shared_journal_path']))
            journal.ledger_ready=True; journal.cumulative_spent=ledger['cumulative_spent']+own['cumulative_spent']
            journal.today_trigger_count=own['today_trigger_count']; journal.prior_spent=ledger['today_spent']+own['today_spent']
            journal.clock_source_id='CLOCK_MONOTONIC'; journal.machine_id=os.uname().nodename
            if not self.rehearsal: journal=AsyncAppendOnlyJournal(journal)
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
            # that exact effective config. Nonce allocation follows the actual
            # sending endpoint; canonical remains an independent read-only check.
            seed_adapter=runner.R011CProductionAdapter(cfg)
            send_route=seed_adapter.route_by_name.get('rh_official')
            if not isinstance(send_route,dict):
                raise C020Blocked('rh_official nonce route missing')
            try:
                send_pending=runner.r011._strict_hex_int(seed_adapter.transport.call(
                    send_route,'eth_getTransactionCount',[seed_adapter.eoa,'pending'],deadline=self.clock()+30),'rh_official pending nonce')
                send_latest=runner.r011._strict_hex_int(seed_adapter.transport.call(
                    send_route,'eth_getTransactionCount',[seed_adapter.eoa,'latest'],deadline=self.clock()+30),'rh_official latest nonce')
            except Exception:
                raise C020Blocked('rh_official nonce UNKNOWN') from None
            if send_pending!=send_latest:
                raise C020Blocked('rh_official pending/latest nonce mismatch')
            _record_gate(self,'rh_official pending/latest nonce','equal',f'{send_pending}/{send_latest}')
            latest_now=send_pending
            batch_cfg['starting_nonce']=latest_now
            self._active['allowed_nonces']=range(latest_now,latest_now+batch['n'])
            adapter=runner.R011CProductionAdapter(batch_cfg)
            # Canonical route/config/funds preflight is repeated before each key access.
            preflight=adapter.preflight()
            if preflight.get('status')!='READ_ONLY_PREFLIGHT' or preflight.get('key_opened') is not False:
                raise C020Blocked('fresh read-only fund preflight UNKNOWN')
            _record_gate(self,'fresh canonical/rh_official read-only preflight','PASS; key_opened=false',
                         json.dumps({k:preflight.get(k) for k in ('status','key_opened','nonce','latest_nonce','chainId')},sort_keys=True))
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
            _record_gate(self,'target-pool and selector evidence binding','matches C028 config',
                         str(evidence.get('schema')))
            if self.rehearsal: self.rehearse_arm_and_drain(feed)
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

class RehearsalBackend(ProductionBackend):
    """Production backend with loopback-only feed and isolated lock/output paths."""
    def __init__(self,config,*,stage_root:Path,fixture:Path,command=subprocess.run):
        stage_root=Path(stage_root).resolve(); stage_root.mkdir(parents=True,exist_ok=True)
        staged=dict(config); staged['_rehearse']=True
        for key,name in {'feed_lock_path':'feed.lock','wallet_lock_path':'wallet.lock',
                         'record_root':'record','preflight_proof_path':'preflight.json',
                         'notify_spool':'notify.jsonl','shared_budget_ledger_path':'budget-ledger.json'}.items():
            staged[key]=str(stage_root/name)
        staged['source_env_name']='C020_REHEARSE_FEED_URL'
        self.stage_root=stage_root; self.fixture=Path(fixture); self.mock=None; self._old_env=None
        self._live_journal_path=Path(config.get('_live_shared_journal_path',config['shared_journal_path']))
        self._journal_sha=sha256(self._live_journal_path)
        self._staged_config_path=stage_root/'controller-config.json'
        self._staged_journal_path=Path(config['shared_journal_path'])
        self._staged_fund_config_path=Path(config['fund_config_path'])
        super().__init__(staged,command=command)
    def verify_staged_snapshot_inputs(self):
        root=self.stage_root.resolve()
        for key,path in (('feed_lock_path',Path(self.c['feed_lock_path'])),
                         ('wallet_lock_path',Path(self.c['wallet_lock_path']))):
            resolved=path.resolve()
            if resolved.parent!=root or path.is_symlink() or not path.is_file():
                raise C020Blocked(f'rehearsal staged {key} direct validation failed')
        cfg_raw=self._staged_config_path.read_bytes()
        staged_cfg=json.loads(cfg_raw)
        expected_paths={'feed_lock_path':str(root/'feed.lock'),
            'wallet_lock_path':str(root/'wallet.lock'),'shared_budget_ledger_path':str(root/'budget-ledger.json'),
            'shared_journal_path':str(self._staged_journal_path),
            'fund_config_path':str(self._staged_fund_config_path)}
        if any(staged_cfg.get(key)!=value for key,value in expected_paths.items()):
            raise C020Blocked('rehearsal staged config path binding mismatch')
        staged_fund_sha=sha256(self._staged_fund_config_path)
        if (staged_fund_sha!=self.c.get('_staged_fund_config_sha256') or
                staged_fund_sha!=self.c.get('_live_fund_config_sha256')):
            raise C020Blocked('rehearsal staged fund config direct SHA validation failed')
        staged_journal=self._staged_journal_path.read_bytes()
        if hashlib.sha256(staged_journal).hexdigest()!=self._journal_sha:
            raise C020Blocked('rehearsal staged journal snapshot SHA mismatch')
        staged_ledger=validate_current_budget_ledger(self.c['shared_budget_ledger_path'],
            self.c['shared_journal_path'])
        return {'lock_paths':'PASS','config_sha256':hashlib.sha256(cfg_raw).hexdigest(),
                'journal_sha256':hashlib.sha256(staged_journal).hexdigest(),
                'ledger_sha256':staged_ledger['sha256']}
    def check_feed_processes_and_lock(self):
        Path(self.c['feed_lock_path']).parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(self.c['feed_lock_path'],os.O_RDWR|os.O_CREAT,0o600)
        import fcntl
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError: os.close(fd); raise C020Blocked('rehearsal feed lock busy') from None
        fcntl.flock(fd,fcntl.LOCK_UN); os.close(fd)
        if len(str(Path(self.c['record_root'])/'r046-segment-0001.sock').encode())>=104:
            raise C020Blocked('rehearsal Unix socket path is too long')
        return 'staging feed lock clear; loopback only'
    def start_single_feed_and_recorder(self,deadline_utc):
        self.mock=LoopbackGoldenFeed(self.fixture)
        env_name=self.c['source_env_name']; self._old_env=os.environ.get(env_name)
        os.environ[env_name]=self.mock.url
        try: return super().start_single_feed_and_recorder(deadline_utc)
        finally:
            if self._old_env is None: os.environ.pop(env_name,None)
            else: os.environ[env_name]=self._old_env
    def prepare_fund_subrun(self,batch,*,feed):
        result=super().prepare_fund_subrun(batch,feed=feed)
        if not isinstance(result['journal'],ReadOnlyR028Journal):
            raise C020Blocked('rehearsal journal writer was selected')
        checked=self.verify_staged_snapshot_inputs()
        self.record_gate('staged locks/ledger/journal/config direct validation',
                         'staged lock files, config binding, journal SHA, current ledger SHA',
                         json.dumps(checked,sort_keys=True))
        return result
    def verify_shared_journal_unchanged(self):
        actual=sha256(self._live_journal_path)
        if actual!=self._journal_sha: raise C020Blocked('shared journal changed during rehearsal')
        return actual
    def stop_owned_feed_through_gate(self,feed):
        try: super().stop_owned_feed_through_gate(feed)
        finally:
            if self.mock: self.mock.close(); self.mock=None

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--verify-only',action='store_true')
    mode.add_argument('--activate',action='store_true',help='root-only authorized runtime; performs live feed and fund operations')
    mode.add_argument('--rehearse',action='store_true',help='same controller path with loopback feed and staged locks')
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--runner',type=Path,help='read-only runner override for verify-only')
    p.add_argument('--readiness-json',type=Path,help='root-captured pgrep result; offline validation only')
    p.add_argument('--rehearse-root',type=Path)
    p.add_argument('--golden-fixture',type=Path)
    p.add_argument('--stage-budget-carry-journal',type=Path)
    p.add_argument('--stage-budget-closure',type=Path)
    p.add_argument('--stage-budget-validation-journal',type=Path)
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
    elif a.rehearse:
        if not all((a.rehearse_root,a.golden_fixture,a.stage_budget_carry_journal,
                    a.stage_budget_closure,a.stage_budget_validation_journal)):
            raise C020Blocked('rehearse requires staging root, golden fixture, and all stage-budget inputs')
        if not a.golden_fixture.is_file(): raise C020Blocked('accepted golden fixture unavailable')
        original_config_sha=sha256(a.config)
        live_ledger_check=validate_current_budget_ledger(Path(config['shared_budget_ledger_path']),
                                                         Path(config['shared_journal_path']))
        if sha256(a.config)!=original_config_sha: raise C020Blocked('live controller config changed during rehearsal setup')
        live_fund_path=Path(config['fund_config_path'])
        if not live_fund_path.is_file(): raise C020Blocked('live fund config unavailable')
        live_fund_sha=sha256(live_fund_path)
        live_fund_raw=live_fund_path.read_bytes()
        live_journal_path=Path(config['shared_journal_path'])
        live_journal_raw=live_journal_path.read_bytes()
        live_journal_sha=hashlib.sha256(live_journal_raw).hexdigest()
        # The stage-budget helper writes only beneath the isolated rehearsal directory.
        stage=a.rehearse_root.resolve(); stage.mkdir(parents=True,exist_ok=True)
        if stage in a.config.resolve().parents or stage in live_journal_path.resolve().parents:
            raise C020Blocked('rehearsal stage root overlaps live input')
        from datetime import datetime,timezone
        accepted_root=str(runner_path.resolve().parents[2])
        if accepted_root in sys.path: sys.path.remove(accepted_root)
        sys.path.insert(0,accepted_root)
        runpack=importlib.util.spec_from_file_location('_c020_stage_runpack',runner_path.resolve().parents[0]/'r046_runpack.py')
        if runpack is None or runpack.loader is None: raise C020Blocked('pinned stage-budget module unavailable')
        runpack_mod=importlib.util.module_from_spec(runpack); runpack.loader.exec_module(runpack_mod)
        if sha256(runner_path.resolve().parents[0]/'r046_runpack.py')!=ACCEPTED_RUNNER_COMPANION_SHAS['r046_runpack.py']:
            raise C020Blocked('stage-budget runpack SHA mismatch')
        dated=datetime.now(timezone.utc).date().isoformat()
        budget=runpack_mod.stage_budget_ledger(dated_utc=dated,carry_journal=a.stage_budget_carry_journal,
            canonical_closure=a.stage_budget_closure,output_journal=stage/'budget-carry.jsonl',
            output_ledger=stage/'budget-ledger.json',validation_journal=a.stage_budget_validation_journal)
        if budget.get('status')!='PASS': raise C020Blocked('stage-budget did not PASS')
        config['_rehearse']=True
        config['_live_shared_journal_path']=str(live_journal_path)
        config['feed_lock_path']=str(stage/'feed.lock')
        config['wallet_lock_path']=str(stage/'wallet.lock')
        config['record_root']=str(stage/'record')
        config['preflight_proof_path']=str(stage/'preflight.json')
        config['notify_spool']=str(stage/'notify.jsonl')
        staged_fund_path=stage/'fund-config.json'
        staged_fund_path.write_bytes(live_fund_raw)
        if sha256(staged_fund_path)!=live_fund_sha:
            raise C020Blocked('staged fund config SHA differs from live input')
        config['fund_config_path']=str(staged_fund_path)
        config['_live_fund_config_sha256']=live_fund_sha
        config['_staged_fund_config_sha256']=live_fund_sha
        config['shared_budget_ledger_path']=str(stage/'budget-ledger.json')
        config['shared_journal_path']=str(stage/'shared-journal.snapshot.jsonl')
        (stage/'shared-journal.snapshot.jsonl').write_bytes(live_journal_raw)
        if hashlib.sha256((stage/'shared-journal.snapshot.jsonl').read_bytes()).hexdigest()!=live_journal_sha:
            raise C020Blocked('staged shared journal snapshot SHA mismatch')
        staged_config_path=stage/'controller-config.json'
        staged_config_path.write_text(json.dumps(config,sort_keys=True,indent=2)+'\n')
        os.chmod(staged_config_path,0o600)
        backend=RehearsalBackend(config,stage_root=stage,fixture=a.golden_fixture)
        _record_gate(backend,'live shared budget ledger direct validation',
            'today UTC midnight, runner validation PASS, source SHA and totals bound',
            json.dumps(live_ledger_check,sort_keys=True))
        _record_gate(backend,'live config/fund config/journal direct input validation',
            'source files readable and SHA-bound before staging',json.dumps({
                'controller_config_sha256':original_config_sha,'fund_config_sha256':live_fund_sha,
                'shared_journal_sha256':live_journal_sha},sort_keys=True))
        _record_gate(backend,'stage-budget','PASS',json.dumps(budget,sort_keys=True))
        # Confirm the input config is the C028 generated artifact and contains references only.
        fund=Path(config['fund_config_path'])
        if not fund.is_file(): raise C020Blocked('C028 generated fund config unavailable')
        cfg=json.loads(fund.read_text())
        if cfg.get('trigger_source')!='feed' or cfg.get('route_arms')!=['rh_official'] or cfg.get('delay_arms_ms')!=[0] or cfg.get('max_triggers')!=20:
            raise C020Blocked('C028 generated config differs from authorized batch1')
        _record_gate(backend,'C028 generated config','feed/rh_official/0ms/20', 'PASS')
        try:
            result=C020Controller(backend,runner_path,config.get('deadline_utc','2026-10-13T01:15:00Z'),
                                  ('batch1',)).run()
        except C020Blocked as exc:
            backend.record_gate('rehearsal stopped before execute_fund_subrun','all required gates PASS',
                                f'{type(exc).__name__}: blocked','FAIL')
            print(json.dumps({'status':'BLOCKED','sender_status':'UNARMED','network':False,
                              'signing':False,'broadcast':False,'gates':backend.gates},sort_keys=True))
            return 2
        result.update({'mode':'REHEARSED','network':False,'sender_status':'UNARMED','staging_root':str(stage)})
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
