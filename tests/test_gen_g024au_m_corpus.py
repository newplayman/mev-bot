import hashlib
import json
from pathlib import Path
import subprocess
import sys

from tools.onchain_research.gen_g024au_m_corpus import analyze_sources


V2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
ADDR = "0x" + "11" * 20
HASH = "0x" + "ab" * 32
BLOCK = "0x" + "cd" * 32


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def setup_source(tmp_path, name="source"):
    root = tmp_path / name
    (root / "ledger").mkdir(parents=True)
    (root / "chain").mkdir()
    (root / "chain/manifest.json").write_text("{}\n")
    return root


def event(tx_hash=HASH, block_hash=BLOCK, block_number="0x1", index="0x1", data="0x" + "00" * 128):
    return {"address": ADDR, "topics": [V2, "0x"+"00"*32, "0x"+"00"*32], "data": data,
            "logIndex": index, "transactionHash": tx_hash, "blockHash": block_hash, "blockNumber": block_number}


def add_pair(root, suffix="1", status=1, logs=None, block="0x1", request=True, tx_hash=HASH,
             receipt_hash=None, tx_result_change=None, receipt_change=None, schema="dispatched", ledger_name="chain"):
    receipt_hash = receipt_hash or tx_hash
    logs = [event(tx_hash=receipt_hash, block_number=block)] if logs is None and status else ([] if logs is None else logs)
    tx = {"hash": tx_hash, "blockHash": BLOCK, "blockNumber": block, "transactionIndex": "0x0", "from": ADDR, "to": ADDR, "value": "0x0"}
    receipt = {"transactionHash": receipt_hash, "blockHash": BLOCK, "blockNumber": block, "transactionIndex": "0x0", "from": ADDR, "to": ADDR, "status": hex(status), "logs": logs}
    if tx_result_change: tx.update(tx_result_change)
    if receipt_change: receipt.update(receipt_change)
    rows = []
    for typ, method, result in (("tx", "eth_getTransactionByHash", tx), ("receipt", "eth_getTransactionReceipt", receipt)):
        rid = f"req-{suffix}-{typ}"
        rel = f"{ledger_name}/raw/{rid}.body"
        body = {"jsonrpc": "2.0", "result": result}
        if request: body.update({"id": rid, "method": method, "params": [tx_hash]})
        digest = write(root / rel, json.dumps(body, sort_keys=True).encode())
        frozen = {"id": rid, "method": method, "params": [tx_hash]} if request else None
        dispatch = {"request_id": rid, "method": method, "state": schema, "chain": root.name}
        if frozen is not None: dispatch["request"] = frozen
        response_state = "complete" if schema == "dispatched" else "post"
        response = {"request_id": rid, "method": method, "chain": root.name, "state": response_state,
                    "raw_path": rel, "raw_sha256": digest}
        rows.extend((dispatch, response))
    with (root / "ledger" / f"{ledger_name}.jsonl").open("a") as f:
        for row in rows: f.write(json.dumps(row) + "\n")


def build(roots, tmp_path, name="out"):
    out = tmp_path / name
    summary = analyze_sources(roots, out)
    return summary, json.loads((out / "fixtures.json").read_text()), json.loads((out / "diagnostics.json").read_text())


def test_original_result_sha_and_deep_binding_are_separate(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root)
    _, fixtures, _ = build([root], tmp_path)
    assert len(fixtures) == 1
    sample = fixtures[0]
    for kind in ("tx", "receipt"):
        ref = sample["provenance"][kind]
        original = json.loads(Path(ref["original_rpc_body_path"]).read_text())
        assert original["result"] == sample[kind]
        assert ref["json_pointer"] == "/result"
        assert hashlib.sha256(Path(ref["original_rpc_body_path"]).read_bytes()).hexdigest() == ref["body_sha256"]
        assert ref["request_binding"] == "MATCH"


def test_body_request_fields_cannot_self_prove_intent(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root, request=False)
    _, fixtures, _ = build([root], tmp_path)
    assert len(fixtures) == 1
    assert fixtures[0]["provenance"]["tx"]["request_intent"] == "UNKNOWN"
    assert fixtures[0]["provenance"]["tx"]["request_binding"] == "UNKNOWN"


def test_identical_swap_event_repeat_counts_once(tmp_path):
    root = setup_source(tmp_path)
    repeated = event()
    add_pair(root, logs=[repeated, dict(repeated)])
    _, fixtures, _ = build([root], tmp_path)
    assert len(fixtures) == 1
    assert fixtures[0]["classification"] == "ordinary_swap_candidate"
    assert fixtures[0]["facts"]["standard_swap_shape_count"] == 1


def test_same_log_identity_with_different_payload_is_excluded(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root, logs=[event(), event(data="0x" + "01" * 128)])
    summary, fixtures, _ = build([root], tmp_path)
    assert fixtures == []
    assert any(x["reason"] == "duplicate_log_identity_payload_conflict" for x in summary["unbound_or_excluded"])


