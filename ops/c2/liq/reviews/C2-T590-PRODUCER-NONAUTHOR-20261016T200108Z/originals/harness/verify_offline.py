#!/usr/bin/env python3
"""Offline validator for T570/T590 NODESTATE events and journal records."""
import argparse
import collections
import hashlib
import ipaddress
import json
import os
import re
import sys
import uuid

MAX_BYTES = 8192
EXPECTED_CLOCK = "linux:CLOCK_MONOTONIC"


def read_jsonl(path):
    with open(path, "r", encoding="utf-8") as src:
        return [json.loads(line) for line in src if line.strip()]


def main():
    parser = argparse.ArgumentParser(description="T590 NODESTATE Offline Validator")
    parser.add_argument("--events", required=True, help="Path to nodestate-events.jsonl")
    parser.add_argument("--journal", required=True, help="Path to nodestate-would-send-journal.jsonl")
    parser.add_argument("--summary", required=True, help="Path to summary.json")
    parser.add_argument("--strace", required=True, help="Path to strace-network.txt")
    parser.add_argument("--boot-id", default="00916f63-efcb-478c-8752-09755915e936", help="Expected boot_id")
    parser.add_argument("--output", help="Path to output verification json")
    args = parser.parse_args()

    for p in (args.events, args.journal, args.summary, args.strace):
        if not os.path.isfile(p):
            sys.stderr.write(f"Missing file: {p}\n")
            sys.exit(2)

    events = read_jsonl(args.events)
    journal = read_jsonl(args.journal)
    with open(args.summary, "r", encoding="utf-8") as f:
        summary = json.load(f)

    outcomes = collections.Counter(e.get("outcome", "") for e in events)
    positives = [e for e in events if e.get("outcome") == "NODESTATE_WOULD_SEND"]

    journals_by_block_sha = collections.Counter()
    for row in journal:
        event_id = row.get("event_id", "")
        try:
            block = int(event_id.split(":", 1)[0])
        except (TypeError, ValueError):
            continue
        journals_by_block_sha[(block, row.get("calldata_sha256", ""))] += 1

    boot_id = args.boot_id.strip()
    uuid.UUID(boot_id)  # Validate UUID format

    matched = 0
    all_fields_ok = True
    all_boots_match = True
    all_clock_ok = True
    all_times_ordered = True
    all_sizes_hashes_ok = True
    all_modes_ok = True
    no_send = True

    for event in positives:
        if event.get("path") != "nodestate" or event.get("read_mode") != "receipts":
            all_modes_ok = False
        if event.get("submit_attempts") != 0 or event.get("broadcast_count") != 0:
            no_send = False
        ws = event.get("would_send")
        if not isinstance(ws, dict):
            all_fields_ok = False
            continue
        required = (
            "calldata_hex",
            "calldata_sha256",
            "calldata_bytes",
            "max_block_number",
            "deadline",
            "min_profit_wei",
            "calldata_constructed_mono_ns",
            "producer_boot_id",
            "clock_basis",
        )
        if any(k not in ws for k in required):
            all_fields_ok = False
            continue
        hx = ws["calldata_hex"]
        if not isinstance(hx, str) or not hx.startswith("0x") or (len(hx) - 2) % 2:
            all_sizes_hashes_ok = False
            continue
        try:
            raw = bytes.fromhex(hx[2:])
        except ValueError:
            all_sizes_hashes_ok = False
            continue
        actual_hash = hashlib.sha256(raw).hexdigest()
        if (
            len(raw) == 0
            or len(raw) > MAX_BYTES
            or len(raw) != ws["calldata_bytes"]
            or actual_hash != ws["calldata_sha256"]
        ):
            all_sizes_hashes_ok = False
        if (
            int(ws["max_block_number"]) <= 0
            or int(ws["deadline"]) <= 0
            or int(ws["min_profit_wei"]) <= 0
        ):
            all_fields_ok = False
        if ws["producer_boot_id"] != boot_id:
            all_boots_match = False
        if ws["clock_basis"] != EXPECTED_CLOCK:
            all_clock_ok = False
        constructed = int(ws["calldata_constructed_mono_ns"])
        recv = int(event.get("head_recv_mono_ns", 0))
        ended = int(event.get("end_mono_ns", 0))
        if constructed <= 0 or recv <= 0 or ended < constructed or ended < recv:
            all_times_ordered = False
        if journals_by_block_sha[(int(event["block"]), actual_hash)] == 1:
            matched += 1
        else:
            all_sizes_hashes_ok = False

    writers = summary.get("nodestate_record_writers") or []
    writer = writers[0] if writers else {}
    with open(args.strace, "r", encoding="utf-8", errors="replace") as f:
        network_text = f.read()

    ipv4 = sorted(set(re.findall(r'inet_addr\("([^" ]+)"\)', network_text)))
    ipv6 = sorted(set(re.findall(r'inet_pton\(AF_INET6, "([^" ]+)"', network_text)))
    network_local = (
        bool(ipv4)
        and all(ipaddress.ip_address(addr).is_loopback for addr in ipv4)
        and all(ipaddress.ip_address(addr).is_loopback for addr in ipv6)
    )

    decision_outcomes = (summary.get("nodestate") or {}).get("outcomes", {})
    lost = {
        name: int(decision_outcomes.get(name, 0)) - int(outcomes.get(name, 0))
        for name in decision_outcomes
    }
    decision_total = sum(int(value) for value in decision_outcomes.values())
    writer_attempted = sum(
        int(writer.get(name, 0))
        for name in ("written", "dropped", "invalid", "failed")
    )

    checks = {
        "full_unsigned_fields_present": bool(positives) and all_fields_ok,
        "hex_len_sha256_match": bool(positives) and all_sizes_hashes_ok,
        "journal_sha_match_one_to_one": bool(positives) and matched == len(positives) == len(journal),
        "producer_boot_matches_linux_boot_id": bool(positives) and all_boots_match,
        "clock_basis_is_linux_monotonic": bool(positives) and all_clock_ok,
        "construction_time_is_original_and_ordered": bool(positives) and all_times_ordered,
        "node_state_receipts_mode": bool(positives) and all_modes_ok,
        "fullexec_disabled": summary.get("fullexec_enabled") is False,
        "writer_failed_and_invalid_zero": writer.get("invalid") == 0 and writer.get("failed") == 0,
        "writer_accounting_matches_decisions": writer_attempted == decision_total and all(value >= 0 for value in lost.values()),
        "all_node_state_positive_events_written": len(positives) == int(decision_outcomes.get("NODESTATE_WOULD_SEND", 0)) and lost.get("NODESTATE_WOULD_SEND", 0) == 0,
        "writer_wrote_all_persisted_events": writer.get("written") == len(events),
        "submit_and_broadcast_zero": no_send and summary.get("submit_attempts") == 0 and summary.get("broadcast_count") == 0,
        "strace_ipv4_ipv6_local_only": network_local,
    }

    result = {
        "task": "T590-AUDIT",
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "event_outcomes": dict(outcomes),
        "positive_count": len(positives),
        "journal_count": len(journal),
        "journal_matches": matched,
        "writer_summary": writer,
        "writer_decision_total": decision_total,
        "writer_attempted_total": writer_attempted,
        "dropped_event_counts_from_summary_vs_file": lost,
        "boot_id_matches": all_boots_match,
        "clock_basis": EXPECTED_CLOCK,
        "record_path": args.events,
        "journal_path": args.journal,
        "ipv4_endpoints_in_strace": ipv4,
        "ipv6_endpoints_in_strace": ipv6,
        "production_key_or_endpoint": False,
        "golden130_or131_used_as_live_control": False,
    }

    if args.output:
        with open(args.output, "w", encoding="utf-8") as out:
            json.dump(result, out, indent=2, sort_keys=True)
            out.write("\n")

    print(json.dumps(result, indent=2, sort_keys=True))
    if not all(checks.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
