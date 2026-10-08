#!/usr/bin/env python3
"""T006 bounded read-only node snapshot producer; invoke via SSH stdin only.

Reads only the hard-coded rhlive run/ledger paths below. It emits JSONL records
to stdout and creates no files, subprocesses, sockets, or RPC requests on node.
"""
import base64
from collections import deque
import glob
import hashlib
import io
import json
import os
import re
import sys
import time

ROOT = "/home/ubuntu/rhlive"
EVENT_LIMIT = 8 * 1024 * 1024
FILE_LIMIT = 32 * 1024 * 1024
TOTAL_LIMIT = 256 * 1024 * 1024
CHUNK = 192 * 1024
SENSITIVE = re.compile(r'("(?:private_?key|mnemonic|seed|password|api_?key|bearer|(?:access|auth|refresh|session)_?token|secret)"\s*:\s*)"[^"\\]*(?:\\.[^"\\]*)*"', re.I)
TEXT_SECRET = re.compile(r'(?i)(\b(?:private_?key|mnemonic|password|api_?key|bearer|(?:access|auth|refresh|session)_?token|secret)\s*[=:]\s*)[^\s,;]+')


def emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def redact(line):
    try:
        obj = json.loads(line)
    except Exception:
        return TEXT_SECRET.sub(r"\1[REDACTED]", line)

    def walk(x):
        if isinstance(x, dict):
            return {k: ("[REDACTED]" if re.search(r"private_?key|mnemonic|seed|password|api_?key|bearer|(?:access|auth|refresh|session)_?token|secret", str(k), re.I) else walk(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        if isinstance(x, str) and x[:1] in ("{", "["):
            try:
                nested = json.loads(x)
                return json.dumps(walk(nested), separators=(",", ":"), ensure_ascii=False)
            except (ValueError, TypeError):
                return TEXT_SECRET.sub(r"\1[REDACTED]", x)
        return x
    return json.dumps(walk(obj), separators=(",", ":"), ensure_ascii=False) + "\n"


def safe_files():
    paths = []
    for stage in ("canary", "window"):
        base = os.path.join(ROOT, "run", stage)
        paths += [os.path.join(base, "state", "events.jsonl"), os.path.join(base, "state", "ctl_trace.jsonl")]
        paths += sorted(glob.glob(os.path.join(base, "diag", "engine_diag*.jsonl")))
        paths += [os.path.join(base, "diag", "blockfinal_timing.jsonl"), os.path.join(base, "engine.log"), os.path.join(base, "bridge_out", "runner_orders.jsonl")]
    paths += [os.path.join(ROOT, "bridge-state", "ledger", "receipt_ledger.jsonl")]
    out = []
    for p in paths:
        rel = os.path.relpath(p, ROOT)
        # Reject path traversal, symlinks, and non-regular files.
        if rel.startswith("../") or os.path.islink(p):
            continue
        try:
            st = os.stat(p, follow_symlinks=False)
            if os.path.isfile(p) and st.st_mode & 0o170000 == 0o100000:
                out.append((rel, p, st.st_size))
        except OSError:
            pass
    return out


def selected_bytes(path, rel, size):
    """Return bounded UTF-8 JSONL bytes. Preserve recent critical engine/diag lines."""
    limit = EVENT_LIMIT if rel.endswith("/events.jsonl") else FILE_LIMIT
    if size <= limit:
        with open(path, "rb") as f:
            raw = f.read(limit)
        actual_truncated = size > limit
        data = b"".join(redact(x.decode("utf-8", "replace")).encode("utf-8") for x in io.BytesIO(raw))
        if len(data) > limit:
            data = data[:limit]
            nl = data.rfind(b"\n")
            if nl > 0: data = data[:nl + 1]
            actual_truncated = True
        return data, actual_truncated, "full"

    # Never scan an unbounded log: read at most the last 32 MiB from each file.
    # For engine/diag, retain timing/block-final lines from that bounded window
    # plus its tail, so these files are useful evidence rather than inventory.
    special = rel.endswith("engine.log") or "/diag/" in rel
    with open(path, "rb") as f:
        f.seek(max(0, size - limit))
        window = f.read(limit)
    if size > limit and window:
        nl = window.find(b"\n")
        if nl >= 0:
            window = window[nl + 1:]
    critical = deque()
    tail = deque()
    used = 0
    used_tail = 0
    tail_cap = limit // 2 if special else limit
    crit_cap = limit - tail_cap if special else 0
    if special and crit_cap:
        needles = (b"order_timing", b"[block-final]", b"record=canonical_batch_eval", b"t_send_raw_returned")
    else:
        needles = ()
    for seq, line in enumerate(io.BytesIO(window)):
        cleaned = redact(line.decode("utf-8", "replace")).encode("utf-8")
        tail.append((seq, cleaned)); used_tail += len(cleaned)
        while used_tail > tail_cap and tail:
            used_tail -= len(tail.popleft()[1])
        if needles and any(n in line for n in needles) and len(cleaned) <= crit_cap:
            critical.append((seq, cleaned)); used += len(cleaned)
            while used > crit_cap and critical:
                used -= len(critical.popleft()[1])
    by_seq = {seq: line for seq, line in list(critical) + list(tail)}
    data = b"".join(by_seq[i] for i in sorted(by_seq))
    if len(data) > limit:
        data = data[-limit:]
        nl = data.find(b"\n")
        if nl >= 0:
            data = data[nl + 1:]
    return data, True, "critical+tail" if special else "tail"


def main():
    try:
        os.nice(19)
    except (AttributeError, OSError):
        pass
    started = time.time_ns()
    total = 0
    manifest = {"type": "manifest", "schema": "t006.snapshot.v1", "root": ROOT,
                "captured_wall_ns": started, "limits_bytes": {"events_per_file": EVENT_LIMIT, "other_file": FILE_LIMIT, "snapshot_total": TOTAL_LIMIT}, "files": []}
    emit({"type": "snapshot_start", "schema": "t006.snapshot.v1", "captured_wall_ns": started})
    candidates = safe_files()
    existing = {rel for rel, _path, _size in candidates}
    captured = set()
    for rel, path, source_bytes in candidates:
        if total >= TOTAL_LIMIT:
            break
        data, truncated, selection = selected_bytes(path, rel, source_bytes)
        remaining = TOTAL_LIMIT - total
        if len(data) > remaining:
            data = data[:remaining]
            nl = data.rfind(b"\n")
            if nl > 0: data = data[:nl + 1]
            truncated = True
        meta = {"path": rel, "source_bytes": source_bytes, "stored_bytes": len(data), "truncated": truncated,
                "selection": selection, "sha256": hashlib.sha256(data).hexdigest(), "missing": False}
        emit({"type": "file_start", **meta})
        for off in range(0, len(data), CHUNK):
            emit({"type": "file_chunk", "path": rel, "offset": off, "data_b64": base64.b64encode(data[off:off + CHUNK]).decode("ascii")})
        emit({"type": "file_end", "path": rel})
        manifest["files"].append(meta)
        captured.add(rel)
        total += len(data)
    # Explicitly report every requested path that was absent, including empty stages.
    requested = {os.path.relpath(p, ROOT) for stage in ("canary", "window") for p in
                 [os.path.join(ROOT,"run",stage,"state","events.jsonl"), os.path.join(ROOT,"run",stage,"state","ctl_trace.jsonl"),
                  os.path.join(ROOT,"run",stage,"diag","blockfinal_timing.jsonl"), os.path.join(ROOT,"run",stage,"engine.log"),
                  os.path.join(ROOT,"run",stage,"bridge_out","runner_orders.jsonl")]} 
    for stage in ("canary", "window"):
        requested.update(os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT,"run",stage,"diag","engine_diag*.jsonl")))
    requested.add("bridge-state/ledger/receipt_ledger.jsonl")
    manifest["missing_paths"] = sorted(requested - existing)
    manifest["not_captured_paths"] = sorted(existing - captured)
    for stage in ("canary", "window"):
        if not glob.glob(os.path.join(ROOT, "run", stage, "diag", "engine_diag*.jsonl")):
            manifest["missing_paths"].append("run/%s/diag/engine_diag*.jsonl" % stage)
    manifest["missing_paths"] = sorted(set(manifest["missing_paths"]))
    manifest["total_stored_bytes"] = total
    manifest["snapshot_truncated"] = bool(manifest["missing_paths"] or manifest["not_captured_paths"]) or any(x["truncated"] for x in manifest["files"])
    manifest["finished_wall_ns"] = time.time_ns()
    emit(manifest)


if __name__ == "__main__":
    main()
