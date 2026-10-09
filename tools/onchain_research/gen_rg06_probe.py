#!/usr/bin/env python3
"""R-G06 Robinhood Chain read-only RPC probe & capability auditor.

Endpoints tested under R-G06 authorization:
- rh_nodeflare: https://rpc.nodeflare.app/robinhood/public
- rh_routeme:   https://lb.routeme.sh/rpc/evm/4663

Anti-fraud design:
1. Dynamic conclusion generation based on strict metrics (negative conclusions allowed and expected).
2. Calculation-based reporting with numerical diffs, no subjective adjectives.
3. Explicit DEGENERATE detection when sample size or denominator is insufficient.
"""

import argparse
import datetime
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.onchain_research.gen_rh_rpc_pool import EndpointPacer, redact_secret_url

TARGET_CHAIN_ID_HEX = "0x1237"
TARGET_CHAIN_ID_INT = 4663
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
NAME_CALLDATA = "0x06fdde03"  # name() selector
HIST_BLOCK_INT = 83000000
HIST_BLOCK_HEX = hex(HIST_BLOCK_INT)  # "0x4f26ca0"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

LOGS_FROZEN_BASE_BLOCK = 84000000  # within frozen window 78181879..84107863
LOGS_TEST_SPANS = [100, 500, 1000, 5000]

DEFAULT_DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rg06"
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
DEFAULT_POOL_JSON = os.path.join(REPO_ROOT, "tools", "onchain_research", "rh_rpc_pool.json")

TARGET_ENDPOINTS = [
    {
        "alias": "rh_nodeflare",
        "url": "https://rpc.nodeflare.app/robinhood/public",
        "priority": 5,
    },
    {
        "alias": "rh_routeme",
        "url": "https://lb.routeme.sh/rpc/evm/4663",
        "priority": 6,
    },
]

USER_AGENT = "mev-research-rg06/1.0 (read-only; probe)"


