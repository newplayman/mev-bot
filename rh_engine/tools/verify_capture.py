#!/usr/bin/env python3
"""Compare rh-engine capture corpus against eth_getLogs on the local node (read-only)."""
import gzip
import json
import sys
import urllib.request
from collections import Counter

CORPUS_TOPICS = [
    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1",
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
    "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde",
    "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c",
    "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec",
    "0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24",
]

if len(sys.argv) < 3:
    print(f"Usage: {sys.argv[0]} <corpus.jsonl.gz> <addresses.json> [topics_comma_separated]", file=sys.stderr)
    sys.exit(1)

corpus, addrs_file = sys.argv[1], sys.argv[2]
topics = sys.argv[3].split(",") if len(sys.argv) > 3 else CORPUS_TOPICS
rpc = "http://127.0.0.1:8547"

def call(method, params):
    req = urllib.request.Request(
        rpc,
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        {"content-type": "application/json"},
    )
    r = json.load(urllib.request.urlopen(req, timeout=60))
    if "error" in r:
        raise RuntimeError(r["error"])
    return r["result"]

cap = {}
meta = 0
removed = 0
for line in gzip.open(corpus, "rt"):
    if "_corpus_meta" in line:
        meta += 1
        continue
    d = json.loads(line)
    lg = d.get("log", d)
    if lg.get("removed"):
        removed += 1
        continue
    k = (int(lg["blockNumber"], 16), int(lg["logIndex"], 16))
    cap[k] = (
        lg["address"].lower(),
        [t.lower() for t in lg["topics"]],
        lg["data"].lower(),
        lg["transactionHash"].lower(),
    )

blocks = sorted({k[0] for k in cap})
if not blocks or blocks[-1] - blocks[0] < 2:
    print(f"DEGENERATE: not enough blocks in corpus ({len(blocks)} blocks found)")
    print("VERDICT: DEGENERATE")
    sys.exit(0)

lo, hi = blocks[0] + 1, blocks[-1] - 1  # skip partial first/last block
addrs = json.load(open(addrs_file))
ref = {}
for s in range(lo, hi + 1, 500):
    e = min(s + 499, hi)
    for i in range(0, len(addrs), 500):
        for lg in call(
            "eth_getLogs",
            [
                {
                    "fromBlock": hex(s),
                    "toBlock": hex(e),
                    "address": addrs[i : i + 500],
                    **({"topics": [topics]} if topics else {}),
                }
            ],
        ):
            k = (int(lg["blockNumber"], 16), int(lg["logIndex"], 16))
            ref[k] = (
                lg["address"].lower(),
                [t.lower() for t in lg["topics"]],
                lg["data"].lower(),
                lg["transactionHash"].lower(),
            )

capw = {k: v for k, v in cap.items() if lo <= k[0] <= hi}
missing = sorted(set(ref) - set(capw))
extra = sorted(set(capw) - set(ref))
diff = [k for k in set(ref) & set(capw) if ref[k] != capw[k]]
n = len(ref)

miss_topics = Counter(ref[k][1][0] for k in missing)
print("missing_by_topic0", dict(miss_topics))
print(
    json.dumps(
        {
            "meta_lines": meta,
            "removed_logs_in_corpus": removed,
            "block_window": [lo, hi],
            "blocks": hi - lo + 1,
            "ref_logs": n,
            "captured_logs_in_window": len(capw),
            "missing": len(missing),
            "extra": len(extra),
            "field_diff": len(diff),
            "missing_sample": missing[:5],
            "extra_sample": extra[:5],
            "diff_sample": diff[:3],
            "degenerate": n < 100,
        },
        indent=1,
    )
)
print(
    "VERDICT:",
    "MATCH"
    if (n >= 100 and not missing and not extra and not diff)
    else ("DEGENERATE" if n < 100 else "MISMATCH"),
)
