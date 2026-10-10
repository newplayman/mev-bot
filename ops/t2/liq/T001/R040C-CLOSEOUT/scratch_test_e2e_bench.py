import sys, time, json, hashlib, socket, threading, queue
from pathlib import Path

rust_path = '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/rust-events.json'
with open(rust_path) as f:
    data = json.load(f)

events = data.get('events', [])

# Prepare raw lines
raw_lines = []
for e in events:
    row = dict(e)
    row['kind'] = 'event'
    row['protocol_version'] = 1
    # Match mono timing
    raw_lines.append((row['match_monotonic_ns'], json.dumps(row, separators=(',', ':')).encode() + b'\n'))

raw_lines.append((0, json.dumps({'kind': 'end', 'protocol_version': 1, 'frame_count': 17509}, separators=(',', ':')).encode() + b'\n'))

# Test with provider
from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource

c, p = socket.socketpair()
src = RustSidecarTriggerSource('/tmp/unused.sock', connector=lambda *_: c)
src.connect()

def sender():
    for _, line in raw_lines:
        p.sendall(line)
        time.sleep(0.00001) # tiny sleep

st = threading.Thread(target=sender)
st.start()

delays = []
while True:
    row = src.next_event(time.monotonic() + 5)
    if row is None: break
    delays.append(row['queue_dequeue_mono_ns'] - row['python_record_ready_monotonic_ns'])

st.join()
src.close()
p.close()

delays.sort()
print(f"Recorded {len(delays)} events")
print(f"record_ready -> dequeue: p50={delays[len(delays)//2]/1e6:.3f}ms, p99={delays[int(len(delays)*0.99)]/1e6:.3f}ms, max={max(delays)/1e6:.3f}ms")