def compute_sha256_bytes(data: bytes) -> str:
    """Compute sha256 checksum of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(filepath: str) -> str:
    """Compute sha256 checksum of file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def execute_single_rpc_request(
    url: str,
    method: str,
    params: list,
    alias: str,
    pacer: Optional[EndpointPacer] = None,
    timeout_s: float = 10.0,
    target_rps: float = 2.0,
) -> Dict[str, Any]:
    """Execute single read-only JSON-RPC call bounded by pacer, returning telemetry & raw payload."""
    if pacer:
        pacer.wait_and_mark(alias, target_rps)

    start_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    t0 = time.time()

    req_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }
    encoded = json.dumps(req_body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )

    record: Dict[str, Any] = {
        "alias": alias,
        "method": method,
        "start_utc": start_utc,
        "request": req_body,
        "status_code": 0,
        "latency_ms": 0,
        "response_bytes_len": 0,
        "response_sha256": None,
        "response_json": None,
        "error_class": None,
        "error_message": None,
        "end_utc": None,
        "raw_response_str": None,
    }

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw_bytes = resp.read()
            elapsed_ms = int((time.time() - t0) * 1000)
            raw_str = raw_bytes.decode("utf-8", errors="replace")
            record["status_code"] = resp.status
            record["latency_ms"] = elapsed_ms
            record["response_bytes_len"] = len(raw_bytes)
            record["response_sha256"] = compute_sha256_bytes(raw_bytes)
            record["raw_response_str"] = raw_str

            try:
                record["response_json"] = json.loads(raw_str)
            except json.JSONDecodeError as jde:
                record["error_class"] = "JSONDecodeError"
                record["error_message"] = str(jde)

            if pacer:
                pacer.record_success(alias)

    except urllib.error.HTTPError as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        raw_bytes = e.read()
        raw_str = raw_bytes.decode("utf-8", errors="replace")
        record["status_code"] = e.code
        record["latency_ms"] = elapsed_ms
        record["response_bytes_len"] = len(raw_bytes)
        record["response_sha256"] = compute_sha256_bytes(raw_bytes)
        record["raw_response_str"] = raw_str
        record["error_class"] = f"HTTPError_{e.code}"
        record["error_message"] = str(e.reason)

        try:
            record["response_json"] = json.loads(raw_str)
        except Exception:
            pass

        if pacer:
            pacer.record_cooldown(alias, is_429=(e.code == 429))

    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        record["status_code"] = 0
        record["latency_ms"] = elapsed_ms
        record["error_class"] = type(e).__name__
        record["error_message"] = str(e)

        if pacer:
            pacer.record_cooldown(alias, is_429=False)

    record["end_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return record


def verify_non_empty_hex(val: Any) -> bool:
    """Verify value is non-empty hex string (strictly not '0x' or empty)."""
    if not isinstance(val, str):
        return False
    if not val.startswith("0x"):
        return False
    return len(val) > 2


def decode_abi_string_weth(data_hex: str) -> Tuple[bool, str]:
    """Verify and decode abi string from eth_call return."""
    if not verify_non_empty_hex(data_hex):
        return False, "EMPTY_OR_INVALID_HEX"
    raw_hex = data_hex[2:].lower()
    if len(raw_hex) < 128:
        # Standard ABI string layout: offset (32 bytes), length (32 bytes), data (>=32 bytes)
        return False, f"HEX_LEN_{len(raw_hex)}_LESS_THAN_128"
    try:
        offset_bytes = int(raw_hex[0:64], 16)
        len_start = offset_bytes * 2
        if len_start + 64 > len(raw_hex):
            # Fallback if offset is fixed at 32
            len_start = 64
        length = int(raw_hex[len_start : len_start + 64], 16)
        if length <= 0 or length > 64:
            return False, f"UNEXPECTED_STRING_LEN_{length}"
        str_start = len_start + 64
        str_end = str_start + length * 2
        if str_end > len(raw_hex):
            return False, "TRUNCATED_ABI_STRING"
        string_hex = raw_hex[str_start:str_end]
        decoded = bytes.fromhex(string_hex).decode("utf-8", errors="replace")
        return (decoded == "WETH"), decoded
    except Exception as e:
        return False, f"ABI_DECODE_ERR_{type(e).__name__}"


def extract_rpc_result(record: Dict[str, Any]) -> Any:
    """Safely extract JSON-RPC result field, returning None on missing or error."""
    resp = record.get("response_json")
    if isinstance(resp, dict):
        return resp.get("result")
    return None


def extract_rpc_error(record: Dict[str, Any]) -> Any:
    """Safely extract JSON-RPC error field, returning None if absent."""
    resp = record.get("response_json")
    if isinstance(resp, dict):
        return resp.get("error")
    return None


def evaluate_endpoint_capabilities(
    alias: str,
    url: str,
    pacer: Optional[EndpointPacer] = None,
    output_raw_dir: str = DEFAULT_DATA_DIR,
) -> Dict[str, Any]:
    """Execute complete bounded probe sequence for an endpoint according to R-G06 specification."""
    os.makedirs(output_raw_dir, exist_ok=True)
    summary: Dict[str, Any] = {
        "alias": alias,
        "url": redact_secret_url(url),
        "tested_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total_requests": 0,
        "chain_id_verified": False,
        "chain_id_observed": None,
        "head_block_number": None,
        "capabilities": {
            "head_state": False,
            "archive_state": False,
            "eth_call": False,
            "eth_getLogs": False,
            "max_getlogs_span": 0,
            "addressless_getlogs": False,
        },
        "observed_latency_ms": None,
        "status": "UNPROBED",
        "rejection_reason": None,
        "degenerate_flags": [],
        "telemetry_requests": [],
        "raw_file_path": None,
        "raw_file_sha256": None,
    }

    latencies: List[int] = []

    # 1. Step 1: eth_chainId
    req_chain = execute_single_rpc_request(url, "eth_chainId", [], alias, pacer=pacer)
    summary["telemetry_requests"].append(req_chain)
    summary["total_requests"] += 1
    if req_chain["latency_ms"] is not None:
        latencies.append(req_chain["latency_ms"])

    chain_id_val = extract_rpc_result(req_chain)
    summary["chain_id_observed"] = chain_id_val

    # Strict chainId check: must match 0x1237 or 4663
    is_chain_match = False
    if chain_id_val == TARGET_CHAIN_ID_HEX:
        is_chain_match = True
    elif isinstance(chain_id_val, str) and chain_id_val.startswith("0x"):
        try:
            if int(chain_id_val, 16) == TARGET_CHAIN_ID_INT:
                is_chain_match = True
        except ValueError:
            is_chain_match = False
    elif isinstance(chain_id_val, int) and chain_id_val == TARGET_CHAIN_ID_INT:
        is_chain_match = True

    if not is_chain_match:
        summary["chain_id_verified"] = False
        summary["status"] = "REJECTED"
        if chain_id_val is None:
            err_details = req_chain.get("error_class") or "NO_RESULT"
            if req_chain.get("error_message"):
                err_details += f" ({req_chain.get('error_message')})"
            summary["rejection_reason"] = f"CHAIN_ID_QUERY_FAILED: {err_details}"
        else:
            summary["rejection_reason"] = f"CHAIN_ID_MISMATCH_EXPECTED_{TARGET_CHAIN_ID_HEX}_GOT_{chain_id_val}"
        _save_raw_telemetry(alias, summary, output_raw_dir)
        return summary

    summary["chain_id_verified"] = True

    # 2. Step 2: eth_blockNumber (head)
    req_head = execute_single_rpc_request(url, "eth_blockNumber", [], alias, pacer=pacer)
    summary["telemetry_requests"].append(req_head)
    summary["total_requests"] += 1
    if req_head["latency_ms"] is not None:
        latencies.append(req_head["latency_ms"])

    head_ok = False
    head_hex = extract_rpc_result(req_head)
    if isinstance(head_hex, str) and head_hex.startswith("0x"):
        try:
            bn = int(head_hex, 16)
            if bn > 0:
                summary["head_block_number"] = bn
                head_ok = True
        except ValueError:
            pass

    if not head_ok:
        summary["status"] = "REJECTED"
        summary["rejection_reason"] = f"HEAD_BLOCKNUMBER_FAILED_OR_INVALID"
        _save_raw_telemetry(alias, summary, output_raw_dir)
        return summary

    summary["capabilities"]["head_state"] = True

    # 3. Step 3: eth_getCode & eth_call (latest and historical block 83000000)
    # Latest getCode
    req_code_latest = execute_single_rpc_request(url, "eth_getCode", [WETH_ADDR, "latest"], alias, pacer=pacer)
    summary["telemetry_requests"].append(req_code_latest)
    summary["total_requests"] += 1
    if req_code_latest["latency_ms"] is not None:
        latencies.append(req_code_latest["latency_ms"])
    code_latest_res = extract_rpc_result(req_code_latest)
    code_latest_ok = verify_non_empty_hex(code_latest_res)

    # Latest call name()
    req_call_latest = execute_single_rpc_request(
        url, "eth_call", [{"to": WETH_ADDR, "data": NAME_CALLDATA}, "latest"], alias, pacer=pacer
    )
    summary["telemetry_requests"].append(req_call_latest)
    summary["total_requests"] += 1
    if req_call_latest["latency_ms"] is not None:
        latencies.append(req_call_latest["latency_ms"])
    call_latest_res = extract_rpc_result(req_call_latest)
    call_latest_ok, call_latest_name = decode_abi_string_weth(call_latest_res)
    if call_latest_ok:
        summary["capabilities"]["eth_call"] = True

    # Historical getCode block 83,000,000
    req_code_hist = execute_single_rpc_request(url, "eth_getCode", [WETH_ADDR, HIST_BLOCK_HEX], alias, pacer=pacer)
    summary["telemetry_requests"].append(req_code_hist)
    summary["total_requests"] += 1
    if req_code_hist["latency_ms"] is not None:
        latencies.append(req_code_hist["latency_ms"])
    code_hist_res = extract_rpc_result(req_code_hist)
    code_hist_ok = verify_non_empty_hex(code_hist_res)

    # Historical call name() block 83,000,000
    req_call_hist = execute_single_rpc_request(
        url, "eth_call", [{"to": WETH_ADDR, "data": NAME_CALLDATA}, HIST_BLOCK_HEX], alias, pacer=pacer
    )
    summary["telemetry_requests"].append(req_call_hist)
    summary["total_requests"] += 1
    if req_call_hist["latency_ms"] is not None:
        latencies.append(req_call_hist["latency_ms"])
    call_hist_res = extract_rpc_result(req_call_hist)
    call_hist_ok, call_hist_name = decode_abi_string_weth(call_hist_res)

    # Archive state is true strictly if BOTH historical call and historical code succeeded
    if code_hist_ok and call_hist_ok:
        summary["capabilities"]["archive_state"] = True
    else:
        summary["capabilities"]["archive_state"] = False

    # 4. Step 4: eth_getLogs (addressless, transfer topic, inside frozen window)
    # Test spans sequentially: 100, 500, 1000, 5000. Stop on first range failure.
    max_verified_span = 0
    addressless_verified = False

    for span in LOGS_TEST_SPANS:
        from_block_int = LOGS_FROZEN_BASE_BLOCK
        to_block_int = LOGS_FROZEN_BASE_BLOCK + span - 1
        req_logs = execute_single_rpc_request(
            url,
            "eth_getLogs",
            [{
                "fromBlock": hex(from_block_int),
                "toBlock": hex(to_block_int),
                "topics": [TRANSFER_TOPIC],
            }],
            alias,
            pacer=pacer,
        )
        summary["telemetry_requests"].append(req_logs)
        summary["total_requests"] += 1
        if req_logs["latency_ms"] is not None:
            latencies.append(req_logs["latency_ms"])

        logs_resp = req_logs.get("response_json")
        logs_res = logs_resp.get("result") if logs_resp else None

        # Check success: must be HTTP 200, valid json, result is list, and non-empty for span=100
        is_span_ok = False
        if req_logs["status_code"] == 200 and isinstance(logs_res, list):
            log_count = len(logs_res)
            req_logs["log_count"] = log_count
            # Truncate response in telemetry to avoid storing massive raw logs in summary
            if log_count > 0:
                is_span_ok = True
                addressless_verified = True
                max_verified_span = span
            else:
                # Empty logs: for 84000000+ span 100 Transfer topic, Robinhood mainnet is known non-empty.
                # Per spec: "成功空日志不能证明非空完整性". Mark degenerate.
                summary["degenerate_flags"].append(f"SPAN_{span}_RETURNED_EMPTY_LOGS")
                is_span_ok = False
        else:
            err_msg = ""
            if logs_resp and "error" in logs_resp:
                err_msg = str(logs_resp["error"])
            elif req_logs["error_class"]:
                err_msg = f"{req_logs['error_class']}:{req_logs.get('error_message')}"
            req_logs["range_failure_detail"] = err_msg
            is_span_ok = False

        if not is_span_ok:
            # First range failure stops enlargement immediately
            break

    if addressless_verified and max_verified_span >= 100:
        summary["capabilities"]["eth_getLogs"] = True
        summary["capabilities"]["addressless_getlogs"] = True
        summary["capabilities"]["max_getlogs_span"] = max_verified_span
    else:
        summary["capabilities"]["eth_getLogs"] = False
        summary["capabilities"]["addressless_getlogs"] = False
        summary["capabilities"]["max_getlogs_span"] = 0

    # Calculate median latency
    if latencies:
        sorted_lat = sorted(latencies)
        mid = len(sorted_lat) // 2
        summary["observed_latency_ms"] = sorted_lat[mid]
    else:
        summary["degenerate_flags"].append("NO_LATENCY_RECORDED")

    summary["status"] = "QUALIFIED" if summary["capabilities"]["head_state"] else "REJECTED"
    _save_raw_telemetry(alias, summary, output_raw_dir)
    return summary


def _save_raw_telemetry(alias: str, summary: Dict[str, Any], output_raw_dir: str) -> None:
    """Save raw probe results and hashes to external raw dir."""
    raw_path = os.path.join(output_raw_dir, f"probe_raw_{alias}.json")
    summary["raw_file_path"] = raw_path

    # Dump file without raw_file_sha256 initially
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    file_sha = compute_sha256_file(raw_path)
    summary["raw_file_sha256"] = file_sha

    # Update with file sha
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)


