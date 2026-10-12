#!/usr/bin/env python3
"""Forward only fully settled C020 batch rows from a synced spool to t2-notify."""
from __future__ import annotations
import argparse
import json
import subprocess
from pathlib import Path


def validate_event(event: dict) -> tuple[str, int]:
    if event.get('event') != 'C020_BATCH_COMPLETE':
        raise ValueError('unsupported C020 spool event')
    receipt = event.get('receipt')
    if not isinstance(receipt, dict) or receipt.get('settled') != 20:
        raise ValueError('batch does not prove 20 settled probe rows')
    rows = receipt.get('rows')
    if not isinstance(rows, list) or len(rows) != 20:
        raise ValueError('settled row evidence missing')
    proof = receipt.get('canonical_confirmation')
    if (not isinstance(proof, dict) or type(proof.get('latest_nonce')) is not int or
            proof.get('latest_nonce') != proof.get('pending_nonce') or
            type(proof.get('estimate_gas')) is not int or not isinstance(proof.get('balance_wei'), str)):
        raise ValueError('canonical post-batch confirmation missing')
    batch = str(event.get('batch', ''))
    if batch not in {'batch1', 'batch2a', 'batch2b'}:
        raise ValueError('unknown C020 batch id')
    return batch, proof['latest_nonce']


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--spool', type=Path, required=True)
    p.add_argument('--cursor', type=Path, required=True)
    p.add_argument('--notify-bin', type=Path, required=True)
    args = p.parse_args(argv)
    if not args.spool.is_file() or not args.notify_bin.is_file():
        p.error('spool or t2-notify executable is missing')
    try:
        offset = int(args.cursor.read_text().strip()) if args.cursor.exists() else 0
        raw = args.spool.read_bytes()
        if offset < 0 or offset > len(raw): raise ValueError('cursor outside spool')
        tail = raw[offset:]
        if tail and not tail.endswith(b'\n'): raise ValueError('spool ends with an incomplete JSON row')
        position = offset
        args.cursor.parent.mkdir(parents=True, exist_ok=True)
        for line in tail.splitlines(keepends=True):
            event = json.loads(line)
            batch, nonce = validate_event(event)
            subprocess.run([str(args.notify_bin), f'[DONE] C020 {batch}: 20 settled; canonical latest/pending nonce {nonce}; inspect synced notify spool for per-tx evidence'], check=True)
            position += len(line)
            args.cursor.write_text(f'{position}\n')
        return 0
    except Exception as exc:
        print(f'C020 notify bridge blocked: {type(exc).__name__}: {exc}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
