#!/usr/bin/env python3
"""Single-block OP PRO-vs-public event cross-check; all RPC passes through RpcPool."""
from __future__ import annotations

import hashlib
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rpc_pool import RpcCallError, RpcPool  # noqa: E402

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012")
LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json")
PRO_PAGE = DATA / "raw-pages" / "pair-02-page-0001.json"
PAIR = "0xe288c8a0cebaca52e68b1414b03fe0625af0698c"
BLOCK = 157940999
TOPIC0 = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"


def normalized_index(value: object) -> int | None:
    try:
        return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
    except (TypeError, ValueError):
        return None


def canonical(log: dict) -> dict:
    address = log.get("address") or log.get("address_hash") or ""
    if isinstance(address, dict):
        address = address.get("hash") or address.get("hash_address") or ""
    topics = [str(x).lower() if x is not None else None for x in (log.get("topics") or [])]
    while topics and topics[-1] is None:
        topics.pop()
    return {"address": str(address).lower(),
            "blockHash": str(log.get("blockHash") or log.get("block_hash") or "").lower(),
            "transactionHash": str(log.get("transactionHash") or log.get("transaction_hash") or log.get("tx_hash") or "").lower(),
            "logIndex": normalized_index(log.get("logIndex", log.get("index"))),
            "topics": topics,
            "data": str(log.get("data") or "").lower()}


def compare(envelope: dict, pro_logs: list[dict]) -> None:
    envelope["pro_page_events_at_block"] = [canonical(x) for x in pro_logs]
    public_events = envelope.get("public_events") or []
    pkeys = {(x["address"], x["transactionHash"], x["logIndex"]) for x in envelope["pro_page_events_at_block"]}
    rkeys = {(x["address"], x["transactionHash"], x["logIndex"]) for x in public_events}
    ppayload = {(x["address"], x["transactionHash"], x["logIndex"]): x for x in envelope["pro_page_events_at_block"]}
    rpayload = {(x["address"], x["transactionHash"], x["logIndex"]): x for x in public_events}
    envelope["normalized_event_key_counts_equal"] = len(pkeys) == len(rkeys)
    envelope["normalized_event_keys_equal"] = pkeys == rkeys
    envelope["normalized_canonical_payloads_equal"] = pkeys == rkeys and all(ppayload[k] == rpayload[k] for k in pkeys)
    envelope["normalization_note"] = "Blockscout embeds address metadata as an object and pads topics with null; comparison uses address.hash and drops only trailing null topics, retaining block hash, tx hash, index, actual topics, and data."
    envelope["pro_payload_sha256"] = hashlib.sha256(json.dumps(envelope["pro_page_events_at_block"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    envelope["public_payload_sha256"] = hashlib.sha256(json.dumps(public_events, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recompute-existing", action="store_true", help="offline-only normalization of the already stored response; sends no RPC")
    args = parser.parse_args()
    out = DATA / "public-cross-check" / "weth_weth_block157940999.json"
    pro = json.loads(PRO_PAGE.read_text(encoding="utf-8"))
    pro_logs = [x for x in pro.get("body", {}).get("items", [])
                if str(x.get("block_number")) in {str(BLOCK), hex(BLOCK)}
                and (x.get("topics") or []) and str(x["topics"][0]).lower() == TOPIC0]
    if out.exists():
        if not args.recompute_existing:
            raise SystemExit("cross-check artifact already exists; refusing duplicate public query (use --recompute-existing for offline normalization)")
        envelope = json.loads(out.read_text(encoding="utf-8"))
        envelope["offline_recomputed_utc"] = datetime.now(timezone.utc).isoformat()
        envelope["previous_unormalized_comparison"] = {k: envelope.get(k) for k in ("event_key_counts_equal", "event_keys_equal", "canonical_payloads_equal")}
        compare(envelope, pro_logs)
        envelope["status"] = "rpc_success_offline_recomputed"
        out.write_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        print(json.dumps({k: envelope.get(k) for k in ("status", "provider", "request_id", "attempt_id", "public_event_count", "normalized_event_keys_equal", "normalized_canonical_payloads_equal")}, sort_keys=True))
        return 0
    filt = {"fromBlock": hex(BLOCK), "toBlock": hex(BLOCK), "address": PAIR, "topics": [TOPIC0]}
    pool = RpcPool.from_env(ledger_path=LEDGER, public_endpoints=True, start_rps=0.1)
    started = datetime.now(timezone.utc).isoformat()
    envelope: dict = {"task": "T-007 one-block public cross-check", "chain": "optimism", "pair": PAIR,
                      "block_number": BLOCK, "filter": filt, "captured_utc": started,
                      "pro_page_request_id": pro.get("request_id"), "pro_page_path": str(PRO_PAGE),
                      "pro_page_events_at_block": [canonical(x) for x in pro_logs]}
    try:
        meta = pool.call_with_meta("optimism", "eth_getLogs", [filt], endpoint_alias="op_publicnode",
                                   retries=0, timeout=20)
        logs = meta.get("result") or []
        envelope.update({"status": "rpc_success", "provider": meta.get("provider"),
                         "request_id": meta.get("request_id"), "attempt_id": meta.get("attempt_id"),
                         "public_events": [canonical(x) for x in logs if isinstance(x, dict)],
                         "public_event_count": len(logs)})
        compare(envelope, pro_logs)
    except Exception as exc:
        envelope.update({"status": "rpc_failed", "error_class": type(exc).__name__,
                         "error": str(exc)[:160] if "http" not in str(exc).lower() and "key" not in str(exc).lower() else type(exc).__name__})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    print(json.dumps({k: envelope.get(k) for k in ("status", "provider", "request_id", "attempt_id", "public_event_count", "normalized_event_keys_equal", "normalized_canonical_payloads_equal", "error_class")}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
