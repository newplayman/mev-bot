"""Conservative offline actor-flow and cycle evidence from EVM tx/receipt pairs."""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"
APPROVAL = "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"
# Independently testable canonical signatures: V2 and Uniswap-V3-compatible pools.
SWAP_SIGNATURES = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": ("UniswapV2 Swap(address,uint256,uint256,uint256,uint256,address)", 3, 128),
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": ("UniswapV3 Swap(address,address,int256,int256,uint160,uint128,int24)", 3, 160),
}
try:
    from Crypto.Hash import keccak as _keccak
except ImportError:  # pragma: no cover
    _keccak = None


def _sync_topic() -> str:
    if _keccak is None:
        raise RuntimeError("Crypto.Hash.keccak is required to identify Sync")
    k = _keccak.new(digest_bits=256)
    k.update(b"Sync(uint112,uint112)")
    return "0x" + k.hexdigest()


SYNC = _sync_topic()
ZERO = "0x" + "0" * 40


def hxint(v):
    if v is None:
        return None
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if not isinstance(v, str) or not v.startswith("0x"):
        raise ValueError("integer must be hex quantity")
    return int(v, 16)


def addr(topic):
    if not isinstance(topic, str) or len(topic) != 66 or not topic.startswith("0x"):
        raise ValueError("indexed address topic malformed")
    return "0x" + topic[-40:].lower()


def _quantity(v):
    return isinstance(v, str) and v.startswith("0x") and len(v) >= 3


