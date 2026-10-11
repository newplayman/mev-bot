import csv
import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path

import pytest

from tools.onchain_research.gen_g024ap_token_flow import (
    DEFAULT_SOURCE, TRANSFER, account_successful_transfer, build, decode_transfer,
)


def copied_source(root):
    source = root / "source"
    source.mkdir()
    shutil.copytree(DEFAULT_SOURCE / "worldchain", source / "worldchain")
    (source / "ledger").mkdir()
    shutil.copy2(DEFAULT_SOURCE / "ledger/worldchain.jsonl", source / "ledger/worldchain.jsonl")
    return source


def test_real_frozen_worldchain_sample_and_two_actual_fee_recalculations(tmp_path):
    out = tmp_path / "out"
    result = build(DEFAULT_SOURCE, out)
    assert result["sampled_pair_count"] == 50
    assert result["candidate_window_total"] == 384
    assert result["ledger_sha256"] == hashlib.sha256((DEFAULT_SOURCE / "ledger/worldchain.jsonl").read_bytes()).hexdigest()
    txs = list(csv.DictReader((out / "tx_execution.csv").open()))
    assert len(txs) == 50
    deltas = {(r["tx_hash"], r["actor"], r["token_emitter_candidate"]): r
              for r in csv.DictReader((out / "sample_receipt_actor_token_deltas.csv").open())}
    checked = 0
    receipt_by_hash = {json.loads(p.read_text())["transactionHash"].lower(): json.loads(p.read_text())
                       for p in (DEFAULT_SOURCE / "worldchain").glob("*.receipt.json")}
    for row in txs:
        receipt = receipt_by_hash[row["tx_hash"]]
        if row["execution_gas_used"] == "UNKNOWN" or row["effective_gas_price_wei"] == "UNKNOWN":
            continue
        assert int(row["actual_execution_fee_wei"]) == int(row["execution_gas_used"]) * int(row["effective_gas_price_wei"])
        assert row["fee_charged_to"] == row["from"]
        if checked < 2:
            actor_totals = {}
            for log in receipt.get("logs", []):
                decoded, err = decode_transfer(log)
                if err or decoded["from"] not in (row["from"], row["to"]) and decoded["to"] not in (row["from"], row["to"]):
                    continue
                for actor in {row["from"], row["to"]}:
                    if actor not in (decoded["from"], decoded["to"]):
                        continue
                    key = (actor, decoded["emitter"])
                    values = actor_totals.setdefault(key, [0, 0])
                    if decoded["from"] == actor: values[1] += decoded["amount"]
                    if decoded["to"] == actor: values[0] += decoded["amount"]
            if actor_totals:
                for (actor, emitter), (ins, outs) in actor_totals.items():
                    actual = deltas[(row["tx_hash"], actor, emitter)]
                    assert (int(actual["transfer_in_raw"]), int(actual["transfer_out_raw"]), int(actual["transfer_net_raw"])) == (ins, outs, ins - outs)
                checked += 1
    assert checked == 2
    flows = list(csv.DictReader((out / "actor_token_flows.csv").open()))
    assert flows
    assert all("@" in row["event_refs_txhash_logIndex_receiptRPCBodySHA256"] for row in flows)
    prov = json.loads((out / "provenance_manifest.json").read_text())
    assert prov["outputs"] and len(prov["input_files"]) >= 100


@pytest.mark.parametrize("field", ["from", "to"])
def test_mutated_copied_receipt_actor_is_rejected(tmp_path, field):
    source = copied_source(tmp_path)
    path = next((source / "worldchain").glob("*.receipt.json"))
    receipt = json.loads(path.read_text())
    receipt[field] = "0x" + "11" * 20
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="no exact original RPC result join"):
        build(source, tmp_path / "out")


def test_mutated_copied_transaction_value_is_rejected(tmp_path):
    source = copied_source(tmp_path)
    path = next((source / "worldchain").glob("*.tx.json"))
    tx = json.loads(path.read_text())
    tx["value"] = "0x1"
    path.write_text(json.dumps(tx))
    with pytest.raises(ValueError, match="no exact original RPC result join"):
        build(source, tmp_path / "out")


