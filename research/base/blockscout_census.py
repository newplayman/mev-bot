"""Resumable Blockscout log census primitives for T-003b.

Network transport is intentionally absent here. Production callers must inject the
T-005 RpcPool adapter; this module owns pagination evidence, not request accounting.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


def log_key(log: dict[str, Any]) -> tuple[str, str, str]:
    """Return the required canonical identity (tx hash, log index, block hash)."""
    def pick(*keys: str) -> str:
        for key in keys:
            value = log.get(key)
            if value is not None:
                return str(value).lower()
        raise ValueError(f"log is missing identity field: {keys[0]}")
    return (pick("transactionHash", "transaction_hash"),
            pick("logIndex", "index"), pick("blockHash", "block_hash"))


def page_digest(logs: Iterable[dict[str, Any]]) -> str:
    normalized = sorted(log_key(item) for item in logs)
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
    pages: list[dict[str, Any]] = field(default_factory=list)
    unique_logs: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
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
        try:
            for log in page.logs:
                key = log_key(log)
                keys.append(key)
                if key in self.unique_logs:
                    prior = self.unique_logs[key]
                    if json.dumps(prior, sort_keys=True) != json.dumps(log, sort_keys=True):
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
                           "count": len(page.logs), "digest": page_digest(page.logs),
                           "first_key": list(keys[0]) if keys else None,
                           "last_key": list(keys[-1]) if keys else None})


def scan_cursor_pages(*, source: str, address: str, start_block: int | None,
                      cutoff_block: int | None,
                      fetch_page: Callable[[str, dict[str, Any] | None], Page],
                      initial_cursor: dict[str, Any] | None = None,
                      max_pages: int | None = None) -> ScanProof:
    """Consume v2 cursor pages; fetch_page must delegate to RpcPool and return its request id."""
    proof = ScanProof(source, address.lower(), start_block, cutoff_block)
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
    left_keys, right_keys = set(left.unique_logs), set(right.unique_logs)
    return {"status": "match" if left_keys == right_keys else "dispute",
            "left_source": left.source, "right_source": right.source,
            "left_count": len(left_keys), "right_count": len(right_keys),
            "left_digest": page_digest(left.unique_logs.values()),
            "right_digest": page_digest(right.unique_logs.values()),
            "left_only": [list(x) for x in sorted(left_keys - right_keys)],
            "right_only": [list(x) for x in sorted(right_keys - left_keys)],
            "combined_as_complete": False}
