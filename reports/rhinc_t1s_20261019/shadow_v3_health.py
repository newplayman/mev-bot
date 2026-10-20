#!/usr/bin/env python3
"""Read-only health check for RH shadow v3 on amd-mi50. Never starts, stops or edits anything.

Prints one HEALTH line (OK, or FAIL with reasons) followed by key metrics.
"""
import json
import os
import subprocess
import time

TARGETS = [  # newest first: (directory, daemon command-line pattern)
    ("/data2/rh_morpho_shadow_v32_20261019", "rh_shadow_observer_v32.py --daemon"),
    ("/data2/rh_morpho_shadow_v3_20261019", "rh_shadow_observer_v3.py --daemon"),
]
now = time.time()
fail = []
D, PATTERN = next(((d, p) for d, p in TARGETS if os.path.isdir(d)), TARGETS[-1])


def age(path):
    return now - os.path.getmtime(path) if os.path.exists(path) else None


def count_lines(name):
    path = os.path.join(D, name)
    if not os.path.exists(path):
        return 0
    with open(path, "rb") as f:
        return sum(1 for _ in f)


pids = subprocess.run(["pgrep", "-f", PATTERN],
                      capture_output=True, text=True).stdout.split()
pid = pids[0] if pids else None
rss, etime = "-", "-"
if pid:
    out = subprocess.run(["ps", "-o", "rss=,etime=", "-p", pid], capture_output=True, text=True).stdout.split()
    if len(out) == 2:
        rss, etime = "%dMB" % (int(out[0]) // 1024), out[1]
uptime_s = 0
if etime != "-":
    days, _, hms = etime.rpartition("-")
    parts = [int(x) for x in hms.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    uptime_s = (int(days) if days else 0) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]
if not pid:
    fail.append("process_not_running")

log_age = age(os.path.join(D, "observer.log"))
if log_age is None or log_age > 600:
    fail.append("observer_log_stale_%ss" % (None if log_age is None else int(log_age)))

ht = os.path.join(D, "head_timing_%s.jsonl" % time.strftime("%Y%m%d", time.gmtime(now)))
if not os.path.exists(ht):
    ht = os.path.join(D, "head_timing.jsonl")
n30, lag = None, None
if os.path.exists(ht):
    with open(ht, "rb") as f:
        f.seek(max(0, os.path.getsize(ht) - 400000))
        lines = f.read().decode(errors="ignore").splitlines()[1:]
    rows = [json.loads(l) for l in lines if l.startswith("{")]
    first = [r for r in rows if r.get("kind") == "first_of_second"]
    recent = [r for r in first if r["arrival_ns"] / 1e9 > now - 1800]
    n30 = len(recent)
    if first:
        last_age = now - first[-1]["arrival_ns"] / 1e9
        if last_age > 120:
            fail.append("head_timing_stale_%ds" % last_age)
    if recent:
        v = sorted(r["lag_first_ms"] for r in recent)
        lag = (round(v[0]), round(v[len(v) // 2]), round(v[min(len(v) - 1, int(0.9 * len(v)))]))
    window = min(1800, uptime_s) if uptime_s else 0
    if window >= 300 and n30 is not None:
        recent_up = sum(1 for r in recent if r["arrival_ns"] / 1e9 > now - window)
        # ~1 first-of-second block per second expected; tolerate gaps up to 1/3
        if recent_up < 0.67 * window:
            fail.append("few_first_of_second_%d_in_%ds" % (recent_up, window))
else:
    fail.append("head_timing_missing")

if os.path.exists(os.path.join(D, "STOP")):
    fail.append("STOP_file_present")
alerts = count_lines("alerts.jsonl")
if alerts:
    fail.append("alerts_%d" % alerts)

cp_path = os.path.join(D, "checkpoint.json")
cp = json.load(open(cp_path)) if os.path.exists(cp_path) else {}
fw_dir = os.path.join(D, "forward_windows")
fw = len(os.listdir(fw_dir)) if os.path.isdir(fw_dir) else 0

print(("HEALTH OK" if not fail else "HEALTH FAIL: " + ",".join(fail))
      + " | utc=" + time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)) + " | dir=" + D)
print("pid=%s etime=%s rss=%s log_age=%ss checkpoint_age=%ss"
      % (pid, etime, rss, None if log_age is None else int(log_age),
         None if age(cp_path) is None else int(age(cp_path))))
print("cycles=%s rpc_main=%s first_of_second_last30m=%s lag_ms(min,p50,p90)=%s"
      % (cp.get("cycles_completed"), cp.get("total_rpc_calls"), n30, lag))
print("predictions=%d fastlane=%d forward_events=%d forward_windows=%d alerts=%d"
      % (count_lines("predictions.jsonl"), count_lines("fastlane.jsonl"),
         count_lines("forward_events.jsonl"), fw, alerts))
