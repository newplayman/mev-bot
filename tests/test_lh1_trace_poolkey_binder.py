import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_trace_poolkey_binder import bind_pools
from lh1_trace_poolkey import POOL_MANAGER, SWAP_SELECTOR


def _pad_word(val_hex: str) -> str:
    return val_hex.zfill(64)


def _address_word(addr: str) -> str:
    raw = addr[2:] if addr.startswith("0x") else addr
    return "0" * 24 + raw.lower()


def test_bind_pools_merges_canonical_and_trace(tmp_path):
    canon_pid = "0x486c838ed8cf56e9a2f502f9b2ae36442cae63900b27a03cf6c527f5ad06b1bd"
    canon_file = tmp_path / "canonical.jsonl"
    canon_file.write_text(json.dumps({
        "pool_id": canon_pid,
        "currency0": "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea",
        "currency1": "0xab093def657f15df31b33922a95e047add645b29",
        "fee_raw": 50000,
        "tick_spacing": 500,
        "hooks": "0x0000000000000000000000000000000000000000",
        "canonical_status": "VERIFIED",
    }) + "\n")

    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    raw_key = (
        _address_word(c0)
        + _address_word(c1)
        + f"{9000:064x}"
        + f"{90:064x}"
        + _address_word("0x" + "00" * 20)
    )
    tx_hash = "0x" + "aa" * 32
    block_hash = "0x" + "bb" * 32

    trace_line = {
        "tx": tx_hash,
        "source_event": {"B": 100, "txIndex": 2},
        "request_result": {
            "method": "debug_traceTransaction",
            "request_sha256": "1" * 64,
            "response_sha256": "2" * 64,
            "response": {
                "result": {
                    "type": "CALL",
                    "to": POOL_MANAGER,
                    "input": SWAP_SELECTOR + raw_key + "00" * 96,
                    "output": "0x" + "00" * 32 + "00" * 32,
                }
            }
        }
    }
    receipt_line = {
        "tx": tx_hash,
        "request_result": {
            "method": "eth_getTransactionReceipt",
            "response": {
                "result": {
                    "blockNumber": "0x64",
                    "blockHash": block_hash,
                    "transactionIndex": "0x2",
                }
            }
        }
    }

    trace_file = tmp_path / "trace_raw.jsonl"
    with trace_file.open("w") as f:
        f.write(json.dumps(trace_line) + "\n")
        f.write(json.dumps(receipt_line) + "\n")

    out_file = tmp_path / "bound.jsonl"
    ledger_file = tmp_path / "ledger.jsonl"

    res = bind_pools(trace_file, canon_file, out_file, ledger_file)
    assert res["total_bindings"] == 2
    assert res["canonical_bindings"] == 1
    assert res["trace_bindings"] == 1

    lines = [json.loads(x) for x in out_file.read_text().splitlines()]
    by_pid = {r["pool_id"]: r for r in lines}
    assert canon_pid in by_pid
    trace_pid = "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"
    assert trace_pid in by_pid
    assert by_pid[trace_pid]["binding_source"] == "TRACE_POOLKEY_KECCAK"
    assert by_pid[trace_pid]["canonical_status"] == "VERIFIED"
    assert by_pid[trace_pid]["currency0"] == c0
    assert by_pid[trace_pid]["currency1"] == c1
    assert by_pid[trace_pid]["fee_raw"] == 9000
    assert by_pid[trace_pid]["tick_spacing"] == 90
    assert by_pid[trace_pid]["block_number"] == 100
    assert by_pid[trace_pid]["block_hash"] == block_hash
