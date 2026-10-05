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

def main():
    if len(sys.argv) < 2:
        print("Usage: fake_ctl_client.py <uds_socket_path>", file=sys.stderr)
        sys.exit(1)

    sock_path = sys.argv[1]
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
    local_nonce = hello_data.get("local_nonce", 0)
    print(f"[Python] Connected, received hello with local_nonce={local_nonce}")

    # 2. Send `grant_lease`
    lease_id = "py-test-lease-01"
    grant_msg = {
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": int(time.time() * 1000),
        "lease_id": lease_id,
        "max_orders": 3,
        "max_spend_wei": 10000000000000000000,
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
    sent_line = read_line(sock, timeout_sec=10.0)
    sent_data = json.loads(sent_line)
    assert sent_data.get("type") == "order_sent", f"expected order_sent, got {sent_data}"
    order_id = sent_data["order_id"]
    tx_hash = sent_data["tx_hash"]
    print(f"[Python] Received order_sent: order_id={order_id}, tx_hash={tx_hash}")

    # 6. Receive `order_outcome`
    outcome_line = read_line(sock, timeout_sec=10.0)
    outcome_data = json.loads(outcome_line)
    assert outcome_data.get("type") == "order_outcome", f"expected order_outcome, got {outcome_data}"
    assert outcome_data.get("order_id") == order_id
    print(f"[Python] Received order_outcome: order_id={order_id}, result={outcome_data.get('result')}")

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
