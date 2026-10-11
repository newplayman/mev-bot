import hashlib, json, socket, threading, time
import os, fcntl
from pathlib import Path
import pytest
from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource

@pytest.fixture
def sidecar_pair(tmp_path):
    client, peer=socket.socketpair()
    src=RustSidecarTriggerSource(tmp_path/'unused.sock','0x'+'12'*20,connector=lambda *_: client); src.connect()
    yield src,peer
    src.close(); peer.close()

def send(sock, row):
    row.setdefault('protocol_version',1)
    sock.sendall(json.dumps(row,separators=(',',':')).encode()+b'\n')
def event(seq=2,h='0x'+'11'*32):
    return {'kind':'event','seq':seq,'frame_ordinal':seq-1,'ordinal':0,'tx_hash':h,'to':'0x'+'22'*20,'selector':'0xaabbccdd','calldata':'0xaabbccdd00','calldata_sha256':hashlib.sha256(bytes.fromhex('aabbccdd00')).hexdigest(),'recv_monotonic_ns':10,'decode_monotonic_ns':12,'match_monotonic_ns':14}

def test_heartbeat_advances_latest_seq_even_without_match(sidecar_pair):
    src,s=sidecar_pair; send(s,{'kind':'heartbeat','seq':1}); send(s,event())
    got=src.next_event(time.monotonic()+1); assert got['seq']==2 and src.latest_seen_seq==2
    from scripts.liq_wsnet.r028_trigger_runner import validate_trigger
    trig=validate_trigger(got,'0x'+'12'*20,{'0x'+'22'*20:['0xaabbccdd']})
    assert trig.router_address=='0x'+'22'*20 and trig.match_method=='router_selector_proxy'

def test_eof_fails_closed(sidecar_pair):
    src,s=sidecar_pair; s.close()
    with pytest.raises(RuntimeError,match='EOF'): src.next_event(time.monotonic()+1)

def test_background_reader_advances_heartbeat_and_eof_invalidates_queued_event(sidecar_pair):
    src,s=sidecar_pair; send(s,event()); send(s,{'kind':'heartbeat','seq':100})
    deadline=time.monotonic()+1
    while src.latest_seen_seq!=100 and time.monotonic()<deadline: time.sleep(.005)
    assert src.latest_seen_seq==100
    s.close()
    while src._error is None and time.monotonic()<deadline+1: time.sleep(.005)
    with pytest.raises(RuntimeError,match='EOF'): src.next_event(time.monotonic()+1)

def test_bounded_real_socket_reader_overflow_is_terminal(sidecar_pair):
    src,s=sidecar_pair
    src.close(); s.close()
    c,p=socket.socketpair(); src=RustSidecarTriggerSource('/unused','0x'+'12'*20,connector=lambda *_:c,reader_queue_size=4);src.connect()
    row=event();row['protocol_version']=1
    payload=(json.dumps(row,separators=(',',':'))+'\n').encode()
    for _ in range(8): p.sendall(payload)
    deadline=time.monotonic()+1
    while src._error is None and time.monotonic()<deadline: time.sleep(.005)
    assert src._error is not None and 'queue full' in str(src._error)
    with pytest.raises(RuntimeError,match='queue full'): src.next_event(time.monotonic()+1)
    src.close();p.close()

def test_explicit_end_marker_drains_only_normal_replay(sidecar_pair):
    src,s=sidecar_pair; send(s,event()); send(s,{'kind':'end','frame_count':1}); s.close()
    assert src.next_event(time.monotonic()+1)['seq']==2
    assert src.next_event(time.monotonic()+1) is None

def test_malformed_record_fails_closed(sidecar_pair):
    src,s=sidecar_pair; s.sendall(b'{bad}\n')
    with pytest.raises(RuntimeError,match='JSON'): src.next_event(time.monotonic()+1)

def test_unsupported_protocol_version_fails_closed(sidecar_pair):
    src,s=sidecar_pair;send(s,{'kind':'heartbeat','seq':1,'protocol_version':2})
    with pytest.raises(RuntimeError,match='protocol version'):src.next_event(time.monotonic()+1)

def test_regressing_heartbeat_fails_closed(sidecar_pair):
    src,s=sidecar_pair; send(s,{'kind':'heartbeat','seq':8}); send(s,{'kind':'heartbeat','seq':7})
    with pytest.raises(RuntimeError,match='heartbeat'): src.next_event(time.monotonic()+1)

def test_duplicate_event_is_suppressed_and_next_event_kept(sidecar_pair):
    src,s=sidecar_pair; send(s,event()); send(s,event(seq=3)); send(s,event(seq=4,h='0x'+'33'*32))
    a=src.next_event(time.monotonic()+1); b=src.next_event(time.monotonic()+1)
    assert (a['seq'],b['seq'])==(2,4)