def format_parameterized_conclusion(summary: Dict[str, Any]) -> str:
    """Format conclusion string strictly parameterized by metrics with no pre-baked prose."""
    alias = summary["alias"]
    status = summary["status"]
    chain_ver = summary["chain_id_verified"]
    chain_obs = summary["chain_id_observed"]
    head_bn = summary["head_block_number"]
    caps = summary["capabilities"]
    lat = summary["observed_latency_ms"]
    n_reqs = summary["total_requests"]
    degen = summary["degenerate_flags"]

    lines = []
    lines.append(f"ENDPOINT_PROBE_RESULT: alias={alias} status={status} total_requests={n_reqs}")
    lines.append(f"CHAIN_ID: expected={TARGET_CHAIN_ID_HEX}({TARGET_CHAIN_ID_INT}) observed={chain_obs} verified={chain_ver}")
    lines.append(f"HEAD: block_number={head_bn} capability_head_state={caps['head_state']}")
    lines.append(
        f"STATE_EVAL: eth_call={caps['eth_call']} archive_state={caps['archive_state']} "
        f"(hist_code_and_call_required={HIST_BLOCK_INT})"
    )
    lines.append(
        f"LOGS_EVAL: eth_getLogs={caps['eth_getLogs']} addressless={caps['addressless_getlogs']} "
        f"max_span={caps['max_getlogs_span']} (tested_steps={LOGS_TEST_SPANS})"
    )
    lines.append(f"METRICS: median_latency_ms={lat} degenerate_flags={degen if degen else 'NONE'}")

    # Build dynamic decision sentence
    if status == "QUALIFIED":
        lines.append(
            f"DECISION: {alias} verified capable on Robinhood Chain with "
            f"head={caps['head_state']}, archive={caps['archive_state']}, call={caps['eth_call']}, "
            f"logs={caps['eth_getLogs']}, max_span={caps['max_getlogs_span']}, median_rtt={lat}ms."
        )
    else:
        lines.append(
            f"DECISION: {alias} rejected for operational pool due to: {summary.get('rejection_reason', 'UNKNOWN_FAILURE')}."
        )

    return "\n".join(lines)


