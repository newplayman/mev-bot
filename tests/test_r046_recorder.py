import gzip
import json
import time
from pathlib import Path

import pytest

from scripts.liq_wsnet.r046_recorder import R046Recorder, RecorderStop


def event(seq=10, ordinal=0):
    return {"seq": seq, "ordinal": ordinal, "recv_wall_ns": 1_800_000_000_000_000_000,
            "recv_monotonic_ns": 55, "tx_hash": "0x" + "11" * 32,
            "from": "0x" + "22" * 20, "to": "0x" + "33" * 20,
            "selector": "0xaabbccdd", "calldata_length": 68,
            "calldata": "must not be persisted", "key": "must not be persisted"}


def run_dir():
    root = Path("out/r046/fake")
    root.mkdir(parents=True, exist_ok=True)
    return root / f"case-{len(list(root.iterdir()))}"


def test_metadata_only_same_frame_order_and_fake_fifty():
    recorder = R046Recorder(run_dir(), min_free_bytes=0, max_bytes=2_000_000_000)
    for i in range(50):
        seq = 10 + i // 5
        if i % 5 == 0: recorder.heartbeat(seq)
        recorder.accept(event(seq, i % 5))
    recorder.close()
    rows = [json.loads(line) for path in sorted(recorder.out.glob("*.gz")) for line in gzip.open(path, "rt")]
    assert len(rows) == 50
    assert "calldata" not in rows[0] and "key" not in rows[0]
    assert rows[0]["recv_monotonic_ns"] == 55 and rows[1]["recv_monotonic_ns"] == 55
    assert recorder.events.qsize() == 50


@pytest.mark.parametrize("mutation,reason", [
    (lambda x: x.update(**{"from": "UNKNOWN"}), "invalid transaction identity"),
    (lambda x: x.pop("recv_wall_ns"), "missing transaction/timing field"),
])
def test_fail_closed_unknown(mutation, reason):
    recorder = R046Recorder(run_dir(), min_free_bytes=0)
    recorder.heartbeat(10)
    recorder.accept(event())
    bad = event(10, 1)
    mutation(bad)
    with pytest.raises(RecorderStop, match=reason):
        recorder.accept(bad)


def test_queue_overflow_and_budget_stop():
    recorder = R046Recorder(run_dir(), min_free_bytes=0, queue_size=1)
    recorder.heartbeat(10)
    recorder.accept(event())
    with pytest.raises(RecorderStop, match="queue overflow"):
        recorder.accept(event(10, 1))
    capped = R046Recorder(run_dir(), min_free_bytes=0, max_bytes=1)
    with pytest.raises(RecorderStop, match="2GB run cap"):
        capped.heartbeat(10)
        capped.accept(event())


def test_heartbeat_gap_is_detected_even_when_gap_has_no_transaction():
    recorder = R046Recorder(run_dir(), min_free_bytes=0)
    recorder.heartbeat(10)
    recorder.heartbeat(12)
    assert recorder.gap_count == 1 and recorder.last_frame_seq == 12
    gap = json.loads((recorder.out / "r046-gap-journal.jsonl").read_text())
    assert gap["reason"] == "sequence_gap_or_duplicate"
    assert (gap["previous_seq"], gap["observed_seq"]) == (10, 12)
    recorder.close()


def test_empty_selector_and_contract_creation_are_explicitly_accepted():
    recorder = R046Recorder(run_dir(), min_free_bytes=0)
    recorder.heartbeat(10)
    create = event()
    create.update({"to": None, "selector": "0x", "calldata_length": 0,
                   "tx_type_evidence": "contract_creation_signed_tx"})
    row = recorder.accept(create)
    assert row["selector"] == "0x" and row["to"] is None
    recorder.close()