def test_close_unblocks_blocked_next_event(sidecar_pair):
    src,_=sidecar_pair; result=[]
    t=threading.Thread(target=lambda: result.append(pytest.raises(RuntimeError,src.next_event,time.monotonic()+10)))
    t.start(); time.sleep(.02); start=time.monotonic(); src.close(); t.join(2)
    assert not t.is_alive() and time.monotonic()-start<2

def test_oversized_sidecar_buffer_fails_closed(sidecar_pair):
    src,peer=sidecar_pair; peer.settimeout(1)
    errors=[]
    def flood():
        try:
            block=b'x'*65536
            for _ in range(80): peer.sendall(block)
        except OSError as e: errors.append(e)
    t=threading.Thread(target=flood,daemon=True);t.start()
    with pytest.raises(RuntimeError,match='oversized'):
        src.next_event(time.monotonic()+3)
    src.close(); t.join(1)
    assert not t.is_alive()


def test_regressing_event_seq_fails_closed(sidecar_pair):
    src,peer=sidecar_pair; send(peer,event(seq=9))
    deadline=time.monotonic()+1
    while src._records.empty() and time.monotonic()<deadline: time.sleep(.005)
    assert src.next_event(time.monotonic()+1)['seq']==9
    send(peer,event(seq=8,h='0x'+'33'*32))
    while src._error is None and time.monotonic()<deadline+1: time.sleep(.005)
    with pytest.raises(RuntimeError,match="event"): src.next_event(time.monotonic()+1)

def test_bad_monotonic_time_fails_closed(sidecar_pair):
    src,s=sidecar_pair; row=event(); row['recv_monotonic_ns']=15
    send(s,row)
    with pytest.raises(RuntimeError,match='monotonic'): src.next_event(time.monotonic()+1)

def test_factory_selects_sidecar_without_python_feed_lock(tmp_path):
    from scripts.liq_wsnet.r028_feed_provider import build_feed_runner
    class Adapter: pass
    class Journal: pass
    cfg={'feed_provider':'rust_sidecar','rust_sidecar_socket':str(tmp_path/'rust.sock')}
    _,source=build_feed_runner(cfg,'0x'+'12'*20,Adapter(),Journal(),max_triggers=1)
    assert isinstance(source,RustSidecarTriggerSource) and source.sock is None

def test_factory_requires_explicit_launcher_paths(tmp_path):
    from scripts.liq_wsnet.r028_feed_provider import build_feed_runner
    with pytest.raises(ValueError,match='rust_sidecar_registry'):
        build_feed_runner({'feed_provider':'rust_sidecar','rust_sidecar_socket':str(tmp_path/'s'),'rust_sidecar_binary':'/offline/r040'},'0x'+'12'*20,object(),object())

def test_fake_runner_real_journal_eof_records_not_sent_and_never_calls_send(tmp_path):
    from decimal import Decimal
    from scripts.liq_wsnet.r028_trigger_runner import R028TriggerRunner
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal
    pool='0x'+'12'*20
    class Adapter:
        sends=0
        def preflight(self): return {'status':'READ_ONLY_PREFLIGHT','chainId':4663,'key_opened':False}
        def estimate_gas(self,deadline): return 21000
        def fee_status(self,deadline): return (1,1)
        def warm_status(self,name): return {'socket_alive':True,'connection_reused':True,'warm_seconds':1.1,'limiter_wait_seconds':0}
        def load_signer(self): return object()
        def sign(self,signer,nonce): return b'fake-signed-bytes','0x'+'44'*32
        def send(self,*args): self.sends+=1; raise AssertionError('fake send must not be reached')
    journal=AppendOnlyJournal(tmp_path/'r040-e2e.jsonl','r040-offline-e2e')
    journal.prior_spent=Decimal('0');journal.cumulative_spent=Decimal('0');journal.today_trigger_count=0;journal.ledger_ready=True
    writer=AsyncAppendOnlyJournal(journal)
    client,peer=socket.socketpair()
    source=RustSidecarTriggerSource(tmp_path/'unused.sock',pool,connector=lambda *_: client);source.connect();peer.close()
    adapter=Adapter()
    cfg={'starting_nonce':1,'eth_usd_upper_bound':Decimal('1000'),'max_fee_gwei':Decimal('1'),'gas_limit':21000,'gas_hard_limit':21000,'reserve_factor':Decimal('1'),'run_timeout_seconds':5,'timeout_seconds':1,'presign_cache_seconds':3,'eoa':pool,'trusted_router_selectors':{}}
    runner=R028TriggerRunner(cfg,pool,adapter,source,writer,max_triggers=1)
    with pytest.raises(RuntimeError,match='EOF'):
        try: runner.run()
        finally:
            source.close();writer.close()
    rows=[json.loads(line) for line in (tmp_path/'r040-e2e.jsonl').read_text().splitlines()]
    statuses=[row['status'] for row in rows]
    assert adapter.sends==0 and source._closed and 'SIGNED' in statuses and 'ARMED' in statuses and 'NOT_SENT_DISCARDED' in statuses

