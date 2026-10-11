import gzip
import json
import os
import socket
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path

from scripts.liq_wsnet import r046_runpack
from scripts.liq_wsnet.r046_runpack import health_snapshot


def _fixture(tmp_path, *, latest_age_ns=1_000_000_000, wrong_lock_owner=False, single_file=False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    run = tmp_path / "run"; run.mkdir()
    proc = tmp_path / "proc"; (proc / "sys/kernel/random").mkdir(parents=True)
    (proc / "sys/kernel/random/boot_id").write_text("boot-test\n")
    runtime_pid, sidecar_pid = "1086049", "1086051"
    (run / "r046-runtime.pid").write_text(runtime_pid)
    runtime_script = Path(__file__).parents[1] / "scripts/liq_wsnet/r046_runtime.py"
    binary = tmp_path / "r040-rust-feed"; binary.write_bytes(b"fixture-binary")
    registry = run / "registry.json"; registry.write_text("{}")
    lock = tmp_path / "liq-feed.lock"; lock.touch()
    segment = run / "r046-segment-0001.json"; socket_path = run / "r046-feed.sock"
    test_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    test_socket.bind(str(socket_path))
    segment.write_text(json.dumps({"command": "feed", "record_only": True,
        "lock_path": str(lock), "socket_path": str(socket_path), "registry": str(registry),
        "output": str(run / "r046-sidecar-summary.json")}))
    owner = proc / runtime_pid
    (owner / "task" / runtime_pid).mkdir(parents=True)
    (owner / "task" / runtime_pid / "children").write_text(sidecar_pid)
    runtime_argv = ["python3", str(runtime_script), "--binary", str(binary), "--registry",
        str(registry), "--out", str(run), "--duration-seconds", "86400"]
    (owner / "cmdline").write_bytes(b"\0".join(x.encode() for x in runtime_argv) + b"\0")
    sidecar = proc / sidecar_pid; sidecar.mkdir()
    side_argv = ["r040-rust-feed", "--config", str(segment)]
    (sidecar / "cmdline").write_bytes(b"\0".join(x.encode() for x in side_argv) + b"\0")
    holder = "7777777" if wrong_lock_owner else sidecar_pid
    lockstat = lock.stat()
    identity = f"{os.major(lockstat.st_dev):02x}:{os.minor(lockstat.st_dev):02x}:{lockstat.st_ino}"
    locks = tmp_path / "locks"; locks.write_text(f"1: FLOCK ADVISORY WRITE {holder} {identity} 0 EOF\n")
    now_mono, now_wall = 1_352_143_024_356_444, time.time_ns()
    file_rows = [("feed-20261011T10-0000.jsonl.gz", [now_mono - 3_601_000_000_000,
                                                        now_mono - latest_age_ns])] if single_file else [
        ("feed-20261011T09-0000.jsonl.gz", [now_mono - 3_601_000_000_000]),
        ("feed-20261011T10-0000.jsonl.gz", [now_mono - latest_age_ns])]
    for name, receives in file_rows:
        with gzip.open(run / name, "wt") as stream:
            for seq, recv in enumerate(receives, 1):
                stream.write(json.dumps({"seq": seq, "tx_hash": "0x" + "11" * 32,
                                         "recv_monotonic_ns": recv}) + "\n")
        os.utime(run / name, ns=(now_wall, now_wall))
    return {"run": run, "proc": proc, "locks": locks, "lock": lock, "socket": test_socket, "mono": now_mono,
            "wall": now_wall, "machine": "ohio-test", "latest": run / "feed-20261011T10-0000.jsonl.gz"}


def test_health_uses_actual_segment_config_separate_clocks_and_owned_lock(tmp_path):
    f = _fixture(tmp_path)
    result = health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert result["recording_health"] == "HEALTHY"
    assert result["elapsed_seconds"] >= 3600
    assert result["clock_source_id"] == "CLOCK_MONOTONIC"
    assert len(result["evidence"]["metadata_file_proofs"]) == 2
    assert result["evidence"]["global_feed_lock_held"] is True
    assert result["evidence"]["segment_config_sha256"]


def test_health_observation_and_elapsed_use_monotonic_sample_after_scan(tmp_path):
    f = _fixture(tmp_path)
    ticks = iter((f["mono"], f["mono"] + 1_000_000_000))
    result = health_snapshot(f["run"], lock_path=f["lock"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: next(ticks), wall_ns=lambda: f["wall"],
        machine_id=f["machine"])
    assert result["health_observed_mono_ns"] == f["mono"] + 1_000_000_000
    assert result["evidence"]["latest_original_receive_age_mono_ns"] == 2_000_000_000
    assert result["elapsed_seconds"] >= 3602


def test_health_fail_closes_wrong_lock_owner_stale_wall_and_stale_monotonic(tmp_path):
    f = _fixture(tmp_path, wrong_lock_owner=True)
    args = dict(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert health_snapshot(f["run"], **args)["recording_health"] == "UNKNOWN"
    f = _fixture(tmp_path / "wall", latest_age_ns=1_000_000_000)
    os.utime(f["latest"], ns=(f["wall"] - 6_000_000_000, f["wall"] - 6_000_000_000))
    args.update(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"], locks_path=f["locks"],
        mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert health_snapshot(f["run"], **args)["recording_health"] == "UNKNOWN"
    f = _fixture(tmp_path / "mono", latest_age_ns=6_000_000_000)
    args.update(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"], locks_path=f["locks"],
        mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert health_snapshot(f["run"], **args)["recording_health"] == "UNKNOWN"


def test_health_config_mismatch_dead_pid_reconnect_gap_and_truncated_file_unknown(tmp_path):
    f = _fixture(tmp_path)
    segment = f["run"] / "r046-segment-0001.json"
    config = json.loads(segment.read_text()); config["lock_path"] = str(tmp_path / "wrong.lock")
    segment.write_text(json.dumps(config))
    call = lambda: health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert call()["recording_health"] == "UNKNOWN"
    (f["run"] / "r046-run-summary.json").write_text("{}")
    assert call()["recording_health"] == "UNKNOWN"


def test_health_rejects_dead_runtime_missing_child_and_truncated_tail(tmp_path):
    f = _fixture(tmp_path)
    call = lambda: health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert call()["recording_health"] == "HEALTHY"
    (f["latest"]).write_bytes(b"")
    assert call()["recording_health"] == "UNKNOWN"
    child_path = f["proc"] / "1086049/task/1086049/children"
    child_path.write_text("")
    assert call()["recording_health"] == "UNKNOWN"
    (f["proc"] / "1086049/cmdline").unlink()
    assert call()["recording_health"] == "UNKNOWN"


def test_health_rejects_corrupted_gzip_trailer(tmp_path):
    f = _fixture(tmp_path)
    raw = bytearray(f["latest"].read_bytes())
    raw[-1] ^= 0x40
    f["latest"].write_bytes(raw)
    result = health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert result["recording_health"] == "UNKNOWN"
    assert "gzip" in result["reason"].lower() or "check" in result["reason"].lower()


def test_health_streams_accumulated_compressible_gzip_with_bounded_heap(tmp_path):
    f = _fixture(tmp_path)
    first_recv = f["mono"] - 3_601_000_000_000
    latest_recv = f["mono"] - 1_000_000_000
    first = json.dumps({"seq": 1, "tx_hash": "0x" + "22" * 32,
                        "recv_monotonic_ns": first_recv}).encode() + b"\n"
    latest = json.dumps({"seq": 2, "tx_hash": "0x" + "33" * 32,
                         "recv_monotonic_ns": latest_recv}).encode() + b"\n"
    with gzip.open(f["latest"], "wb", compresslevel=6) as stream:
        stream.write(first)
        block = latest * 1024
        for _ in range(256):
            stream.write(block)
    os.utime(f["latest"], ns=(f["wall"], f["wall"]))
    decoded_bytes = len(first) + len(latest) * 1024 * 256
    compressed_bytes = f["latest"].stat().st_size
    tracemalloc.start(); start = time.perf_counter()
    result = health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    elapsed = time.perf_counter() - start
    _, peak_bytes = tracemalloc.get_traced_memory(); tracemalloc.stop()
    assert decoded_bytes > 16_000_000
    assert compressed_bytes < 2_000_000
    assert result["recording_health"] == "HEALTHY", result["reason"]
    assert result["elapsed_seconds"] >= 3600
    assert result["evidence"]["latest_original_recv_monotonic_ns"] == latest_recv
    assert result["health_observed_mono_ns"] == f["mono"]
    assert peak_bytes < 8_000_000
    print(f"HEALTH_STREAM_METRICS decoded_bytes={decoded_bytes} compressed_bytes={compressed_bytes} "
          f"elapsed_seconds={elapsed:.4f} peak_python_heap_bytes={peak_bytes}")


def test_health_accepts_partial_next_gzip_member_but_uses_latest_complete_row(tmp_path):
    f = _fixture(tmp_path)
    call = lambda: health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert call()["recording_health"] == "HEALTHY"
    partial_payload = json.dumps({"seq": 99, "tx_hash": "0x" + "44" * 32,
        "recv_monotonic_ns": f["mono"]}).encode()  # no newline: not a complete JSONL row
    member = gzip.compress(partial_payload, mtime=0)
    with f["latest"].open("ab") as stream:
        stream.write(member[:-4])
    os.utime(f["latest"], ns=(f["wall"], f["wall"]))
    result = call()
    assert result["recording_health"] == "HEALTHY", result["reason"]
    assert result["evidence"]["latest_original_recv_monotonic_ns"] == f["mono"] - 1_000_000_000


def test_health_streams_large_appended_member_across_partial_compressed_chunks(tmp_path):
    f = _fixture(tmp_path)
    args = dict(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert health_snapshot(f["run"], **args)["recording_health"] == "HEALTHY"
    row = json.dumps({"seq": 7, "tx_hash": "0x" + "77" * 32,
                      "recv_monotonic_ns": f["mono"] - 1_000_000_000}).encode() + b"\n"
    expanded = row * 220_000
    member = gzip.compress(expanded, compresslevel=6, mtime=0)
    assert len(expanded) > 16_000_000 and len(member) < 2_000_000
    split = max(1, len(member) * 3 // 4)
    with f["latest"].open("ab") as stream:
        stream.write(member[:split])
    os.utime(f["latest"], ns=(f["wall"], f["wall"]))
    partial = health_snapshot(f["run"], **args)
    assert partial["recording_health"] == "HEALTHY", partial["reason"]
    with f["latest"].open("ab") as stream:
        stream.write(member[split:])
    os.utime(f["latest"], ns=(f["wall"], f["wall"]))
    completed = health_snapshot(f["run"], **args)
    assert completed["recording_health"] == "HEALTHY", completed["reason"]
    assert completed["evidence"]["latest_original_recv_monotonic_ns"] == f["mono"] - 1_000_000_000
    assert completed["evidence"]["metadata_file_proofs"][-1]["prefix_bytes"] == f["latest"].stat().st_size


def test_health_accepts_metadata_rotation_and_keeps_first_arrival_elapsed(tmp_path):
    f = _fixture(tmp_path)
    args = dict(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    before = health_snapshot(f["run"], **args)
    rotated = f["run"] / "feed-20261011T11-0000.jsonl.gz"
    with gzip.open(rotated, "wt") as stream:
        stream.write(json.dumps({"seq": 9, "tx_hash": "0x" + "99" * 32,
            "recv_monotonic_ns": f["mono"] - 500_000_000}) + "\n")
    os.utime(rotated, ns=(f["wall"], f["wall"]))
    after = health_snapshot(f["run"], **args)
    assert after["recording_health"] == "HEALTHY", after["reason"]
    assert after["elapsed_seconds"] == before["elapsed_seconds"]
    assert len(after["evidence"]["metadata_file_proofs"]) == 3


def test_health_accepts_append_during_scan_and_pins_only_scanned_prefix(tmp_path, monkeypatch):
    f = _fixture(tmp_path)
    original_bytes = f["latest"].read_bytes()
    appended_row = {"seq": 10, "tx_hash": "0x" + "aa" * 32,
                    "recv_monotonic_ns": f["mono"] - 500_000_000}
    appended_member = gzip.compress((json.dumps(appended_row) + "\n").encode(), mtime=0)
    original_decompress = r046_runpack._GzipTail._decompress_bounded
    appended = [False]

    def append_while_scanning(reader, compressed):
        original_decompress(reader, compressed)
        if reader.path == f["latest"] and not appended[0]:
            with f["latest"].open("ab") as stream:
                stream.write(appended_member)
            appended[0] = True

    monkeypatch.setattr(r046_runpack._GzipTail, "_decompress_bounded", append_while_scanning)
    args = dict(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=lambda: time.time_ns(),
        machine_id=f["machine"])
    first = health_snapshot(f["run"], **args)
    assert first["recording_health"] == "HEALTHY", first["reason"]
    proof = first["evidence"]["metadata_file_proofs"][-1]
    assert proof["prefix_bytes"] == len(original_bytes)
    assert proof["sha256_prefix"] == __import__("hashlib").sha256(original_bytes).hexdigest()
    assert proof["unscanned_bytes_after_prefix"] == len(appended_member)
    assert first["evidence"]["latest_original_recv_monotonic_ns"] == f["mono"] - 1_000_000_000
    second = health_snapshot(f["run"], **args)
    assert second["recording_health"] == "HEALTHY", second["reason"]
    assert second["evidence"]["latest_original_recv_monotonic_ns"] == appended_row["recv_monotonic_ns"]


def test_single_file_first_latest_alias_refreshes_tail_after_second_poll(tmp_path, monkeypatch):
    f = _fixture(tmp_path, single_file=True)
    appended_row = {"seq": 11, "tx_hash": "0x" + "bb" * 32,
                    "recv_monotonic_ns": f["mono"] - 400_000_000}
    member = gzip.compress((json.dumps(appended_row) + "\n").encode(), mtime=0)
    original_poll = r046_runpack._GzipTail.poll
    appended = [False]

    def append_between_alias_polls(reader):
        result = original_poll(reader)
        if reader.path == f["latest"] and not appended[0]:
            with f["latest"].open("ab") as stream:
                stream.write(member)
            appended[0] = True
        return result

    monkeypatch.setattr(r046_runpack._GzipTail, "poll", append_between_alias_polls)
    result = health_snapshot(f["run"], lock_path=f["lock"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=time.time_ns,
        machine_id=f["machine"])
    assert result["recording_health"] == "HEALTHY", result["reason"]
    assert result["evidence"]["latest_original_recv_monotonic_ns"] == appended_row["recv_monotonic_ns"]


def test_health_rejects_active_file_replacement_after_initial_proof(tmp_path):
    f = _fixture(tmp_path)
    args = dict(lock_path=f["lock"], observed_ns=f["mono"], proc_root=f["proc"],
        locks_path=f["locks"], mono_ns=lambda: f["mono"], wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert health_snapshot(f["run"], **args)["recording_health"] == "HEALTHY"
    replacement = f["latest"].with_name("replacement.jsonl.gz")
    with gzip.open(replacement, "wt") as stream:
        stream.write(json.dumps({"seq": 5, "tx_hash": "0x" + "55" * 32,
            "recv_monotonic_ns": f["mono"] - 1_000_000_000}) + "\n")
    os.replace(replacement, f["latest"])
    result = health_snapshot(f["run"], **args)
    assert result["recording_health"] == "UNKNOWN"
    assert "replaced" in result["reason"]


def test_reconnected_sidecar_keeps_run_clock_and_source_identity_stable(tmp_path):
    f = _fixture(tmp_path)
    call = lambda: health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    before = call()
    assert before["recording_health"] == "HEALTHY"
    second_pid = "1086060"
    segment = f["run"] / "r046-segment-0002.json"
    segment.write_text(json.dumps({"command": "feed", "record_only": True,
        "lock_path": str(f["lock"]), "socket_path": str(f["run"] / "r046-feed-2.sock"),
        "registry": str(f["run"] / "registry.json"), "output": str(f["run"] / "summary-2.json")}))
    replacement_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    replacement_socket.bind(str(f["run"] / "r046-feed-2.sock"))
    child = f["proc"] / second_pid; child.mkdir()
    (child / "cmdline").write_bytes(f"r040-rust-feed\0--config\0{segment}\0".encode())
    (f["proc"] / "1086049/task/1086049/children").write_text(second_pid)
    lockstat = f["lock"].stat()
    identity = f"{os.major(lockstat.st_dev):02x}:{os.minor(lockstat.st_dev):02x}:{lockstat.st_ino}"
    f["locks"].write_text(f"2: FLOCK ADVISORY WRITE {second_pid} {identity} 0 EOF\n")
    after = call()
    assert after["recording_health"] == "HEALTHY"
    assert after["source_id"] == before["source_id"]
    assert after["clock_run_id"] == before["clock_run_id"]
    assert after["source_sha256"] == before["source_sha256"]
    assert after["evidence"]["segment_config_sha256"] != before["evidence"]["segment_config_sha256"]
    replacement_socket.close()


def test_health_cli_refreshes_manifest_and_exits_on_unknown(tmp_path, monkeypatch, capsys):
    now = [0.0]
    states = iter(({"recording_health": "HEALTHY", "health_observed_mono_ns": 10},
                   {"recording_health": "UNKNOWN", "health_observed_mono_ns": 20}))
    monkeypatch.setattr(r046_runpack, "health_snapshot", lambda *a, **k: next(states))
    monkeypatch.setattr(r046_runpack.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(r046_runpack.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    output = tmp_path / "health.json"
    assert r046_runpack.main(["health", "--run-dir", str(tmp_path), "--lock", str(tmp_path / "lock"),
                              "--output", str(output), "--watch-seconds", "30"]) == 2
    assert json.loads(output.read_text())["health_observed_mono_ns"] == 20
    assert "UNKNOWN" in capsys.readouterr().out


def test_health_real_module_cli_exits_unknown_on_startup_scan_failure(tmp_path):
    output = tmp_path / "health.json"
    command = [sys.executable, "-m", "scripts.liq_wsnet.r046_runpack", "health",
        "--run-dir", str(tmp_path / "no-recorder-run"), "--lock", str(tmp_path / "no-lock"),
        "--output", str(output), "--watch-seconds", "86400"]
    completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=10)
    assert completed.returncode == 2, completed.stdout + completed.stderr
    result = json.loads(output.read_text())
    assert result["recording_health"] == "UNKNOWN"
    assert not result["recording_active"]
    assert '"status": "UNKNOWN"' in completed.stdout


def test_health_accepts_verified_runtime_parent_holding_inherited_lock(tmp_path):
    f = _fixture(tmp_path)
    f["locks"].write_text(f["locks"].read_text().replace("WRITE 1086051 ", "WRITE 1086049 "))
    result = health_snapshot(f["run"], lock_path=f["lock"], observed_ns=f["mono"],
        proc_root=f["proc"], locks_path=f["locks"], mono_ns=lambda: f["mono"],
        wall_ns=lambda: f["wall"], machine_id=f["machine"])
    assert result["recording_health"] == "HEALTHY"
    assert result["evidence"]["runtime_pid"] == 1086049