def test_two_ledger_schemas_pair_request_ids_independently(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root, suffix="same", tx_hash=HASH, ledger_name="alpha", schema="dispatched")
    # Same request IDs in a different ledger file are a separate namespace and valid pair.
    add_pair(root, suffix="same", tx_hash="0x"+"ef"*32, ledger_name="beta", schema="pre")
    summary, fixtures, _ = build([root], tmp_path)
    assert summary["ledger_state_counts"]["pre"] == 2
    assert summary["ledger_state_counts"]["post"] == 2
    assert len(fixtures) == 2
    assert {x["namespace"]["ledger_path"].split("/")[-1] for x in fixtures} == {"alpha.jsonl", "beta.jsonl"}


def test_same_hash_on_different_chain_namespaces_does_not_join(tmp_path):
    root_a, root_b = setup_source(tmp_path, "chain-a"), setup_source(tmp_path, "chain-b")
    add_pair(root_a, suffix="a", tx_hash=HASH)
    add_pair(root_b, suffix="b", tx_hash=HASH, ledger_name="other")
    # Keep only tx responses in one namespace and only receipt responses in the other.
    arows = (root_a / "ledger/chain.jsonl").read_text().splitlines()
    brows = (root_b / "ledger/other.jsonl").read_text().splitlines()
    (root_a / "ledger/chain.jsonl").write_text("\n".join([arows[0], arows[1]]) + "\n")
    (root_b / "ledger/other.jsonl").write_text("\n".join([brows[2], brows[3]]) + "\n")
    summary, fixtures, _ = build([root_a, root_b], tmp_path)
    assert fixtures == []
    assert summary["candidate_pairs"] == 0


def test_conflicting_original_results_and_receipt_identity_are_excluded(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root, suffix="block", receipt_change={"blockHash": "0x"+"99"*32})
    summary, fixtures, _ = build([root], tmp_path)
    assert fixtures == []
    assert any("blockHash_mismatch" in x.get("reason", "") for x in summary["unbound_or_excluded"])


def test_sync_and_missing_event_identity_do_not_count_swap(tmp_path):
    root = setup_source(tmp_path)
    sync = {"address": ADDR, "topics": ["0x"+"22"*32], "data": "0x"+"00"*64}
    incomplete = {"address": ADDR, "topics": [V2, "0x"+"00"*32, "0x"+"00"*32], "data": "0x"+"00"*128}
    add_pair(root, logs=[sync, incomplete])
    _, fixtures, _ = build([root], tmp_path)
    assert fixtures == []


def test_cli_output_default_is_independent_and_manifest_keeps_budget_scope(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root)
    original_out, repair_out = tmp_path / "out", tmp_path / "repair-offline"
    original_out.mkdir()
    marker = original_out / "preserve.txt"
    marker.write_text("original\n")
    proc = subprocess.run([sys.executable, "tools/onchain_research/gen_g024au_m_corpus.py", "--source", str(root),
                           "--out", str(original_out), "--repair-offline", "--repair-out", str(repair_out)],
                          check=True, capture_output=True, text=True)
    summary = json.loads((repair_out / "fixture_manifest.json").read_text())
    fixtures = json.loads((repair_out / "fixtures.json").read_text())
    diagnostics = json.loads((repair_out / "diagnostics.json").read_text())
    assert len(fixtures) == len(diagnostics) == 1
    assert summary["raw_scan_budget"] == 1800
    assert summary["real_asset_cycle"] == "UNKNOWN/NOT_TESTED; no complete independent asset and fund-flow evidence supplied"
    assert marker.read_text() == "original\n"
    assert not (original_out / "fixture_manifest.json").exists()
    assert json.loads(proc.stdout)["output_dir"] == str(repair_out)


def test_pre_post_with_raw_chain_layout_and_absolute_body_paths(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root, schema="pre")
    ledger = root / "ledger/chain.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    for row in rows:
        if row["state"] == "post":
            original = root / row["raw_path"]
            target = root / "raw/chain" / original.name
            target.parent.mkdir(parents=True, exist_ok=True)
            original.rename(target)
            row["raw_path"] = str(target)
    ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
    summary, fixtures, _ = build([root], tmp_path)
    assert summary["raw_files_scanned"] == 2
    assert summary["candidate_pairs"] == 1
    assert len(fixtures) == 1


def test_frozen_request_method_must_agree_with_ledger_method(tmp_path):
    root = setup_source(tmp_path)
    add_pair(root)
    ledger = root / "ledger/chain.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    for row in rows:
        if row["state"] == "dispatched" and row["method"] == "eth_getTransactionReceipt":
            row["request"]["method"] = "eth_getTransactionByHash"
    ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
    _, fixtures, _ = build([root], tmp_path)
    assert fixtures[0]["provenance"]["receipt"]["request_binding"] == "UNKNOWN"


def test_same_log_position_with_conflicting_emitter_is_excluded(tmp_path):
    root = setup_source(tmp_path)
    first = event()
    second = dict(first, address="0x" + "99" * 20)
    add_pair(root, logs=[first, second])
    summary, fixtures, _ = build([root], tmp_path)
    assert fixtures == []
    assert any(x["reason"] == "duplicate_log_identity_payload_conflict" for x in summary["unbound_or_excluded"])
