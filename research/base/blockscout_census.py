"""Resumable Blockscout log census primitives for T-003b.

Network transport is intentionally absent here. Production callers must inject the
T-005 RpcPool adapter; this module owns pagination evidence, not request accounting.
"""
from __future__ import annotations

import hashlib
import json
import argparse
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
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
    attempt_id: str | None = None
    status: str = "ok"
    message: str = "OK"
    raw_response: dict[str, Any] | None = None


@dataclass
class ScanProof:
    source: str
    address: str
    start_block: int | None
    cutoff_block: int | None
    indexed_head: int | None = None
    cutoff_block_hash: str | None = None
    indexed_head_evidence: dict[str, Any] | None = None
    cutoff_evidence: dict[str, Any] | None = None
    query_fingerprint: str | None = None
    topic0: str | None = None
    pages: list[dict[str, Any]] = field(default_factory=list)
    unique_logs: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    raw_pages: list[dict[str, Any]] = field(default_factory=list)
    out_of_scope_count: int = 0
    duplicate_count: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    stop_reason: str | None = None

    def record_page(self, page: Page, cursor: dict[str, Any] | None) -> None:
        self.raw_pages.append({"request_id": page.request_id, "source": page.source,
                               "attempt_id": page.attempt_id, "cursor_in": cursor,
                               "logs": page.logs, "next_cursor": page.next_cursor,
                               "response_body": page.raw_response})
        if page.status != "ok":
            self.errors.append({"request_id": page.request_id, "status": page.status,
                                "message": page.message, "source": page.source})
            self.stop_reason = "provider_error"
            return
        keys = []
        in_scope = []
        out_of_scope = []
        nonmatching = []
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
                if self.topic0 and (not log.get("topics") or
                                    str(log["topics"][0]).lower() != self.topic0.lower()):
                    nonmatching.append(log)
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
                           "attempt_id": page.attempt_id,
                           "cursor_in": cursor, "cursor_out": page.next_cursor,
                           "count": len(page.logs), "in_scope_count": len(in_scope),
                           "out_of_scope_count": len(out_of_scope), "nonmatching_count": len(nonmatching),
                           "digest": page_digest(page.logs),
                           "first_key": list(keys[0]) if keys else None,
                           "last_key": list(keys[-1]) if keys else None})


def scan_cursor_pages(*, source: str, address: str, start_block: int | None,
                      cutoff_block: int | None,
                      fetch_page: Callable[[str, dict[str, Any] | None], Page],
                      indexed_head: int | None = None,
                      cutoff_block_hash: str | None = None,
                      indexed_head_evidence: dict[str, Any] | None = None,
                      cutoff_evidence: dict[str, Any] | None = None,
                      query_fingerprint: str | None = None,
                      topic0: str | None = None,
                      initial_cursor: dict[str, Any] | None = None,
                      max_pages: int | None = None) -> ScanProof:
    """Consume v2 cursor pages; fetch_page must delegate to RpcPool and return its request id."""
    proof = ScanProof(source, address.lower(), start_block, cutoff_block,
                      indexed_head=indexed_head, cutoff_block_hash=cutoff_block_hash,
                      indexed_head_evidence=indexed_head_evidence,
                      cutoff_evidence=cutoff_evidence,
                      query_fingerprint=query_fingerprint,
                      topic0=topic0.lower() if topic0 else None)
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
            indexed_evidence_ok = (isinstance(indexed_head_evidence, dict) and
                                   indexed_head_evidence.get("height") == indexed_head and
                                   indexed_head_evidence.get("request_id") and
                                   indexed_head_evidence.get("provider"))
            cutoff_evidence_ok = (isinstance(cutoff_evidence, dict) and
                                  cutoff_evidence.get("height") == cutoff_block and
                                  str(cutoff_evidence.get("hash", "")).lower() == str(cutoff_block_hash or "").lower() and
                                  cutoff_evidence.get("request_id") and cutoff_evidence.get("provider"))
            if (indexed_head is None or cutoff_block is None or indexed_head < cutoff_block or
                    not cutoff_block_hash or not re.fullmatch(r"0x[0-9a-fA-F]{64}", cutoff_block_hash) or
                    not indexed_evidence_ok or not cutoff_evidence_ok):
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
    same_data = left_keys == right_keys and not differing_payloads
    status = ("match" if same_data and left.complete and right.complete else
              "incomplete" if same_data else "dispute")
    return {"status": status,
            "left_source": left.source, "right_source": right.source,
            "left_count": len(left_keys), "right_count": len(right_keys),
            "left_digest": page_digest(left.unique_logs.values()),
            "right_digest": page_digest(right.unique_logs.values()),
            "payload_disagreements": differing_payloads,
            "left_only": [list(x) for x in sorted(left_keys - right_keys)],
            "right_only": [list(x) for x in sorted(right_keys - left_keys)],
            "combined_as_complete": False}


