import json
import shutil
from pathlib import Path

import pytest

from tools.onchain_research.gen_g024ao_swap_assets import (
    DEFAULT_AB, DEFAULT_AK, TOKEN_SELECTORS, V2_TOPIC, V3_TOPIC, _bind_samples,
    _metadata_audit, _metadata_params_bind, _verified_rpc_results, decode_swap, signed_word,
)


def _word(value):
    return f"{value:064x}"


def test_real_original_50_sample_replay_and_two_body_locations(tmp_path):
    rpc = _verified_rpc_results(DEFAULT_AB)
    txs, receipts, found = _bind_samples(DEFAULT_AB, rpc)
    assert len(txs) == len(receipts) == 50
    # These are real frozen response bodies, each indexed by its actual RPC result.
    located = []
    for txh in sorted(receipts)[:2]:
        entry = found["eth_getTransactionReceipt"][txh][0]
        assert entry[1]["method"] == "eth_getTransactionReceipt"
        assert entry[2].is_file()
        located.append(entry[2].name)
    assert len(set(located)) == 2


def test_same_hash_receipt_copy_with_tampered_content_is_rejected(tmp_path):
    source = tmp_path / "source"
    (source / "pulsechain").mkdir(parents=True)
    original_tx_files = sorted((DEFAULT_AB / "pulsechain").glob("*.tx.json"))
    original_receipt_files = sorted((DEFAULT_AB / "pulsechain").glob("*.receipt.json"))
    for path in original_tx_files + original_receipt_files:
        shutil.copyfile(path, source / "pulsechain" / path.name)
    first = next((source / "pulsechain").glob("*.receipt.json"))
    altered = json.loads(first.read_text())
    altered["status"] = "0x0" if altered.get("status") != "0x0" else "0x1"
    first.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match="exact original RPC-result binding"):
        _bind_samples(source, _verified_rpc_results(DEFAULT_AB))


def test_ak_metadata_raw_sha_selector_and_block_cannot_be_inferred(tmp_path):
    audit, ledger_audit = _metadata_audit(DEFAULT_AK, ["0x" + "11" * 20] * 12)
    assert ledger_audit["dispatch_count"] == 108
    assert ledger_audit["post_count"] == 108
    assert ledger_audit["all_dispatches_have_params"] is False
    assert len(audit) == 12
    assert all(row["metadata_status"] == "UNKNOWN" for row in audit)
    assert all(row["token0"] == row["token1"] == "UNKNOWN" for row in audit)
    emitter = "0x" + "33" * 20
    pre = {"method": "eth_call", "block": "0x123", "params": [{"to": emitter, "data": next(k for k,v in TOKEN_SELECTORS.items() if v == "token0")}, "0x123"]}
    post = {"method": "eth_call", "block": "0x123"}
    assert _metadata_params_bind(pre, post, emitter)
    wrong_selector = {**pre, "params": [{"to": emitter, "data": "0xdeadbeef"}, "0x123"]}
    wrong_block = {**pre, "params": [pre["params"][0], "0x124"]}
    assert not _metadata_params_bind(wrong_selector, post, emitter)
    assert not _metadata_params_bind(pre, {**post, "block": "0x124"}, emitter)

    # A copied ledger with an altered response hash is rejected, even if its
    # index still claims an emitter/method/block association.
    ak = tmp_path / "ak"
    ak.mkdir()
    rows = [json.loads(line) for line in (DEFAULT_AK / "ledger.jsonl").read_text().splitlines()]
    first_post = next(row for row in rows if row["state"] == "post")
    first_post["body_sha256"] = "0" * 64
    (ak / "ledger.jsonl").write_text("\n".join(json.dumps(row) for row in rows))
    bad, _ = _metadata_audit(ak, ["0x" + "22" * 20] * 12)
    assert all("SHA/id or request params/selector/block mismatch" in row["reason"] for row in bad)


@pytest.mark.parametrize("value,expected", [(0, 0), (1, 1), ((1 << 255) - 1, (1 << 255) - 1),
                                                (1 << 255, -(1 << 255)), ((1 << 256) - 1, -1)])
def test_v3_signed_word_boundaries(value, expected):
    assert signed_word("0x" + _word(value)) == expected


def test_v2_shape_strict_and_pool_delta_direction():
    log = {"address": "0x" + "ab" * 20, "topics": [V2_TOPIC, "0x" + "00" * 32, "0x" + "00" * 32],
           "data": "0x" + "".join(_word(n) for n in (9, 0, 0, 4))}
    decoded = decode_swap(log)
    assert decoded["amount0_in"] == 9 and decoded["amount0_out"] == 0
    assert decoded["amount1_in"] == 0 and decoded["amount1_out"] == 4
    assert decoded["amount0"] == 9 and decoded["amount1"] == -4
    log["data"] += "00"
    assert decode_swap(log) is None


def test_v3_swap_topic_signed_values():
    log = {"address": "0x" + "cd" * 20, "topics": [V3_TOPIC, "0x" + "00" * 32, "0x" + "00" * 32],
           "data": "0x" + _word((1 << 256) - 3) + _word(7) + _word(0) * 3}
    decoded = decode_swap(log)
    assert decoded["amount0"] == -3 and decoded["amount1"] == 7