def analyze(tx: dict, receipt: dict, *, dust: dict[str, int] | None = None,
            chain: str = "unknown", wrapped_native: set[str] | None = None) -> dict:
    """Analyze known transfer flows. Unknown evidence prevents full-closure claims.

    ``wrapped_native`` is an explicit trusted token-address set. Deposit/Withdrawal
    signatures alone never identify a token as WETH.
    """
    dust = {k.lower(): int(v) for k, v in (dust or {}).items()}
    wrapped_native = {x.lower() for x in (wrapped_native or set())}
    errors: list[str] = []
    unknown: list[str] = []
    parsed: list[dict] = []
    transfers: list[dict] = []
    swaps: list[dict] = []
    informational: list[dict] = []
    flows = defaultdict(lambda: [0, 0])  # gross out, in
    th = tx.get("hash") or tx.get("transactionHash")
    rh = receipt.get("transactionHash")
    if not th or not rh or th.lower() != rh.lower():
        errors.append("tx_receipt_hash_missing_or_mismatch")
    for key in ("blockHash", "blockNumber"):
        if tx.get(key) is None or receipt.get(key) is None:
            errors.append(f"{key}_missing")
        elif str(tx[key]).lower() != str(receipt[key]).lower():
            errors.append(f"{key}_mismatch")
    for key in ("from", "to"):
        if not tx.get(key):
            errors.append(f"tx_{key}_missing")
        elif receipt.get(key) and tx[key].lower() != receipt[key].lower():
            errors.append(f"{key}_mismatch")
    txfrom = (tx.get("from") or "").lower()
    txto = (tx.get("to") or "").lower()
    try:
        status = hxint(receipt.get("status"))
    except (ValueError, TypeError):
        status = None
        unknown.append("receipt_status_invalid")
    try:
        value = hxint(tx.get("value"))
    except (ValueError, TypeError):
        value = None
        errors.append("tx_value_invalid")
    if value is None:
        unknown.append("tx_value_missing")
    native = "native:" + chain.lower()
    logs = receipt.get("logs")
    if logs is None:
        unknown.append("receipt_logs_missing")
        logs = []
    if status not in (0, 1):
        unknown.append("receipt_status_missing_or_invalid")

    # Dedupe event pairs one-to-one: one Deposit/Withdrawal consumes at most one
    # corresponding zero-address Transfer. Also count pair evidence for value dedupe.
    transfer_rows = []
    used_pair_indices: set[int] = set()
    for i, log in enumerate(logs):
        topics = [str(x).lower() for x in (log.get("topics") or [])]
        if topics and topics[0] == TRANSFER and len(topics) == 3 and isinstance(log.get("data"), str):
            try:
                transfer_rows.append((i, (log.get("address") or "").lower(), addr(topics[1]), addr(topics[2]), int(log["data"], 16)))
            except (ValueError, TypeError):
                pass
    events = []
    for i, log in enumerate(logs):
        topics = [str(x).lower() for x in (log.get("topics") or [])]
        item = {"index": i, "address": (log.get("address") or "").lower(), "topics": topics,
                "data": log.get("data"), "logIndex": log.get("logIndex"),
                "blockHash": log.get("blockHash"), "transactionHash": log.get("transactionHash")}
        parsed.append(item)
        if not topics:
            unknown.append(f"log_{i}_topics_missing")
            continue
        topic = topics[0]
        if not log.get("transactionHash") or not log.get("blockHash"):
            unknown.append(f"log_{i}_identity_fields_missing")
        if log.get("transactionHash") and th and log["transactionHash"].lower() != th.lower():
            errors.append(f"log_{i}_txhash_mismatch")
        if log.get("blockHash") and receipt.get("blockHash") and log["blockHash"].lower() != receipt["blockHash"].lower():
            errors.append(f"log_{i}_blockhash_mismatch")
        if log.get("logIndex") is None:
            unknown.append(f"log_{i}_order_missing")
        elif not _quantity(log.get("logIndex")):
            errors.append(f"log_{i}_logindex_invalid")
        if topic == TRANSFER:
            if len(topics) != 3 or not isinstance(log.get("data"), str) or not log["data"].startswith("0x") or len(log["data"]) != 66:
                unknown.append(f"log_{i}_malformed_or_non_erc20_transfer")
                continue
            try:
                src, dst, amount = addr(topics[1]), addr(topics[2]), int(log["data"], 16)
            except (ValueError, TypeError):
                unknown.append(f"log_{i}_malformed_transfer")
                continue
            if not item["address"]:
                unknown.append(f"log_{i}_token_missing")
                continue
            event = {**item, "event": "Transfer", "from": src, "to": dst, "amount_raw": str(amount)}
            transfers.append(event)
            if status == 1:
                if src in (txfrom, txto): flows[item["address"]][0] += amount
                if dst in (txfrom, txto): flows[item["address"]][1] += amount
        elif topic in (DEPOSIT, WITHDRAWAL):
            if item["address"] not in wrapped_native:
                unknown.append(f"log_{i}_wrapped_token_identity_unconfigured")
                continue
            if len(topics) != 2 or not isinstance(log.get("data"), str):
                unknown.append(f"log_{i}_wrapped_event_malformed")
                continue
            try:
                who, amount = addr(topics[1]), int(log["data"], 16)
            except (ValueError, TypeError):
                unknown.append(f"log_{i}_wrapped_event_amount_unknown")
                continue
            pair = None
            for ti, token, src, dst, amt in transfer_rows:
                if ti in used_pair_indices or token != item["address"] or amt != amount: continue
                if (topic == DEPOSIT and src == ZERO and dst == who) or (topic == WITHDRAWAL and src == who and dst == ZERO):
                    pair = ti
                    break
            if pair is not None: used_pair_indices.add(pair)
            transfers.append({**item, "event": "Deposit" if topic == DEPOSIT else "Withdrawal",
                              "account": who, "amount_raw": str(amount), "paired_transfer_index": pair})
            # Token mint/burn is already accounted by Transfer. Native side is the
            # economically distinct leg, unless paired with the exact top-level value.
            if status == 1 and who in (txfrom, txto):
                if topic == DEPOSIT:
                    flows[native][0] += amount
                else:
                    flows[native][1] += amount
        elif topic in SWAP_SIGNATURES:
            sig, expected_topics, expected_data_bytes = SWAP_SIGNATURES[topic]
            if len(topics) != expected_topics or not isinstance(log.get("data"), str) or not log["data"].startswith("0x") or len(log["data"]) != 2 + expected_data_bytes * 2:
                unknown.append(f"log_{i}_malformed_swap:{sig}")
                continue
            if not item["address"]:
                unknown.append(f"log_{i}_swap_pool_identity_missing")
                continue
            ev = {**item, "event": "Swap", "signature": sig}
            swaps.append(ev)
            unknown.append(f"log_{i}_swap_pool_identity_unverified:event_emitter_only")
        elif topic == SYNC:
            data = log.get("data")
            try:
                if len(topics) != 1 or not isinstance(data, str) or not data.startswith("0x") or len(data) != 130:
                    raise ValueError("shape")
                raw = bytes.fromhex(data[2:])
                if len(raw) != 64 or raw[:18] != b"\0" * 18 or raw[32:50] != b"\0" * 18:
                    raise ValueError("uint112_padding")
                reserve0, reserve1 = int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
                if reserve0 >= 1 << 112 or reserve1 >= 1 << 112:
                    raise ValueError("uint112_overflow")
            except (ValueError, TypeError):
                unknown.append(f"log_{i}_malformed_sync")
                continue
            informational.append({**item, "event": "Sync", "signature": "Sync(uint112,uint112)",
                                  "reserve0_raw": str(reserve0), "reserve1_raw": str(reserve1),
                                  "identity": "UNKNOWN"})
        else:
            # ERC20 Approval is common and does not taint known Transfer accounting.
            if topic != APPROVAL:
                unknown.append(f"log_{i}_unknown_or_unsupported_topic:{topic}")

    # Successful top-level value is one sender outflow/recipient inflow. A matching
    # Deposit or Withdrawal represents the same native movement and consumes it.
    if status == 1 and value is not None:
        matched_deposit = any(e.get("event") == "Deposit" and e.get("account") == txfrom and e.get("amount_raw") == str(value) for e in transfers)
        matched_withdrawal = any(e.get("event") == "Withdrawal" and e.get("account") == txto and e.get("amount_raw") == str(value) for e in transfers)
        if not matched_deposit and not matched_withdrawal:
            flows[native][0] += value
            if txto: flows[native][1] += value
    # Failed tx has no execution transfer/value effects. Contradictory receipt logs are
    # evidence errors, while gas remains separately reportable.
    if status == 0 and (transfers or swaps):
        errors.append("failed_receipt_contains_execution_events")
    if status != 0 and status != 1:
        errors.append("execution_status_unavailable")
    valid_indices = []
    for i, log in enumerate(logs):
        if not _quantity(log.get("logIndex")):
            continue
        try:
            valid_indices.append(hxint(log["logIndex"]))
        except (ValueError, TypeError):
            errors.append(f"log_{i}_logindex_invalid")
    if len(valid_indices) != len(set(valid_indices)):
        errors.append("duplicate_log_index")
    elif valid_indices != sorted(valid_indices):
        unknown.append("receipt_log_order_not_ascending")

    # Internal native value is not observable without trace evidence.
    unknown.append("internal_native_transfers_unobserved_without_trace")
    actor_ledgers = {}
    actors = [txfrom] if txfrom and txfrom == txto else [a for a in (txfrom, txto) if a]
    for actor in actors:
        led = defaultdict(lambda: [0, 0])
        if status == 1:
            for e in transfers:
                if e.get("event") == "Transfer":
                    if e.get("from") == actor: led[e["address"]][0] += int(e["amount_raw"])
                    if e.get("to") == actor: led[e["address"]][1] += int(e["amount_raw"])
                elif e.get("event") == "Deposit" and e.get("account") == actor:
                    led[native][0] += int(e["amount_raw"])
                elif e.get("event") == "Withdrawal" and e.get("account") == actor:
                    led[native][1] += int(e["amount_raw"])
        actor_ledgers[actor] = {a: {"out": str(v[0]), "in": str(v[1]), "delta": str(v[1] - v[0])} for a, v in led.items()}
    # De-duplicate native top-level leg when actor ledger incorporates matched WETH event.
    if status == 1 and value is not None:
        md = any(e.get("event") == "Deposit" and e.get("account") == txfrom and e.get("amount_raw") == str(value) for e in transfers)
        mw = any(e.get("event") == "Withdrawal" and e.get("account") == txto and e.get("amount_raw") == str(value) for e in transfers)
        if not md and not mw:
            if txfrom in actor_ledgers: actor_ledgers[txfrom].setdefault(native, {"out":"0","in":"0","delta":"0"})
            if txfrom in actor_ledgers:
                x=actor_ledgers[txfrom][native]; x["out"]=str(int(x["out"])+value); x["delta"]=str(int(x["in"])-int(x["out"]))
            if txto in actor_ledgers:
                actor_ledgers[txto].setdefault(native, {"out":"0","in":"0","delta":"0"}); x=actor_ledgers[txto][native]; x["in"]=str(int(x["in"])+value); x["delta"]=str(int(x["in"])-int(x["out"]))
    union = {a: str(v[1] - v[0]) for a, v in flows.items()}
    actor_cycles = {}
    for actor, ledger in actor_ledgers.items():
        found = []
        for asset, v in ledger.items():
            if int(v["out"]) > 0 and int(v["in"]) > 0 and all(abs(int(ov["delta"])) <= dust.get(other, 0) for other, ov in ledger.items() if other != asset):
                found.append(asset)
        actor_cycles[actor] = found
    log_uncertainty = any(r.startswith("log_") and "_swap_pool_identity_unverified:" not in r for r in unknown)
    if status == 0:
        observed = False
    elif status != 1 or errors or log_uncertainty or not actors:
        observed = None
    else:
        observed = None if "receipt_log_order_not_ascending" in unknown else bool(len(swaps) >= 2 and any(actor_cycles.values()))
    # Wrapped/native diagnostics were only partially accepted; no cycle claim from them.
    if any(e.get("event") in ("Deposit", "Withdrawal") for e in transfers):
        unknown.append("wrapped_native_accounting_not_validated")
        observed = None
    # Full economic closure is UNKNOWN without traces for internal native movement.
    full = False if status == 0 else None
    try:
        gas_used, gas_price = hxint(receipt.get("gasUsed")), hxint(receipt.get("effectiveGasPrice"))
        fee = str(gas_used * gas_price) if gas_used is not None and gas_price is not None else None
    except (ValueError, TypeError): fee = None
    if fee is None: unknown.append("gas_fee_fields_missing")
    reasons = []
    if status == 0: reasons.append("failed_transaction")
    if len(swaps) < 2: reasons.append("fewer_than_two_valid_swap_events")
    if not any(actor_cycles.values()): reasons.append("no_single_actor_same_asset_cycle_within_explicit_dust")
    reasons.extend(errors); reasons.extend(unknown)
    actors_out = {"from": {"deltas_raw": {}, "gross_raw": {}}, "to": {"deltas_raw": {}, "gross_raw": {}}}
    for label, actor in (("from", txfrom), ("to", txto)):
        led = actor_ledgers.get(actor, {})
        actors_out[label] = {"deltas_raw": {a:v["delta"] for a,v in led.items()}, "gross_raw": led}
    return {"chain": chain, "tx_hash": th, "block_hash": receipt.get("blockHash"), "block_number": receipt.get("blockNumber"),
            "informational_events": informational,
            "tx_from": txfrom or None, "tx_to": txto or None, "status": status, "value_raw": str(value) if value is not None else None,
            "actors": actors_out, "actor_cycle_assets": actor_cycles, "union_deltas_raw": union,
            "observed_token_cycle": observed, "full_closure": full,
            "closed_loop": False if status == 0 else (False if status == 1 and not errors and not log_uncertainty and len(swaps) < 2 else None),
            "swap_event_count": len(swaps), "swap_events": swaps, "transfer_events": transfers, "parsed_logs": parsed,
            "unknown_reasons": sorted(set(unknown)), "evidence_errors": sorted(set(errors)), "reasons": sorted(set(reasons)),
            "gas": {"gas_used":receipt.get("gasUsed"),"effective_gas_price":receipt.get("effectiveGasPrice"),"fee_wei":fee},
            "net_profit":"UNKNOWN", "bot_identity":"UNKNOWN", "internal_native_transfers":"UNKNOWN", "native_accounting_status":"NOT_VALIDATED"}


def main():
    p=argparse.ArgumentParser(); p.add_argument("--tx",required=True); p.add_argument("--receipt",required=True); p.add_argument("--chain",default="unknown"); p.add_argument("--out",required=True)
    a=p.parse_args(); out=analyze(json.load(open(a.tx)),json.load(open(a.receipt)),chain=a.chain); Path(a.out).write_text(json.dumps(out,indent=2)+"\n"); print(json.dumps({"tx_hash":out["tx_hash"],"closed_loop":out["closed_loop"],"observed_token_cycle":out["observed_token_cycle"],"swap_event_count":out["swap_event_count"],"unknown_reasons":out["unknown_reasons"],"evidence_errors":out["evidence_errors"]}))
if __name__=="__main__": main()
