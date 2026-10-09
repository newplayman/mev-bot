"""Process-wide DNS worker bound and late-result isolation using fake transports."""
import socket
import threading
import time

import pytest

from scripts.liq_wsnet import r011_send_prepare as runner


def test_dns_workers_are_globally_bounded_across_domains_and_transport_instances(monkeypatch):
    # Isolate this proof from unrelated tests that may still have a fake slow DNS call.
    monkeypatch.setattr(runner, "_DNS_RESOLVER_SLOTS", threading.BoundedSemaphore(2))
    slots = runner._DNS_RESOLVER_SLOTS
    release_resolvers = threading.Event()
    two_resolvers_started = threading.Event()
    lock = threading.Lock()
    started = []
    active = 0
    max_active = 0
    connects = []
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: connects.append(args))

    def fake_resolver(host, port, type=None):
        nonlocal active, max_active
        with lock:
            started.append(host)
            active += 1
            max_active = max(max_active, active)
            if active == 2:
                two_resolvers_started.set()
        release_resolvers.wait()
        with lock:
            active -= 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]

    for cycle in range(2):
        outcomes = []
        transports = [runner.JsonRpcTransport(timeout=1, resolver=fake_resolver) for _ in range(8)]

        def invoke(index):
            host = f"fake-{cycle}-{index}.invalid"
            try:
                transports[index]._resolve_bounded(host, 443, time.monotonic() + 0.1)
            except TimeoutError as exc:
                outcomes.append(str(exc))

        callers = [threading.Thread(target=invoke, args=(index,)) for index in range(8)]
        callers[0].start()
        callers[1].start()
        assert two_resolvers_started.wait(1)
        for caller in callers[2:]:
            caller.start()
        try:
            for caller in callers:
                caller.join(timeout=1)
                assert not caller.is_alive()
            assert len(outcomes) == 8
            assert len(started) == (cycle + 1) * 2
            assert max_active <= 2
        finally:
            # A timed-out resolver may finish later, but its local result cannot
            # resume the expired request or initiate a connection.
            release_resolvers.set()
            limit = time.monotonic() + 1
            while active and time.monotonic() < limit:
                time.sleep(0.001)
            assert active == 0
            assert slots.acquire(timeout=1)
            assert slots.acquire(timeout=1)
            slots.release()
            slots.release()
            assert connects == []
            release_resolvers.clear()
            two_resolvers_started.clear()

    assert connects == []


def test_late_dns_result_after_call_deadline_never_connects(monkeypatch):
    monkeypatch.setattr(runner, "_DNS_RESOLVER_SLOTS", threading.BoundedSemaphore(2))
    release_resolver = threading.Event()
    resolver_started = threading.Event()
    resolver_finished = threading.Event()
    connects = []

    def fake_resolver(host, port, type=None):
        resolver_started.set()
        try:
            release_resolver.wait()
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]
        finally:
            resolver_finished.set()

    class FakeConnection:
        def __init__(self, host, port, timeout, context):
            self.host, self.port, self.timeout, self.sock = host, port, timeout, None
            self._create_connection = self.fake_connect
        def fake_connect(self, address, timeout=None, source_address=None):
            connects.append(address)
            return object()
        def request(self, method, path, body=None, headers=None):
            self._create_connection((self.host, self.port), timeout=self.timeout)
        def close(self):
            self.sock = None

    monkeypatch.setattr(runner.http.client, "HTTPSConnection", FakeConnection)
    transport = runner.JsonRpcTransport(timeout=1, resolver=fake_resolver)
    route = {"name": "late-dns", "endpoint": "https://late.invalid/rpc", "auth": {"type": "none"}}
    transport._prepared_threads.add(threading.get_ident())
    with pytest.raises(runner.GateError, match="UNKNOWN"):
        transport.call(route, "eth_chainId", [], deadline=time.monotonic() + 0.1)
    assert resolver_started.is_set()
    release_resolver.set()
    deadline = time.monotonic() + 1
    assert resolver_finished.wait(max(0, deadline - time.monotonic()))
    slots = runner._DNS_RESOLVER_SLOTS
    assert slots.acquire(timeout=1)
    assert slots.acquire(timeout=1)
    slots.release()
    slots.release()
    assert connects == []