@pytest.mark.skipif(not os.environ.get('R040_TEST_BINARY'), reason='set R040_TEST_BINARY to compiled local Rust binary')
def test_python_launches_mock_feed_sidecar_and_close_releases_rust_lock(tmp_path,monkeypatch):
    from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource
    listener=socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(); port=listener.getsockname()[1]
    errors=[]
    def fake_feed():
        try:
            conn,_=listener.accept(); data=b''
            while b'\r\n\r\n' not in data: data+=conn.recv(4096)
            import base64
            from hashlib import sha1
            key=next(x.split(b':',1)[1].strip() for x in data.split(b'\r\n') if x.lower().startswith(b'sec-websocket-key:'))
            accept=base64.b64encode(sha1(key+b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
            conn.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+b'\r\n\r\n')
            time.sleep(.4); conn.close()
        except Exception as e: errors.append(e)
    thread=threading.Thread(target=fake_feed,daemon=True);thread.start()
    run=tmp_path/'mock-run';run.mkdir();lock=run/'liq-feed.lock'; sock=run/'feed.sock'
    registry=run/'registry.json';registry.write_text(json.dumps({'trusted_router_selectors':{}}))
    sock=Path('/Volumes/My Passport/Local-Migrations/codex-t2/tmp')/f'r040-mock-{os.getpid()}.sock'
    monkeypatch.setenv('R040_MOCK_FEED_URL',f'ws://127.0.0.1:{port}/')
    src=RustSidecarTriggerSource(sock,connector=socket.socket,binary_path=os.environ['R040_TEST_BINARY'],feed_url_env='R040_MOCK_FEED_URL',offline_mock=True,lock_path=lock,config_path={'registry':registry,'runtime':run/'sidecar.json'},log_path=run/'sidecar.log')
    src.connect(timeout=5);proc=src.process;time.sleep(.1)
    held_fd=os.open(lock,os.O_CREAT|os.O_RDWR,0o600)
    try:
        with pytest.raises(BlockingIOError):fcntl.flock(held_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    finally:os.close(held_fd)
    start=time.monotonic();src.close()
    assert time.monotonic()-start<2 and proc.poll() is not None
    fd=os.open(lock,os.O_CREAT|os.O_RDWR,0o600)
    try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); fcntl.flock(fd,fcntl.LOCK_UN)
    finally: os.close(fd)
    thread.join(1);listener.close();assert not errors

@pytest.mark.skipif(not os.environ.get('R040_TEST_BINARY'), reason='set R040_TEST_BINARY to compiled local Rust binary')
def test_mock_feed_disconnect_is_terminal_and_child_releases_lock(tmp_path,monkeypatch):
    from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen();port=listener.getsockname()[1]
    def fake_feed():
        conn,_=listener.accept();data=b''
        while b'\r\n\r\n' not in data:data+=conn.recv(4096)
        import base64
        from hashlib import sha1
        key=next(x.split(b':',1)[1].strip() for x in data.split(b'\r\n') if x.lower().startswith(b'sec-websocket-key:'))
        accept=base64.b64encode(sha1(key+b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
        conn.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+b'\r\n\r\n');time.sleep(.1);conn.close()
    thread=threading.Thread(target=fake_feed,daemon=True);thread.start()
    run=tmp_path/'mock-run';run.mkdir();registry=run/'registry.json';registry.write_text(json.dumps({'trusted_router_selectors':{}}))
    sock=Path('/Volumes/My Passport/Local-Migrations/codex-t2/tmp')/f'r040-crash-{os.getpid()}.sock';lock=run/'liq-feed.lock'
    monkeypatch.setenv('R040_CRASH_FEED_URL',f'ws://127.0.0.1:{port}/')
    src=RustSidecarTriggerSource(sock,binary_path=os.environ['R040_TEST_BINARY'],feed_url_env='R040_CRASH_FEED_URL',offline_mock=True,lock_path=lock,config_path={'registry':registry,'runtime':run/'sidecar.json'},log_path=run/'sidecar.log')
    src.connect(timeout=5);proc=src.process
    with pytest.raises(RuntimeError):src.next_event(time.monotonic()+2)
    proc.wait(timeout=1);assert proc.returncode!=0
    fd=os.open(lock,os.O_CREAT|os.O_RDWR,0o600)
    try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(fd,fcntl.LOCK_UN)
    finally:os.close(fd)
    src.close();thread.join(1);listener.close()
