#!/usr/bin/env python3
# headlag_check.py -- K9 headlag watchdog helper. READ-ONLY. One evaluation of work/headlag.jsonl (one row per block; fields used: kind, number_check, head_minus_feed_ns, feed_recv_wall_ns (fallback head_recv_wall_ns for rows without a feed frame)).
# usage: python3 -I -B headlag_check.py --file F [--window-s 300] [--p50-ms 100] [--paired-min 0.99] [--min-rows 100] [--stale-s 60] [--now-ns NS]
# Window = rows with feed_recv_wall_ns in (now-window_s, now]. now = wall clock unless --now-ns (replay/tests).
# Stop conditions (either one, on a window that really covers >= 90% of window_s and >= min-rows rows):
#   HEADLAG_P50    : median(head_minus_feed_ns) over the window > p50-ms        (Nitro head behind the feed, sustained for the whole window)
#   HEADLAG_PAIRED : share of rows with kind=="PAIRED" and number_check=="MATCH" in the window < paired-min
# Not a stop (warn only): file missing/unreadable/no parsable rows (HEADLAG_DATA MISSING), newest row older than stale-s (STALE), window not yet covered (INSUFFICIENT). Corrupt lines are skipped and counted.
# Per-second node readings are NOT used here (record-only elsewhere).
# rc 0 ok/insufficient, 1 trigger (prints HEADLAG_FAIL <code> ...), 3 data warning (prints HEADLAG_WARN <code> ...). Only the last --tail-bytes (6 MB) of the file are read.
import argparse, json, os, sys, time
ap = argparse.ArgumentParser(); ap.add_argument("--file", required=True); ap.add_argument("--window-s", type=float, default=300); ap.add_argument("--p50-ms", type=float, default=100)
ap.add_argument("--paired-min", type=float, default=0.99); ap.add_argument("--min-rows", type=int, default=100); ap.add_argument("--stale-s", type=float, default=60); ap.add_argument("--now-ns", type=int); ap.add_argument("--tail-bytes", type=int, default=6_000_000)   # 0 = whole file (replay tests)
a = ap.parse_args()
now = a.now_ns if a.now_ns is not None else time.time_ns()
try:
    sz = os.path.getsize(a.file)
    with open(a.file, "rb") as f:
        f.seek(max(0, sz - a.tail_bytes) if a.tail_bytes else 0); raw = f.read()
    lines = raw.split(b"\n")
    if a.tail_bytes and sz > a.tail_bytes: lines = lines[1:]
except Exception as e:
    print("HEADLAG_WARN MISSING file unreadable (%s)" % type(e).__name__); sys.exit(3)
rows, bad = [], 0
for ln in lines:
    if not ln.strip(): continue
    try:
        r = json.loads(ln); t = r.get("feed_recv_wall_ns") or r["head_recv_wall_ns"]   # rows with no feed frame (kind UNKNOWN) are timed by the head receive time and count as NOT paired
        if not isinstance(t, int) or isinstance(t, bool): raise ValueError
        rows.append((t, r))
    except Exception: bad += 1
if not rows: print("HEADLAG_WARN MISSING no parsable rows bad_lines=%d" % bad); sys.exit(3)
newest = max(t for t, _ in rows)
if now - newest > a.stale_s * 1e9: print("HEADLAG_WARN STALE newest_row_age_s=%.1f bad_lines=%d" % ((now - newest) / 1e9, bad)); sys.exit(3)
lo = now - int(a.window_s * 1e9)
w = [(t, r) for t, r in rows if lo < t <= now]
span = (max(t for t, _ in w) - min(t for t, _ in w)) / 1e9 if w else 0
if len(w) < a.min_rows or span < 0.9 * a.window_s:
    print("HEADLAG_INSUFFICIENT rows=%d span_s=%.1f bad_lines=%d" % (len(w), span, bad)); sys.exit(0)
d = sorted(r["head_minus_feed_ns"] for _, r in w if isinstance(r.get("head_minus_feed_ns"), (int, float)) and not isinstance(r.get("head_minus_feed_ns"), bool))
paired = sum(1 for _, r in w if r.get("kind") == "PAIRED" and r.get("number_check") == "MATCH") / len(w)
p50 = (d[len(d) // 2] / 1e6) if d else None
info = "p50_ms=%s paired=%.5f rows=%d span_s=%.1f bad_lines=%d" % ("%.2f" % p50 if p50 is not None else "NA", paired, len(w), span, bad)
codes = []
if p50 is not None and p50 > a.p50_ms: codes.append("HEADLAG_P50")
if paired < a.paired_min: codes.append("HEADLAG_PAIRED")
if codes:
    for c in codes: print("HEADLAG_FAIL %s %s thresholds p50_ms>%s paired<%s window_s=%s" % (c, info, a.p50_ms, a.paired_min, a.window_s))
    sys.exit(1)
print("HEADLAG_OK " + info); sys.exit(0)
