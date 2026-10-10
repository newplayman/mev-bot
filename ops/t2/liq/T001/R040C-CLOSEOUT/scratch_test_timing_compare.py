import json

sample_path = '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/samples.jsonl'
events = []
with open(sample_path) as f:
    for line in f:
        if not line.strip(): continue
        x = json.loads(line)
        if x.get('kind') == 'event':
            events.append(x)

rust_path = '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/rust-events.json'
with open(rust_path) as f:
    data = json.load(f)

frame_metrics = data.get('frame_metrics', [])

# In Ohio run-1213:
# Rust frame metrics has schedule_offset_ns and schedule_lateness_ns.
# Did Rust send events at the scheduled time or all at once?
offsets = [f.get('schedule_offset_ns') for f in frame_metrics if f.get('schedule_offset_ns') is not None]
recv_times = [f['recv_monotonic_ns'] for f in frame_metrics]
span_sched = max(offsets) - min(offsets)
span_recv = max(recv_times) - min(recv_times)
print(f"Schedule span: {span_sched / 1e9:.2f} s")
print(f"Recv span: {span_recv / 1e9:.2f} s")

# In Ohio samples:
sample_ev_recv = [e['recv_monotonic_ns'] for e in events]
sample_ev_py = [e['python_receive_monotonic_ns'] for e in events]
span_ev_recv = max(sample_ev_recv) - min(sample_ev_recv)
span_ev_py = max(sample_ev_py) - min(sample_ev_py)
print(f"Sample event recv span: {span_ev_recv / 1e9:.2f} s")
print(f"Sample event py span: {span_ev_py / 1e9:.2f} s")
