#!/usr/bin/env python3
"""
BSC Pending Transaction Visibility Probe.
Generates reports/BSC_PENDING_VISIBILITY.json.
Conforms to R13-C:
- Subscribes to newPendingTransactions for 10 minutes (600s).
- Records all received pending transaction hashes.
- Compares with transactions mined during those 10 minutes + 20 subsequent blocks.
- Computes visibility ratio = seen_in_mempool / total_mined.
- Audits RPC calls and saves raw data.
- Includes input_manifest and audit_log_line_range.
"""

import os
import sys
import json
import time
import socket
import ssl
import base64
import struct
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Set, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient
from tools.probe_endpoints import ENDPOINTS

REPORTS_DIR = ROOT / "reports"


def send_ws_frame(ss: ssl.SSLSocket, payload_bytes: bytes, opcode: int = 0x1):
    fin_opcode = 0x80 | (opcode & 0x0F)
    length = len(payload_bytes)
    mask_key = os.urandom(4)
    if length < 126:
        header = bytes([fin_opcode, 0x80 | length]) + mask_key
    elif length < 65536:
        header = bytes([fin_opcode, 0x80 | 126]) + struct.pack("!H", length) + mask_key
    else:
        header = bytes([fin_opcode, 0x80 | 127]) + struct.pack("!Q", length) + mask_key

    masked = bytearray(payload_bytes)
    for i in range(len(masked)):
        masked[i] ^= mask_key[i % 4]
    ss.sendall(header + masked)


def read_ws_frame(ss: ssl.SSLSocket) -> Tuple[int, bytes]:
    """Reads a single WebSocket frame, returning (opcode, payload_bytes)."""
    h = ss.recv(2)
    if not h or len(h) < 2:
        return 0, b""
    fin_opcode = h[0]
    opcode = fin_opcode & 0x0F
    mask_len = h[1]
    has_mask = bool(mask_len & 0x80)
    length = mask_len & 0x7F
    if length == 126:
        raw_len = ss.recv(2)
        if len(raw_len) < 2:
            return 0, b""
        length = struct.unpack("!H", raw_len)[0]
    elif length == 127:
        raw_len = ss.recv(8)
        if len(raw_len) < 8:
            return 0, b""
        length = struct.unpack("!Q", raw_len)[0]

    mask = ss.recv(4) if has_mask else None
    data = bytearray()
    while len(data) < length:
        chunk = ss.recv(min(8192, length - len(data)))
        if not chunk:
            break
        data.extend(chunk)

    if has_mask and mask:
        for i in range(len(data)):
            data[i] ^= mask[i % 4]

    return opcode, bytes(data)


def open_ws_connection(
    ws_url: str,
    timeout: float = 10.0,
    read_timeout: float = 2.0,
    user_agent: str = "BSC-MEV-Radar-PendingProbe/1.0 (curl/7.81.0)",
) -> Tuple[ssl.SSLSocket, bytes]:
    """Establishes a standard library SSL WebSocket connection and performs HTTP Upgrade handshake."""
    stripped = ws_url.replace("wss://", "").replace("ws://", "")
    parts = stripped.split("/", 1)
    host_port = parts[0]
    path = "/" + parts[1] if len(parts) > 1 else "/"
    if ":" in host_port:
        host, port_str = host_port.split(":", 1)
        port = int(port_str)
    else:
        host = host_port
        port = 443

    ctx = ssl.create_default_context()
    s = socket.create_connection((host, port), timeout=timeout)
    ss = ctx.wrap_socket(s, server_hostname=host)
    ss.settimeout(read_timeout)

    key = base64.b64encode(os.urandom(16)).decode("utf-8")
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        f"User-Agent: {user_agent}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    )
    ss.sendall(req.encode("utf-8"))
    resp = b""
    while b"\r\n\r\n" not in resp:
        chunk = ss.recv(4096)
        if not chunk:
            break
        resp += chunk
    return ss, resp


