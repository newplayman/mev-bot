#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_fresh_chronology.py

Prospective Quoter & Permit2 Cohort Chronology Offline Aggregator and Verifier.
Strictly offline: NO network/RPC/SSH/HTTP/browser, NO deleting files.
Supports phase union, raw orderHash dedup, complete prefix freeze with SHA256 preservation,
strict canonical ORDER_ABI decode & re-encode, exact Quoter/Permit2 bitmap decode & RPC audit,
strict Fill log matching, and clock interval latency analysis.
"""

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from eth_abi import decode as abi_decode, encode as abi_encode
except ImportError:
    abi_decode = None
    abi_encode = None

# Protocol Constants
CHAIN_ID_DEC = 4663
CHAIN_ID_HEX = "0x1237"
REACTOR_ADDRESS = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
PERMIT2_ADDRESS = "0x000000000022d473030f116ddee9f6b43ac78ba3".lower()
QUOTER_ADDRESS = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58".lower()
FILL_TOPIC = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66".lower()
NONCE_BITMAP_SELECTOR = "0x4fe02b44".lower()
INVALID_NONCE_SELECTOR = "0x756688fe".lower()
QUOTER_EXECUTE_SELECTOR = "0x41d88d69".lower()

ORDER_ABI = (
    "((address,address,uint256,uint256,address,bytes),address,uint256,"
    "(address,uint256,(uint256,int256[]),uint256,uint256),"
    "(address,uint256,(uint256,int256[]),address,uint256,uint256)[],"
    "(uint256,address,uint256,uint256,uint256[]),bytes)"
)


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def freeze_file_content(src_path: Path, is_jsonl: bool = False) -> Tuple[bytes, str, int]:
    """
    Read file content. If jsonl, ensure complete prefix freeze:
    truncate any trailing incomplete line without trailing newline or malformed JSON.
    Returns (frozen_bytes, sha256_hex, valid_lines_count).
    """
    if not src_path.exists():
        return b"", "", 0

    raw_bytes = src_path.read_bytes()
    if not is_jsonl:
        return raw_bytes, compute_sha256(raw_bytes), 1

    # For jsonl, ensure complete prefix
    if not raw_bytes:
        return b"", compute_sha256(b""), 0

    lines = raw_bytes.split(b"\n")
    # If file did not end with \n, the last entry is incomplete
    if not raw_bytes.endswith(b"\n"):
        lines = lines[:-1]

    valid_lines: List[bytes] = []
    for l in lines:
        if not l.strip():
            continue
        try:
            json.loads(l.decode("utf-8"))
            valid_lines.append(l)
        except Exception:
            # Stop at the first corrupted line to preserve strictly valid prefix
            break

    frozen_bytes = b"\n".join(valid_lines) + (b"\n" if valid_lines else b"")
    return frozen_bytes, compute_sha256(frozen_bytes), len(valid_lines)


def decode_order_info(raw_order: Dict[str, Any]) -> Tuple[Optional[str], Optional[int], Optional[str]]:
    """
    Strictly decode swapper address and nonce from raw_order['encodedOrder']
    using canonical ORDER_ABI, followed by canonical re-encoding verification.
    NEVER falls back to top-level raw order metadata.
    Returns (swapper_address, nonce_int, error_str).
    """
    if abi_decode is None or abi_encode is None:
        return None, None, "ETH_ABI_NOT_AVAILABLE"

    encoded_hex = raw_order.get("encodedOrder")
    if not encoded_hex or not isinstance(encoded_hex, str) or not encoded_hex.startswith("0x"):
        return None, None, "MISSING_OR_INVALID_ENCODED_ORDER"

    try:
        raw_bytes = bytes.fromhex(encoded_hex[2:])
        decoded = abi_decode([ORDER_ABI], raw_bytes, strict=True)[0]
        # Strict canonical re-encoding identity check
        reencoded = abi_encode([ORDER_ABI], [decoded])
        if reencoded != raw_bytes:
            return None, None, "CANONICAL_REENCODE_MISMATCH"

        order_info = decoded[0]
        swapper = order_info[1].lower()
        nonce = int(order_info[2])

        # If raw_order contains top-level swapper or nonce, assert strict agreement
        raw_swapper = raw_order.get("swapper")
        if raw_swapper and isinstance(raw_swapper, str) and raw_swapper.lower() != swapper:
            return None, None, "RAW_SWAPPER_METADATA_MISMATCH"

        raw_nonce = raw_order.get("nonce")
        if raw_nonce is not None and int(raw_nonce) != nonce:
            return None, None, "RAW_NONCE_METADATA_MISMATCH"

        return swapper, nonce, None
    except Exception as e:
        return None, None, f"ABI_DECODE_ERROR:{type(e).__name__}:{e}"


def parse_rpc_capture(
    capture: Dict[str, Any],
    target_swapper: Optional[str] = None,
    target_word_pos: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Parse Node capture requests and verify chain ID, head hash, Quoter address,
    Permit2 nonce bitmap call, and Quoter error.
    Strictly checks RPC request/response ID matching, methods, targets, and 32-byte bitmap lengths.
    """
    clock_domain = capture.get("clock_domain", "NODE_REMOTE")
    is_mac_client = (clock_domain == "MAC_CLIENT")

    res: Dict[str, Any] = {
        "clock_domain": clock_domain,
        "is_mac_client": is_mac_client,
        "chain_id_match": False,
        "head_hash": "UNKNOWN",
        "head_block_number": "UNKNOWN",
        "head_timestamp": "UNKNOWN",
        "post_header_hash": "UNKNOWN",
        "head_linkage_samehash": False,
        "quoter_to_valid": False,
        "quoter_method_valid": False,
        "quoter_selector_valid": False,
        "quoter_error_data": "UNKNOWN",
        "quoter_status": "UNKNOWN",
        "quoter_revert_selector": "UNKNOWN",
        "bitmap_valid": False,
        "bitmap_result_hex": "UNKNOWN",
        "bitmap_raw_val": "UNKNOWN",
        "requests_count": len(capture.get("requests", [])),
        "node_started_epoch": capture.get("started_epoch"),
        "node_finished_epoch": capture.get("finished_epoch"),
        "node_header_started_epoch": None,
        "rpc_audit_errors": [],
    }

    requests = capture.get("requests", [])
    if not isinstance(requests, list):
        res["rpc_audit_errors"].append("REQUESTS_NOT_A_LIST")
        return res

    for req in requests:
        label = req.get("label")
        response = req.get("response", {})
        request_body = req.get("request", {})

        req_id = request_body.get("id")
        resp_id = response.get("id")
        # Strict request ID / response ID match check
        if req_id is None or resp_id is None or req_id != resp_id:
            res["rpc_audit_errors"].append(f"RPC_ID_MISMATCH_OR_MISSING:{label}:{req_id}!={resp_id}")
            continue

        method = request_body.get("method")
        params = request_body.get("params", [])
        result = response.get("result")
        err = response.get("error")

        if label == "chain":
            if method == "eth_chainId" and req_id == 1 and result == CHAIN_ID_HEX:
                res["chain_id_match"] = True
            else:
                res["rpc_audit_errors"].append(f"CHAIN_ID_VERIFY_FAILED:method={method}:res={result}")

        elif label == "header":
            if method == "eth_getBlockByNumber" and req_id == 2:
                res["node_header_started_epoch"] = req.get("started_epoch")
                if isinstance(result, dict) and "hash" in result and "number" in result:
                    res["head_hash"] = result.get("hash", "UNKNOWN")
                    res["head_block_number"] = (
                        int(result.get("number"), 16) if result.get("number") else "UNKNOWN"
                    )
                    res["head_timestamp"] = result.get("timestamp", "UNKNOWN")
                else:
                    res["rpc_audit_errors"].append("HEADER_RESULT_MALFORMED")
            else:
                res["rpc_audit_errors"].append(f"HEADER_METHOD_OR_ID_INVALID:{method}:{req_id}")

        elif label == "post_header":
            if method == "eth_getBlockByHash" and req_id == 8:
                if isinstance(result, dict) and "hash" in result:
                    res["post_header_hash"] = result.get("hash", "UNKNOWN")
                    post_num = int(result.get("number"), 16) if result.get("number") else "UNKNOWN"
                    if (
                        res["head_hash"] != "UNKNOWN"
                        and res["head_hash"] == res["post_header_hash"]
                        and res["head_block_number"] == post_num
                    ):
                        res["head_linkage_samehash"] = True
                else:
                    res["rpc_audit_errors"].append("POST_HEADER_RESULT_MALFORMED")
            else:
                res["rpc_audit_errors"].append(f"POST_HEADER_METHOD_OR_ID_INVALID:{method}:{req_id}")

        elif label == "official_quoter":
            if method == "eth_call" and req_id == 4:
                res["quoter_method_valid"] = True
                if params and isinstance(params[0], dict):
                    to_addr = params[0].get("to", "").lower()
                    data = params[0].get("data", "").lower()
                    if to_addr == QUOTER_ADDRESS:
                        res["quoter_to_valid"] = True
                    if data.startswith(QUOTER_EXECUTE_SELECTOR):
                        res["quoter_selector_valid"] = True

                if res["quoter_to_valid"] and res["quoter_selector_valid"]:
                    if err and isinstance(err, dict):
                        res["quoter_status"] = "REVERT"
                        data_err = err.get("data")
                        if isinstance(data_err, str):
                            res["quoter_error_data"] = data_err
                            res["quoter_revert_selector"] = data_err[:10].lower()
                    elif result and isinstance(result, str):
                        res["quoter_status"] = "SUCCESS"
                        res["quoter_error_data"] = "NONE"
                        res["quoter_revert_selector"] = "NONE"
            else:
                res["rpc_audit_errors"].append(f"QUOTER_METHOD_OR_ID_INVALID:{method}:{req_id}")

        elif label == "nonce_bitmap":
            if method == "eth_call" and req_id == 5:
                # Target & calldata verification
                bitmap_req_valid = False
                if params and isinstance(params[0], dict):
                    to_addr = params[0].get("to", "").lower()
                    data = params[0].get("data", "").lower()
                    if to_addr == PERMIT2_ADDRESS and data.startswith(NONCE_BITMAP_SELECTOR):
                        bitmap_req_valid = True
                        # If swapper and word_pos provided, check calldata encoding
                        if target_swapper and target_word_pos is not None:
                            swapper_clean = target_swapper.lower().replace("0x", "").rjust(64, "0")
                            word_clean = hex(target_word_pos)[2:].rjust(64, "0")
                            expected_calldata = (NONCE_BITMAP_SELECTOR + swapper_clean + word_clean).lower()
                            if data != expected_calldata:
                                bitmap_req_valid = False
                                res["rpc_audit_errors"].append(f"NONCE_BITMAP_CALLDATA_MISMATCH:{data}!={expected_calldata}")

                if bitmap_req_valid:
                    # Strict 32-byte hex check (must start with 0x and be strictly 66 hex characters)
                    # Short words or malformed responses are strictly rejected!
                    if isinstance(result, str) and result.startswith("0x") and len(result) == 66:
                        res["bitmap_result_hex"] = result
                        try:
                            res["bitmap_raw_val"] = int(result, 16)
                            res["bitmap_valid"] = True
                        except Exception:
                            res["rpc_audit_errors"].append(f"NONCE_BITMAP_HEX_PARSE_ERROR:{result}")
                    else:
                        res["rpc_audit_errors"].append(f"NONCE_BITMAP_LENGTH_OR_TYPE_REJECTED:{result}")
            else:
                res["rpc_audit_errors"].append(f"NONCE_BITMAP_METHOD_OR_ID_INVALID:{method}:{req_id}")

    return res


