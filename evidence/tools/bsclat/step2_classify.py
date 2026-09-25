#!/usr/bin/env python3
"""
R15-BSCLAT step 2: single streaming pass over the raw bsc_forward .sealed
segment files (read-only) to:
  (a) build a per-pool, time-ordered index of Swap-event log positions
      (block_number, transactionIndex, logIndex, transactionHash) for the
      4390 pools touched by the 8366 STRICT positive-profit trades,
  (b) capture each trade's own transactionIndex,
  (c) capture header info (timestamp, wall_ns arrival) for every block in
      the covered range, for header-latency statistics,
then classify each trade's "triggering transaction" per the R15-BSCLAT spec:
  (i)   same block, immediately preceding swap on the pool (index gap == 1)
  (ii)  same block, preceding swap on the pool but with a gap > 1
  (iii) trigger swap is in an earlier block (mispricing survived across blocks)
  (iv)  no qualifying preceding swap found within the streamed window
        (left-censored: could be before the capture window started, or the
        pool/data genuinely has none within the retained index)

"Non-arbitrage swap" = a Swap log whose transactionHash is NOT among the
11622 tx_hash values in R15e's full closed-loop-arbitrage candidate list
(STRICT+LOOSE+REJECTED) -- i.e. not itself a detected closed-loop arb tx.

Read-only against the segments; only writes under ~/r14_artifacts/bsclat/.
Must be launched under research_run.sh for the memory cap.
"""
import bisect
import gzip
import json
import os
import sys
import time

BASE = os.path.expanduser("~/r14_artifacts/bsclat")
SEG_DIR = os.path.expanduser(
    "~/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward/segments"
)

V2_SWAP_SIG = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V3_SWAP_SIG = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
SWAP_SIGS = {V2_SWAP_SIG, V3_SWAP_SIG}

BLOCK_SEC_ASSUMED = 0.45  # BSC target block time; used only as a documented fallback

with open(os.path.join(BASE, "step1_trades.json")) as f:
    step1 = json.load(f)
trades = step1["trades"]
coverage = step1["coverage"]
segment_files = coverage["segment_files"]

with open(os.path.join(BASE, "step1_target_blocks.json")) as f:
    target_blocks = set(json.load(f))

with open(os.path.join(BASE, "step1_interesting_pools.json")) as f:
    interesting_pools = set(json.load(f))

with open(os.path.join(BASE, "step1_arb_tx_hashes.json")) as f:
    arb_tx_hashes = set(json.load(f))

trade_tx_hashes = set(t["tx_hash"] for t in trades)

pool_swaps = {p: [] for p in interesting_pools}   # pool -> list[(block,txidx,logidx,txhash)]
own_tx_index = {}    # tx_hash -> transactionIndex (int)
headers = {}          # block_number -> {timestamp:int(s), wall_ns:int}

t0 = time.time()
lines_seen = 0
logs_seen = 0
matched_swap_logs = 0
files_done = 0

for fn in segment_files:
    path = os.path.join(SEG_DIR, fn)
    if not os.path.exists(path):
        print(f"WARN missing segment file referenced by coverage: {fn}", file=sys.stderr)
        continue
    try:
        with gzip.open(path, "rt") as f:
            for line in f:
                lines_seen += 1
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                rt = obj.get("record_type")
                if rt == "header":
                    num = int(obj["number"], 16)
                    headers[num] = {
                        "timestamp": int(obj["timestamp"], 16),
                        "wall_ns": obj.get("wall_ns"),
                    }
                    continue
                if rt != "log":
                    continue
                logs_seen += 1
                addr = obj.get("address")
                txh = obj.get("transactionHash")
                if txh in trade_tx_hashes and txh not in own_tx_index:
                    own_tx_index[txh] = int(obj["transactionIndex"], 16)
                topics = obj.get("topics") or []
                if not topics or topics[0] not in SWAP_SIGS:
                    continue
                if addr not in interesting_pools:
                    continue
                bn = int(obj["blockNumber"], 16)
                txidx = int(obj["transactionIndex"], 16)
                logidx = int(obj["logIndex"], 16)
                pool_swaps[addr].append((bn, txidx, logidx, txh))
                matched_swap_logs += 1
    except EOFError as e:
        # sealed/truncated segment -- already accounted for in R15e's own
        # segment_read_reports (truncated_segment_count); continue with
        # whatever was read before the truncation point.
        print(f"EOFError on {fn} (expected, matches R15e truncated_segments): {e}", file=sys.stderr)
    files_done += 1
    print(f"[{time.time()-t0:.1f}s] done {fn} ({files_done}/{len(segment_files)}) "
          f"lines={lines_seen} logs={logs_seen} matched_swap_logs={matched_swap_logs}",
          flush=True)