@pytest.mark.parametrize("field", ["from", "to"])
def test_mutated_copied_transaction_actor_is_rejected(tmp_path, field):
    source = copied_source(tmp_path)
    path = next((source / "worldchain").glob("*.tx.json"))
    tx = json.loads(path.read_text())
    tx[field] = "0x" + "11" * 20
    path.write_text(json.dumps(tx))
    with pytest.raises(ValueError, match="no exact original RPC result join"):
        build(source, tmp_path / "out")


def test_mutated_copied_receipt_transfer_data_is_rejected(tmp_path):
    source = copied_source(tmp_path)
    path = next(p for p in sorted((source / "worldchain").glob("*.receipt.json"))
                if any(isinstance(log, dict) and isinstance(log.get("topics"), list) and
                       log["topics"] and log["topics"][0].lower() == TRANSFER
                       for log in json.loads(p.read_text()).get("logs", [])))
    receipt = json.loads(path.read_text())
    log = next(log for log in receipt["logs"] if log.get("topics", [None])[0].lower() == TRANSFER)
    log["data"] = "0x" + "00" * 31 + "01"
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="no exact original RPC result join"):
        build(source, tmp_path / "out")


def test_missing_original_body_is_quarantined_and_fail_closed(tmp_path):
    source = copied_source(tmp_path)
    row = next(json.loads(line) for line in (source / "ledger/worldchain.jsonl").read_text().splitlines()
               if json.loads(line).get("state") == "complete")
    original = source / row["raw_path"]
    quarantine = tmp_path / "quarantine"
    quarantine.mkdir()
    isolated = quarantine / original.name
    original.rename(isolated)
    try:
        with pytest.raises(ValueError, match="raw body missing/SHA mismatch"):
            build(source, tmp_path / "out")
    finally:
        isolated.rename(original)


def test_body_sha_tamper_and_bad_ledger_sha_fail_closed(tmp_path):
    source = copied_source(tmp_path)
    ledger = source / "ledger/worldchain.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    complete = next(row for row in rows if row.get("state") == "complete")
    complete["raw_sha256"] = "0" * 64
    ledger.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    with pytest.raises(ValueError, match="raw body missing/SHA mismatch"):
        build(source, tmp_path / "out")


def test_strict_transfer_shape_and_integer_amount():
    actor = "0x" + "11" * 20
    valid = {"address": "0x" + "aa" * 20,
             "topics": [TRANSFER, "0x" + "00" * 12 + actor[2:], "0x" + "00" * 32],
             "data": "0x" + "00" * 31 + "09"}
    decoded, err = decode_transfer(valid)
    assert err is None and decoded["amount"] == 9
    valid["topics"][1] = "0x" + "ff" * 12 + actor[2:]
    assert decode_transfer(valid)[1] == "indexed_address_word_padding_invalid"
    valid["topics"][1] = "0x" + "00" * 12 + actor[2:]
    valid["data"] = "0x09"
    assert decode_transfer(valid)[1] == "transfer_data_not_exact_bytes32"


def test_self_transfer_is_once_for_actor_and_failed_status_is_excluded():
    actor = "0x" + "11" * 20
    decoded = {"emitter": "0x" + "aa" * 20, "from": actor, "to": actor, "amount": 12}
    flow = defaultdict(lambda: {"in": 0, "out": 0, "refs": [], "txs": set()})
    account_successful_transfer(flow, "success", [actor, actor], decoded, 1, "ref1")
    assert flow[(actor, decoded["emitter"])] == {"in": 12, "out": 12, "refs": ["ref1"], "txs": {"success"}}
    account_successful_transfer(flow, "failed", [actor], decoded, 0, "ref2")
    assert flow[(actor, decoded["emitter"])] == {"in": 12, "out": 12, "refs": ["ref1"], "txs": {"success"}}