def _response_meta(response: Any) -> tuple[dict[str, Any], str, str, str | None]:
    if not isinstance(response, dict) or not isinstance(response.get("body"), dict):
        raise ValueError("RpcPool Blockscout response is missing body metadata envelope")
    request_id = response.get("request_id")
    if not request_id:
        raise ValueError("RpcPool response is missing request_id")
    return response["body"], str(response.get("provider") or "blockscout"), str(request_id), response.get("attempt_id")


def v2_page_fetcher(pool: Any, chain: str, *, address: str) -> Callable[[str, dict[str, Any] | None], Page]:
    """Build a lazy v2 page fetcher; invocation delegates the request to T-005 RpcPool."""
    def fetch(_address: str, cursor: dict[str, Any] | None) -> Page:
        if _address.lower() != address.lower():
            raise ValueError("page fetcher address mismatch")
        response = pool.get_blockscout_logs(chain, address, cursor or {}, api="v2", return_meta=True)
        body, provider, request_id, attempt_id = _response_meta(response)
        logs, next_cursor = body.get("items"), body.get("next_page_params")
        if not isinstance(logs, list) or (next_cursor is not None and not isinstance(next_cursor, dict)):
            return Page([], None, request_id, provider, attempt_id, "invalid_response", "invalid v2 page shape", body)
        return Page(logs, next_cursor or None, request_id, provider, attempt_id, raw_response=body)
    return fetch


def etherscan_page_fetcher(pool: Any, chain: str, *, address: str, from_block: int,
                           to_block: int, topic0: str, offset: int = 1000
                           ) -> Callable[[str, dict[str, Any] | None], Page]:
    """Build a lazy getLogs page fetcher. Caller supplies one bounded block window."""
    if from_block < 0 or to_block < from_block or offset < 1:
        raise ValueError("invalid getLogs range or offset")
    base_params = {"module": "logs", "action": "getLogs", "address": address,
                   "fromBlock": from_block, "toBlock": to_block, "topic0": topic0,
                   "offset": offset, "sort": "asc"}
    def fetch(_address: str, cursor: dict[str, Any] | None) -> Page:
        if _address.lower() != address.lower():
            raise ValueError("page fetcher address mismatch")
        params = dict(base_params)
        params.update(cursor or {"page": 1})
        response = pool.get_blockscout_logs(chain, address, params, api="etherscan", return_meta=True)
        body, provider, request_id, attempt_id = _response_meta(response)
        result = body.get("result")
        status = str(body.get("status", ""))
        message = str(body.get("message", ""))
        if status == "0" and not result and "no records" in message.lower():
            return Page([], None, request_id, provider, attempt_id, raw_response=body)
        if status != "1" or not isinstance(result, list):
            return Page([], None, request_id, provider, attempt_id, "provider_error",
                        f"status={status}; message={message[:120]}", body)
        page_num = int(params["page"])
        next_cursor = ({"page": page_num + 1, "offset": offset} if len(result) == offset else None)
        return Page(result, next_cursor, request_id, provider, attempt_id, raw_response=body)
    return fetch


def query_fingerprint(*, address: str, start_block: int, cutoff_block: int,
                      topic0: str) -> str:
    body = {"address": address.lower(), "from_block": start_block,
            "to_block": cutoff_block, "topic0": topic0.lower()}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_pair_inventory(path: Path, *, expected_factory: str, expected_count: int = 91) -> list[dict[str, Any]]:
    pairs = []
    seen = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"invalid pair inventory JSON at line {line_number}") from exc
        pair = str(row.get("pair", "")).lower()
        if row.get("chain_id") != 8453 or str(row.get("factory", "")).lower() != expected_factory.lower():
            raise ValueError(f"unexpected chain/factory at line {line_number}")
        if not re.fullmatch(r"0x[0-9a-f]{40}", pair) or pair in seen:
            raise ValueError(f"invalid or duplicate pair at line {line_number}")
        seen.add(pair)
        pairs.append(row)
    if len(pairs) != expected_count:
        raise ValueError(f"expected {expected_count} pair rows; found {len(pairs)}")
    return pairs