def run_pending_visibility_probe(duration_sec: int = 600) -> Dict[str, Any]:
    client = BscRpcClient()
    start_line = client.get_current_audit_line_count() + 1

    # Find endpoint supporting websocket
    ws_endpoint = None
    for ep in ENDPOINTS:
        if ep.get("ws_url"):
            ws_endpoint = ep
            break

    if not ws_endpoint:
        report = {
            "schema_version": "bsc-pending-visibility/1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "UNSUPPORTED",
            "message": "未知：无公共端点支持 pending 订阅",
            "input_manifest": {
                "inputs": [],
                "rpc_audit_log": "reports/RPC_REQUEST_AUDIT.jsonl",
                "rpc_audit_line_range": [start_line, start_line],
            },
        }
        out_file = REPORTS_DIR / "BSC_PENDING_VISIBILITY.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        return report

    alias = ws_endpoint["alias"]
    ws_url = ws_endpoint["ws_url"]
    http_url = ws_endpoint["http_url"]

    print(f"[*] Starting pending tx subscription on {alias} ({ws_url}) for {duration_sec}s...")

    # Establish initial head block
    r_start_head = client.call(alias, http_url, "eth_blockNumber", [])
    start_block = int(r_start_head["result"], 16)
    print(f"    - Starting head block: {start_block}")

    # WebSocket connection
    ss, resp = open_ws_connection(ws_url, timeout=10.0, read_timeout=2.0)

    # Subscribe to newPendingTransactions
    sub_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_subscribe",
        "params": ["newPendingTransactions"],
    }).encode("utf-8")
    send_ws_frame(ss, sub_payload, opcode=0x1)

    seen_pending_hashes: Set[str] = set()
    t_start = time.time()
    last_status_print = t_start

    try:
        while time.time() - t_start < duration_sec:
            now = time.time()
            if now - last_status_print >= 60.0:
                elapsed = int(now - t_start)
                print(f"    - Elapsed {elapsed}/{duration_sec}s, captured {len(seen_pending_hashes)} pending tx hashes...")
                last_status_print = now

            try:
                opcode, frame_data = read_ws_frame(ss)
            except socket.timeout:
                continue
            except Exception as e:
                print(f"    [!] WebSocket read error: {e}")
                break

            if opcode == 0x9:  # Ping
                send_ws_frame(ss, frame_data, opcode=0xA)  # Pong
            elif opcode == 0x8:  # Close
                print("    [!] WebSocket received close frame")
                break
            elif opcode == 0x1:  # Text
                try:
                    msg = json.loads(frame_data.decode("utf-8", errors="replace"))
                    if "params" in msg and "result" in msg["params"]:
                        tx_hash = msg["params"]["result"]
                        if isinstance(tx_hash, str) and tx_hash.startswith("0x"):
                            seen_pending_hashes.add(tx_hash.lower())
                except Exception:
                    pass
    finally:
        try:
            ss.close()
        except Exception:
            pass

    actual_duration = round(time.time() - t_start, 1)
    print(f"[*] Subscription complete. Captured {len(seen_pending_hashes)} pending hashes in {actual_duration}s.")

    # Record head block at end of subscription
    r_sub_end_head = client.call(alias, http_url, "eth_blockNumber", [])
    sub_end_block = int(r_sub_end_head["result"], 16)
    target_end_block = sub_end_block + 20
    print(f"    - Subscription ended at block {sub_end_block}. Waiting for block {target_end_block} (+20 blocks)...")

    # Wait for +20 blocks
    while True:
        r_cur = client.call(alias, http_url, "eth_blockNumber", [])
        cur_head = int(r_cur["result"], 16)
        if cur_head >= target_end_block:
            break
        print(f"    - Waiting for block {target_end_block}, current head: {cur_head}...")
        time.sleep(6.0)

    # Now fetch all mined transactions from start_block to target_end_block
    total_blocks_to_query = target_end_block - start_block + 1
    print(f"[*] Fetching mined transactions for {total_blocks_to_query} blocks ({start_block}..{target_end_block})...")

    mined_tx_hashes: Set[str] = set()
    block_tx_counts: Dict[int, int] = {}
    batch_size = 50

    for chunk_start in range(start_block, target_end_block + 1, batch_size):
        chunk_end = min(chunk_start + batch_size, target_end_block + 1)
        batch_items = [
            {
                "jsonrpc": "2.0",
                "id": i,
                "method": "eth_getBlockByNumber",
                "params": [hex(b), False],
            }
            for i, b in enumerate(range(chunk_start, chunk_end))
        ]
        b_res = client.call_batch(alias, http_url, batch_items)
        if b_res["ok"] and isinstance(b_res.get("result"), list):
            for item in b_res["result"]:
                blk = item.get("result")
                if blk:
                    bn = int(blk["number"], 16)
                    txs = blk.get("transactions", [])
                    block_tx_counts[bn] = len(txs)
                    for tx in txs:
                        if isinstance(tx, str):
                            mined_tx_hashes.add(tx.lower())
                        elif isinstance(tx, dict) and "hash" in tx:
                            mined_tx_hashes.add(tx["hash"].lower())

    # Compute intersection and visibility ratio
    seen_and_mined = seen_pending_hashes.intersection(mined_tx_hashes)
    mined_count = len(mined_tx_hashes)
    seen_count = len(seen_pending_hashes)
    seen_in_mined_count = len(seen_and_mined)
    visibility_ratio = (
        round(seen_in_mined_count / mined_count, 6) if mined_count > 0 else 0.0
    )

    end_line = client.get_current_audit_line_count()

    endpoint_stats = {
        alias: {
            "subscription_duration_sec": actual_duration,
            "pending_hashes_received_total": seen_count,
            "mined_hashes_in_window_total": mined_count,
            "seen_and_subsequently_mined_count": seen_in_mined_count,
            "seen_but_unmined_count": seen_count - seen_in_mined_count,
            "visibility_ratio": visibility_ratio,
            "visibility_percentage": round(visibility_ratio * 100, 2),
            "sample_size_mined_n": mined_count,
            "sample_size_pending_n": seen_count,
        }
    }

    report = {
        "schema_version": "bsc-pending-visibility/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": {
            "inputs": [],
            "rpc_audit_log": "reports/RPC_REQUEST_AUDIT.jsonl",
            "rpc_audit_line_range": [start_line, end_line],
            "total_requests_in_run": end_line - start_line + 1 if end_line >= start_line else 0,
        },
        "observation_window": {
            "start_block": start_block,
            "subscription_end_block": sub_end_block,
            "buffer_end_block": target_end_block,
            "total_blocks_analyzed": total_blocks_to_query,
            "duration_seconds": actual_duration,
        },
        "by_endpoint": endpoint_stats,
        "aggregate": {
            "overall_visibility_ratio": visibility_ratio,
            "overall_visibility_percentage": round(visibility_ratio * 100, 2),
            "total_pending_seen": seen_count,
            "total_mined_transactions": mined_count,
        },
    }

    out_file = REPORTS_DIR / "BSC_PENDING_VISIBILITY.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[+] Pending Visibility Probe Complete. Saved to {out_file}")
    return report


if __name__ == "__main__":
    duration = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    run_pending_visibility_probe(duration_sec=duration)
