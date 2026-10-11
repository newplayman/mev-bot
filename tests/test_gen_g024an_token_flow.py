import csv
import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path

import pytest

from tools.onchain_research.gen_g024an_token_flow import (
    DEFAULT_SOURCE, TRANSFER, accumulate_transfer, build, decode_transfer,
)


def copied_source(root):
    source = root / "source"
    source.mkdir()
    shutil.copytree(DEFAULT_SOURCE / "pulsechain", source / "pulsechain")
    (source / "ledger").mkdir()
    shutil.copy2(DEFAULT_SOURCE / "ledger/pulsechain.jsonl", source / "ledger/pulsechain.jsonl")
    return source


def test_real_frozen_sample_replays_and_exact_fee_math(tmp_path):
    out = tmp_path / "out"
    summary = build(DEFAULT_SOURCE, out)
    assert summary["sample_count"] == 50
    txrows = list(csv.DictReader((out / "tx_execution.csv").open()))
    assert len(txrows) == 50
    for row in txrows:
        if row["gas_used"] != "UNKNOWN" and row["effective_gas_price_wei"] != "UNKNOWN":
            assert int(row["actual_execution_fee_wei"]) == int(row["gas_used"]) * int(row["effective_gas_price_wei"])
            assert row["fee_actor"] == row["from"]
    flows = list(csv.DictReader((out / "actor_token_flows.csv").open()))
    assert all(len(r["event_refs_logIndex_at_receiptRPCBodySHA256"].split("@")[-1]) == 64 for r in flows)
    assert json.loads((out / "provenance_manifest.json").read_text())["outputs"]


def test_self_transfer_cancels_and_distinct_actor_token_keys_do_not_merge():
    actor, other = "0x" + "11" * 20, "0x" + "22" * 20
    token_a, token_b = "0x" + "aa" * 20, "0x" + "bb" * 20
    flow = defaultdict(lambda: {"in": 0, "out": 0, "refs": []})
    accumulate_transfer(flow, "tx", [actor], {"emitter": token_a, "from": actor, "to": actor, "amount": 9}, "1@sha")
    accumulate_transfer(flow, "tx", [actor], {"emitter": token_a, "from": actor, "to": other, "amount": 5}, "2@sha")
    accumulate_transfer(flow, "tx", [other], {"emitter": token_b, "from": actor, "to": other, "amount": 5}, "3@sha")
    assert flow[("tx", actor, token_a)]["in"] - flow[("tx", actor, token_a)]["out"] == -5
    assert flow[("tx", other, token_b)]["in"] == 5
    assert len(flow) == 2


def test_copied_receipt_mutation_is_rejected_against_original_rpc_result(tmp_path):
    source = copied_source(tmp_path)
    receipt_path = next((source / "pulsechain").glob("*.receipt.json"))
    receipt = json.loads(receipt_path.read_text())
    receipt["from"] = "0x" + "11" * 20
    receipt_path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="no exact original RPC result join"):
        build(source, tmp_path / "out")


def test_missing_sha_and_malformed_transfer_are_explicit_unknown(tmp_path):
    source = copied_source(tmp_path)
    ledger = source / "ledger/pulsechain.jsonl"
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    next(row for row in rows if row.get("state") == "complete").pop("raw_sha256", None)
    ledger.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    with pytest.raises(ValueError, match="raw body SHA missing/mismatch.*UNKNOWN"):
        build(source, tmp_path / "out")
    actor = "0x" + "11" * 20
    malformed = {"address": actor, "topics": [TRANSFER, "0x" + "ff" * 32, "0x" + "00" * 32], "data": "0x01"}
    decoded, reason = decode_transfer(malformed)
    assert decoded is None
    assert reason == "indexed_address_word_padding_invalid"
    malformed["topics"] = [TRANSFER, "0x" + "00" * 32, "0x" + "00" * 32]
    assert decode_transfer(malformed)[1] == "transfer_data_not_exact_bytes32"
