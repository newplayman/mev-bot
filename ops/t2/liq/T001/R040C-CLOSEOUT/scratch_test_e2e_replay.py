import sys, time, json, hashlib, socket, threading, queue
from pathlib import Path

rust_path = '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/rust-events.json'
with open(rust_path) as f:
    data = json.load(f)

events = data.get('events', [])
print(f"Loaded {len(events)} events")

def run_test(switch_intv=0.005, sample_sha_stride=1, reader_recv_size=65536, queue_size=256):
    old_sw = sys.getswitchinterval()
    try:
        sys.setswitchinterval(switch_intv)
        c, p = socket.socketpair()
        c.setblocking(False)
        p.setblocking(True)
        
        # Test direct socket reader vs thread reader
        # Let's test the thread reader with various switch_interval
        # First, prepare messages
        stop = threading.Event()
        
        # Queue
        q = queue.Queue(maxsize=queue_size)
        err = [None]
        
        # Reader thread
        def reader():
            import selectors
            buf = bytearray()
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(c, selectors.EVENT_READ)
                    while not stop.is_set():
                        ready = sel.select(0.1)
                        if not ready: continue
                        chunk = c.recv(reader_recv_size)
                        if not chunk: break
                        buf.extend(chunk)
                        while b'\n' in buf:
                            line, _, rest = buf.partition(b'\n')
                            buf = bytearray(rest)
                            ready_ns = time.monotonic_ns()
                            rec = json.loads(line)
                            parse_ns = time.monotonic_ns()
                            rec['python_record_ready_monotonic_ns'] = ready_ns
                            rec['python_json_parse_done_monotonic_ns'] = parse_ns
                            q.put(rec)
            except Exception as e:
                err[0] = e
        
        rt = threading.Thread(target=reader, daemon=True)
        rt.start()
        
        # Sender thread: sends events simulating bursts
        # Ohio has 8290 bursts spanning 1800s, but we can send without the 1800s idle gaps!
        # Just send burst by burst with tiny sleep
        def sender():
            from collections import defaultdict
            bursts = defaultdict(list)
            for e in events:
                bursts[e['seq']].append(e)
            
            for seq, evs in bursts.items():
                for e in evs:
                    row = dict(e)
                    row['kind'] = 'event'
                    row['protocol_version'] = 1
                    # Give fresh monotonic times
                    now = time.monotonic_ns()
                    row['recv_monotonic_ns'] = now - 200_000
                    row['decode_monotonic_ns'] = now - 100_000
                    row['match_monotonic_ns'] = now
                    p.sendall(json.dumps(row, separators=(',', ':')).encode() + b'\n')
                # Tiny yield between bursts
                time.sleep(0.0001)
            p.sendall(json.dumps({'kind': 'end', 'protocol_version': 1}).encode() + b'\n')
            p.close()
            
        st = threading.Thread(target=sender, daemon=True)
        st.start()
        
        # Consumer:
        delays_match = []
        delays_ready = []
        parse_times = []
        count = 0
        while True:
            try:
                rec = q.get(timeout=2.0)
            except queue.Empty:
                break
            if rec.get('kind') == 'end': break
            
            # Validation
            h = rec.get('tx_hash'); to = rec.get('to'); sel = rec.get('selector'); cal = rec.get('calldata')
            bytes.fromhex(h[2:])
            bytes.fromhex(to[2:])
            bytes.fromhex(sel[2:])
            cal_b = bytes.fromhex(cal[2:])
            digest = rec.get('calldata_sha256')
            if sample_sha_stride == 1:
                hashlib.sha256(cal_b).hexdigest()
            elif count % sample_sha_stride == 0:
                hashlib.sha256(cal_b).hexdigest()
                
            now = time.monotonic_ns()
            delays_match.append(now - rec['match_monotonic_ns'])
            delays_ready.append(now - rec['python_record_ready_monotonic_ns'])
            parse_times.append(rec['python_json_parse_done_monotonic_ns'] - rec['python_record_ready_monotonic_ns'])
            count += 1
            
        stop.set()
        c.close()
        st.join()
        rt.join()
        
        delays_match.sort()
        delays_ready.sort()
        parse_times.sort()
        def p(xs, pct): return xs[int(len(xs)*pct)]
        return {
            'count': count,
            'match_p50': p(delays_match, 0.50),
            'match_p99': p(delays_match, 0.99),
            'match_max': max(delays_match),
            'ready_p50': p(delays_ready, 0.50),
            'ready_p99': p(delays_ready, 0.99),
            'parse_p50': p(parse_times, 0.50),
            'parse_p99': p(parse_times, 0.99),
        }
    finally:
        sys.setswitchinterval(old_sw)

print("Starting simulations...")
for sw in [0.005, 0.001, 0.0005]:
    for stride in [1, 64]:
        res = run_test(switch_intv=sw, sample_sha_stride=stride)
        print(f"sw={sw*1000:4.1f}ms sha_stride={stride:2d}: match p50={res['match_p50']/1e6:.3f}ms p99={res['match_p99']/1e6:.3f}ms max={res['match_max']/1e6:.3f}ms | ready p50={res['ready_p50']/1e6:.3f}ms p99={res['ready_p99']/1e6:.3f}ms | parse p50={res['parse_p50']/1e6:.3f}ms p99={res['parse_p99']/1e6:.3f}ms")