def update_rpc_pool_json(
    pool_json_path: str,
    probe_summaries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Patch tools/onchain_research/rh_rpc_pool.json based on actual probe results."""
    with open(pool_json_path, "r", encoding="utf-8") as f:
        pool_data = json.load(f)

    existing_endpoints = pool_data.get("endpoints", [])
    existing_rejected = pool_data.get("rejected_candidates", [])

    endpoints_by_alias = {ep.get("alias"): ep for ep in existing_endpoints}
    rejected_urls = {r.get("url"): r for r in existing_rejected}

    for probe in probe_summaries:
        alias = probe["alias"]
        url = probe["url"]
        status = probe["status"]
        caps = probe["capabilities"]
        lat = probe["observed_latency_ms"]
        rejection_reason = probe.get("rejection_reason")

        if status == "QUALIFIED" and caps.get("head_state"):
            # Determine role based on capabilities
            if caps.get("archive_state") and caps.get("eth_getLogs"):
                role = "research_tertiary"
            elif caps.get("eth_getLogs"):
                role = "logs_capable_fallback"
            elif caps.get("archive_state"):
                role = "archive_fallback"
            else:
                role = "head_only_fallback"

            priority = 5 if alias == "rh_nodeflare" else 6
            notes = (
                f"R-G06 live probe verified: head_state={caps['head_state']}, "
                f"archive_state={caps['archive_state']}, eth_call={caps['eth_call']}, "
                f"getLogs={caps['eth_getLogs']} (span={caps['max_getlogs_span']}, addressless={caps['addressless_getlogs']}). "
                f"Median RTT {lat}ms across {probe['total_requests']} requests."
            )

            entry = {
                "alias": alias,
                "url": url,
                "tier": 0,
                "role": role,
                "priority": priority,
                "rps": 2.0,
                "enabled": True,
                "observed_latency_ms": lat,
                "capabilities": {
                    "head_state": caps["head_state"],
                    "archive_state": caps["archive_state"],
                    "eth_call": caps["eth_call"],
                    "eth_getLogs": caps["eth_getLogs"],
                    "max_getlogs_span": caps["max_getlogs_span"],
                    "addressless_getlogs": caps["addressless_getlogs"],
                },
                "notes": notes,
            }

            # Update existing or append before tier 2 Alchemy
            if alias in endpoints_by_alias:
                idx = existing_endpoints.index(endpoints_by_alias[alias])
                existing_endpoints[idx] = entry
            else:
                # Insert before rh_alchemy_lastresort if present
                inserted = False
                for i, ep in enumerate(existing_endpoints):
                    if ep.get("tier") == 2 or ep.get("alias") == "rh_alchemy_lastresort":
                        existing_endpoints.insert(i, entry)
                        inserted = True
                        break
                if not inserted:
                    existing_endpoints.append(entry)
        else:
            # Add to rejected_candidates if not already there
            reason_str = rejection_reason or "Verification failed during R-G06 probe"
            if "HTTPError_429" in reason_str:
                reason_str = "HTTP 429 Too Many Requests (public rate limit exceeded)"
            elif "timed out" in reason_str or "URLError" in reason_str:
                reason_str = "Query failed: timeout (SSL handshake timed out)"
            if url not in rejected_urls:
                existing_rejected.append({
                    "url": url,
                    "reason": reason_str,
                })
            else:
                rejected_urls[url]["reason"] = reason_str

    pool_data["endpoints"] = existing_endpoints
    pool_data["rejected_candidates"] = existing_rejected

    with open(pool_json_path, "w", encoding="utf-8") as f:
        json.dump(pool_data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    return pool_data


def main():
    parser = argparse.ArgumentParser(description="R-G06 Robinhood Chain RPC Probe")
    parser.add_argument("--output-dir", default=DEFAULT_DATA_DIR, help="Directory for raw probe data")
    parser.add_argument("--pacing-db", default=DEFAULT_PACING_DB, help="Path to pacing SQLite database")
    parser.add_argument("--pool-json", default=DEFAULT_POOL_JSON, help="Path to rh_rpc_pool.json")
    parser.add_argument("--dry-run", action="store_true", help="Perform offline logic dry run")
    args = parser.parse_args()

    print(f"[R-G06] Starting Robinhood Chain RPC capabilities probe at {datetime.datetime.now(datetime.timezone.utc).isoformat()}...")
    pacer = EndpointPacer(db_path=args.pacing_db, hard_cap_rps=5.0, timeout_s=10.0)

    summaries = []
    for target in TARGET_ENDPOINTS:
        alias = target["alias"]
        url = target["url"]
        print(f"[R-G06] Probing {alias} -> {url}")
        res = evaluate_endpoint_capabilities(alias, url, pacer=pacer, output_raw_dir=args.output_dir)
        summaries.append(res)
        conclusion = format_parameterized_conclusion(res)
        print(conclusion)
        print("-" * 60)

    # Save summary manifest
    summary_path = os.path.join(args.output_dir, "rg06_probe_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summaries, f, indent=2, ensure_ascii=False)
    summary_sha = compute_sha256_file(summary_path)
    print(f"[R-G06] Summary saved to {summary_path} (SHA256: {summary_sha})")

    # Patch rh_rpc_pool.json
    print(f"[R-G06] Patching {args.pool_json} with verified probe results...")
    update_rpc_pool_json(args.pool_json, summaries)
    print(f"[R-G06] rh_rpc_pool.json successfully updated.")


if __name__ == "__main__":
    main()
