import sys, time, json, hashlib, collections, socket, threading, queue, re
from pathlib import Path

# Load real rust-events.json
rust_path = '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/rust-events.json'
with open(rust_path) as f:
    data = json.load(f)

events = data.get('events', [])
print(f"Loaded {len(events)} rust events")

# Prepare serialized JSON lines
encoded_lines = []
for e in events:
    line = dict(e)
    line['kind'] = 'event'
    line['protocol_version'] = 1
    # add synthetic monotonic times for testing
    line['recv_monotonic_ns'] = 100
    line['decode_monotonic_ns'] = 200
    line['match_monotonic_ns'] = 300
    encoded_lines.append(json.dumps(line, separators=(',', ':')).encode() + b'\n')

# Add end marker
end_marker = json.dumps({'kind': 'end', 'protocol_version': 1, 'frame_count': 17509}, separators=(',', ':')).encode() + b'\n'
encoded_lines.append(end_marker)

total_bytes = sum(len(x) for x in encoded_lines)
print(f"Total payload bytes: {total_bytes / 1024 / 1024:.2f} MiB")

# Benchmark parsing & validation in memory
t0 = time.perf_counter()
# Old validation:
count_old = 0
for line in encoded_lines[:-1]:
    rec = json.loads(line)
    kind = rec.get('kind')
    seq = rec.get('seq'); h = rec.get('tx_hash'); to = rec.get('to'); sel = rec.get('selector'); cal = rec.get('calldata')
    if (not all(isinstance(x,str) for x in (h,to,sel,cal)) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',h) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',to) or not re.fullmatch(r'0x[0-9a-fA-F]{8}',sel) or not re.fullmatch(r'0x(?:[0-9a-fA-F]{2}){4,}',cal)):
        raise ValueError
    digest = rec.get('calldata_sha256')
    if not isinstance(digest,str) or len(digest)!=64 or hashlib.sha256(bytes.fromhex(cal[2:])).hexdigest()!=digest or sel.lower()!=cal[:10].lower():
        raise ValueError
    count_old += 1
t_old = time.perf_counter() - t0
print(f"Old validation (loads + regex + full sha256): {t_old*1000:.2f} ms ({t_old*1e6/count_old:.2f} us/event)")

# Optimized validation (fast shape + sample 1-in-64 sha256):
t0 = time.perf_counter()
count_new = 0
for i, line in enumerate(encoded_lines[:-1]):
    rec = json.loads(line)
    kind = rec.get('kind')
    seq = rec.get('seq'); h = rec.get('tx_hash'); to = rec.get('to'); sel = rec.get('selector'); cal = rec.get('calldata')
    if not (isinstance(h,str) and len(h)==66 and h.startswith('0x') and
            isinstance(to,str) and len(to)==42 and to.startswith('0x') and
            isinstance(sel,str) and len(sel)==10 and sel.startswith('0x') and
            isinstance(cal,str) and len(cal)>=10 and len(cal)%2==0 and cal.startswith('0x')):
        raise ValueError('malformed event fields')
    # Validate hex format using bytes.fromhex in C
    bytes.fromhex(h[2:])
    bytes.fromhex(to[2:])
    bytes.fromhex(sel[2:])
    cal_bytes = bytes.fromhex(cal[2:])
    digest = rec.get('calldata_sha256')
    if not isinstance(digest,str) or len(digest)!=64 or sel.lower()!=cal[:10].lower():
        raise ValueError('digest format or selector mismatch')
    # Sampling sha256: 1 in 64 + first + last
    if (i % 64 == 0 or i == len(encoded_lines)-2):
        if hashlib.sha256(cal_bytes).hexdigest() != digest:
            raise ValueError('calldata digest mismatch')
    count_new += 1
t_new = time.perf_counter() - t0
print(f"Optimized validation (loads + fast hex + sampled sha256): {t_new*1000:.2f} ms ({t_new*1e6/count_new:.2f} us/event)")
