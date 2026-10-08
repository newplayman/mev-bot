"""Resumable Blockscout log census primitives for T-003b.

Network transport is intentionally absent here. Production callers must inject the
T-005 RpcPool adapter; this module owns pagination evidence, not request accounting.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


def _number(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"invalid {field}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 16 if value.lower().startswith("0x") else 10)
        except ValueError:
            pass
    raise ValueError(f"invalid {field}")


def _required(log: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if log.get(key) is not None:
            return log[key]
    raise ValueError(f"log is missing field: {keys[0]}")


def log_key(log: dict[str, Any]) -> tuple[str, int, str]:
    """Return the required canonical identity (tx hash, log index, block hash)."""
    tx_hash = str(_required(log, "transactionHash", "transaction_hash")).lower()
    block_hash = str(_required(log, "blockHash", "block_hash")).lower()
    index = _number(_required(log, "logIndex", "index"), "log index")
    if not tx_hash.startswith("0x") or not block_hash.startswith("0x"):
        raise ValueError("invalid txHash/blockHash")
    return tx_hash, index, block_hash


def canonical_payload(log: dict[str, Any]) -> dict[str, Any]:
    key = log_key(log)
    address = log.get("address")
    if isinstance(address, dict):
        address = address.get("hash")
    if address is None and isinstance(log.get("smart_contract"), dict):
        address = log["smart_contract"].get("hash")
    if address is None:
        raise ValueError("log is missing address")
    topics = log.get("topics")
    if not isinstance(topics, list):
        raise ValueError("log is missing topics")
    data = log.get("data")
    if data is None:
        raise ValueError("log is missing data")
    block_number = log.get("blockNumber", log.get("block_number"))
    return {"tx_hash": key[0], "log_index": key[1], "block_hash": key[2],
            "block_number": _number(block_number, "block number") if block_number is not None else None,
            "address": str(address).lower(), "topics": [str(x).lower() for x in topics],
            "data": str(data).lower()}


def page_digest(logs: Iterable[dict[str, Any]]) -> str:
    normalized = sorted((canonical_payload(item) for item in logs),
                        key=lambda value: (value["tx_hash"], value["log_index"], value["block_hash"]))
    return hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Page:
    logs: list[dict[str, Any]]
    next_cursor: dict[str, Any] | None
    request_id: str
    source: str
    status: str = "ok"
    message: str = "OK"


@dataclass
class ScanProof:
    source: str
    address: str
    start_block: int | None
    cutoff_block: int | None
    indexed_head: int | None = None
    query_fingerprint: str | None = None
    pages: list[dict[str, Any]] = field(default_factory=list)
    unique_logs: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    raw_pages: list[dict[str, Any]] = field(default_factory=list)
    out_of_scope_count: int = 0
    duplicate_count: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    stop_reason: str | None = None

    def record_page(self, page: Page, cursor: dict[str, Any] | None) -> None:
        if page.status != "ok":
            self.errors.append({"request_id": page.request_id, "status": page.status,
                                "message": page.message, "source": page.source})
            self.stop_reason = "provider_error"
            return
        keys = []
        in_scope = []
        out_of_scope = []
        self.raw_pages.append({"request_id": page.request_id, "source": page.source,
                               "cursor_in": cursor, "logs": page.logs,
                               "next_cursor": page.next_cursor})
        try:
            for log in page.logs:
                key = log_key(log)
                keys.append(key)
                payload = canonical_payload(log)
                block_number = payload["block_number"]
                if block_number is None and (self.start_block is not None or self.cutoff_block is not None):
                    raise ValueError("log is missing block number required for frozen window")
                if self.cutoff_block is not None and block_number is not None and block_number > self.cutoff_block:
                    out_of_scope.append(log)
                    self.out_of_scope_count += 1
                    continue
                if self.start_block is not None and block_number is not None and block_number < self.start_block:
                    out_of_scope.append(log)
                    self.out_of_scope_count += 1
                    continue
                in_scope.append(log)
                if key in self.unique_logs:
                    prior = self.unique_logs[key]
                    if canonical_payload(prior) != payload:
                        self.errors.append({"request_id": page.request_id, "source": page.source,
                                            "identity": list(key), "status": "identity_conflict"})
                        self.stop_reason = "identity_conflict"
                        return
                    self.duplicate_count += 1
                else:
                    self.unique_logs[key] = log
        except ValueError as exc:
            self.errors.append({"request_id": page.request_id, "source": page.source,
                                "status": "malformed_log", "message": str(exc)})
            self.stop_reason = "malformed_log"
            return
        self.pages.append({"request_id": page.request_id, "source": page.source,
                           "cursor_in": cursor, "cursor_out": page.next_cursor,
                           "count": len(page.logs), "in_scope_count": len(in_scope),
                           "out_of_scope_count": len(out_of_scope),
                           "digest": page_digest(page.logs),
                           "first_key": list(keys[0]) if keys else None,
                           "last_key": list(keys[-1]) if keys else None})


def scan_cursor_pages(*, source: str, address: str, start_block: int | None,
                      cutoff_block: int | None,
                      fetch_page: Callable[[str, dict[str, Any] | None], Page],
                      indexed_head: int | None = None,
                      query_fingerprint: str | None = None,
                      initial_cursor: dict[str, Any] | None = None,
                      max_pages: int | None = None) -> ScanProof:
    """Consume v2 cursor pages; fetch_page must delegate to RpcPool and return its request id."""
    proof = ScanProof(source, address.lower(), start_block, cutoff_block,
                      indexed_head=indexed_head, query_fingerprint=query_fingerprint)
    cursor = initial_cursor
    seen = set()
    while max_pages is None or len(proof.pages) < max_pages:
        fingerprint = json.dumps(cursor, sort_keys=True, separators=(",", ":")) if cursor else "<start>"
        if fingerprint in seen:
            proof.stop_reason = "cursor_cycle"
            proof.errors.append({"source": source, "status": "cursor_cycle", "cursor": cursor})
            return proof
        seen.add(fingerprint)
        page = fetch_page(address, cursor)
        before = len(proof.pages)
        proof.record_page(page, cursor)
        if proof.stop_reason:
            return proof
        if len(proof.pages) == before:
            proof.stop_reason = "page_not_recorded"
            return proof
        if not page.logs and page.next_cursor:
            proof.stop_reason = "empty_page_with_cursor"
            proof.errors.append({"request_id": page.request_id, "source": page.source,
                                 "status": "empty_page_with_cursor"})
            return proof
        if page.next_cursor is None:
            if indexed_head is None or cutoff_block is None or indexed_head < cutoff_block:
                proof.stop_reason = "indexed_head_below_cutoff_or_unverified"
            else:
                proof.complete = True
                proof.stop_reason = "cursor_exhausted"
            return proof
        cursor = page.next_cursor
    proof.stop_reason = "page_limit"
    return proof


def compare_sources(left: ScanProof, right: ScanProof) -> dict[str, Any]:
    """Compare same-address, same-window source outputs without unioning them."""
    if (left.address, left.start_block, left.cutoff_block) != (right.address, right.start_block, right.cutoff_block):
        raise ValueError("source comparison requires identical address and block window")
    if left.query_fingerprint != right.query_fingerprint:
        raise ValueError("source comparison requires identical filters/topics")
    if left.query_fingerprint is None:
        raise ValueError("source comparison requires a recorded filter fingerprint")
    left_keys, right_keys = set(left.unique_logs), set(right.unique_logs)
    differing_payloads = []
    for key in sorted(left_keys & right_keys):
        if canonical_payload(left.unique_logs[key]) != canonical_payload(right.unique_logs[key]):
            differing_payloads.append(list(key))
    return {"status": "match" if left_keys == right_keys and not differing_payloads else "dispute",
            "left_source": left.source, "right_source": right.source,
            "left_count": len(left_keys), "right_count": len(right_keys),
            "left_digest": page_digest(left.unique_logs.values()),
            "right_digest": page_digest(right.unique_logs.values()),
            "payload_disagreements": differing_payloads,
            "left_only": [list(x) for x in sorted(left_keys - right_keys)],
            "right_only": [list(x) for x in sorted(right_keys - left_keys)],
            "combined_as_complete": False}
