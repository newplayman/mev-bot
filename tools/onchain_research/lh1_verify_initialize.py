#!/usr/bin/env python3
"""Bind Initialize log identities to canonical block headers and tx indexes."""
import argparse
import fcntl
import hashlib
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from lh1_head_gate import probe


def verify_row(row, header):
    if not isinstance(header, dict):
        return {"canonical_status": "UNKNOWN", "block_hash_match": False, "tx_index_hash_match": False}
    try:
        number = int(header["number"], 16)
        index = int(row["transaction_index"])
        txs = header["transactions"]
        tx_hash = txs[index] if isinstance(txs, list) and index < len(txs) else None
        if isinstance(tx_hash, dict):
            tx_hash = tx_hash.get("hash")
        hash_match = str(header["hash"]).lower() == str(row["block_hash"]).lower()
        tx_match = isinstance(tx_hash, str) and tx_hash.lower() == str(row["transaction_hash"]).lower()
        number_match = number == int(row["block_number"])
    except (KeyError, IndexError, TypeError, ValueError):
        return {"canonical_status": "UNKNOWN", "block_hash_match": False, "tx_index_hash_match": False}
    return {"canonical_status": "VERIFIED" if hash_match and tx_match and number_match else "MISMATCH",
            "block_hash_match": hash_match, "tx_index_hash_match": tx_match,
            "block_number_match": number_match, "canonical_block_hash": str(header["hash"]).lower()}


def _batch(url, blocks):
    reqs = [{"jsonrpc": "2.0", "id": i + 1, "method": "eth_getBlockByNumber",
             "params": [hex(b), False]} for i, b in enumerate(blocks)]
    body = json.dumps(reqs, separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("batch response is not an array")
    by_id = {x.get("id"): x for x in parsed if isinstance(x, dict)}
    return body.decode(), raw.decode(), {b: by_id.get(i + 1) for i, b in enumerate(blocks)}


def verify(input_path, output_path, ledger_path, deadline_utc, url="http://127.0.0.1:8547"):
    rows = [json.loads(s) for s in Path(input_path).read_text().splitlines()]
    blocks = sorted({int(r["block_number"]) for r in rows})
    deadline = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00")).timestamp()
    lease_path = Path.home() / "mev-research/liq/family-node-shared.lock"
    headers = {}
    for offset in range(0, len(blocks), 100):
        chunk = blocks[offset:offset + 100]
        while True:
            if time.time() >= deadline:
                return {"state": "DEADLINE", "verified": 0, "rows": len(rows)}
            with lease_path.open("a+") as lease:
                try:
                    fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    time.sleep(60)
                    continue
                gate = probe(url, checkpoint=f"init-header-{offset}")
                if gate.state != "PASS":
                    fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                    if time.time() + 60 >= deadline:
                        return {"state": "PAUSED_AT_DEADLINE", "reason": gate.reason,
                                "verified": 0, "rows": len(rows)}
                    time.sleep(60)
                    continue
                try:
                    request_body, response_body, result = _batch(url, chunk)
                except Exception as exc:
                    fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                    return {"state": "RPC_ERROR", "error_type": type(exc).__name__}
                with Path(ledger_path).open("a") as ledger:
                    ledger.write(json.dumps({"gate": gate.__dict__, "request": request_body,
                                             "request_sha256": hashlib.sha256(request_body.encode()).hexdigest(),
                                             "response": response_body,
                                             "response_sha256": hashlib.sha256(response_body.encode()).hexdigest()},
                                            sort_keys=True, separators=(",", ":")) + "\n")
                for block, obj in result.items():
                    headers[block] = obj.get("result") if obj and "error" not in obj else None
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
                break
    verified_rows = []
    for row in rows:
        verified_rows.append({**row, **verify_row(row, headers.get(int(row["block_number"])))})
    Path(output_path).write_text("".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n"
                                                  for r in verified_rows))
    return {"state": "COMPLETE", "rows": len(rows),
            "verified": sum(r["canonical_status"] == "VERIFIED" for r in verified_rows),
            "mismatch": sum(r["canonical_status"] == "MISMATCH" for r in verified_rows),
            "unknown": sum(r["canonical_status"] == "UNKNOWN" for r in verified_rows)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--deadline-utc", required=True)
    a = p.parse_args()
    print(json.dumps(verify(a.input, a.output, a.ledger, a.deadline_utc), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
