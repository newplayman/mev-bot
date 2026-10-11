import fcntl
import json
import os
from pathlib import Path
from types import SimpleNamespace

from scripts.liq_wsnet import r046_runtime as runtime
from scripts.liq_wsnet.r046_recorder import R046Recorder


def _free_disk(path):
    return SimpleNamespace(total=10**10, used=10**8, free=10**10)


def test_five_fake_start_failures_log_gaps_and_hold_one_exclusive_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.shutil, "disk_usage", _free_disk)
    monkeypatch.setattr(runtime.time, "sleep", lambda _: None)
    monkeypatch.setattr(runtime, "R046Recorder", lambda out, queue_size: R046Recorder(
        out, queue_size=queue_size, min_free_bytes=0, disk_usage=_free_disk))
    lock = tmp_path / "feed.lock"
    attempts = []

    def fake_spawn(args, out, segment_no, lock_fd, deadline):
        probe = os.open(lock, os.O_RDWR)
        try:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                raise AssertionError("supervisor lock was not held")
            except BlockingIOError:
                pass
        finally:
            os.close(probe)
        attempts.append(segment_no)
        raise OSError("fake disconnect")

    monkeypatch.setattr(runtime, "_spawn_segment", fake_spawn)
    args = SimpleNamespace(out=str(tmp_path / "run"), lock_path=str(lock), duration_seconds=30,
                           queue_size=16, binary="offline-fake", registry="offline-registry", feed_url_env="NOT_READ")
    assert runtime.run(args) == 2
    summary = json.loads((Path(args.out) / "r046-run-summary.json").read_text())
    gaps = [json.loads(line) for line in (Path(args.out) / "r046-gap-journal.jsonl").read_text().splitlines()]
    assert attempts == [1, 2, 3, 4, 5]
    assert len(summary["failure_attempts"]) == 5 and "notify required" in summary["reason"]
    assert len(gaps) == 5 and all(g["reason"] == "sidecar_start_failure" for g in gaps)
    assert all(g["gap_end_monotonic_ns"] >= g["gap_start_monotonic_ns"] for g in gaps)
    verify = os.open(lock, os.O_RDWR)
    fcntl.flock(verify, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.close(verify)


def test_heartbeat_gap_is_journaled_but_unknown_tx_does_not_stop(tmp_path):
    rec = R046Recorder(tmp_path / "rec", min_free_bytes=0)
    rec.heartbeat(100)
    rec.heartbeat(102)
    assert rec.gap_count == 1
    gap = json.loads((rec.out / "r046-gap-journal.jsonl").read_text())
    assert gap["reason"] == "sequence_gap_or_duplicate" and gap["previous_seq"] == 100 and gap["observed_seq"] == 102
    item = {"seq":102,"ordinal":0,"recv_wall_ns":1_800_000_000_000_000_000,"recv_monotonic_ns":100,
            "tx_hash":"0x"+"cd"*32,"tx_type_evidence":"type_0x4e","raw_type_byte":78,"tx_length":51,
            "error_class":"rlp_trailing_data"}
    rec.record_unknown(item)
    assert rec.unknown_count == 1 and rec.transaction_count == 0 and not rec.closed
    rec.close()


def test_fake_failures_do_not_extend_the_outer_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.shutil, "disk_usage", _free_disk)
    monkeypatch.setattr(runtime, "MAX_DURATION_NS", 50_000_000)
    monkeypatch.setattr(runtime, "R046Recorder", lambda out, queue_size: R046Recorder(
        out, queue_size=queue_size, min_free_bytes=0, disk_usage=_free_disk))
    attempts = []

    def fake_spawn(args, out, segment_no, lock_fd, deadline):
        attempts.append(segment_no)
        runtime.time.sleep(0.03)
        raise OSError("fake disconnect before hard deadline")

    monkeypatch.setattr(runtime, "_spawn_segment", fake_spawn)
    args = SimpleNamespace(out=str(tmp_path / "deadline-run"), lock_path=str(tmp_path / "deadline.lock"),
                           duration_seconds=30, queue_size=8, binary="offline-fake", registry="unused",
                           feed_url_env="NOT_READ")
    started = runtime.time.monotonic()
    assert runtime.run(args) == 2
    elapsed = runtime.time.monotonic() - started
    summary = json.loads((Path(args.out) / "r046-run-summary.json").read_text())
    assert elapsed < 0.5
    assert len(attempts) <= 2
    assert summary["elapsed_ns"] <= 100_000_000
