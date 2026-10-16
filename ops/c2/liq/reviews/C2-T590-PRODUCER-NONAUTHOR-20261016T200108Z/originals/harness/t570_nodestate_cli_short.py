#!/usr/bin/env python3
"""T570 full CLI loopback: local mocks only, NODESTATE receipts, FULLEXEC=0."""
import json
import os
import socket
import subprocess
import sys
import time

ROOT = "/data2/t570-nodestate-real-output-narrow-20261016T184234Z"
OLD = "/data2/t551-lb-20261016T173029Z"
UNIVERSE = OLD + "/universe-fixtures/r2real-chain-v31c"
RUN = ROOT + "/out/nodestate-cli-002"
WORK = ROOT + "/w1"
LEDGER = ROOT + "/l1"
BIN = ROOT + "/package/g2-live-shadow-x86_64"
MANIFEST = OLD + "/manifests/stagec-shadow-main.json"
MOCK = OLD + "/tools/live_mock_v6.py"
PORTS = {"relay": 19820, "rpc": 19821, "node_ws": 19822}


def open_new(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, "wb")


def assert_new(path):
    if os.path.exists(path):
        raise RuntimeError("refuse_existing_output:" + path)


def main():
    for p in (BIN, MANIFEST, MOCK, UNIVERSE + "/universe.json", UNIVERSE + "/evidence.jsonl", UNIVERSE + "/layouts.json", UNIVERSE + "/token-tax.json", UNIVERSE + "/chainstate.json"):
        if not os.path.isfile(p):
            raise RuntimeError("required_read_only_input_missing:" + p)
    for port in PORTS.values():
        probe = socket.socket()
        probe.bind(("127.0.0.1", port))
        probe.close()
    if os.path.exists(WORK) or os.path.exists(LEDGER):
        raise RuntimeError("refuse_existing_work_or_ledger_path")
    os.mkdir(RUN, 0o700)
    os.mkdir(LEDGER, 0o700)
    stats_path = RUN + "/mock-stats.json"
    strace_path = RUN + "/strace-network.txt"
    engine_out_path = RUN + "/engine.out"
    engine_err_path = RUN + "/engine.err"
    mock_log_path = RUN + "/mock.log"
    record_path = RUN + "/run-record.json"
    for p in (stats_path, strace_path, engine_out_path, engine_err_path, mock_log_path, record_path):
        assert_new(p)
    mock_argv = [
        "/usr/bin/python3", MOCK, "--manifest", MANIFEST,
        "--ws-port", str(PORTS["relay"]), "--rpc-port", str(PORTS["rpc"]),
        "--nodews-port", str(PORTS["node_ws"]), "--chainstate", UNIVERSE + "/chainstate.json",
        "--universe-json", UNIVERSE + "/universe.json", "--stats-out", stats_path,
        "--rounds", "1", "--empties", "3", "--pace-ms", "114", "--run-secs", "70",
        "--offset", "80000000", "--no-audit-truth", "--nh-delay-ms", "8",
        "--node-lag-ms", "4", "--parent-lag-ms", "4", "--receipt-pool-log-every", "2",
    ]
    engine_argv = [
        "/usr/bin/strace", "-f", "-qq", "--seccomp-bpf", "-e", "trace=%network", "-o", strace_path,
        "/usr/bin/nice", "-n", "10", BIN,
        "--allowed-root", ROOT, "--work-dir", WORK, "--ledger-dir", LEDGER,
        "--v2-fees", ROOT + "/source/worktree/config/v2_fee_table.toml",
        "--relay-url", "ws://127.0.0.1:" + str(PORTS["relay"]),
        "--rpc-url", "http://127.0.0.1:" + str(PORTS["rpc"]),
        "--node-ws-url", "ws://127.0.0.1:" + str(PORTS["node_ws"]),
        "--nodestate-read-mode", "receipts",
        "--universe", UNIVERSE + "/universe.json",
        "--universe-evidence", UNIVERSE + "/evidence.jsonl",
        "--universe-layouts", UNIVERSE + "/layouts.json",
        "--universe-token-tax", UNIVERSE + "/token-tax.json",
        "--duration-secs", "60", "--l2-block-offset", "80000000",
        "--audit-every", "0", "--test-fake-exec-sim", "--rollup-secs", "10", "--fullexec=0",
    ]
    base_env = {"PATH": "/usr/bin:/bin", "HOME": "/home/d3"}
    mock_env = dict(base_env, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    mock = None
    engine_rc = None
    mock_rc = None
    try:
        with open_new(mock_log_path) as mock_log:
            mock = subprocess.Popen(mock_argv, cwd=RUN, env=mock_env, stdout=mock_log, stderr=subprocess.STDOUT)
            time.sleep(4)
            if mock.poll() is not None:
                raise RuntimeError("loopback_mock_exited_before_cli_start")
            with open_new(engine_out_path) as engine_out, open_new(engine_err_path) as engine_err:
                engine = subprocess.run(engine_argv, cwd=RUN, env=base_env, stdout=engine_out, stderr=engine_err, check=False)
                engine_rc = engine.returncode
        if mock.poll() is None:
            mock.terminate()
        mock_rc = mock.wait()
    finally:
        if mock is not None and mock.poll() is None:
            mock.terminate()
            mock_rc = mock.wait()
    record = {
        "task": "T570",
        "case": "production_binary_local_nodestate_receipts_fullexec0",
        "fullexec_enabled": False,
        "nodestate_enabled": True,
        "nodestate_read_mode": "receipts",
        "test_fake_exec_sim": True,
        "synthetic_signer_only": True,
        "production_key_or_endpoint": False,
        "endpoints": {"relay": "ws://127.0.0.1:19820", "rpc": "http://127.0.0.1:19821", "node_ws": "ws://127.0.0.1:19822"},
        "fixture_root_read_only": UNIVERSE,
        "manifest_read_only": MANIFEST,
        "allowed_root": ROOT,
        "work_dir": WORK,
        "ledger_dir": LEDGER,
        "mock_stdout": mock_log_path,
        "mock_stats": stats_path,
        "engine_stdout": engine_out_path,
        "engine_stderr": engine_err_path,
        "strace_network": strace_path,
        "engine_rc": engine_rc,
        "mock_rc": mock_rc,
    }
    fd = os.open(record_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(record, out, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    print("engine_rc=" + str(engine_rc))
    print("mock_rc=" + str(mock_rc))
    print("run_root=" + RUN)
    print("nodestate_events=" + WORK + "/nodestate-events.jsonl")
    print("nodestate_journal=" + WORK + "/nodestate/nodestate-would-send-journal.jsonl")


if __name__ == "__main__":
    main()