def _tree_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(item.stat().st_size for item in root.rglob("*") if item.is_file())


def write_scan_proof(root: Path, run_id: str, proof: ScanProof,
                     *, spec: dict[str, Any], max_bytes: int = 5 * 1024**3) -> Path:
    """Persist raw pages and proof without overwriting a prior run or exceeding the cap."""
    if not run_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in run_id):
        raise ValueError("run_id must be a safe identifier")
    raw_blob = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
                       for row in proof.raw_pages).encode()
    manifest = {"source": proof.source, "address": proof.address,
                "start_block": proof.start_block, "cutoff_block": proof.cutoff_block,
                "indexed_head": proof.indexed_head, "query_fingerprint": proof.query_fingerprint,
                "cutoff_block_hash": proof.cutoff_block_hash,
                "indexed_head_evidence": proof.indexed_head_evidence,
                "cutoff_evidence": proof.cutoff_evidence,
                "complete": proof.complete, "stop_reason": proof.stop_reason,
                "page_count": len(proof.pages), "unique_log_count": len(proof.unique_logs),
                "duplicate_count": proof.duplicate_count, "out_of_scope_count": proof.out_of_scope_count,
                "pages": proof.pages, "errors": proof.errors, "spec": spec,
                "raw_pages_file": "raw_pages.jsonl"}
    manifest_blob = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    if _tree_bytes(root) + len(raw_blob) + len(manifest_blob) > max_bytes:
        raise ValueError("T-003b output would exceed 5 GB cap")
    run_dir = root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "raw_pages.jsonl").write_bytes(raw_blob)
    (run_dir / "coverage.json").write_bytes(manifest_blob)
    return run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-003b Blockscout census preflight (no network requests)")
    parser.add_argument("--preflight", action="store_true", help="validate pair input and report bounded storage plan")
    parser.add_argument("--pairs", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003/base_current_factory_pairs.jsonl"))
    parser.add_argument("--output-root", type=Path, default=Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b"))
    parser.add_argument("--max-bytes", type=int, default=5 * 1024**3)
    args = parser.parse_args(argv)
    if not args.preflight:
        parser.error("formal run requires root to pass T-005 and explicitly release the data phase")
    required_prefix = "/Volumes/My Passport/Local-Migrations/base-research-data/"
    try:
        args.output_root.resolve().relative_to(Path(required_prefix).resolve())
    except ValueError:
        parser.error("output must remain under external base-research-data")
    factory = "0x8557a9a33b573dc4403708c5a8746a52648374ea"
    pairs = load_pair_inventory(args.pairs, expected_factory=factory)
    used = _tree_bytes(args.output_root)
    if used > args.max_bytes:
        parser.error("existing T-003b output exceeds configured byte cap")
    print(json.dumps({"preflight_only": True, "network_requests": 0,
                      "pair_count": len(pairs), "factory": factory, "chain_id": 8453,
                      "output_root": str(args.output_root), "existing_bytes": used,
                      "max_bytes": args.max_bytes, "remaining_bytes": args.max_bytes - used,
                      "initial_api_budget": 3000, "budget_is_resumable": True,
                      "cutoff": "must be frozen and accompanied by block hash before data phase",
                      "request_estimate": "unknown until T-005 endpoint span/page limits are measured"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def _hex_bytes(value: Any, field: str) -> bytes:
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(f"invalid {field}")
    try:
        return bytes.fromhex(value[2:])
    except ValueError as exc:
        raise ValueError(f"invalid {field}") from exc


def decode_swap(log: dict[str, Any], *, pair: str, token_in: str,
                token_out: str, block_timestamp: int | None = None,
                decimals_in: int | None = None, decimals_out: int | None = None) -> dict[str, Any]:
    """Decode the documented pair event while leaving unavailable joins null."""
    topics = log.get("topics") or []
    if len(topics) < 3 or str(topics[0]).lower() != "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555":
        raise ValueError("not a SwappedExactAmountOut pair log")
    payload = _hex_bytes(log.get("data"), "data")
    if len(payload) < 128 or len(payload) % 32:
        raise ValueError("malformed SwappedExactAmountOut data")
    amount_out, amount_in_max, amount_in, bytes_offset = [
        int.from_bytes(payload[offset:offset + 32], "big") for offset in (0, 32, 64, 96)]
    if bytes_offset % 32 or bytes_offset + 32 > len(payload):
        raise ValueError("invalid dynamic bytes offset")
    bytes_len = int.from_bytes(payload[bytes_offset:bytes_offset + 32], "big")
    if bytes_offset + 32 + bytes_len > len(payload):
        raise ValueError("truncated dynamic bytes")
    def topic_address(topic: Any) -> str:
        raw = str(topic).lower()
        if len(raw) != 66 or not raw.startswith("0x"):
            raise ValueError("invalid indexed address topic")
        return "0x" + raw[-40:]
    block_number = log.get("blockNumber", log.get("block_number"))
    return {"block_number": _number(block_number, "block number") if block_number is not None else None,
            "block_hash": log.get("blockHash", log.get("block_hash")),
            "block_timestamp": block_timestamp,
            "pair": pair.lower(), "tx_hash": str(log.get("transactionHash", log.get("transaction_hash", ""))).lower(),
            "log_index": _number(log.get("logIndex", log.get("index")), "log index"),
            "sender": topic_address(topics[1]), "receiver": topic_address(topics[2]),
            "tx_from": None, "called_contract": None,
            "token_in": token_in.lower(), "token_out": token_out.lower(),
            "amount_in_raw": amount_in, "amount_out_raw": amount_out,
            "amount_in_max_raw": amount_in_max,
            "amount_in": (amount_in / 10 ** decimals_in) if decimals_in is not None else None,
            "amount_out": (amount_out / 10 ** decimals_out) if decimals_out is not None else None,
            "decimals_in": decimals_in, "decimals_out": decimals_out,
            "auction_age_seconds": None, "gross_profit_usd": None,
            "net_profit_usd": None, "gas_l2_usd": None, "gas_l1_usd": None,
            "operator_fee_usd": None, "total_fee_usd": None, "pnl_state": "unpriced"}


def summarize_competition(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Summarize a stated sample; unknown tx metadata is excluded, never imputed."""
    rows = list(records)
    tx_groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        tx_hash = row.get("tx_hash")
        if tx_hash:
            tx_groups.setdefault(str(tx_hash).lower(), []).append(row)
    known = [row for row in rows if row.get("tx_from") and row.get("called_contract")]
    counts_from: dict[str, int] = {}
    counts_to: dict[str, int] = {}
    for tx_hash, tx_rows in tx_groups.items():
        by_from = {str(row["tx_from"]).lower() for row in tx_rows if row.get("tx_from")}
        by_to = {str(row["called_contract"]).lower() for row in tx_rows if row.get("called_contract")}
        for address in by_from:
            counts_from[address] = counts_from.get(address, 0) + 1
        for address in by_to:
            counts_to[address] = counts_to.get(address, 0) + 1
    tx_count = len(tx_groups)
    batched = sum(1 for tx_rows in tx_groups.values()
                  if len({str(row.get("pair", "")).lower() for row in tx_rows if row.get("pair")}) > 1)
    def shares(counts: dict[str, int]) -> dict[str, Any]:
        ranked = sorted(counts.values(), reverse=True)
        denominator = sum(ranked)
        return {f"top{n}_share": (sum(ranked[:n]) / denominator if denominator else None)
                for n in (1, 3, 5)} | {"address_count": len(counts), "transaction_denominator": denominator}
    priced = [row["net_profit_usd"] for row in rows
              if isinstance(row.get("net_profit_usd"), (int, float)) and row.get("pnl_state") == "priced"]
    sorted_pnl = sorted(priced)
    def nearest_rank(p: float) -> float | None:
        if not sorted_pnl:
            return None
        return sorted_pnl[max(0, min(len(sorted_pnl) - 1, int((len(sorted_pnl) * p + .999999999) - 1)))]
    return {"sample_event_count": len(rows), "sample_tx_count": tx_count,
            "tx_metadata_complete_count": len(known),
            "batch_tx_count": batched,
            "batch_tx_share": (batched / tx_count if tx_count else None),
            "by_tx_from": shares(counts_from), "by_called_contract": shares(counts_to),
            "priced_net_pnl_count": len(sorted_pnl),
            "unpriced_or_unknown_pnl_count": len(rows) - len(sorted_pnl),
            "net_pnl_median_priced_only": statistics.median(sorted_pnl) if sorted_pnl else None,
            "net_pnl_p90_priced_only_nearest_rank": nearest_rank(.9)}
