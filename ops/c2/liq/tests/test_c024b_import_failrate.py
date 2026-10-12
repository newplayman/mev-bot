import builtins
import importlib.util
import json
import queue
import socket
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("c024b_controller", ROOT / "ops/c2/liq/c020_controller.py")
c = importlib.util.module_from_spec(spec); sys.modules[spec.name] = c; spec.loader.exec_module(c)
FIXTURE = Path("/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl")
REPLAY = Path("/Volumes/My Passport/Local-Migrations/codex-t2/liq/C024/replay_c024.py")


def test_signed_fields_import_failure_stops_reader_without_events(monkeypatch):
    runtime, _ = c.load_approved_runtime(); real_import = builtins.__import__
    def fail_import(name, *args, **kwargs):
        if name == "scripts.liq_wsnet.r028_feed_provider": raise ImportError("injected")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", fail_import)
    left, right = socket.socketpair(); failure = []; rows = queue.Queue(); stopped = threading.Event()
    runtime.read_sidecar(left, rows, failure, stopped, check_clock_freshness=False)
    assert stopped.is_set() and "UNKNOWN: signed_tx_fields import failed" in str(failure)
    assert rows.empty() and right.fileno() >= 0
    left.close(); right.close()


def test_fixture_injected_parse_rate_over_five_percent_stops_reader(monkeypatch):
    runtime, modules = c.load_approved_runtime()
    source = [json.loads(line) for line in FIXTURE.open() if line.strip() and json.loads(line).get("kind") == "event"][:50]
    assert len(source) == 50
    for row in source: row.setdefault("protocol_version", 1)
    parser = modules["r028_feed_provider"].signed_tx_fields; calls = 0
    def injected(raw):
        nonlocal calls
        calls += 1
        if calls <= 3: raise ValueError("fixture injection")
        return parser(raw)
    monkeypatch.setattr(modules["r028_feed_provider"], "signed_tx_fields", injected)
    class FixtureSocket:
        def __init__(self): self.sent = False
        def recv(self, _size):
            if self.sent: return b""
            self.sent = True
            return b"".join((json.dumps(row) + "\n").encode() for row in source)
    left = FixtureSocket()
    failure = []; rows = queue.Queue(); stats = {"calldata_parse_failures": 0, "event_count": 0}
    runtime.read_sidecar(left, rows, failure, threading.Event(), check_clock_freshness=False, stats=stats)
    assert failure and "UNKNOWN: calldata parse failure rate" in str(failure[0]), (failure, stats, calls)
    assert stats["event_count"] == 50 and stats["calldata_parse_failures"] / stats["event_count"] > 0.05


def test_original_fixture_replay_remains_827_triggers():
    result = subprocess.run([sys.executable, str(REPLAY)], check=True, capture_output=True, text=True, timeout=90)
    output = json.loads(result.stdout)
    assert output["triggers"] == 827 and output["calldata_parse_failures"] == 11
    assert output["events"] == 7221 and output["network_used"] is False
