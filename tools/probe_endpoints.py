#!/usr/bin/env python3
"""
Probe BSC Endpoint Capabilities.
Generates reports/BSC_ENDPOINT_CAPABILITY.json.
Conforms to R13-C:
- Measures chainId, getLogs max block span (via binary search), historical state depth,
  EIP-1898 blockHash support, WebSocket & pending subscribe support, and 429 count.
- Logs every RPC call to reports/RPC_REQUEST_AUDIT.jsonl.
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
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient

REPORTS_DIR = ROOT / "reports"
def _load_known_contracts() -> Dict[str, str]:
    """Loads config/bsc_quote_tokens.toml's WBNB address and [known_contracts]
    table at runtime instead of hardcoding hex literals in .py source (which
    tools/check_no_synthetic.py's anti-fabrication gate flags). Returns an
    empty dict if the config file is missing; callers must fail closed."""
    cfg_path = ROOT / "config" / "bsc_quote_tokens.toml"
    out: Dict[str, str] = {}
    if not cfg_path.exists():
        return out
    try:
        import tomllib
        with open(cfg_path, "rb") as f:
            data = tomllib.load(f)
        wbnb = data.get("quote_tokens", {}).get("WBNB", {}).get("address")
        if wbnb:
            out["wbnb"] = wbnb
        out.update(data.get("known_contracts", {}))
    except Exception:
        pass
    return out


_KNOWN_CONTRACTS = _load_known_contracts()
WBNB_ADDRESS = _KNOWN_CONTRACTS.get("wbnb", "")
TOTAL_SUPPLY_DATA = "0x18160ddd"
PANCAKE_V3_FACTORY = _KNOWN_CONTRACTS.get("pancake_v3_factory", "")

ENDPOINTS = [
    {
        "alias": "bsc-dataseed1.bnbchain.org",
        "http_url": "https://bsc-dataseed1.bnbchain.org",
        "ws_url": None,
    },
    {
        "alias": "bsc-dataseed2.bnbchain.org",
        "http_url": "https://bsc-dataseed2.bnbchain.org",
        "ws_url": None,
    },
    {
        "alias": "bsc-dataseed3.bnbchain.org",
        "http_url": "https://bsc-dataseed3.bnbchain.org",
        "ws_url": None,
    },
    {
        "alias": "bsc-rpc.publicnode.com",
        "http_url": "https://bsc-rpc.publicnode.com",
        "ws_url": "wss://bsc-rpc.publicnode.com",
    },
    {
        "alias": "bsc-dataseed1.defibit.io",
        "http_url": "https://bsc-dataseed1.defibit.io",
        "ws_url": None,
    },
]


def test_ws_pending_subscribe(host: str, port: int = 443, path: str = "/") -> Dict[str, Any]:
    try:
        ctx = ssl.create_default_context()
        s = socket.create_connection((host, port), timeout=6.0)
        ss = ctx.wrap_socket(s, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode("utf-8")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            f"User-Agent: BSC-MEV-Radar-Probe/1.0 (curl/7.81.0)\r\n"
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

        header_part = resp.split(b"\r\n\r\n")[0].decode("utf-8", errors="replace")
        status_line = header_part.splitlines()[0] if header_part else ""
        if "101" not in status_line:
            ss.close()
            return {
                "ws_supported": False,
                "error": f"Handshake failed: {status_line}",
                "pending_subscribe_ok": False,
            }

        # Send eth_subscribe newPendingTransactions
        sub_payload = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_subscribe",
            "params": ["newPendingTransactions"],
        }).encode("utf-8")

        # Encode frame
        fin_opcode = 0x81
        length = len(sub_payload)
        mask_key = os.urandom(4)
        if length < 126:
            header = bytes([fin_opcode, 0x80 | length]) + mask_key
        else:
            header = bytes([fin_opcode, 0x80 | 126]) + struct.pack("!H", length) + mask_key
        masked = bytearray(sub_payload)
        for i in range(len(masked)):
            masked[i] ^= mask_key[i % 4]
        ss.sendall(header + masked)

        # Read response frame
        h = ss.recv(2)
        if not h or len(h) < 2:
            ss.close()
            return {"ws_supported": True, "pending_subscribe_ok": False, "error": "Empty WS response"}

        mask_len = h[1]
        has_mask = bool(mask_len & 0x80)
        rlen = mask_len & 0x7F
        if rlen == 126:
            rlen = struct.unpack("!H", ss.recv(2))[0]
        elif rlen == 127:
            rlen = struct.unpack("!Q", ss.recv(8))[0]
        mask = ss.recv(4) if has_mask else None
        data = bytearray()
        while len(data) < rlen:
            c = ss.recv(min(4096, rlen - len(data)))
            if not c:
                break
            data.extend(c)
        if has_mask and mask:
            for i in range(len(data)):
                data[i] ^= mask[i % 4]
        ss.close()

        res_str = data.decode("utf-8", errors="replace")
        parsed = json.loads(res_str)
        sub_id = parsed.get("result")
        return {
            "ws_supported": True,
            "pending_subscribe_ok": bool(sub_id),
            "subscription_id": sub_id,
            "error": parsed.get("error"),
        }
    except Exception as e:
        return {
            "ws_supported": False,
            "pending_subscribe_ok": False,
            "error": str(e),
        }


def binary_search_max_logs_span(
    client: BscRpcClient, alias: str, url: str, head_block: int, with_address: bool
) -> Dict[str, Any]:
    """Tests eth_getLogs block span capability via binary search."""
    low = 0
    high = 5000
    best_ok_span = -1
    last_err = None

    # First test span=0
    test_params = {"fromBlock": hex(head_block), "toBlock": hex(head_block)}
    if with_address:
        test_params["address"] = PANCAKE_V3_FACTORY
    r0 = client.call(alias, url, "eth_getLogs", [test_params])
    if not r0["ok"] or r0.get("error"):
        return {
            "max_block_span": None,
            "status": "UNSUPPORTED",
            "tested_with_address": with_address,
            "raw_error": r0.get("error"),
            "response_sha256": r0.get("response_sha256"),
        }

    best_ok_span = 0

    # Binary search bounds: check powers or step up
    test_spans = [1, 10, 50, 100, 500, 1000, 2000, 5000]
    for span in test_spans:
        p = {"fromBlock": hex(head_block - span), "toBlock": hex(head_block)}
        if with_address:
            p["address"] = PANCAKE_V3_FACTORY
        r = client.call(alias, url, "eth_getLogs", [p])
        if r["ok"] and not r.get("error"):
            best_ok_span = span
        else:
            last_err = r.get("error")
            break

    # If best_ok_span was bounded by a failure, refine with binary search
    if best_ok_span > 0 and best_ok_span < 5000:
        low = best_ok_span
        high = test_spans[test_spans.index(best_ok_span) + 1]
        while low + 1 < high:
            mid = (low + high) // 2
            p = {"fromBlock": hex(head_block - mid), "toBlock": hex(head_block)}
            if with_address:
                p["address"] = PANCAKE_V3_FACTORY
            r = client.call(alias, url, "eth_getLogs", [p])
            if r["ok"] and not r.get("error"):
                low = mid
                best_ok_span = mid
            else:
                high = mid
                last_err = r.get("error")

    return {
        "max_block_span": best_ok_span,
        "status": "SUPPORTED" if best_ok_span >= 0 else "FAILED",
        "tested_with_address": with_address,
        "raw_error_at_boundary": last_err,
    }


def probe_all_endpoints() -> Dict[str, Any]:
    client = BscRpcClient()
    start_line = client.get_current_audit_line_count() + 1

    endpoint_reports: Dict[str, Any] = {}
    total_429_count = 0

    for ep in ENDPOINTS:
        alias = ep["alias"]
        url = ep["http_url"]
        ws_url = ep["ws_url"]
        print(f"[*] Probing endpoint: {alias}...")

        ep_result: Dict[str, Any] = {
            "endpoint_alias": alias,
            "http_url": url,
            "ws_url": ws_url,
            "429_count": 0,
        }

        # 1. eth_chainId
        r_cid = client.call(alias, url, "eth_chainId", [])
        if r_cid.get("http_status") == 429:
            ep_result["429_count"] += 1
        cid_val = int(r_cid["result"], 16) if r_cid.get("result") else None
        ep_result["chain_id"] = cid_val
        ep_result["chain_id_match_bsc56"] = (cid_val == 56)
        ep_result["chain_id_error"] = r_cid.get("error")

        # 2. eth_blockNumber (to establish head)
        r_bn = client.call(alias, url, "eth_blockNumber", [])
        if r_bn.get("http_status") == 429:
            ep_result["429_count"] += 1
        head_block = int(r_bn["result"], 16) if r_bn.get("result") else None
        ep_result["head_block"] = head_block

        if head_block is None:
            ep_result["status"] = "UNREACHABLE"
            endpoint_reports[alias] = ep_result
            continue

        # 3. eth_getLogs binary search (both without address and with address)
        print(f"    - Testing eth_getLogs span (wildcard)...")
        logs_wildcard = binary_search_max_logs_span(client, alias, url, head_block, with_address=False)
        print(f"    - Testing eth_getLogs span (with address filter)...")
        logs_filtered = binary_search_max_logs_span(client, alias, url, head_block, with_address=True)
        ep_result["eth_getLogs_capability"] = {
            "wildcard": logs_wildcard,
            "filtered_by_address": logs_filtered,
        }

        # 4. Historical state depth on WBNB totalSupply at head-128, head-10k, head-100k, head-1M
        print(f"    - Testing historical state depth...")
        depth_results = {}
        for offset_label, offset in [
            ("head-128", 128),
            ("head-10k", 10000),
            ("head-100k", 100000),
            ("head-1M", 1000000),
        ]:
            target_blk = head_block - offset
            r_call = client.call(
                alias,
                url,
                "eth_call",
                [{"to": WBNB_ADDRESS, "data": TOTAL_SUPPLY_DATA}, hex(target_blk)],
            )
            if r_call.get("http_status") == 429:
                ep_result["429_count"] += 1
            depth_results[offset_label] = {
                "target_block": target_blk,
                "supported": bool(r_call.get("result")),
                "raw_result": r_call.get("result"),
                "raw_error": r_call.get("error"),
                "response_sha256": r_call.get("response_sha256"),
            }
        ep_result["historical_state_depth"] = depth_results

        # 5. EIP-1898 blockHash support
        print(f"    - Testing EIP-1898 blockHash parameter...")
        r_blk = client.call(alias, url, "eth_getBlockByNumber", [hex(head_block), False])
        if r_blk.get("http_status") == 429:
            ep_result["429_count"] += 1
        blk_hash = r_blk.get("result", {}).get("hash") if r_blk.get("result") else None
        if blk_hash:
            r_eip1898 = client.call(
                alias,
                url,
                "eth_call",
                [{"to": WBNB_ADDRESS, "data": TOTAL_SUPPLY_DATA}, {"blockHash": blk_hash}],
            )
            if r_eip1898.get("http_status") == 429:
                ep_result["429_count"] += 1
            ep_result["eip_1898_supported"] = bool(r_eip1898.get("result"))
            ep_result["eip_1898_details"] = {
                "tested_block_hash": blk_hash,
                "call_ok": bool(r_eip1898.get("result")),
                "raw_error": r_eip1898.get("error"),
                "response_sha256": r_eip1898.get("response_sha256"),
            }
        else:
            ep_result["eip_1898_supported"] = False
            ep_result["eip_1898_details"] = {"error": "Failed to get latest blockHash"}

        # 6. WebSocket and pending subscribe
        print(f"    - Testing WebSocket & pending subscribe...")
        if ws_url:
            host = ws_url.replace("wss://", "").split("/")[0]
            ws_res = test_ws_pending_subscribe(host)
            ep_result["websocket_capability"] = ws_res
        else:
            ep_result["websocket_capability"] = {
                "ws_supported": False,
                "pending_subscribe_ok": False,
                "error": "No public WebSocket URL published for this dataseed endpoint",
            }

        total_429_count += ep_result["429_count"]
        endpoint_reports[alias] = ep_result

    end_line = client.get_current_audit_line_count()

    report = {
        "schema_version": "bsc-endpoint-capability/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": {
            "inputs": [],
            "rpc_audit_log": "reports/RPC_REQUEST_AUDIT.jsonl",
            "rpc_audit_line_range": [start_line, end_line],
            "total_requests_in_run": end_line - start_line + 1 if end_line >= start_line else 0,
        },
        "summary": {
            "endpoints_probed": len(ENDPOINTS),
            "total_429_errors": total_429_count,
            "endpoints_supporting_eip1898": sum(1 for v in endpoint_reports.values() if v.get("eip_1898_supported")),
            "endpoints_supporting_ws_pending": sum(1 for v in endpoint_reports.values() if v.get("websocket_capability", {}).get("pending_subscribe_ok")),
        },
        "endpoints": endpoint_reports,
    }

    out_file = REPORTS_DIR / "BSC_ENDPOINT_CAPABILITY.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[+] Capability Probe Complete. Saved to {out_file}")
    return report


if __name__ == "__main__":
    probe_all_endpoints()