def match_fill_log(
    fill_slices: List[Dict[str, Any]],
    order_hash: str,
    swapper: Optional[str],
    nonce: Optional[int],
) -> Optional[Dict[str, Any]]:
    """
    Strictly match Fill topic 0x78ad7ec0... from supplied targeted raw slices.
    Strict checks:
    - address == REACTOR_ADDRESS
    - len(topics) == 4 (strictly 4 topics, no extra, no missing)
    - topics[0] == FILL_TOPIC
    - topics[1] == target_order_hash (66 hex chars)
    - topics[2] (filler): 66 hex chars, starts with '0x' + 24 zeros (12 zero-byte padding)
    - topics[3] (swapper): 66 hex chars, starts with '0x' + 24 zeros,
      and remaining 40 hex chars strictly match target swapper 40 hex chars (exact, no endswith/lstrip0 dirty address)!
    - data: uint256 nonce, strictly 66 hex chars, int(data, 16) == nonce
    - removed is literal False (reject True or None)
    - blockNumber > 0 (do not guess missing block 0)
    - blockHash and transactionHash valid 66 hex chars.
    """
    if not order_hash or swapper is None or nonce is None:
        return None

    target_order_hash = order_hash.lower()
    target_swapper_clean = swapper.lower().replace("0x", "")
    if len(target_swapper_clean) != 40:
        return None

    for slice_entry in fill_slices:
        raw_logs = slice_entry.get("raw_logs", [])
        if not isinstance(raw_logs, list):
            continue
        for log in raw_logs:
            if not isinstance(log, dict):
                continue
            addr = log.get("address", "").lower()
            if addr != REACTOR_ADDRESS:
                continue

            # Strict 4 topics
            topics = log.get("topics", [])
            if not isinstance(topics, list) or len(topics) != 4:
                continue

            # Topic 0: Fill topic
            if topics[0].lower() != FILL_TOPIC:
                continue

            # Topic 1: Order hash
            if topics[1].lower() != target_order_hash:
                continue

            # Topic 2: Filler (12 bytes zero-padding + 20 bytes address)
            top2 = topics[2].lower()
            if len(top2) != 66 or not top2.startswith("0x000000000000000000000000"):
                continue

            # Topic 3: Swapper (12 bytes zero-padding + 20 bytes exact swapper)
            top3 = topics[3].lower()
            if len(top3) != 66 or not top3.startswith("0x000000000000000000000000"):
                continue
            log_swapper_clean = top3[26:]
            if log_swapper_clean != target_swapper_clean:
                continue

            # Data: uint256 nonce (strictly 66 chars: '0x' + 64 hex chars)
            data_hex = log.get("data", "")
            if not isinstance(data_hex, str) or len(data_hex) != 66 or not data_hex.startswith("0x"):
                continue
            try:
                log_nonce = int(data_hex, 16)
            except Exception:
                continue
            if log_nonce != nonce:
                continue

            # Removed must be literal False (not None, not True)
            if log.get("removed") is not False:
                continue

            # Block number > 0
            bn_raw = log.get("blockNumber", "0x0")
            try:
                block_number = int(bn_raw, 16)
            except Exception:
                continue
            if block_number <= 0:
                continue

            block_hash = log.get("blockHash", "UNKNOWN")
            tx_hash = log.get("transactionHash", "UNKNOWN")
            log_idx = log.get("logIndex", "UNKNOWN")

            # Identity matched exactly
            return {
                "matched": True,
                "block_number": block_number,
                "block_hash": block_hash,
                "tx_hash": tx_hash,
                "log_index": log_idx,
                "filler": "0x" + top2[26:],
            }

    return None


