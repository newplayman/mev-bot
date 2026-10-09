#!/usr/bin/env python3
"""Offline replay of already closed Sui GraphQL gzip pages/checkpoints."""
import argparse
import gzip
import hashlib
import json
import os
from datetime import datetime, timezone

from nevm_sui_collect import parse_tx


def replay(source, output, max_output_bytes=2_000_000_000):
    os.makedirs(output, exist_ok=False)
    paths = []
    for root, _, names in os.walk(source):
        for name in names:
            if name.endswith(".json.gz"):
                paths.append(os.path.join(root, name))
    paths.sort()
    entries = []
    by_checkpoint = {}
    for path in paths:
        try:
            raw = gzip.open(path, "rb").read()
            data = json.loads(raw)
        except (OSError, EOFError, json.JSONDecodeError):
            continue  # An open/truncated gzip is not a replay input.
        cp = (data.get("data") or {}).get("checkpoint")
        if not cp:
            continue
        with open(path, "rb") as source_file:
            compressed_sha = hashlib.sha256(source_file.read()).hexdigest()
        entry = {"path": path, "raw": raw, "cp": cp, "sha_compressed": compressed_sha}
        entries.append(entry)
        by_checkpoint.setdefault(cp.get("sequenceNumber"), []).append(entry)
    complete_checkpoints = set()
    for sn, pages in by_checkpoint.items():
        indexes = sorted(_page_index(e["path"]) for e in pages)
        terminal = any(((e["cp"].get("transactions") or {}).get("pageInfo") or {}).get("hasNextPage") is False for e in pages)
        if indexes == list(range(max(indexes) + 1)) and terminal:
            complete_checkpoints.add(sn)
    seen = set()
    manifest = []
    written = 0
    partial = 0
    with gzip.open(os.path.join(output, "records.jsonl.gz"), "wt", encoding="utf-8") as records:
        for entry in entries:
            path, raw, cp = entry["path"], entry["raw"], entry["cp"]
            cp_meta = {"sequenceNumber": cp.get("sequenceNumber"), "timestamp": cp.get("timestamp"),
                       "epochId": (cp.get("epoch") or {}).get("epochId"),
                       "referenceGasPrice": (cp.get("epoch") or {}).get("referenceGasPrice")}
            tx_obj = cp.get("transactions") or {}
            info = tx_obj.get("pageInfo") or {}
            is_complete = cp_meta["sequenceNumber"] in complete_checkpoints
            if not is_complete:
                partial += 1
            added = 0
            for tx in tx_obj.get("nodes") or []:
                digest = tx.get("digest") or (tx.get("transactionJson") or {}).get("digest")
                if not digest or digest in seen:
                    continue
                item = parse_tx(tx, cp_meta)
                item["raw_source"] = os.path.relpath(path, source)
                item["raw_sha256_compressed"] = entry["sha_compressed"]
                item["is_partial_checkpoint"] = not is_complete
                line = json.dumps(item, separators=(",", ":")) + "\n"
                size = len(line.encode("utf-8"))
                if written + size > max_output_bytes:
                    raise RuntimeError("output byte budget reached; manifest records bounded partial replay")
                records.write(line)
                written += size
                seen.add(digest)
                added += 1
            manifest.append({"source": os.path.relpath(path, source), "sha256_uncompressed": hashlib.sha256(raw).hexdigest(),
                             "checkpoint_sn": cp_meta["sequenceNumber"], "page": _page_index(path),
                             "has_next_page": info.get("hasNextPage"), "coverage": "complete_checkpoint" if is_complete else "partial_page",
                             "transactions_seen": len(tx_obj.get("nodes") or []), "records_added": added})
    with open(os.path.join(output, "coverage.json"), "w", encoding="utf-8") as f:
        json.dump({"created_utc": datetime.now(timezone.utc).isoformat(), "source": os.path.abspath(source),
                   "raw_files": len(manifest), "unique_records": len(seen), "partial_files": partial,
                   "output_uncompressed_bytes": written, "complete_checkpoints": len(complete_checkpoints),
                   "coverage_note": "A checkpoint is complete only when page indexes are contiguous from zero and a terminal page hasNextPage=false.",
                   "pages": manifest}, f, indent=2)
    return len(seen), partial


def _page_index(path):
    base = os.path.basename(path)
    if "_page_" in base:
        try:
            return int(base.rsplit("_page_", 1)[1].split(".", 1)[0])
        except ValueError:
            pass
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", help="directory containing closed raw gzip pages")
    p.add_argument("output", help="new output directory; must not exist")
    p.add_argument("--max-output-bytes", type=int, default=2_000_000_000)
    a = p.parse_args()
    count, partial = replay(a.source, a.output, a.max_output_bytes)
    print(f"unique_records={count} partial_files={partial} output={a.output}")
