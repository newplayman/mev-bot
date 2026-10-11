"""Offline safety and evidence-shape checks for the G024AB collector."""
import json
import hashlib
import io
from pathlib import Path

from tools.onchain_research import gen_g024ab_collector as c


def test_chain_ids_endpoints_and_runtime_topics():
    assert {k: v["chain_id"] for k, v in c.CHAINS.items()} == {"shibarium": 109, "pulsechain": 369, "evmos": 9001}
    assert c.TOPICS == ("0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
                        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67")
    assert all("key=" not in x["url"].lower() for x in c.CHAINS.values())


def test_swap_shape_requires_canonical_topic_and_payload_length():
    assert c.valid_swap({"topics": [c.TOPICS[0], "0x" + "0" * 64, "0x" + "0" * 64], "data": "0x" + "0" * 256})
    assert not c.valid_swap({"topics": [c.TOPICS[0], "0x" + "0" * 64], "data": "0x" + "0" * 256})
    assert not c.valid_swap({"topics": [c.V4_TOPIC, "0x" + "0" * 64, "0x" + "0" * 64], "data": "0x" + "0" * 384})


def test_candidate_requires_two_real_shape_valid_supported_logs():
    tx1 = "0x" + "1" * 64
    tx2 = "0x" + "2" * 64
    v2 = {"transactionHash": tx1, "topics": [c.TOPICS[0], "0x" + "0" * 64, "0x" + "0" * 64], "data": "0x" + "0" * 256}
    v2_second = {**v2, "topics": [c.TOPICS[0], "0x" + "1" * 64, "0x" + "2" * 64], "logIndex": "0x2"}
    one = {"transactionHash": tx2, "topics": [c.TOPICS[1], "0x" + "0" * 64, "0x" + "0" * 64], "data": "0x" + "0" * 320}
    by_tx, candidates = c.qualify_candidates([v2, one, v2_second])
    assert set(by_tx) == {tx1, tx2}
    assert candidates == [tx1]


def test_restart_counts_unique_dispatched_requests_and_global_429(tmp_path: Path):
    ledger = tmp_path / "ledger" / "shibarium.jsonl"; ledger.parent.mkdir()
    ledger.write_text("".join(json.dumps(row) + "\n" for row in [
        {"request_id": "shibarium-000001", "state": "dispatched"},
        {"request_id": "shibarium-000001", "state": "error", "status_code": 503},
        {"request_id": "shibarium-000002", "state": "dispatched"},
    ]))
    rpc = c.RPC("shibarium", tmp_path)
    assert rpc.count == 2 and rpc.seq == 2
    with (tmp_path / "ledger" / "evmos.jsonl").open("w") as f:
        f.write(json.dumps({"request_id": "evmos-1", "state": "error", "status_code": 429}) + "\n")
    assert c.RPC("pulsechain", tmp_path).halted is False
    assert c.GLOBAL_HALT is True


def test_rpc_persists_dispatch_then_hashed_response_without_network(tmp_path: Path, monkeypatch):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"jsonrpc":"2.0","result":"0x171"}'
    monkeypatch.setattr(c.urllib.request, "urlopen", lambda *a, **k: Response())
    c.GLOBAL_HALT = False; c.GLOBAL_LAST = 0.0
    rpc = c.RPC("shibarium", tmp_path)
    assert rpc.call("eth_chainId", []) == "0x171"
    ledger = [json.loads(x) for x in (tmp_path / "ledger/shibarium.jsonl").read_text().splitlines()]
    assert [x["state"] for x in ledger] == ["dispatched", "complete"]
    assert ledger[0]["request_id"] == ledger[1]["request_id"] == "shibarium-000001"
    assert ledger[1]["raw_sha256"] == hashlib.sha256(Response().read()).hexdigest()
    assert (tmp_path / ledger[1]["raw_path"]).read_bytes() == Response().read()


def test_candidate_selection_and_missing_fields_stay_unknown():
    assert c.candidate_top3_to([{"to": "0xB"}, {"to": "0xb"}, {"to": "0xa"}]) == ["0xb", "0xa"]
    # The collector passes only an observed hash when tx is absent; shared analyzer
    # must continue to report missing evidence rather than inferred economics.
    from tools.onchain_research.cycle_closure import analyze
    d = analyze({"hash": "0x01"}, {"transactionHash": "0x01", "status": "0x1", "logs": []})
    assert d["net_profit"] == "UNKNOWN" and d["bot_identity"] == "UNKNOWN"


def test_fee_failure_cost_is_unknown_without_complete_gas_evidence():
    assert c.quantity(None) is None
