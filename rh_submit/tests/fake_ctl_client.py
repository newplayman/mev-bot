#!/usr/bin/env python3
"""
fake_ctl_client.py: End-to-end Python control plane client testing the real UDS interface.
Protocol flow:
1. Connect to UDS socket
2. Receive and verify `hello`
3. Send `grant_lease`
4. Receive and verify `lease_ack`
5. Send `heartbeat`
6. Receive and verify `order_sent`
7. Receive and verify `order_outcome`
8. Send `outcome_ack`
9. Clean exit
"""

import sys
import os
import socket
import json
import time
import argparse

def read_line(sock, timeout_sec=5.0):
    start = time.time()
    buf = b""
    while True:
        if time.time() - start > timeout_sec:
            raise TimeoutError("read_line timed out after {}s".format(timeout_sec))
        try:
            chunk = sock.recv(1)
            if not chunk:
                raise EOFError("socket closed by peer")
            buf += chunk
            if chunk == b"\n":
                line = buf.decode("utf-8").strip()
                if line:
                    return line
        except socket.timeout:
            continue

def read_message_type(sock, expected_type, timeout_sec=5.0, allow_interleaved_lease_ack=False):
    deadline = time.time() + timeout_sec
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            raise TimeoutError("waiting for {} timed out".format(expected_type))
        message = json.loads(read_line(sock, timeout_sec=remaining))
        if message.get("type") == expected_type:
            return message
        # The server may have queued its 1 s lease heartbeat just as the grant is processed.
        if allow_interleaved_lease_ack and message.get("type") == "lease_ack":
            continue
        raise AssertionError("expected {}, got {}".format(expected_type, message))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("uds_socket_path")
    parser.add_argument("--allow-interleaved-lease-ack", action="store_true")
    args = parser.parse_args()
    sock_path = args.uds_socket_path
    if not os.path.exists(sock_path):
        print(f"Socket does not exist: {sock_path}", file=sys.stderr)
        sys.exit(2)

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.2)
    sock.connect(sock_path)

    # 1. Receive `hello`
    hello_line = read_line(sock, timeout_sec=5.0)
    hello_data = json.loads(hello_line)
    assert hello_data.get("type") == "hello", f"expected hello, got {hello_data}"
    assert hello_data.get("version") == "0.3", f"expected version 0.3, got {hello_data.get('version')}"
    local_nonce = hello_data.get("local_nonce", 0)
    print(f"[Python] Connected, received hello v0.3 with local_nonce={local_nonce}")

    # 1.5 Verify v0.3 idle heartbeat while unleased (cadence 1 s ± 100 ms)
    t_wait_start = time.time()
    unleased_ack_line = read_line(sock, timeout_sec=2.0)
    t_wait_elapsed = time.time() - t_wait_start
    unleased_ack = json.loads(unleased_ack_line)
    assert unleased_ack.get("type") == "lease_ack", f"expected lease_ack, got {unleased_ack}"
    assert unleased_ack.get("lease_id") is None, f"expected null lease_id, got {unleased_ack.get('lease_id')}"
    assert unleased_ack.get("orders_left") == 0
    assert unleased_ack.get("spend_left_wei") == 0
    print(f"[Python] Received unleased idle lease_ack in {t_wait_elapsed:.3f}s (cadence target 1s)")

    # 2. Send `grant_lease`
    lease_id = "py-test-lease-01"
    grant_msg = {
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": int(time.time() * 1000),
        "lease_id": lease_id,
        "max_orders": 3,
        "max_spend_wei": 10000000000000000,
        "max_gas_wei_per_order": 50000000000000000,
        "ttl_s": 3600,
        "nonce_expected": local_nonce,
    }
    sock.sendall((json.dumps(grant_msg) + "\n").encode("utf-8"))
    print("[Python] Sent grant_lease")

    # 3. Receive `lease_ack`
    ack_line = read_line(sock, timeout_sec=5.0)
    ack_data = json.loads(ack_line)
    assert ack_data.get("type") == "lease_ack", f"expected lease_ack, got {ack_data}"
    assert ack_data.get("lease_id") == lease_id
    print(f"[Python] Received lease_ack for {lease_id}")

    # 4. Send `heartbeat`
    hb_msg = {
        "type": "heartbeat",
        "seq": 2,
        "ts_ms": int(time.time() * 1000),
        "governor_ok": True,
        "daily_remaining_wei": 10000000000000000000,
        "lease_id": lease_id,
        "lease_ttl_refreshed": True,
    }
    sock.sendall((json.dumps(hb_msg) + "\n").encode("utf-8"))
    print("[Python] Sent heartbeat (governor_ok=True)")

    # 5. Receive `order_sent`
    sent_data = read_message_type(sock, "order_sent", timeout_sec=10.0,
                                  allow_interleaved_lease_ack=args.allow_interleaved_lease_ack)
    order_id = sent_data["order_id"]
    tx_hash = sent_data["tx_hash"]
    print(f"[Python] Received order_sent: order_id={order_id}, tx_hash={tx_hash}")

    # 6. Receive `order_outcome` and verify v0.3 deltas:
    #    (a) tx_hash present and matching order_sent
    #    (b) token_deltas schema: [{"token": "0x...", "holder": "0x...", "amount": "<signed decimal string>"}]
    outcome_data = read_message_type(sock, "order_outcome", timeout_sec=10.0,
                                     allow_interleaved_lease_ack=args.allow_interleaved_lease_ack)
    assert outcome_data.get("order_id") == order_id
    assert outcome_data.get("tx_hash") == tx_hash, f"outcome tx_hash {outcome_data.get('tx_hash')} != sent tx_hash {tx_hash}"

    token_deltas = outcome_data.get("token_deltas")
    assert isinstance(token_deltas, list), f"token_deltas must be list, got {type(token_deltas)}"
    for delta in token_deltas:
        assert isinstance(delta.get("token"), str) and delta["token"].startswith("0x"), f"invalid token in delta: {delta}"
        assert isinstance(delta.get("holder"), str) and delta["holder"].startswith("0x"), f"invalid holder in delta: {delta}"
        assert isinstance(delta.get("amount"), str), f"invalid amount (must be decimal string) in delta: {delta}"
        int(delta["amount"])  # Must parse as signed decimal integer
    print(f"[Python] Verified v0.3 deltas: tx_hash={tx_hash}, token_deltas={token_deltas}")

    # 7. Send `outcome_ack`
    outcome_ack_msg = {
        "type": "outcome_ack",
        "seq": 3,
        "ts_ms": int(time.time() * 1000),
        "order_id": order_id,
        "governor_ok": True,
        "lease_remaining_orders": 9,
        "lease_remaining_wei": 9990000000000000000,
    }
    sock.sendall((json.dumps(outcome_ack_msg) + "\n").encode("utf-8"))
    print(f"[Python] Sent outcome_ack for {order_id}")

    # Keep connection open briefly so test can verify next order acceptance before connection_lost
    time.sleep(1.0)
    sock.close()
    print("[Python] Protocol flow successfully completed!")
    sys.exit(0)

if __name__ == "__main__":
    main()