def test_unsupported_transaction_metadata_is_persisted_and_recording_continues():
    recorder = R046Recorder(run_dir(), min_free_bytes=0)
    recorder.heartbeat(10)
    item = {"seq": 10, "ordinal": 0, "recv_wall_ns": 1_800_000_000_000_000_000,
            "recv_monotonic_ns": 55, "tx_hash": "0x" + "ab" * 32,
            "raw_type_byte": 0x4E,
            "tx_type_evidence": "unsupported_or_invalid_type_0x4e", "tx_length": 51,
            "error_class": "rlp_trailing_data: trailing RLP data"}
    recorder.record_unknown(item)
    row = json.loads((recorder.out / "r046-unknown-transactions.jsonl").read_text())
    assert row == {**item, "decode_status": "UNKNOWN"}
    assert "raw_tx" not in row and "calldata" not in row
    assert recorder.unknown_count == 1 and recorder.transaction_seen_count == 1
    assert recorder.transaction_count == 0 and not recorder.closed
    next_event = event(10, 1)
    recorder.accept(next_event)
    assert recorder.transaction_seen_count == 2 and recorder.transaction_count == 1
    recorder.close()


def test_hash_and_from_recovery_fixture_is_in_memory_only():
    from eth_account import Account
    from eth_utils import keccak
    from scripts.liq_wsnet.r046_runtime import recover_sender
    fixture_key = bytes.fromhex("01" * 32)
    signed = Account.sign_transaction({"nonce": 0, "gasPrice": 1, "gas": 21000,
                                       "to": "0x" + "33" * 20, "value": 0, "chainId": 4663}, fixture_key)
    raw = bytes(signed.raw_transaction)
    digest = "0x" + keccak(raw).hex()
    assert recover_sender("0x" + raw.hex(), digest) == Account.from_key(fixture_key).address.lower()


def test_fake_single_reader_receiver_writer_pipeline_records_fifty(tmp_path):
    import socket
    import threading
    import time
    from eth_account import Account
    from eth_utils import keccak
    from scripts.liq_wsnet.r046_runtime import read_sidecar

    fixture_key = bytes.fromhex("02" * 32)
    signed = Account.sign_transaction({"nonce": 0, "gasPrice": 1, "gas": 21000,
                                       "to": "0x" + "44" * 20, "value": 0, "chainId": 4663}, fixture_key)
    raw_tx = "0x" + bytes(signed.raw_transaction).hex()
    digest = "0x" + keccak(bytes.fromhex(raw_tx[2:])).hex()
    client, peer = socket.socketpair()
    q, failure, stopped = __import__("queue").Queue(maxsize=128), [], threading.Event()
    reader = threading.Thread(target=read_sidecar, args=(client, q, failure, stopped),
                              kwargs={"check_clock_freshness": False}, daemon=True)
    reader.start()
    recorder = R046Recorder(tmp_path / "pipeline", min_free_bytes=0, queue_size=64)
    for seq in range(50):
        wall, mono = time.time_ns() + seq * 100_000, time.monotonic_ns() + seq * 100_000
        heartbeat = {"protocol_version": 1, "kind": "heartbeat", "seq": seq, "recv_wall_ns": wall,
                     "recv_monotonic_ns": mono, "decode_monotonic_ns": mono + 1}
        event_row = {"protocol_version": 1, "kind": "event", "seq": seq, "ordinal": 0, "tx_hash": digest,
                     "to": "0x" + "44" * 20, "selector": "0x", "calldata_length": 0,
                     "tx_type_evidence": "signed_tx_type_2", "raw_tx": raw_tx,
                     "recv_wall_ns": wall, "recv_monotonic_ns": mono, "decode_monotonic_ns": mono + 1}
        peer.sendall((json.dumps(heartbeat) + "\n" + json.dumps(event_row) + "\n").encode())
    for _ in range(100):
        if q.qsize() == 100: break
        time.sleep(.01)
    for _ in range(100):
        kind, seq, row = q.get(timeout=1)
        if kind == "heartbeat": recorder.heartbeat(seq)
        else:
            row.pop("kind")
            recorder.accept(row)
    stopped.set(); client.close(); peer.close(); reader.join(1); recorder.close()
    rows = [json.loads(line) for p in (tmp_path / "pipeline").glob("*.gz") for line in gzip.open(p, "rt")]
    assert not failure and len(rows) == 50 and recorder.feed_message_count == 50
    assert rows[0]["from"] == Account.from_key(fixture_key).address.lower()
    assert "raw_tx" not in rows[0] and "calldata" not in rows[0]


