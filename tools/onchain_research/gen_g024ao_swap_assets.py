#!/usr/bin/env python3
"""Offline, raw-bound V2/V3 Swap integer directions for G024AO."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from Crypto.Hash import keccak
from tools.onchain_research.gen_g024ai_offline import analyze as verify_g024ab

DEFAULT_AK = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ak")
DEFAULT_AB = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ao/out")
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")
HASH = WORD


def topic(signature: str) -> str:
    h = keccak.new(digest_bits=256, data=signature.encode()).hexdigest()
    return "0x" + h


V2_TOPIC = topic("Swap(address,uint256,uint256,uint256,uint256,address)")
V3_TOPIC = topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOKEN_SELECTORS = {
    "0x" + keccak.new(digest_bits=256, data=b"token0()" ).hexdigest()[:8]: "token0",
    "0x" + keccak.new(digest_bits=256, data=b"token1()" ).hexdigest()[:8]: "token1",
}


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing/invalid evidence: {path}") from exc


def hx(value):
    return int(value, 16) if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]+", value) else None


def signed_word(word: str) -> int:
    if not isinstance(word, str) or not WORD.fullmatch(word):
        raise ValueError("ABI word must be exactly 32 bytes")
    value = int(word[2:], 16)
    return value - (1 << 256) if value & (1 << 255) else value


def decode_swap(log: dict):
    """Strict topic+shape decoder; returned signed values use pool perspective."""
    if not isinstance(log, dict) or not ADDR.fullmatch(str(log.get("address", ""))):
        return None
    topics = log.get("topics")
    if not isinstance(topics, list) or len(topics) != 3 or not all(isinstance(x, str) and WORD.fullmatch(x) for x in topics):
        return None
    family = topics[0].lower()
    data = log.get("data")
    if not isinstance(data, str):
        return None
    if family == V2_TOPIC and re.fullmatch(r"0x[0-9a-fA-F]{256}", data):
        values = [int(data[i:i + 64], 16) for i in range(2, len(data), 64)]
        return {"family": "V2", "amount0_in": values[0], "amount1_in": values[1],
                "amount0_out": values[2], "amount1_out": values[3],
                "amount0": values[0] - values[2], "amount1": values[1] - values[3],
                "amount_sign_convention": "V2 pool balance delta; positive=inflow, negative=outflow"}
    if family == V3_TOPIC and re.fullmatch(r"0x[0-9a-fA-F]{320}", data):
        words = [data[i:i + 64] for i in range(2, len(data), 64)]
        a0, a1 = signed_word("0x" + words[0]), signed_word("0x" + words[1])
        return {"family": "V3", "amount0": a0, "amount1": a1,
                "amount_sign_convention": "pool perspective; positive=inflow, negative=outflow"}
    return None


def _read_ledger(path: Path):
    try:
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing/invalid RPC ledger: {path}") from exc


def _verified_rpc_results(source: Path):
    ledger = _read_ledger(source / "ledger/pulsechain.jsonl")
    complete = {}
    for row in ledger:
        if row.get("state") != "complete":
            continue
        rel, expected = row.get("raw_path"), row.get("raw_sha256")
        if not isinstance(rel, str) or not expected or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError(f"bad raw binding fields: {row.get('request_id')}")
        body = source / rel
        if not body.is_file() or sha(body) != expected:
            raise ValueError(f"raw body SHA missing/mismatch: {row.get('request_id')}")
        payload = load(body)
        if str(payload.get("id")) != str(row.get("request_id")) or payload.get("jsonrpc") != "2.0":
            raise ValueError(f"JSON-RPC id/version mismatch: {row.get('request_id')}")
        if row.get("request_id") in complete:
            raise ValueError(f"duplicate ledger request id: {row.get('request_id')}")
        complete[row["request_id"]] = (row, payload, body)
    return complete


def _metadata_params_bind(pre: dict, post: dict, emitter: str) -> bool:
    params = pre.get("params")
    if pre.get("method") != "eth_call" or not isinstance(params, list) or len(params) != 2:
        return False
    call, block_tag = params
    if not isinstance(call, dict) or str(call.get("to", "")).lower() != emitter.lower():
        return False
    if call.get("data") not in TOKEN_SELECTORS:
        return False
    if not isinstance(block_tag, str) or hx(block_tag) is None:
        return False
    return pre.get("block") == post.get("block") == block_tag


def _bind_samples(source: Path, rpc):
    tx_by_hash, receipt_by_hash = {}, {}
    for path in sorted((source / "pulsechain").glob("*.tx.json")):
        obj = load(path); key = str(obj.get("hash", "")).lower()
        if not HASH.fullmatch(key) or key in tx_by_hash:
            raise ValueError(f"invalid/duplicate sampled tx: {path.name}")
        tx_by_hash[key] = (obj, path)
    for path in sorted((source / "pulsechain").glob("*.receipt.json")):
        obj = load(path); key = str(obj.get("transactionHash", "")).lower()
        if not HASH.fullmatch(key) or key in receipt_by_hash:
            raise ValueError(f"invalid/duplicate sampled receipt: {path.name}")
        receipt_by_hash[key] = (obj, path)
    if len(tx_by_hash) != 50 or len(receipt_by_hash) != 50 or set(tx_by_hash) != set(receipt_by_hash):
        raise ValueError("sample denominator/hash join is not exactly 50")
    found = {"eth_getTransactionByHash": {}, "eth_getTransactionReceipt": {}}
    for row, payload, body in rpc.values():
        method = row.get("method")
        if method not in found or not isinstance(payload.get("result"), dict):
            continue
        obj = payload["result"]
        key = str(obj.get("hash" if method == "eth_getTransactionByHash" else "transactionHash", "")).lower()
        if key:
            found[method].setdefault(key, []).append((obj, row, body))
    for txh, (obj, _) in tx_by_hash.items():
        originals = found["eth_getTransactionByHash"].get(txh, [])
        if not originals or any(item[0] != obj for item in originals):
            raise ValueError(f"sample tx lacks exact original RPC-result binding: {txh}")
    for txh, (obj, _) in receipt_by_hash.items():
        originals = found["eth_getTransactionReceipt"].get(txh, [])
        if not originals or any(item[0] != obj for item in originals):
            raise ValueError(f"sample receipt lacks exact original RPC-result binding: {txh}")
    return tx_by_hash, receipt_by_hash, found


def _metadata_audit(ak: Path, top12):
    """Audit AK delivery; absent request params make emitter/selector joins UNKNOWN."""
    ledger_path = ak / "ledger.jsonl"
    rows = _read_ledger(ledger_path)
    dispatch = {r.get("id"): r for r in rows if r.get("state") == "dispatch"}
    posts = {r.get("id"): r for r in rows if r.get("state") == "post"}
    audit = []
    for emitter in top12:
        candidate = {"emitter": emitter, "metadata_status": "UNKNOWN", "token0": "UNKNOWN", "token1": "UNKNOWN",
                     "metadata_block": "UNKNOWN",
                     "reason": "G024AK ledger has no original eth_call params/emitter/selector; index is not evidence"}
        related = []
        decoded_calls = {}
        raw_binding_rejected = False
        for call_id, post in sorted(posts.items(), key=lambda kv: kv[0] if isinstance(kv[0], int) else -1):
            pre = dispatch.get(call_id)
            if not pre or pre.get("method") != post.get("method"):
                raw_binding_rejected = True
                continue
            if pre.get("block") != post.get("block"):
                raw_binding_rejected = True
                continue
            raw_rel = post.get("raw_path")
            expected = post.get("body_sha256")
            if not raw_rel or not expected:
                continue
            body = Path(raw_rel)
            if not body.is_absolute(): body = ak / body
            if not body.is_file() or sha(body) != expected:
                raw_binding_rejected = True
                continue
            payload = load(body)
            if str(payload.get("id")) != str(post.get("jsonrpc_id", post.get("id"))):
                raw_binding_rejected = True
                continue
            related.append({"id": call_id, "method": post.get("method"), "block": post.get("block"),
                            "raw_sha256": expected, "result_present": "result" in payload})
            if not _metadata_params_bind(pre, post, emitter):
                raw_binding_rejected = True
                continue
            selector = pre["params"][0]["data"]
            field = TOKEN_SELECTORS[selector]
            result = payload.get("result")
            if not isinstance(result, str) or not WORD.fullmatch(result) or result[:26].lower() != "0x" + "0" * 24:
                raw_binding_rejected = True
                continue
            decoded_calls.setdefault(post["block"], {})[field] = "0x" + result[-40:].lower()
        complete_pair = next(((block, fields) for block, fields in decoded_calls.items()
                              if "token0" in fields and "token1" in fields), None)
        if complete_pair:
            block, fields = complete_pair
            candidate.update({"metadata_status": "BOUND_RPC_RESULT", "metadata_block": block,
                              "token0": fields["token0"], "token1": fields["token1"],
                              "reason": "eth_call params, selector, block tag, JSON-RPC id, response SHA, and ABI address word bound"})
        candidate["rejected_call_count"] = int(raw_binding_rejected)
        candidate["audited_response_count"] = len(related)
        if not complete_pair:
            candidate["reason"] = ("AK raw body SHA/id or request params/selector/block mismatch; metadata binding rejected"
                                    if raw_binding_rejected else
                                    "AK raw response SHA/id checked, but original request params absent; emitter/selector/result join UNKNOWN")
        candidate["evidence"] = related[:1]
        audit.append(candidate)
    return audit, {"ledger_path": str(ledger_path), "ledger_sha256": sha(ledger_path),
                   "dispatch_count": len(dispatch), "post_count": len(posts),
                   "all_dispatches_have_params": all("params" in r for r in dispatch.values()),
                   "candidate_count": len(top12)}


def build(ak: Path = DEFAULT_AK, ab: Path = DEFAULT_AB, out: Path = DEFAULT_OUT):
    out.mkdir(parents=True, exist_ok=True)
    binding_dir = out / "g024ab_binding"
    verified = verify_g024ab(ab, binding_dir)
    if verified.get("receipt_join", {}).get("overall_match") != "MATCH":
        raise ValueError("G024AB original raw/result replay did not MATCH")
    rpc = _verified_rpc_results(ab)
    txs, receipts, _ = _bind_samples(ab, rpc)

    count = Counter()
    log_rows = []
    for txh in sorted(receipts):
        receipt, _ = receipts[txh]
        for log in receipt.get("logs", []) if isinstance(receipt.get("logs"), list) else []:
            if not isinstance(log, dict) or not isinstance(log.get("topics"), list) or not log["topics"]:
                continue
            sig = str(log["topics"][0]).lower()
            if sig not in (V2_TOPIC, V3_TOPIC):
                continue
            dec = decode_swap(log)
            emitter = str(log.get("address", "")).lower()
            if dec:
                count[emitter] += 1
            log_rows.append((txh, receipt, log, dec))
    top12 = sorted(count, key=lambda a: (-count[a], a))[:12]
    metadata, ak_audit = _metadata_audit(ak, top12)
    metadata_by_emitter = {x["emitter"]: x for x in metadata}
    tx_rows = []
    for txh, receipt, log, dec in log_rows:
        emitter = str(log.get("address", "")).lower()
        block = hx(log.get("blockNumber")); index = hx(log.get("logIndex"))
        original = [(row, payload, body) for row, payload, body in rpc.values()
                    if row.get("method") == "eth_getTransactionReceipt"
                    and str(payload.get("result", {}).get("transactionHash", "")).lower() == txh]
        bodysha = original[0][0].get("raw_sha256") if original else "UNKNOWN"
        bodypath = str(original[0][2]) if original else "UNKNOWN"
        rpc_id = original[0][1].get("id") if original else "UNKNOWN"
        fields = dec or {"family": "UNKNOWN", "amount0": None, "amount1": None,
                         "amount_sign_convention": "UNKNOWN; strict event shape failed"}
        meta = metadata_by_emitter.get(emitter)
        status = "UNKNOWN_NOT_IN_TOP12" if meta is None else meta["metadata_status"]
        metadata_block = meta.get("metadata_block", "UNKNOWN") if meta else "UNKNOWN"
        if meta is None or meta.get("metadata_status") != "BOUND_RPC_RESULT":
            temporal_status = "UNKNOWN"
        elif hx(metadata_block) != block:
            temporal_status = "temporal_mismatch"
        else:
            temporal_status = "same_block_poststate_not_prestate"
        tx_rows.append({"tx_hash": txh, "emitter": emitter or "UNKNOWN", "block": block if block is not None else "UNKNOWN",
                        "log_index": index if index is not None else "UNKNOWN", "raw_receipt_body_path": bodypath,
                        "raw_receipt_jsonrpc_id": rpc_id, "raw_receipt_rpc_method": "eth_getTransactionReceipt",
                        "raw_receipt_body_sha256": bodysha,
                        "raw_event_topics": json.dumps(log.get("topics"), separators=(",", ":")),
                        "raw_event_data": log.get("data", "UNKNOWN"),
                        **fields, "metadata_status": status,
                        "metadata_block": metadata_block, "temporal_status": temporal_status,
                        "token0": meta.get("token0", "UNKNOWN") if meta else "UNKNOWN",
                        "token1": meta.get("token1", "UNKNOWN") if meta else "UNKNOWN"})
    csv_path = out / "swap_events.csv"
    cols = list(tx_rows[0]) if tx_rows else ["tx_hash", "emitter", "block", "log_index", "family", "amount0", "amount1"]
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(tx_rows)
    meta_path = out / "metadata_12.json"
    meta_path.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
    summary = {"task": "G024AO", "chain": "PulseChain", "status": "PARTIAL_METADATA_UNKNOWN",
               "sample_tx_denominator": 50, "sample_tx_bound": len(txs), "receipt_original_rpc_join": verified["receipt_join"],
               "supported_swap_event_count": len(log_rows), "top12_emitter_denominator": 12,
               "metadata_known_count": sum(x["metadata_status"] == "BOUND_RPC_RESULT" for x in metadata),
               "metadata_unknown_count": sum(x["metadata_status"] != "BOUND_RPC_RESULT" for x in metadata),
               "metadata_ledger_audit": ak_audit,
               "v2_topic": V2_TOPIC, "v3_topic": V3_TOPIC,
               "limits": ["G024AK request params absent, so no eth_call can be attributed to emitter or selector",
                          "event block and metadata block mapping UNKNOWN; no target-pre-tx claim",
                          "non-top12 emitters retained with metadata UNKNOWN", "no cross-asset profit/USD/fee inference"]}
    summary_path = out / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    inputs = [ab / "pulsechain/manifest.json", ab / "ledger/pulsechain.jsonl", ak / "ledger.jsonl"]
    inputs += sorted((ab / "pulsechain/raw").glob("*.body"))
    inputs += sorted((ab / "pulsechain").glob("*.tx.json"))
    inputs += sorted((ab / "pulsechain").glob("*.receipt.json"))
    inputs += sorted((ak / "raw").glob("*.body"))
    input_sha = [{"path": str(p), "sha256": sha(p)} for p in inputs]
    outputs = [csv_path, meta_path, summary_path]
    manifest = {"inputs": input_sha, "outputs": [{"path": str(p), "sha256": sha(p)} for p in outputs],
                "sample_denominator": 50, "emitter_denominator": 12, "receipt_join": "MATCH"}
    (out / "provenance.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ak", type=Path, default=DEFAULT_AK)
    p.add_argument("--ab", type=Path, default=DEFAULT_AB)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    build(args.ak, args.ab, args.out)


if __name__ == "__main__":
    main()
