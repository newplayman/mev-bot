"""Offline loopback integration: Rust R040 hash extraction to metadata receiver."""
import base64
import json
import os
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

import pytest
from eth_account import Account
from eth_utils import keccak


def test_rust_record_only_preserves_tx_hash_and_python_recovers_from(tmp_path, monkeypatch):
    binary = os.environ.get("R046_TEST_BINARY")
    if not binary:
        pytest.skip("set R046_TEST_BINARY to local offline Rust test build")
    from scripts.liq_wsnet.r046_runtime import recover_sender

    fixture_key = bytes.fromhex("03" * 32)
    signed = Account.sign_transaction({"nonce": 0, "gasPrice": 1, "gas": 21000,
                                       "to": "0x" + "55" * 20, "value": 0, "data": b"", "chainId": 4663}, fixture_key)
    raw_tx = bytes(signed.raw_transaction)
    expected_hash = "0x" + keccak(raw_tx).hex()
    l2 = b"\x04" + raw_tx
    frame = json.dumps({"version": 1, "messages": [
        {"sequenceNumber": 0, "message": {"message": {"l2Msg": base64.b64encode(l2).decode()}}},
        {"sequenceNumber": 1, "message": {"message": {"l2Msg": base64.b64encode(l2).decode()}}},
    ]}, separators=(",", ":")).encode()
    server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen(1)
    port = server.getsockname()[1]
    errors = []

    def mock_feed():
        try:
            conn, _ = server.accept(); request = bytearray()
            while b"\r\n\r\n" not in request: request.extend(conn.recv(4096))
            import hashlib
            key = next(line.split(b":", 1)[1].strip() for line in request.split(b"\r\n") if line.lower().startswith(b"sec-websocket-key:"))
            accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            n = len(frame)
            header = b"\x81" + bytes([n]) if n < 126 else b"\x81\x7e" + struct.pack("!H", n)
            conn.sendall(header + frame)
            time.sleep(2); conn.close()
        except Exception as exc: errors.append(exc)

    thread = threading.Thread(target=mock_feed, daemon=True); thread.start()
    sock_path = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp") / f"r046-{os.getpid()}.sock"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"command": "feed", "feed_url_env": "R046_LOCAL_MOCK_URL", "offline_mock": True,
        "registry": str(tmp_path / "registry.json"), "socket_path": str(sock_path),
        "lock_path": str(tmp_path / "feed.lock"), "record_only": True, "output": str(tmp_path / "summary.json")}))
    (tmp_path / "registry.json").write_text('{"trusted_router_selectors":{}}')
    child_env = {"R046_LOCAL_MOCK_URL": f"ws://127.0.0.1:{port}/"}
    child = subprocess.Popen([binary, "--config", str(config)], env=child_env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); client.settimeout(8)
    deadline = time.monotonic() + 8
    while True:
        try: client.connect(str(sock_path)); break
        except OSError:
            if child.poll() is not None or time.monotonic() >= deadline: raise RuntimeError("Rust sidecar failed before Unix accept")
            time.sleep(.02)
    stream = client.makefile("rb")
    records = [json.loads(stream.readline()) for _ in range(4)]
    child.terminate(); child.wait(timeout=3); client.close(); thread.join(3); server.close()
    assert not errors
    assert [(row["kind"], row["seq"]) for row in records] == [
        ("heartbeat", 0), ("event", 0), ("heartbeat", 1), ("event", 1)]
    for event in (records[1], records[3]):
        assert event["tx_hash"] == expected_hash
        assert event["selector"] == "0x" and event["calldata_length"] == 0
        assert event["recv_wall_ns"] > 0 and event["recv_monotonic_ns"] > 0
        assert recover_sender(event["raw_tx"], event["tx_hash"]) == Account.from_key(fixture_key).address.lower()
        assert "from" not in event  # only the receiver derives it in memory