def test_receiver_stops_on_wall_mono_clock_discontinuity():
    import socket
    import threading
    import time
    from scripts.liq_wsnet.r046_runtime import read_sidecar
    client, peer = socket.socketpair()
    q, failure, stopped = __import__("queue").Queue(maxsize=8), [], threading.Event()
    reader = threading.Thread(target=read_sidecar, args=(client, q, failure, stopped),
                              kwargs={"check_clock_freshness": False}, daemon=True)
    reader.start()
    base = {"protocol_version": 1, "kind": "heartbeat", "recv_monotonic_ns": 1_000_000_000,
            "decode_monotonic_ns": 1_000_000_001}
    peer.sendall((json.dumps({**base, "seq": 1, "recv_wall_ns": 5_000_000_000}) + "\n" +
                   json.dumps({**base, "seq": 2, "recv_monotonic_ns": 2_000_000_000,
                               "recv_wall_ns": 9_000_000_001}) + "\n").encode())
    for _ in range(100):
        if failure: break
        time.sleep(.01)
    stopped.set(); client.close(); peer.close(); reader.join(1)
    assert failure and "clock discontinuity" in str(failure[0])


def test_sender_recovery_failure_is_queued_as_unknown_without_raw_bytes():
    import queue
    import socket
    import threading
    from eth_utils import keccak
    from scripts.liq_wsnet.r046_runtime import read_sidecar
    raw = bytes.fromhex("0201")
    row = {"protocol_version": 1, "kind": "event", "seq": 10, "ordinal": 0,
           "tx_hash": "0x" + keccak(bytes(raw)).hex(), "to": "0x" + "77" * 20,
           "selector": "0x", "calldata_length": 0, "tx_type_evidence": "signed_tx_type_2",
           "raw_tx": "0x" + raw.hex(), "recv_wall_ns": 1, "recv_monotonic_ns": 1}
    client, peer = socket.socketpair()
    q, failure, stopped = queue.Queue(maxsize=8), [], threading.Event()
    thread = threading.Thread(target=read_sidecar, args=(client, q, failure, stopped),
                              kwargs={"check_clock_freshness": False}, daemon=True)
    thread.start(); peer.sendall((json.dumps(row) + "\n").encode())
    item = q.get(timeout=2)
    stopped.set(); client.close(); peer.close(); thread.join(1)
    assert item[0] == "unknown" and item[2]["tx_hash"] == row["tx_hash"]
    assert item[2]["error_class"].startswith("sender_recovery_")
    assert item[2]["tx_length"] == len(raw) and "raw_tx" not in item[2] and "from" not in item[2]
    assert not failure


@pytest.mark.parametrize("wall_ns,mono_ns", [(1, 1), (time.time_ns() + 60_000_000_000, time.monotonic_ns())])
def test_receiver_stops_on_stale_or_future_receive_clock(wall_ns, mono_ns):
    import socket
    import threading
    import time
    from scripts.liq_wsnet.r046_runtime import read_sidecar
    client, peer = socket.socketpair()
    q, failure, stopped = __import__("queue").Queue(maxsize=8), [], threading.Event()
    reader = threading.Thread(target=read_sidecar, args=(client, q, failure, stopped), daemon=True)
    reader.start()
    row = {"protocol_version": 1, "kind": "heartbeat", "seq": 1, "recv_wall_ns": wall_ns,
           "recv_monotonic_ns": mono_ns, "decode_monotonic_ns": mono_ns}
    peer.sendall((json.dumps(row) + "\n").encode())
    for _ in range(100):
        if failure: break
        time.sleep(.01)
    stopped.set(); client.close(); peer.close(); reader.join(1)
    assert failure and "stale/future" in str(failure[0])
