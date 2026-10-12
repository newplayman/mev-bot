"""Fail-closed TriggerSource for a local Rust feed sidecar."""
from __future__ import annotations
import hashlib, json, queue, re, selectors, socket, sys, threading, time
from pathlib import Path
_ROOT=str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path: sys.path.insert(0,_ROOT)
from scripts.liq_wsnet import feed_conn_guard

class RustSidecarTriggerSource:
    def __init__(self, socket_path, target_pool=(), *, connector=socket.socket, monotonic=time.monotonic, monotonic_ns=time.monotonic_ns, binary_path=None, feed_url_env='RUST_FEED_URL', offline_mock=False, lock_path=None, config_path=None, log_path=None, reader_queue_size=256, r046_seed=None):
        self.socket_path=Path(socket_path); self._connector=connector; self._clock=monotonic; self._mono_ns=monotonic_ns
        self.candidate_pools=sorted({str(x).lower() for x in target_pool} if isinstance(target_pool,(list,tuple,set)) else {str(target_pool).lower()} if target_pool else set())
        self.sock=None; self.latest_seen_seq=None; self._buffer=bytearray(); self._closed=False; self._error=None
        self._records=queue.Queue(maxsize=reader_queue_size); self._state_lock=threading.Lock(); self._reader=None
        self.binary_path=binary_path; self.feed_url_env=feed_url_env; self.offline_mock=offline_mock; self.lock_path=lock_path; self.config_path=config_path; self.log_path=log_path; self.process=None; self._end=False; self._lease=None; self.dropped_messages=0; self._log_start=0
        self._wake_r,self._wake_w=socket.socketpair(); self._wake_r.setblocking(False); self._wake_w.setblocking(False)
        self._last_seq=None; self._last_event_seq=None; self._last_reader_event_seq=None; self._seen=set()
        import random
        self._r046_rng=random.Random(r046_seed) if r046_seed is not None else None
        self._r046_seed=r046_seed; self._sample_seq=None; self._sample_include=False; self._sample_emitted=False
    def connect(self, timeout=5.0):
        if self.sock is not None: raise RuntimeError('sidecar already connected')
        if self._closed: raise RuntimeError('sidecar source is closed')
        if self.binary_path is not None:
            import subprocess
            from pathlib import Path
            if not self.config_path or not self.lock_path: raise ValueError('config_path and lock_path required to launch sidecar')
            cfg={'command':'feed','feed_url_env':self.feed_url_env,'offline_mock':self.offline_mock,'registry':str(self.config_path['registry']),'socket_path':str(self.socket_path),'lock_path':str(self.lock_path)}
            Path(self.config_path['runtime']).write_text(json.dumps(cfg,separators=(',',':')))
            if not self.offline_mock:
                # The spawned sidecar opens the real feed connection: take the host-level slot FIRST (raises FeedGuardRefused, no retry).
                self._lease=feed_conn_guard.acquire(feed_conn_guard.ROBINHOOD_FEED_TAG)
            try:
                self._log_handle=open(self.log_path,'ab') if self.log_path else None
                self._log_start=Path(self.log_path).stat().st_size if self.log_path else 0
                log=self._log_handle if self._log_handle else subprocess.DEVNULL
                self.process=subprocess.Popen([str(self.binary_path),'--config',str(self.config_path['runtime'])],stdin=subprocess.DEVNULL,stdout=log,stderr=log,close_fds=True)
            except BaseException:
                self._release_lease(); raise
        s=self._connector(socket.AF_UNIX,socket.SOCK_STREAM); s.settimeout(timeout)
        try:
            if self._connector is socket.socket:
                end=self._clock()+timeout
                while True:
                    try: s.connect(str(self.socket_path)); break
                    except OSError:
                        if self.process is not None and self.process.poll() is not None: raise RuntimeError(f'sidecar exited {self.process.returncode} before socket accept')
                        if self._clock()>=end: raise
                        time.sleep(.02)
        except Exception:
            s.close()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
                try: self.process.wait(timeout=1)
                except Exception: self.process.kill(); self.process.wait(timeout=1)
            self._scan_log_for_ban()
            if getattr(self,'_log_handle',None): self._log_handle.close()
            self._release_lease()
            raise
        s.setblocking(False); self.sock=s
        self._reader=threading.Thread(target=self._reader_loop,name='r040-sidecar-reader',daemon=True); self._reader.start()
        return {'transport':'unix','path':str(self.socket_path)}
    def _release_lease(self):
        lease,self._lease=self._lease,None
        if lease is not None: lease.release()
    def _scan_log_for_ban(self):
        """A 4xx / Cloudflare challenge in the sidecar log means the feed refused us: persist the ban (no retry anywhere)."""
        if not self.log_path or self.process is None: return
        try:
            with open(self.log_path,'rb') as f:
                f.seek(0,2); f.seek(max(self._log_start,f.tell()-8192)); tail=f.read().decode('utf-8','replace')
        except OSError: return
        if feed_conn_guard.record_text(tail): self._error=self._error or RuntimeError('feed ban recorded by host guard')
    def _fail(self, error):
        with self._state_lock:
            if self._error is None: self._error=error
    def _reader_loop(self):
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(self.sock,selectors.EVENT_READ); sel.register(self._wake_r,selectors.EVENT_READ)
                while not self._closed:
                    ready=sel.select(.2)
                    if any(k.fileobj is self._wake_r for k,_ in ready): return
                    if not any(k.fileobj is self.sock for k,_ in ready): continue
                    try: chunk=self.sock.recv(65536)
                    except BlockingIOError: continue
                    if not chunk:
                        if not self._end: self._fail(EOFError('EOF: sidecar disconnected'))
                        return
                    self._buffer.extend(chunk)
                    if len(self._buffer)>4*1024*1024: raise ValueError('oversized sidecar record exceeds 4 MiB')
                    while b'\n' in self._buffer:
                        line,_,rest=self._buffer.partition(b'\n'); self._buffer=bytearray(rest)
                        if len(line)>4*1024*1024: raise ValueError('oversized sidecar record exceeds 4 MiB')
                        record_ready_ns=self._mono_ns()
                        try: record=json.loads(line)
                        except Exception as e: raise ValueError(f'JSON protocol error: {e}') from e
                        parse_done_ns=self._mono_ns()
                        if record.get('protocol_version') != 1: raise ValueError('unsupported sidecar protocol version')
                        kind=record.get('kind')
                        if kind=='heartbeat':
                            seq=record.get('seq')
                            if type(seq) is not int or seq<0 or (self._last_seq is not None and seq<self._last_seq): raise ValueError('invalid or regressing heartbeat seq')
                            self._last_seq=seq; self.latest_seen_seq=seq
                            continue
                        elif kind=='end': self._end=True; continue
                        elif kind!='event': raise ValueError('unknown sidecar record kind')
                        else:
                            seq=record.get('seq')
                            if type(seq) is not int or seq<0 or (self._last_reader_event_seq is not None and seq<self._last_reader_event_seq): raise ValueError('invalid or regressing event seq')
                            self._last_reader_event_seq=seq
                            if self._r046_rng is not None:
                                if seq != self._sample_seq:
                                    self._sample_seq=seq
                                    self._sample_include=self._r046_rng.random() < .5
                                    self._sample_emitted=False
                                if not self._sample_include or self._sample_emitted:
                                    continue
                                self._sample_emitted=True
                                record['r046_frame_sampled']=True
                                record['r046_selection_seed']=self._r046_seed
                                record['r046_sampling_probability']=.5
                            record['python_record_ready_monotonic_ns']=record_ready_ns
                            record['python_json_parse_done_monotonic_ns']=parse_done_ns
                        try: self._records.put_nowait(record)
                        except queue.Full: self.dropped_messages+=1  # slow consumer must never drop the feed connection: drop newest, counted
        except Exception as e: self._fail(e)
    def next_event(self, deadline):
        while self._clock()<deadline:
            if self._closed: raise RuntimeError('sidecar source closed')
            if self._error: raise RuntimeError(f'Rust sidecar failed closed: {self._error}') from self._error
            try: record=self._records.get(timeout=max(0.0,min(.05,deadline-self._clock())))
            except queue.Empty:
                if self._error: raise RuntimeError(f'Rust sidecar failed closed: {self._error}') from self._error
                if self._end: return None
                if self.process is not None and self.process.poll() is not None and not self._end:
                    self._scan_log_for_ban()
                    self._fail(RuntimeError(f'sidecar exited {self.process.returncode}'))
                    raise RuntimeError(f'Rust sidecar failed closed: {self._error}') from self._error
                if self._closed: raise RuntimeError('sidecar source closed')
                continue
            # Terminal conditions invalidate queued events; never drain after EOF.
            if self._error: raise RuntimeError(f'Rust sidecar failed closed: {self._error}') from self._error
            kind=record.get('kind')
            seq=record.get('seq'); h=record.get('tx_hash'); to=record.get('to'); sel=record.get('selector'); cal=record.get('calldata')
            ordinal=record.get('ordinal')
            frame_ordinal=record.get('frame_ordinal')
            if type(seq) is not int or seq<0 or (self._last_event_seq is not None and seq<self._last_event_seq):
                self._error=ValueError('invalid or regressing event seq'); raise RuntimeError('invalid sidecar event')
            if type(ordinal) is not int or ordinal < 0:
                self._error=ValueError('invalid sidecar transaction ordinal'); raise RuntimeError('invalid sidecar event')
            if type(frame_ordinal) is not int or frame_ordinal <= 0:
                self._error=ValueError('invalid sidecar frame ordinal'); raise RuntimeError('invalid sidecar event')
            if (not all(isinstance(x,str) for x in (h,to,sel,cal)) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',h) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',to) or not re.fullmatch(r'0x[0-9a-fA-F]{8}',sel) or not re.fullmatch(r'0x(?:[0-9a-fA-F]{2}){4,}',cal)):
                self._error=ValueError('malformed event fields'); raise RuntimeError('invalid sidecar event')
            digest=record.get('calldata_sha256')
            if not isinstance(digest,str) or len(digest)!=64 or hashlib.sha256(bytes.fromhex(cal[2:])).hexdigest()!=digest or sel.lower()!=cal[:10].lower():
                self._error=ValueError('calldata digest or selector mismatch'); raise RuntimeError('invalid sidecar event')
            try:
                recv=int(record['recv_monotonic_ns']); decoded=int(record['decode_monotonic_ns']); matched=int(record['match_monotonic_ns'])
                if not 0 <= recv <= decoded <= matched <= self._mono_ns(): raise ValueError('invalid monotonic timing')
            except Exception as e:
                self._error=e; raise RuntimeError('invalid sidecar monotonic time') from e
            if h.lower() in self._seen: continue
            self._seen.add(h.lower()); self._last_event_seq=seq; self._last_seq=seq if self._last_seq is None else max(self._last_seq,seq); self.latest_seen_seq=max(self.latest_seen_seq or 0,self._last_seq)
            record.pop('kind',None); record['tx_ordinal']=ordinal; record['pool_address']=''; record['candidate_pools']=self.candidate_pools; record['swap_topic']='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'; record['match_method']='router_selector_proxy'; record['router_address']=to.lower(); record['evidence_sha256']=digest.lower(); record['recv_to_decode_ns']=int(record.get('decode_monotonic_ns',0))-int(record.get('recv_monotonic_ns',0)); record['decode_to_match_ns']=int(record.get('match_monotonic_ns',0))-int(record.get('decode_monotonic_ns',0)); record['queue_dequeue_mono_ns']=self._mono_ns(); record['queue_delay_ns']=record['queue_dequeue_mono_ns']-int(record.get('match_monotonic_ns',0))
            return record
        return None
    def close(self):
        deadline=time.monotonic()+1.8
        self._closed=True
        try: self._wake_w.send(b'x')
        except OSError: pass
        s,self.sock=self.sock,None
        if s is not None:
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            s.close()
        if self._reader is not None and self._reader is not threading.current_thread(): self._reader.join(timeout=min(.25,max(0,deadline-time.monotonic())))
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try: self.process.wait(timeout=max(.1,deadline-time.monotonic()))
            except Exception:
                self.process.kill(); self.process.wait(timeout=max(.1,min(.2,deadline+0.2-time.monotonic())))
        self._scan_log_for_ban()
        if getattr(self,'_log_handle',None): self._log_handle.close()
        self._release_lease()
