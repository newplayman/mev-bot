#!/usr/bin/env python3
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
CAPTURE_DIR = ROOT_DIR / "ops/t2/feed/T002-capture"
CAUSAL_FILE = ROOT_DIR / "ops/t2/feed/T003-logs/causal-input-candidates.jsonl"
OUT_BENCH_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-stage1/tools/feed_rust_decode_bench/data")

CAPTURE_FILES = [
    CAPTURE_DIR / "feed_stage0_full7210_20261008_012649_271669000.jsonl.gz",
    CAPTURE_DIR / "feed_stage0_full7210_20261008_033417_829792000.jsonl.gz",
]

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()

def main():
    OUT_BENCH_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "captures": {},
        "total_rpc_blocks_indexed": 0,
        "matched_frames_count": 0,
        "causal_180_signed_matched": 0,
        "blocks": [],
    }

    # 1. 计算 capture SHA256
    for cap_path in CAPTURE_FILES:
        print(f"Hashing {cap_path.name}...")
        manifest["captures"][cap_path.name] = {
            "path": str(cap_path),
            "sha256": sha256_file(cap_path),
            "size_bytes": cap_path.stat().st_size,
        }

    # 2. 读取 180 真实 signed 参考
    causal_candidates = {}
    total_180 = 0
    if CAUSAL_FILE.exists():
        with open(CAUSAL_FILE, "r") as f:
            for line in f:
                if not line.strip():
                    continue
                item = json.loads(line)
                blk_num = item.get("block")
                raw_txs = item.get("raw_signed_transactions", [])
                causal_candidates[blk_num] = raw_txs
                total_180 += len(raw_txs)
    print(f"Loaded {total_180} raw signed transactions across {len(causal_candidates)} candidate blocks.")

    # 3. 扫描两个 capture，索引 rpc_block 和 feed raw frame
    # 注意：同一个 block 可能在 feed 中先到达，rpc_block 在之后记录
    # 为了准确配对，我们建立两遍或边读边存
    rpc_blocks = {} # seq -> {tx_count, signed_hashes, deposit_0x6a_count, rpc_raw}
    feed_frames = {} # seq -> raw_json_str

    for cap_path in CAPTURE_FILES:
        print(f"Scanning {cap_path.name}...")
        with gzip.open(cap_path, "rt", encoding="utf-8") as f:
            for line in f:
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                k = record.get("kind")
                if k == "rpc_block":
                    raw = record.get("raw")
                    if isinstance(raw, dict):
                        bn_str = raw.get("number")
                        if bn_str:
                            bn = int(bn_str, 16)
                            txs = raw.get("transactions", [])
                            signed = []
                            dep_0x6a = 0
                            for tx in txs:
                                if isinstance(tx, dict):
                                    t_str = str(tx.get("type", "0x0"))
                                    t_val = int(t_str, 16) if t_str.startswith("0x") else int(t_str)
                                    h = tx.get("hash", "").lower()
                                    if t_val == 0x6a:
                                        dep_0x6a += 1
                                    elif t_val in (0x0, 0x1, 0x2, 0x4):
                                        signed.append(h)
                                    else:
                                        # 其他类型
                                        pass
                            rpc_blocks[bn] = {
                                "block_number": bn,
                                "total_rpc_txs": len(txs),
                                "signed_hashes": signed,
                                "deposit_0x6a_count": dep_0x6a,
                            }
                elif k == "feed":
                    raw_str = record.get("raw")
                    if raw_str:
                        try:
                            parsed = json.loads(raw_str)
                            for msg in parsed.get("messages", []):
                                seq = msg.get("sequenceNumber")
                                if seq is not None and seq not in feed_frames:
                                    feed_frames[seq] = raw_str
                        except Exception:
                            pass

    print(f"Indexed {len(rpc_blocks)} rpc_blocks, {len(feed_frames)} feed frames.")
    manifest["total_rpc_blocks_indexed"] = len(rpc_blocks)

    # 4. 配对 rpc_block 与 feed frame
    fixtures = []
    matched_seqs = sorted([s for s in rpc_blocks if s in feed_frames])
    print(f"Matched {len(matched_seqs)} blocks between rpc_block and feed_frames.")

    # 提取至少 200 个（最多全部匹配的，如 264 个中有约 200+ 个）
    for seq in matched_seqs:
        rb_info = rpc_blocks[seq]
        raw_feed = feed_frames[seq]
        is_causal = seq in causal_candidates
        fixtures.append({
            "seq": seq,
            "raw_feed_json": raw_feed,
            "rpc_signed_hashes": rb_info["signed_hashes"],
            "rpc_deposit_0x6a_count": rb_info["deposit_0x6a_count"],
            "total_rpc_txs": rb_info["total_rpc_txs"],
            "is_causal_candidate": is_causal,
            "causal_raw_signed_count": len(causal_candidates.get(seq, [])),
        })

    # 保存 fixtures
    out_fixtures_path = OUT_BENCH_DIR / "fixtures.json"
    with open(out_fixtures_path, "w", encoding="utf-8") as f:
        json.dump(fixtures, f)
    print(f"Saved {len(fixtures)} fixtures to {out_fixtures_path} ({out_fixtures_path.stat().st_size / 1024 / 1024:.2f} MB)")

    # 提取 180 signed 验证对照表
    causal_map = {}
    for blk, raw_list in causal_candidates.items():
        causal_map[str(blk)] = raw_list
    with open(OUT_BENCH_DIR / "causal_180_signed.json", "w", encoding="utf-8") as f:
        json.dump(causal_map, f)

    manifest["matched_frames_count"] = len(fixtures)
    manifest["blocks"] = [
        {
            "seq": fx["seq"],
            "signed_tx_count": len(fx["rpc_signed_hashes"]),
            "deposit_0x6a_count": fx["rpc_deposit_0x6a_count"],
            "is_causal": fx["is_causal_candidate"],
        }
        for fx in fixtures
    ]

    out_manifest_path = OUT_BENCH_DIR / "selection_manifest.json"
    with open(out_manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"Saved selection manifest to {out_manifest_path}")

if __name__ == "__main__":
    main()
