import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_rebuild_initialize import rebuild
from lh1_v4_initialize import TOPIC0


def _word(v):
    return f"{v % (1 << 256):064x}"


def test_rebuild_uses_raw_log_response_not_stale_parsed_rows(tmp_path):
    pool = "0x" + "11" * 32
    log = {"removed": False, "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
           "topics": [TOPIC0, pool, "0x" + _word(1), "0x" + _word(2)],
           "data": "0x" + _word(50000) + _word(500) + _word(0) + _word(1 << 96) + _word(0),
           "blockNumber": "0x10", "transactionIndex": "0x2", "logIndex": "0x3",
           "blockHash": "0x" + "22" * 32, "transactionHash": "0x" + "33" * 32}
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"kind": "getLogs", "from": 0, "to": 10,
                                  "request_sha256": "req", "response_sha256": "resp",
                                  "response": json.dumps({"jsonrpc": "2.0", "id": 1, "result": [log]})}) + "\n")
    out = tmp_path / "reparsed.jsonl"
    result = rebuild(ledger, [pool], out)
    row = json.loads(out.read_text())
    assert result["pool_bindings"] == 1
    assert row["tick_spacing"] == 500 and row["hooks"] == "0x" + "00" * 20
    assert row["transaction_index"] == 2 and row["source_response_sha256"] == "resp"
