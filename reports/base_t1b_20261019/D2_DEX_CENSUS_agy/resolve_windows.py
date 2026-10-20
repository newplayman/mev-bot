#!/usr/bin/env python3
"""Calculate exact start and end blocks for the 12 target census windows."""
import datetime as dt
import json
import time
import urllib.request
from pathlib import Path

RPC_URL = "https://base.api.pocket.network"


def get_block_ts(b: int) -> int:
    req = urllib.request.Request(
        RPC_URL,
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": [hex(b), False]}).encode(),
        headers={"User-Agent": "mev-research-d2/1.0", "Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return int(json.loads(r.read())["result"]["timestamp"], 16)


def find_block(target_ts: int, guess: int) -> int:
    b = guess
    t = get_block_ts(b)
    diff_s = target_ts - t
    if diff_s != 0:
        b += int(diff_s // 2)
        t = get_block_ts(b)
    while t < target_ts:
        t_next = get_block_ts(b + 1)
        if t_next > target_ts:
            break
        b += 1
        t = t_next
    while t > target_ts:
        t_prev = get_block_ts(b - 1)
        b -= 1
        t = t_prev
    return b


def main():
    dates = [("2026-10-15", "burst"), ("2026-10-18", "calm")]
    hours = [2, 6, 10, 14, 18, 22]
    res = []

    cur_guess = 52620127
    for d, tag in dates:
        day_str = d.replace("-", "")
        for h in hours:
            t_start = int(dt.datetime.fromisoformat(f"{d}T{h:02d}:00:00+00:00").timestamp())
            t_end = t_start + 3600
            b_start = find_block(t_start, cur_guess)
            cur_guess = b_start + 1800
            b_end = find_block(t_end, cur_guess)
            cur_guess = b_end
            win_id = f"{day_str}_{h:02d}"
            item = {
                "id": win_id,
                "day": d,
                "hour": f"{h:02d}",
                "tag": tag,
                "start_utc": f"{d}T{h:02d}:00:00Z",
                "end_utc": f"{d}T{(h+1):02d}:00:00Z",
                "start_ts": t_start,
                "end_ts": t_end,
                "from_block": b_start,
                "to_block": b_end,
                "blocks": b_end - b_start + 1
            }
            res.append(item)
            print(f"Done {win_id}: {b_start}..{b_end} ({b_end - b_start + 1} blks, start_ts={t_start})", flush=True)

    out_file = Path(__file__).parent / "windows.json"
    out_file.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved {len(res)} windows to {out_file}")


if __name__ == "__main__":
    main()
