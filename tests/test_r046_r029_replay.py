"""Full offline R029 hash/order replay against the frozen decoder oracle."""
import json
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest
from eth_account import Account
from tools import r029_offline_decoder as oracle
from scripts.liq_wsnet.r046_recorder import R046Recorder
from scripts.liq_wsnet.r046_runtime import recover_sender

RAW = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz")


def test_frozen_r029_all_hashes_type4_and_same_frame_order(tmp_path):
    binary = os.environ.get("R046_TEST_BINARY")
    if not binary:
        pytest.skip("set R046_TEST_BINARY to offline Rust sidecar build")
    if not RAW.is_file():
        pytest.skip("frozen R029 raw is not mounted")
    expected = {}
    types = {}
    for frame in oracle.stream_raw_gz_frames(RAW):
        for msg in frame.messages:
            if msg.sequence_number is None:
                continue
            for tx in msg.txs:
                key = (msg.sequence_number, tx.tx_index_in_msg)
                expected[key] = tx.tx_hash.lower()
                types[key] = tx.raw_bytes[0] if tx.raw_bytes[0] < 0x80 else 0

    (tmp_path / "registry.json").write_text('{"trusted_router_selectors":{}}')
    config = tmp_path / "replay.json"
    sock_path = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp") / f"r046-r029-{os.getpid()}.sock"
    config.write_text(json.dumps({"command": "replay", "input": str(RAW), "registry": str(tmp_path / "registry.json"),
                                  "socket_path": str(sock_path), "lock_path": str(tmp_path / "lock"), "record_only": True,
                                  "output": str(tmp_path / "summary.json")}))
    child = subprocess.Popen([binary, "--config", str(config)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    deadline = time.monotonic() + 10
    while True:
        try:
            client.connect(str(sock_path)); break
        except OSError:
            if child.poll() is not None or time.monotonic() >= deadline:
                pytest.fail("offline R029 sidecar did not open its local socket")
            time.sleep(.01)
    stream = client.makefile("rb")
    got = {}
    heartbeat_seqs = []
    active_heartbeat = None
    type4_seen = 0
    unknown_seen = []
    recorder = R046Recorder(tmp_path / "real-r029-recorder", min_free_bytes=0)
    target_unknown_seq = next(seq for (seq, _), tx_type in types.items() if tx_type == 0x4E)
    capture_through_unknown = False
    continue_after_unknown = False
    while True:
        line = stream.readline()
        if not line:
            break
        row = json.loads(line)
        if row["kind"] == "heartbeat":
            heartbeat_seqs.append(row["seq"])
            active_heartbeat = row["seq"]
            recorder.heartbeat(row["seq"])
            if row["seq"] == target_unknown_seq or continue_after_unknown:
                capture_through_unknown = True
        elif row["kind"] in ("event", "unknown"):
            assert active_heartbeat == row["seq"]
            key = (row["seq"], row["ordinal"])
            got[key] = row["tx_hash"].lower()
            if types.get(key) == 4:
                assert row["kind"] == "event"
                assert row["tx_type_evidence"] == "signed_tx_type_4"
                assert Account.recover_transaction(bytes.fromhex(row["raw_tx"][2:]))
                type4_seen += 1
            if row["kind"] == "unknown":
                unknown_seen.append({k: row[k] for k in ("seq", "ordinal", "tx_hash", "tx_type_evidence", "tx_length", "error_class")})
                assert "raw_tx" not in row
                recorder.record_unknown(row)
                if capture_through_unknown:
                    continue_after_unknown = True
            elif row["seq"] == target_unknown_seq or capture_through_unknown:
                raw_tx = row.pop("raw_tx")
                row["from"] = recover_sender(raw_tx, row["tx_hash"])
                recorder.accept(row)
                # This replay harness is the bounded queue consumer, as in the runtime.
                recorder.events.get_nowait()
                recorder.events.task_done()
                if continue_after_unknown:
                    capture_through_unknown = False
                    continue_after_unknown = False
        elif row["kind"] == "end":
            break
    client.close()
    out, err = child.communicate(timeout=10)
    recorder.close()
    assert child.returncode == 0, (out[-1000:], err[-1000:])
    assert len(expected) == 82_818
    assert got == expected
    assert type4_seen == 178
    assert len(unknown_seen) == 1
    assert unknown_seen[0]["tx_type_evidence"] == "unsupported_or_invalid_type_0x4e"
    assert unknown_seen[0]["seq"] == 84_471_179
    assert len(heartbeat_seqs) == 17_478  # R029 contains 31 confirmation-only frames without sequencer messages.
    assert set(expected_seq for expected_seq, _ in expected).issubset(set(heartbeat_seqs))
    assert recorder.transaction_seen_count == recorder.transaction_count + 1
    assert recorder.unknown_count == 1
    assert recorder.transaction_count >= 1
    assert recorder.feed_message_count == 17_478 and recorder.closed
    print({"oracle_tx_count": len(expected), "sidecar_tx_count": len(got),
           "hash_mismatch_count": sum(got.get(k) != v for k, v in expected.items()),
           "type4_recovered_count": type4_seen, "unsupported_unknown_count": len(unknown_seen),
           "unsupported_metadata": unknown_seen[0], "sequencer_message_heartbeat_count": len(heartbeat_seqs),
           "confirmation_only_frame_count": 31, "recorder_seen": recorder.transaction_seen_count,
           "recorder_decoded": recorder.transaction_count, "recorder_unknown": recorder.unknown_count})
    assert child.returncode == 0