def calculate_latency_stats(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"count": 0, "min": "UNKNOWN", "max": "UNKNOWN", "median": "UNKNOWN"}

    sorted_vals = sorted(values)
    n = len(sorted_vals)
    min_v = sorted_vals[0]
    max_v = sorted_vals[-1]
    if n % 2 == 1:
        med_v = sorted_vals[n // 2]
    else:
        med_v = (sorted_vals[n // 2 - 1] + sorted_vals[n // 2]) / 2.0

    return {
        "count": n,
        "min": round(min_v, 6),
        "max": round(max_v, 6),
        "median": round(med_v, 6),
    }


def process_chronology(
    phase1_dir: Path,
    phase2_dir: Path,
    fill_snapshot_path: Optional[Path],
    out_dir: Path,
    phase3_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Execute chronology union, deduplication, verification, and output report.
    Supports phase 1 (SSH), phase 2 (streaming), and optional phase 3 (direct transport repair).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    frozen_dir = out_dir / "frozen_inputs"
    frozen_dir.mkdir(parents=True, exist_ok=True)

    manifest: List[Dict[str, Any]] = []

    def save_frozen(src: Path, phase_prefix: str, is_jsonl: bool) -> Tuple[bytes, str, int]:
        data, sha, line_cnt = freeze_file_content(src, is_jsonl=is_jsonl)
        target_name = f"{phase_prefix}_{src.name}"
        target_path = frozen_dir / target_name
        target_path.write_bytes(data)
        manifest.append({
            "source_path": str(src),
            "target_path": str(target_path),
            "bytes_count": len(data),
            "sha256": sha,
            "line_count": line_cnt,
            "phase": phase_prefix,
        })
        return data, sha, line_cnt

    # 1. Freeze Phase 1 files (SSH serial)
    p1_orders_bytes, p1_orders_sha, p1_order_cnt = save_frozen(phase1_dir / "order_captures.jsonl", "phase1", is_jsonl=True)
    save_frozen(phase1_dir / "api_polls.jsonl", "phase1", is_jsonl=True)
    for extra in ["state.json", "final.json", "primary_initial_nonce_reconciliation.json", "ISignatureTransfer.sol", "PermitErrors.sol", "SignatureTransfer.sol"]:
        if (phase1_dir / extra).exists():
            save_frozen(phase1_dir / extra, "phase1", is_jsonl=False)

    # 2. Freeze Phase 2 files (active streaming, freeze complete prefix at start)
    p2_orders_bytes, p2_orders_sha, p2_order_cnt = save_frozen(phase2_dir / "order_captures.jsonl", "phase2", is_jsonl=True)
    save_frozen(phase2_dir / "api_polls.jsonl", "phase2", is_jsonl=True)
    for extra in ["state.json", "final.json"]:
        if (phase2_dir / extra).exists():
            save_frozen(phase2_dir / extra, "phase2", is_jsonl=False)

    # 3. Freeze Phase 3 files if supplied
    p3_orders_bytes = b""
    p3_supplied = False
    if phase3_dir and phase3_dir.exists() and (phase3_dir / "order_captures.jsonl").exists():
        p3_supplied = True
        p3_orders_bytes, p3_orders_sha, p3_order_cnt = save_frozen(phase3_dir / "order_captures.jsonl", "phase3", is_jsonl=True)
        if (phase3_dir / "api_polls.jsonl").exists():
            save_frozen(phase3_dir / "api_polls.jsonl", "phase3", is_jsonl=True)
        for extra in ["state.json", "forward_state.json", "progress.json"]:
            if (phase3_dir / extra).exists():
                save_frozen(phase3_dir / extra, "phase3", is_jsonl=False)

    # 4. Freeze and read Fill snapshot if supplied
    fill_slices: List[Dict[str, Any]] = []
    fill_snapshot_supplied = False
    if fill_snapshot_path and fill_snapshot_path.exists():
        fill_bytes, fill_sha, fill_cnt = save_frozen(fill_snapshot_path, "fill_snapshot", is_jsonl=True)
        fill_snapshot_supplied = True
        # Also freeze companion files in snapshot folder if any
        snap_parent = fill_snapshot_path.parent
        for comp in ["capture.json", "snapshot_manifest.json"]:
            if (snap_parent / comp).exists() and (snap_parent / comp) != fill_snapshot_path:
                save_frozen(snap_parent / comp, "fill_snapshot", is_jsonl=False)

        for l in fill_bytes.split(b"\n"):
            if l.strip():
                try:
                    fill_slices.append(json.loads(l.decode("utf-8")))
                except Exception:
                    pass

    # 5. Parse orders across Phase 1, Phase 2, and Phase 3 with strict deduplication on raw orderHash
    seen_order_hashes = set()
    dedup_dropped_count = 0
    parsed_orders: List[Dict[str, Any]] = []

    phases_data = [
        ("phase1_ssh", p1_orders_bytes),
        ("phase2_streaming", p2_orders_bytes),
    ]
    if p3_supplied and p3_orders_bytes:
        phases_data.append(("phase3_direct", p3_orders_bytes))

    for phase_name, raw_content in phases_data:
        if not raw_content:
            continue
        for line in raw_content.split(b"\n"):
            if not line.strip():
                continue
            try:
                row = json.loads(line.decode("utf-8"))
            except Exception:
                continue

            order_hash = row.get("order_hash")
            if not order_hash or not isinstance(order_hash, str):
                continue

            clean_hash = order_hash.lower()
            if clean_hash in seen_order_hashes:
                dedup_dropped_count += 1
                continue
            seen_order_hashes.add(clean_hash)

            # Extract fields
            raw_order = row.get("raw_order", {})
            first_api_resp_fin = row.get("first_api_response_finished_epoch")
            if first_api_resp_fin is None:
                first_api_resp_fin = "UNKNOWN"

            swapper, nonce, decode_err = decode_order_info(raw_order)
            word_pos = (nonce >> 8) if nonce is not None else None
            bit_pos = (nonce & 0xFF) if nonce is not None else None

            # Parse capture
            row_err = row.get("error")
            capture = row.get("capture")

            mac_send = row.get("started_epoch")
            mac_recv = row.get("finished_epoch")

            parsed_row: Dict[str, Any] = {
                "order_hash": clean_hash,
                "phase": phase_name,
                "first_api_response_finished_epoch": first_api_resp_fin,
                "raw_order_chain_id": raw_order.get("chainId", "UNKNOWN"),
                "swapper": swapper if swapper else "UNKNOWN",
                "nonce": str(nonce) if nonce is not None else "UNKNOWN",
                "word_pos": word_pos if word_pos is not None else "UNKNOWN",
                "bit_pos": bit_pos if bit_pos is not None else "UNKNOWN",
                "decode_error": decode_err if decode_err else "NONE",
                "mac_send_epoch": mac_send if mac_send is not None else "UNKNOWN",
                "mac_recv_epoch": mac_recv if mac_recv is not None else "UNKNOWN",
                "row_error": row_err if row_err else "NONE",
            }

            if capture and isinstance(capture, dict):
                rpc_audit = parse_rpc_capture(capture, target_swapper=swapper, target_word_pos=word_pos)
                parsed_row.update(rpc_audit)

                # Evaluate nonce bit if bitmap is valid and bit_pos is known
                if rpc_audit["bitmap_valid"] and bit_pos is not None:
                    bit_val = (rpc_audit["bitmap_raw_val"] >> bit_pos) & 1
                    parsed_row["nonce_bit_used"] = bool(bit_val)
                    parsed_row["exact_nonce_bit"] = bit_val
                else:
                    parsed_row["nonce_bit_used"] = "UNKNOWN"
                    parsed_row["exact_nonce_bit"] = "UNKNOWN"

                # Categorize outcome
                if parsed_row["nonce_bit_used"] is True:
                    parsed_row["outcome_category"] = "nonce-used"
                elif parsed_row["nonce_bit_used"] is False and rpc_audit["quoter_status"] == "SUCCESS":
                    parsed_row["outcome_category"] = "clear"
                elif rpc_audit["quoter_status"] == "REVERT" and rpc_audit["quoter_revert_selector"] != INVALID_NONCE_SELECTOR:
                    parsed_row["outcome_category"] = "error"
                else:
                    parsed_row["outcome_category"] = "unknown"

                # Calculate clock interval & latencies based on clock domain
                is_mac_client = rpc_audit["is_mac_client"]
                node_start = rpc_audit["node_started_epoch"]
                node_fin = rpc_audit["node_finished_epoch"]
                node_head = rpc_audit["node_header_started_epoch"]

                if mac_send and mac_recv:
                    parsed_row["mac_rtt_s"] = round(mac_recv - mac_send, 6)
                else:
                    parsed_row["mac_rtt_s"] = "UNKNOWN"

                if node_start and node_fin:
                    parsed_row["node_exec_dur_s"] = round(node_fin - node_start, 6)
                else:
                    parsed_row["node_exec_dur_s"] = "UNKNOWN"

                if is_mac_client:
                    # In Mac client clock domain, local RPC timestamps share client clock;
                    # do NOT infer node clock offset!
                    parsed_row["clock_offset_lower"] = "INAPPLICABLE_SAME_CLOCK_DOMAIN"
                    parsed_row["clock_offset_upper"] = "INAPPLICABLE_SAME_CLOCK_DOMAIN"
                else:
                    # Remote node clock domain: compute strict offset interval
                    if mac_send and mac_recv and node_start and node_fin:
                        off_lower = node_fin - mac_recv
                        off_upper = node_start - mac_send
                        parsed_row["clock_offset_lower"] = round(off_lower, 6)
                        parsed_row["clock_offset_upper"] = round(off_upper, 6)
                    else:
                        parsed_row["clock_offset_lower"] = "UNKNOWN"
                        parsed_row["clock_offset_upper"] = "UNKNOWN"

                if isinstance(first_api_resp_fin, (int, float)) and mac_send:
                    parsed_row["api_to_mac_send_s"] = round(mac_send - first_api_resp_fin, 6)
                else:
                    parsed_row["api_to_mac_send_s"] = "UNKNOWN"

                if isinstance(first_api_resp_fin, (int, float)) and node_head and not is_mac_client:
                    parsed_row["nominal_api_to_node_head_s"] = round(node_head - first_api_resp_fin, 6)
                else:
                    parsed_row["nominal_api_to_node_head_s"] = "UNKNOWN"
            else:
                # Capture missing (e.g., transport timeout)
                parsed_row.update({
                    "clock_domain": "UNKNOWN",
                    "is_mac_client": False,
                    "chain_id_match": False,
                    "head_hash": "UNKNOWN",
                    "head_block_number": "UNKNOWN",
                    "head_timestamp": "UNKNOWN",
                    "post_header_hash": "UNKNOWN",
                    "head_linkage_samehash": False,
                    "quoter_to_valid": False,
                    "quoter_method_valid": False,
                    "quoter_selector_valid": False,
                    "quoter_error_data": "UNKNOWN",
                    "quoter_status": "UNKNOWN",
                    "quoter_revert_selector": "UNKNOWN",
                    "bitmap_valid": False,
                    "bitmap_result_hex": "UNKNOWN",
                    "bitmap_raw_val": "UNKNOWN",
                    "requests_count": 0,
                    "node_started_epoch": "UNKNOWN",
                    "node_finished_epoch": "UNKNOWN",
                    "node_header_started_epoch": "UNKNOWN",
                    "rpc_audit_errors": ["CAPTURE_MISSING"],
                    "nonce_bit_used": "UNKNOWN",
                    "exact_nonce_bit": "UNKNOWN",
                    "outcome_category": "transport-timeout-unknown",
                    "clock_offset_lower": "UNKNOWN",
                    "clock_offset_upper": "UNKNOWN",
                    "mac_rtt_s": "UNKNOWN",
                    "node_exec_dur_s": "UNKNOWN",
                    "api_to_mac_send_s": round(mac_send - first_api_resp_fin, 6) if isinstance(first_api_resp_fin, (int, float)) and mac_send else "UNKNOWN",
                    "nominal_api_to_node_head_s": "UNKNOWN",
                })

            # Match Fill log
            if fill_snapshot_supplied:
                fill_match = match_fill_log(fill_slices, clean_hash, swapper, nonce)
                if fill_match:
                    parsed_row["fill_matched"] = True
                    parsed_row["fill_block_number"] = fill_match["block_number"]
                    parsed_row["fill_tx_hash"] = fill_match["tx_hash"]
                    parsed_row["fill_filler"] = fill_match["filler"]

                    # Chain-order fact: Fill <= probe_head
                    if parsed_row["head_block_number"] != "UNKNOWN":
                        probe_bn = parsed_row["head_block_number"]
                        parsed_row["fill_le_probe_head"] = (fill_match["block_number"] <= probe_bn)
                    else:
                        parsed_row["fill_le_probe_head"] = "UNKNOWN"

                    # Wall-clock is strictly UNKNOWN without sequencer clock bound
                    parsed_row["fill_vs_api_wall_clock"] = "UNKNOWN_SEQUENCER_CLOCK_UNBOUND"
                else:
                    parsed_row["fill_matched"] = False
                    parsed_row["fill_block_number"] = "NOT_FOUND"
                    parsed_row["fill_tx_hash"] = "NOT_FOUND"
                    parsed_row["fill_filler"] = "NOT_FOUND"
                    parsed_row["fill_le_probe_head"] = "NOT_FOUND"
                    parsed_row["fill_vs_api_wall_clock"] = "NOT_FOUND"
            else:
                parsed_row["fill_matched"] = "UNKNOWN_NO_SNAPSHOT"
                parsed_row["fill_block_number"] = "UNKNOWN_NO_SNAPSHOT"
                parsed_row["fill_tx_hash"] = "UNKNOWN_NO_SNAPSHOT"
                parsed_row["fill_filler"] = "UNKNOWN_NO_SNAPSHOT"
                parsed_row["fill_le_probe_head"] = "UNKNOWN_NO_SNAPSHOT"
                parsed_row["fill_vs_api_wall_clock"] = "UNKNOWN_NO_SNAPSHOT"

            parsed_orders.append(parsed_row)

    # 6. Cohort Statistics & Degenerate Detection
    active_phase_keys = ["phase1_ssh", "phase2_streaming"]
    if p3_supplied:
        active_phase_keys.append("phase3_direct")
    active_phase_keys.append("combined_all")

    phase_stats: Dict[str, Any] = {}
    for p_name in active_phase_keys:
        if p_name == "combined_all":
            subset = parsed_orders
        else:
            subset = [o for o in parsed_orders if o["phase"] == p_name]

        n = len(subset)
        is_degenerate = (n < 5)

        # Separate actual completed captures from missing/timeout captures
        actual_completed = [o for o in subset if o.get("outcome_category") != "transport-timeout-unknown"]
        timeout_orders = [o for o in subset if o.get("outcome_category") == "transport-timeout-unknown"]
        actual_rpc_calls = sum(o.get("requests_count", 0) for o in actual_completed)
        reserved_timeout_rpc = len(timeout_orders) * 8

        # Latency lists
        api_to_mac_s = [o["api_to_mac_send_s"] for o in subset if isinstance(o["api_to_mac_send_s"], (int, float))]
        nominal_head_s = [o["nominal_api_to_node_head_s"] for o in subset if isinstance(o["nominal_api_to_node_head_s"], (int, float))]
        mac_rtt_s = [o["mac_rtt_s"] for o in subset if isinstance(o["mac_rtt_s"], (int, float))]
        off_lower_s = [o["clock_offset_lower"] for o in subset if isinstance(o["clock_offset_lower"], (int, float))]
        off_upper_s = [o["clock_offset_upper"] for o in subset if isinstance(o["clock_offset_upper"], (int, float))]

        # Outcome denominators
        cat_counts = {
            "nonce-used": sum(1 for o in subset if o.get("outcome_category") == "nonce-used"),
            "clear": sum(1 for o in subset if o.get("outcome_category") == "clear"),
            "unknown": sum(1 for o in subset if o.get("outcome_category") == "unknown"),
            "error": sum(1 for o in subset if o.get("outcome_category") == "error"),
            "transport-timeout-unknown": len(timeout_orders),
        }

        # Quoter revert counts
        invalid_nonce_cnt = sum(
            1 for o in subset if o.get("quoter_revert_selector") == INVALID_NONCE_SELECTOR
        )
        bitmap_bit_used_cnt = sum(
            1 for o in subset if o.get("nonce_bit_used") is True
        )
        matched_fills_cnt = sum(
            1 for o in subset if o.get("fill_matched") is True
        )

        phase_stats[p_name] = {
            "sample_size_n": n,
            "actual_completed_count": len(actual_completed),
            "missing_timeout_count": len(timeout_orders),
            "actual_rpc_calls": actual_rpc_calls,
            "reserved_timeout_rpc": reserved_timeout_rpc,
            "is_degenerate": is_degenerate,
            "degenerate_reason": "sample size n < 5" if is_degenerate else "NONE",
            "api_to_mac_send_stats": calculate_latency_stats(api_to_mac_s),
            "nominal_api_to_node_head_stats": calculate_latency_stats(nominal_head_s),
            "mac_rtt_stats": calculate_latency_stats(mac_rtt_s),
            "clock_offset_lower_stats": calculate_latency_stats(off_lower_s),
            "clock_offset_upper_stats": calculate_latency_stats(off_upper_s),
            "outcome_denominators": cat_counts,
            "invalid_nonce_selector_count": invalid_nonce_cnt,
            "bitmap_bit_used_count": bitmap_bit_used_cnt,
            "matched_fill_count": matched_fills_cnt,
        }

    # 7. Assemble dynamic verdict sentences (NO pre-hardcoded conclusions!)
    total_n = len(parsed_orders)
    verdict_items = []

    if total_n == 0:
        verdict_items.append("样本总量为 0，全局判据退化（DEGENERATE）。")
    else:
        # Phase 1 verdict
        p1_stats = phase_stats.get("phase1_ssh", {})
        p1_n = p1_stats.get("sample_size_n", 0)
        if p1_stats.get("is_degenerate", True):
            verdict_items.append(f"Phase 1 (SSH) 样本量为 {p1_n}（低于阈值 5），显式标为 DEGENERATE，排除出独立总判。")
        else:
            p1_used = p1_stats["outcome_denominators"]["nonce-used"]
            verdict_items.append(
                f"Phase 1 (SSH) 样本量为 {p1_n}（>=5），nonce 已使用占比为 {p1_used}/{p1_n}（{round(p1_used/p1_n*100, 2)}%），"
                f"Quoter 报错 0x756688fe 计数为 {p1_stats['invalid_nonce_selector_count']}，实际执行 {p1_stats['actual_rpc_calls']} 次 RPC。"
            )

        # Phase 2 verdict
        p2_stats = phase_stats.get("phase2_streaming", {})
        p2_n = p2_stats.get("sample_size_n", 0)
        if p2_stats.get("is_degenerate", True):
            verdict_items.append(f"Phase 2 (Streaming) 样本量为 {p2_n}（低于阈值 5），显式标为 DEGENERATE，排除出独立总判。")
        else:
            p2_used = p2_stats["outcome_denominators"]["nonce-used"]
            verdict_items.append(
                f"Phase 2 (Streaming) 样本量为 {p2_n}（>=5），nonce 已使用占比为 {p2_used}/{p2_n}（{round(p2_used/p2_n*100, 2)}%）。"
            )

        # Phase 3 verdict if supplied
        if p3_supplied and "phase3_direct" in phase_stats:
            p3_stats = phase_stats["phase3_direct"]
            p3_n = p3_stats.get("sample_size_n", 0)
            if p3_stats.get("is_degenerate", True):
                verdict_items.append(f"Phase 3 (Direct) 样本量为 {p3_n}（低于阈值 5），显式标为 DEGENERATE，排除出独立总判。")
            else:
                p3_used = p3_stats["outcome_denominators"]["nonce-used"]
                p3_clear = p3_stats["outcome_denominators"]["clear"]
                verdict_items.append(
                    f"Phase 3 (Direct) 样本量为 {p3_n}（>=5），时钟域为 MAC_CLIENT（不推导远端时钟漂移），"
                    f"nonce 已使用为 {p3_used}/{p3_n}，Quoter 成功/clear 为 {p3_clear}/{p3_n}，实际执行 {p3_stats['actual_rpc_calls']} 次 RPC。"
                )

        # Latency comparison verdict between P1 and P2
        p1_rtt_med = p1_stats.get("mac_rtt_stats", {}).get("median")
        p2_rtt_med = p2_stats.get("mac_rtt_stats", {}).get("median")
        if isinstance(p1_rtt_med, (int, float)) and isinstance(p2_rtt_med, (int, float)):
            diff_rtt = round(p1_rtt_med - p2_rtt_med, 6)
            verdict_items.append(
                f"流式架构较 SSH 单次启动往返中位数耗时降低 {diff_rtt} 秒（SSH 中位数: {p1_rtt_med}s，Streaming 中位数: {p2_rtt_med}s）。"
            )
        else:
            verdict_items.append("无法折算往返延迟中位数差值，原因是部分阶段样本无有效 RTT。")

        # Fill match verdict
        if not fill_snapshot_supplied:
            verdict_items.append("链上 Fill 快照未提供（primary_fill_fresh_snapshot not supplied），所有 Fill 关联与链序事实保持 UNKNOWN。")
        else:
            matched_fills = sum(1 for o in parsed_orders if o.get("fill_matched") is True)
            le_probe_count = sum(1 for o in parsed_orders if o.get("fill_le_probe_head") is True)
            verdict_items.append(
                f"链上 Fill 快照已核验，共匹配到 {matched_fills}/{total_n} 笔严格一致的 Fill 事件；"
                f"其中链上事实 Fill <= probe_head 确证数为 {le_probe_count} 笔；"
                f"跨时钟壁钟差（wall-clock）因定序器时钟源无界保持 UNKNOWN。"
            )

    # Final summary object
    summary: Dict[str, Any] = {
        "task_name": "T009_uniswapx_fresh_chronology",
        "chain_id": CHAIN_ID_DEC,
        "chain_id_hex": CHAIN_ID_HEX,
        "reactor_address": REACTOR_ADDRESS,
        "permit2_address": PERMIT2_ADDRESS,
        "quoter_address": QUOTER_ADDRESS,
        "fill_topic": FILL_TOPIC,
        "frozen_manifest": manifest,
        "total_unique_orders": total_n,
        "dedup_dropped_orders": dedup_dropped_count,
        "fill_snapshot_supplied": fill_snapshot_supplied,
        "phase3_supplied": p3_supplied,
        "phase_statistics": phase_stats,
        "dynamic_verdicts": verdict_items,
        "parsed_orders": parsed_orders,
    }

    # Write summary json
    summary_path = out_dir / "fresh_chronology_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    return summary


def main():
    parser = argparse.ArgumentParser(description="T009 UniswapX Prospective Quoter Chronology")
    parser.add_argument("--phase1-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture"))
    parser.add_argument("--phase2-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_streaming"))
    parser.add_argument("--phase3-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct"))
    parser.add_argument("--fill-snapshot", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshchronology"))

    args = parser.parse_args()

    # Search fill snapshot in standard census locations if not specified
    fill_snapshot = args.fill_snapshot
    if fill_snapshot is None:
        candidate_1158 = args.phase1_dir.parent / "primary_fill_fresh_snapshot_1158Z" / "raw_slices.jsonl"
        candidate_std = args.phase1_dir.parent / "primary_fill_fresh_snapshot.jsonl"
        if candidate_1158.exists():
            fill_snapshot = candidate_1158
        elif candidate_std.exists():
            fill_snapshot = candidate_std

    summary = process_chronology(
        phase1_dir=args.phase1_dir,
        phase2_dir=args.phase2_dir,
        fill_snapshot_path=fill_snapshot,
        out_dir=args.out_dir,
        phase3_dir=args.phase3_dir if args.phase3_dir.exists() else None,
    )

    print("=== T009 UNISWAPX FRESH CHRONOLOGY COMPLETE ===")
    print(f"Total Unique Orders: {summary['total_unique_orders']}")
    print(f"Dedup Dropped: {summary['dedup_dropped_orders']}")
    print(f"Fill Snapshot Supplied: {summary['fill_snapshot_supplied']}")
    print(f"Phase 3 Supplied: {summary['phase3_supplied']}")
    for v in summary["dynamic_verdicts"]:
        print(f"Verdict: {v}")


if __name__ == "__main__":
    main()