# sort each pool's swap list by stream order (defensive; should already be ordered)
pool_swap_keys = {}
for p in pool_swaps:
    pool_swaps[p].sort(key=lambda x: (x[0], x[1], x[2]))
    pool_swap_keys[p] = [(x[0], x[1], x[2]) for x in pool_swaps[p]]

print(f"[{time.time()-t0:.1f}s] streaming done. headers={len(headers)} "
      f"own_tx_index={len(own_tx_index)}/{len(trade_tx_hashes)}", flush=True)

# ---- classify each trade ----
results = []
missing_own_idx = 0
for t in trades:
    txh = t["tx_hash"]
    bn = t["block_number"]
    own_idx = own_tx_index.get(txh)
    if own_idx is None:
        missing_own_idx += 1
        results.append({**t, "class": "OWN_TX_INDEX_NOT_FOUND", "trigger": None})
        continue

    best = None  # (block, txidx, logidx, txhash, pool)
    for pool in t["pools"]:
        lst = pool_swaps.get(pool)
        keys = pool_swap_keys.get(pool)
        if not lst:
            continue
        # bisect to the first entry with key >= (bn, own_idx, 0), then walk
        # backward skipping the trade's own logs and other detected-arb txs.
        j = bisect.bisect_left(keys, (bn, own_idx, 0))
        cand = None
        k = j - 1
        while k >= 0:
            eb, etx, elog, eh = lst[k]
            if eh != txh and eh not in arb_tx_hashes:
                cand = lst[k]
                break
            k -= 1
        if cand is not None:
            key = (cand[0], cand[1], cand[2])
            if best is None or key > (best[0], best[1], best[2]):
                best = (*cand, pool)

    if best is None:
        results.append({**t, "class": "iv_no_trigger_found", "trigger": None})
        continue

    tb, ttx, tlog, th, tpool = best
    if tb == bn:
        gap = own_idx - ttx
        cls = "i_same_block_backrun_gap1" if gap == 1 else "ii_same_block_gap_gt1"
        survive_ms = None
    else:
        cls = "iii_cross_block_survive"
        survive_blocks = bn - tb
        h_trade = headers.get(bn)
        h_trig = headers.get(tb)
        if h_trade and h_trig:
            survive_ms = (h_trade["timestamp"] - h_trig["timestamp"]) * 1000.0
        else:
            survive_ms = survive_blocks * BLOCK_SEC_ASSUMED * 1000.0

    results.append({
        **t,
        "class": cls,
        "own_transaction_index": own_idx,
        "trigger": {
            "block_number": tb,
            "transaction_index": ttx,
            "log_index": tlog,
            "tx_hash": th,
            "pool": tpool,
            "survive_blocks": (bn - tb) if tb != bn else 0,
            "survive_ms": survive_ms,
        },
    })

with open(os.path.join(BASE, "step2_classified_trades.json"), "w") as f:
    json.dump({
        "n_trades": len(trades),
        "missing_own_idx": missing_own_idx,
        "results": results,
    }, f)

# header latency sample (all headers captured, not just target blocks)
lat_samples = []
for bn2, h in headers.items():
    if h["wall_ns"] is None:
        continue
    lat_s = h["wall_ns"] / 1e9 - h["timestamp"]
    lat_samples.append(lat_s)

with open(os.path.join(BASE, "step2_header_latency_samples.json"), "w") as f:
    json.dump({"n": len(lat_samples), "latency_s": lat_samples}, f)

print(f"[{time.time()-t0:.1f}s] classification done. missing_own_idx={missing_own_idx} "
      f"header_latency_samples={len(lat_samples)}", flush=True)

from collections import Counter
c = Counter(r["class"] for r in results)
print("class counts:", dict(c), flush=True)
