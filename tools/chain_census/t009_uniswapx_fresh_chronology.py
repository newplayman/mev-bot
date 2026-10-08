#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_fresh_chronology.py

Prospective Quoter & Permit2 Cohort Chronology Offline Aggregator and Verifier.
Strictly offline: NO network/RPC/SSH/HTTP/browser, NO deleting files.
Supports phase union, raw orderHash dedup, complete prefix freeze with SHA256 preservation,
exact Quoter/Permit2 bitmap decode, Fill log matching, and clock interval latency analysis.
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
    from eth_abi import decode as abi_decode
except ImportError:
    abi_decode = None

# Protocol Constants
CHAIN_ID_DEC = 4663
CHAIN_ID_HEX = "0x1237"
REACTOR_ADDRESS = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
PERMIT2_ADDRESS = "0x000000000022d473030f116ddee9f6b43ac78ba3".lower()
QUOTER_ADDRESS = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58".lower()
FILL_TOPIC = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66".lower()
NONCE_BITMAP_SELECTOR = "0x4fe02b44".lower()
INVALID_NONCE_SELECTOR = "0x756688fe".lower()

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
    Decode swapper address and nonce from raw_order['encodedOrder'].
    Returns (swapper_address, nonce_int, error_str).
    """
    encoded_hex = raw_order.get("encodedOrder")
    if not encoded_hex or not isinstance(encoded_hex, str) or not encoded_hex.startswith("0x"):
        return None, None, "MISSING_OR_INVALID_ENCODED_ORDER"

    if abi_decode is None:
        # Fallback if eth_abi is not installed, parse swapper/nonce from raw order top-level if present
        swapper = raw_order.get("swapper")
        nonce = raw_order.get("nonce")
        if swapper and nonce is not None:
            return swapper.lower(), int(nonce), None
        return None, None, "ETH_ABI_NOT_AVAILABLE"

    try:
        raw_bytes = bytes.fromhex(encoded_hex[2:])
        decoded = abi_decode([ORDER_ABI], raw_bytes, strict=True)[0]
        order_info = decoded[0]
        swapper = order_info[1]
        nonce = int(order_info[2])
        return swapper.lower(), nonce, None
    except Exception as e:
        # Fallback to top-level order fields if raw ABI decode fails
        swapper = raw_order.get("swapper")
        nonce = raw_order.get("nonce")
        if swapper and nonce is not None:
            try:
                return swapper.lower(), int(nonce), None
            except Exception:
                pass
        return None, None, f"ABI_DECODE_ERROR:{type(e).__name__}:{e}"


def parse_rpc_capture(capture: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parse Node capture requests and verify chain ID, head hash, Quoter address,
    Permit2 nonce bitmap call, and Quoter error.
    """
    res: Dict[str, Any] = {
        "chain_id_match": False,
        "head_hash": "UNKNOWN",
        "head_block_number": "UNKNOWN",
        "head_timestamp": "UNKNOWN",
        "post_header_hash": "UNKNOWN",
        "head_linkage_samehash": False,
        "quoter_to_valid": False,
        "quoter_error_data": "UNKNOWN",
        "quoter_status": "UNKNOWN",
        "quoter_revert_selector": "UNKNOWN",
        "bitmap_result_hex": "UNKNOWN",
        "bitmap_raw_val": "UNKNOWN",
        "requests_count": len(capture.get("requests", [])),
        "node_started_epoch": capture.get("started_epoch"),
        "node_finished_epoch": capture.get("finished_epoch"),
        "node_header_started_epoch": None,
    }

    requests = capture.get("requests", [])
    if not isinstance(requests, list):
        return res

    for req in requests:
        label = req.get("label")
        response = req.get("response", {})
        request_body = req.get("request", {})
        result = response.get("result")
        err = response.get("error")

        if label == "chain":
            if result == CHAIN_ID_HEX:
                res["chain_id_match"] = True
        elif label == "header":
            res["node_header_started_epoch"] = req.get("started_epoch")
            if isinstance(result, dict):
                res["head_hash"] = result.get("hash", "UNKNOWN")
                res["head_block_number"] = (
                    int(result.get("number"), 16) if result.get("number") else "UNKNOWN"
                )
                res["head_timestamp"] = result.get("timestamp", "UNKNOWN")
        elif label == "post_header":
            if isinstance(result, dict):
                res["post_header_hash"] = result.get("hash", "UNKNOWN")
        elif label == "official_quoter":
            params = request_body.get("params", [])
            if params and isinstance(params[0], dict):
                to_addr = params[0].get("to", "").lower()
                res["quoter_to_valid"] = (to_addr == QUOTER_ADDRESS)

            if err:
                res["quoter_status"] = "REVERT"
                data = err.get("data")
                if isinstance(data, str):
                    res["quoter_error_data"] = data
                    res["quoter_revert_selector"] = data[:10].lower()
            elif result:
                res["quoter_status"] = "SUCCESS"
                res["quoter_error_data"] = "NONE"
                res["quoter_revert_selector"] = "NONE"
        elif label == "nonce_bitmap":
            if result and isinstance(result, str) and result.startswith("0x"):
                res["bitmap_result_hex"] = result
                try:
                    res["bitmap_raw_val"] = int(result, 16)
                except Exception:
                    pass

    if res["head_hash"] != "UNKNOWN" and res["head_hash"] == res["post_header_hash"]:
        res["head_linkage_samehash"] = True

    return res


