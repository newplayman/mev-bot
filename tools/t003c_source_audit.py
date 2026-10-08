#!/usr/bin/env python3
"""Fail-closed comparison primitives for PoolTogether source audits.

Network adapters are deliberately injected by the caller. Production adapters
must route every request through the T-005 RpcPool ledger.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol

CANONICAL_FIELDS = ("blockHash", "transactionHash", "logIndex", "address", "topics", "data")


class AuditError(ValueError):
    pass


class AuditClient(Protocol):
    def get_logs(self, source: str, *, address: str, topics: list[str],
                 from_block: int, to_block: int) -> "SourceSnapshot": ...


@dataclass(frozen=True)
class SourceSnapshot:
    source: str
    logs: list[dict[str, Any]]
    complete: bool
    cutoff_block: int
    queried_from: int
    queried_to: int
    page_count: int
    request_ids: list[str]
    filter_address: str = ""
    filter_topics: tuple[str, ...] = ()
    index_head: int = -1
    notes: str = ""

    def validate(self, from_block: int, to_block: int) -> None:
        if not self.complete:
            raise AuditError(f"{self.source}: source completeness is not established")
        if (self.queried_from, self.queried_to) != (from_block, to_block):
            raise AuditError(f"{self.source}: queried range differs from requested range")
        if self.cutoff_block < to_block:
            raise AuditError(f"{self.source}: cutoff is before requested range end")
        if self.index_head < self.cutoff_block:
            raise AuditError(f"{self.source}: index head is before frozen cutoff")
        if self.page_count <= 0:
            raise AuditError(f"{self.source}: missing pagination evidence")
        if not self.request_ids:
            raise AuditError(f"{self.source}: missing unified-ledger request IDs")


def canonical_log(log: dict[str, Any]) -> dict[str, Any]:
    """Return the exact cross-source comparison fields, normalized only for case."""
    missing = [key for key in CANONICAL_FIELDS if key not in log]
    if missing:
        raise AuditError("log missing canonical fields: " + ",".join(missing))
    result: dict[str, Any] = {}
    for key in CANONICAL_FIELDS:
        value = log[key]
        if key in ("blockHash", "transactionHash", "data", "address"):
            if not isinstance(value, str) or not value.startswith("0x"):
                raise AuditError(f"invalid {key}")
            value = value.lower()
        elif key == "logIndex":
            if isinstance(value, int):
                value = hex(value)
            elif isinstance(value, str) and value.startswith("0x"):
                value = hex(int(value, 16))
            else:
                raise AuditError("invalid logIndex")
        else:
            if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                raise AuditError("invalid topics")
            value = [x.lower() for x in value]
        result[key] = value
    return result


def canonical_records(logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [canonical_log(row) for row in logs]
    ids = [(r["blockHash"], r["transactionHash"], r["logIndex"]) for r in rows]
    if len(ids) != len(set(ids)):
        raise AuditError("duplicate canonical log identity within source")
    return sorted(rows, key=lambda r: (r["blockHash"], r["transactionHash"], int(r["logIndex"], 16)))


def digest(records: list[dict[str, Any]]) -> str:
    payload = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def compare_event_records(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Compare one preserved event from each source without implying window completeness."""
    a, b = canonical_log(left), canonical_log(right)
    same = a == b
    return {
        "status": "EVENT_MATCH" if same else "EVENT_MISMATCH",
        "scope": "single_event_only; does_not_establish_window_completeness",
        "left_sha256": digest([a]),
        "right_sha256": digest([b]),
        "canonical_equal": same,
        "left": a,
        "right": b,
    }


def compare_snapshots(left: SourceSnapshot, right: SourceSnapshot,
                      *, from_block: int, to_block: int) -> dict[str, Any]:
    left.validate(from_block, to_block)
    right.validate(from_block, to_block)
    if left.cutoff_block != right.cutoff_block:
        raise AuditError("sources do not share the same frozen cutoff")
    if not left.filter_address or not right.filter_address:
        raise AuditError("source snapshot missing frozen address filter")
    if left.filter_address.lower() != right.filter_address.lower():
        raise AuditError("source address filters differ")
    if not left.filter_topics or not right.filter_topics:
        raise AuditError("source snapshot missing frozen topic filter")
    if tuple(x.lower() for x in left.filter_topics) != tuple(x.lower() for x in right.filter_topics):
        raise AuditError("source topic filters differ")
    a, b = canonical_records(left.logs), canonical_records(right.logs)
    a_ids = {(r["blockHash"], r["transactionHash"], r["logIndex"]): r for r in a}
    b_ids = {(r["blockHash"], r["transactionHash"], r["logIndex"]): r for r in b}
    ids = sorted(set(a_ids) | set(b_ids))
    mismatches = [
        {"identity": list(identity),
         "left": a_ids.get(identity), "right": b_ids.get(identity)}
        for identity in ids if a_ids.get(identity) != b_ids.get(identity)
    ]
    return {
        "status": "MATCH" if not mismatches else "MISMATCH",
        "from_block": from_block, "to_block": to_block,
        "sources": [left.source, right.source],
        "cutoff_blocks": {left.source: left.cutoff_block, right.source: right.cutoff_block},
        "index_heads": {left.source: left.index_head, right.source: right.index_head},
        "filter": {"address": left.filter_address.lower(),
                   "topics": [x.lower() for x in left.filter_topics]},
        "pages": {left.source: left.page_count, right.source: right.page_count},
        "request_ids": {left.source: left.request_ids, right.source: right.request_ids},
        "counts": {left.source: len(a), right.source: len(b)},
        "sha256": {left.source: digest(a), right.source: digest(b)},
        "mismatches": mismatches,
        "union_used": False,
    }


def audit_pair(client: AuditClient, *, address: str, topic0: str,
               from_block: int, to_block: int,
               sources: tuple[str, str] = ("blockscout", "public_rpc")) -> dict[str, Any]:
    """Fetch the same exact filter from two injected, ledger-backed adapters."""
    if from_block < 0 or to_block < from_block:
        raise AuditError("invalid block interval")
    snapshots = [client.get_logs(src, address=address, topics=[topic0],
                                 from_block=from_block, to_block=to_block)
                 for src in sources]
    return compare_snapshots(snapshots[0], snapshots[1],
                             from_block=from_block, to_block=to_block)


def snapshot_from_json(data: dict[str, Any]) -> SourceSnapshot:
    """Read a preserved response envelope; raw API output remains in its input file."""
    return SourceSnapshot(
        source=data["source"], logs=data["logs"], complete=data["complete"],
        cutoff_block=int(data["cutoff_block"]), queried_from=int(data["queried_from"]),
        queried_to=int(data["queried_to"]), page_count=int(data["page_count"]),
        request_ids=list(data["request_ids"]),
        filter_address=str(data["filter_address"]),
        filter_topics=tuple(data["filter_topics"]), index_head=int(data["index_head"]),
        notes=str(data.get("notes", "")),
    )