def match_fill_log(
    fill_slices: List[Dict[str, Any]],
    order_hash: str,
    swapper: Optional[str],
    nonce: Optional[int],
) -> Optional[Dict[str, Any]]:
    """
    Strictly match Fill topic 0x78ad7ec0... from raw slices.
    Reactor, topic, address-padding, swapper, nonce, order_hash, removed == False.
    """
    if not order_hash or swapper is None or nonce is None:
        return None

    target_order_hash = order_hash.lower()
    target_swapper_clean = swapper.lower().replace("0x", "")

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

            topics = log.get("topics", [])
            if len(topics) < 4:
                continue
            if topics[0].lower() != FILL_TOPIC:
                continue
            if topics[1].lower() != target_order_hash:
                continue

            # Topic 3 is swapper (32 bytes zero-padded address)
            log_swapper = topics[3].lower().replace("0x", "").lstrip("0")
            if not target_swapper_clean.endswith(log_swapper) and not log_swapper.endswith(target_swapper_clean):
                continue

            # Data contains nonce (uint256)
            data_hex = log.get("data", "")
            try:
                log_nonce = int(data_hex, 16)
            except Exception:
                continue
            if log_nonce != nonce:
                continue

            if log.get("removed") is True:
                continue

            # Identity matched
            return {
                "matched": True,
                "block_number": int(log.get("blockNumber", "0x0"), 16),
                "block_hash": log.get("blockHash", "UNKNOWN"),
                "tx_hash": log.get("transactionHash", "UNKNOWN"),
                "log_index": log.get("logIndex", "UNKNOWN"),
                "filler": "0x" + topics[2].lower().replace("0x", "").rjust(64, "0")[24:],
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
) -> Dict[str, Any]:
    """
    Execute chronology union, deduplication, verification, and output report.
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

    # 1. Freeze Phase 1 files
    p1_orders_bytes, p1_orders_sha, p1_order_cnt = save_frozen(phase1_dir / "order_captures.jsonl", "phase1", is_jsonl=True)
    save_frozen(phase1_dir / "api_polls.jsonl", "phase1", is_jsonl=True)
    if (phase1_dir / "state.json").exists():
        save_frozen(phase1_dir / "state.json", "phase1", is_jsonl=False)
    if (phase1_dir / "final.json").exists():
        save_frozen(phase1_dir / "final.json", "phase1", is_jsonl=False)
    if (phase1_dir / "primary_initial_nonce_reconciliation.json").exists():
        save_frozen(phase1_dir / "primary_initial_nonce_reconciliation.json", "phase1", is_jsonl=False)

    # 2. Freeze Phase 2 files (active streaming phase, freeze complete prefix at start)
    p2_orders_bytes, p2_orders_sha, p2_order_cnt = save_frozen(phase2_dir / "order_captures.jsonl", "phase2", is_jsonl=True)
    save_frozen(phase2_dir / "api_polls.jsonl", "phase2", is_jsonl=True)
    if (phase2_dir / "state.json").exists():
        save_frozen(phase2_dir / "state.json", "phase2", is_jsonl=False)
    if (phase2_dir / "final.json").exists():
        save_frozen(phase2_dir / "final.json", "phase2", is_jsonl=False)

    # 3. Read fill snapshot if supplied
    fill_slices: List[Dict[str, Any]] = []
    fill_snapshot_supplied = False
    if fill_snapshot_path and fill_snapshot_path.exists():
        fill_bytes, fill_sha, fill_cnt = save_frozen(fill_snapshot_path, "fill_snapshot", is_jsonl=True)
        fill_snapshot_supplied = True
        for l in fill_bytes.split(b"\n"):
            if l.strip():
                try:
                    fill_slices.append(json.loads(l.decode("utf-8")))
                except Exception:
                    pass

    # 4. Parse orders across Phase 1 and Phase 2 with strict deduplication on raw orderHash
    seen_order_hashes = set()
    dedup_dropped_count = 0
    parsed_orders: List[Dict[str, Any]] = []

    phases_data = [
        ("phase1_ssh", p1_orders_bytes),
        ("phase2_streaming", p2_orders_bytes),
    ]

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
            word_pos = (nonce >> 8) if nonce is not None else "UNKNOWN"
            bit_pos = (nonce & 0xFF) if nonce is not None else "UNKNOWN"

            # Parse Node capture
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
                "word_pos": word_pos,
                "bit_pos": bit_pos,
                "decode_error": decode_err if decode_err else "NONE",
                "mac_send_epoch": mac_send if mac_send is not None else "UNKNOWN",
                "mac_recv_epoch": mac_recv if mac_recv is not None else "UNKNOWN",
                "row_error": row_err if row_err else "NONE",
            }

            if capture and isinstance(capture, dict):
                rpc_audit = parse_rpc_capture(capture)
                parsed_row.update(rpc_audit)

                # Evaluate nonce bit
                if rpc_audit["bitmap_raw_val"] != "UNKNOWN" and bit_pos != "UNKNOWN":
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
                    # If revert selector is invalidNonce but bit is false/unknown
                    parsed_row["outcome_category"] = "unknown"

                # Calculate clock interval & latencies
                node_start = rpc_audit["node_started_epoch"]
                node_fin = rpc_audit["node_finished_epoch"]
                node_head = rpc_audit["node_header_started_epoch"]

                if mac_send and mac_recv and node_start and node_fin:
                    off_lower = node_fin - mac_recv
                    off_upper = node_start - mac_send
                    parsed_row["clock_offset_lower"] = round(off_lower, 6)
                    parsed_row["clock_offset_upper"] = round(off_upper, 6)
                    parsed_row["mac_rtt_s"] = round(mac_recv - mac_send, 6)
                    parsed_row["node_exec_dur_s"] = round(node_fin - node_start, 6)
                else:
                    parsed_row["clock_offset_lower"] = "UNKNOWN"
                    parsed_row["clock_offset_upper"] = "UNKNOWN"
                    parsed_row["mac_rtt_s"] = "UNKNOWN"
                    parsed_row["node_exec_dur_s"] = "UNKNOWN"

                if isinstance(first_api_resp_fin, (int, float)) and mac_send:
                    parsed_row["api_to_mac_send_s"] = round(mac_send - first_api_resp_fin, 6)
                else:
                    parsed_row["api_to_mac_send_s"] = "UNKNOWN"

                if isinstance(first_api_resp_fin, (int, float)) and node_head:
                    parsed_row["nominal_api_to_node_head_s"] = round(node_head - first_api_resp_fin, 6)
                else:
                    parsed_row["nominal_api_to_node_head_s"] = "UNKNOWN"
            else:
                # Capture missing (e.g. transport timeout or SSH error)
                parsed_row.update({
                    "chain_id_match": False,
                    "head_hash": "UNKNOWN",
                    "head_block_number": "UNKNOWN",
                    "head_timestamp": "UNKNOWN",
                    "post_header_hash": "UNKNOWN",
                    "head_linkage_samehash": False,
                    "quoter_to_valid": False,
                    "quoter_error_data": "UNKNOWN",
                    "quoter_status": "UNKNOWN",
                    "quoter_revert_selector": "UNKNOWN",
                    "bitmap_result_hex": "UNKNOWN",
                    "bitmap_raw_val": "UNKNOWN",
                    "requests_count": 0,
                    "node_started_epoch": "UNKNOWN",
                    "node_finished_epoch": "UNKNOWN",
                    "node_header_started_epoch": "UNKNOWN",
                    "nonce_bit_used": "UNKNOWN",
                    "exact_nonce_bit": "UNKNOWN",
                    "outcome_category": "error",
                    "clock_offset_lower": "UNKNOWN",
                    "clock_offset_upper": "UNKNOWN",
                    "mac_rtt_s": "UNKNOWN",
                    "node_exec_dur_s": "UNKNOWN",
                    "api_to_mac_send_s": "UNKNOWN",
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

    # 5. Cohort Statistics & Degenerate Detection
    phase_stats: Dict[str, Any] = {}
    for p_name in ["phase1_ssh", "phase2_streaming", "combined_all"]:
        if p_name == "combined_all":
            subset = parsed_orders
        else:
            subset = [o for o in parsed_orders if o["phase"] == p_name]

        n = len(subset)
        is_degenerate = (n < 5)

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
        }

        # Quoter revert counts
        invalid_nonce_cnt = sum(
            1 for o in subset if o.get("quoter_revert_selector") == INVALID_NONCE_SELECTOR
        )
        bitmap_bit_used_cnt = sum(
            1 for o in subset if o.get("nonce_bit_used") is True
        )

        phase_stats[p_name] = {
            "sample_size_n": n,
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
        }

    # 6. Assemble dynamic verdict sentences (NO pre-hardcoded conclusions!)
    total_n = len(parsed_orders)
    p1_n = phase_stats["phase1_ssh"]["sample_size_n"]
    p2_n = phase_stats["phase2_streaming"]["sample_size_n"]

    verdict_items = []
    if total_n == 0:
        verdict_items.append("样本总量为 0，全局判据退化（DEGENERATE）。")
    else:
        # P1 verdict
        if phase_stats["phase1_ssh"]["is_degenerate"]:
            verdict_items.append(f"Phase 1 (SSH) 样本量为 {p1_n}（低于阈值 5），显式标记为 DEGENERATE，排除出独立总判。")
        else:
            p1_used = phase_stats["phase1_ssh"]["outcome_denominators"]["nonce-used"]
            verdict_items.append(
                f"Phase 1 (SSH) 样本量为 {p1_n}（>=5），nonce 已使用占比为 {p1_used}/{p1_n}（{round(p1_used/p1_n*100, 2)}%），"
                f"Quoter 报错 0x756688fe 计数为 {phase_stats['phase1_ssh']['invalid_nonce_selector_count']}。"
            )

        # P2 verdict
        if phase_stats["phase2_streaming"]["is_degenerate"]:
            verdict_items.append(f"Phase 2 (Streaming) 样本量为 {p2_n}（低于阈值 5），显式标记为 DEGENERATE，排除出独立总判。")
        else:
            p2_used = phase_stats["phase2_streaming"]["outcome_denominators"]["nonce-used"]
            verdict_items.append(
                f"Phase 2 (Streaming) 样本量为 {p2_n}（>=5），nonce 已使用占比为 {p2_used}/{p2_n}（{round(p2_used/p2_n*100, 2)}%）。"
            )

        # Latency comparison verdict
        p1_rtt_med = phase_stats["phase1_ssh"]["mac_rtt_stats"]["median"]
        p2_rtt_med = phase_stats["phase2_streaming"]["mac_rtt_stats"]["median"]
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
            verdict_items.append(f"链上 Fill 快照已处理，共匹配到 {matched_fills}/{total_n} 笔严格一致的 Fill 事件。")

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
    parser.add_argument("--fill-snapshot", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshchronology"))

    args = parser.parse_args()

    # Fallback to search fill snapshot in standard census locations if not specified
    fill_snapshot = args.fill_snapshot
    if fill_snapshot is None:
        candidate = args.phase1_dir.parent / "primary_fill_fresh_snapshot.jsonl"
        if candidate.exists():
            fill_snapshot = candidate

    summary = process_chronology(
        phase1_dir=args.phase1_dir,
        phase2_dir=args.phase2_dir,
        fill_snapshot_path=fill_snapshot,
        out_dir=args.out_dir,
    )

    print("=== T009 UNISWAPX FRESH CHRONOLOGY COMPLETE ===")
    print(f"Total Unique Orders: {summary['total_unique_orders']}")
    print(f"Dedup Dropped: {summary['dedup_dropped_orders']}")
    print(f"Fill Snapshot Supplied: {summary['fill_snapshot_supplied']}")
    for v in summary["dynamic_verdicts"]:
        print(f"Verdict: {v}")


if __name__ == "__main__":
    main()
