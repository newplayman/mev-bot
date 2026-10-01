#!/usr/bin/env python3
"""
tools/test_shadow_rpc_keepalive.py -- R20-KEEPALIVE: tools/shadow/provider.py's
JsonRpcHttpClient reuses one persistent HTTP(S) connection per thread instead
of the legacy urlopen's new TCP+TLS connection per call.

Everything runs against a loopback HTTP / HTTPS server started inside the test
(self-signed cert generated with the openssl CLI; certificate verification is
disabled ONLY here, by injecting an unverified SSLContext). No external
network, no real RPC endpoint, no secrets.
"""
from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools.shadow import runner as runner_mod
from tools.shadow.provider import JsonRpcHttpClient, ProviderConfig


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, handler, mode="ok"):
        super().__init__(("127.0.0.1", 0), handler)
        self.mode = mode
        self.connections = 0
        self.requests = 0
        self.lock = threading.Lock()
        self.sleep_s = 0.0

    def get_request(self):
        sock, addr = super().get_request()
        with self.lock:
            self.connections += 1
        return sock, addr


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # silence
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        req = json.loads(self.rfile.read(n))
        srv = self.server
        with srv.lock:
            srv.requests += 1
        mode = srv.mode
        if mode == "slow":
            time.sleep(srv.sleep_s)
        if mode == "http500":
            body = b'{"oops": true}'
            self.send_response(500)
        elif mode == "http403":
            body = b"forbidden"
            self.send_response(403)
        elif mode == "rpcerror":
            body = json.dumps({"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32000, "message": "boom"}}).encode()
            self.send_response(200)
        else:
            body = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": "0x1"}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        if mode == "close_after_response":
            # server silently drops the keep-alive connection after replying
            # (no "Connection: close" header, i.e. what an idle-timeout does)
            self.close_connection = True


@pytest.fixture(scope="module")
def cert_pair(tmp_path_factory):
    if shutil.which("openssl") is None:
        pytest.skip("openssl CLI not available")
    d = tmp_path_factory.mktemp("cert")
    crt, key = d / "c.pem", d / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
         "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    return str(crt), str(key)


def _start(cert_pair, tls: bool, mode="ok"):
    srv = _Server(_Handler, mode=mode)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*cert_pair)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    return srv


def _client(srv, tls: bool, **kw):
    url = f"{'https' if tls else 'http'}://127.0.0.1:{srv.server_address[1]}/v2/SECRETKEY?x=1"
    c = JsonRpcHttpClient(ProviderConfig(http_url=url), **kw)
    if tls:  # TEST ONLY: self-signed loopback cert
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        c._ssl_context = ctx
    return c


@pytest.fixture(params=[False, True], ids=["http", "https"])
def tls(request):
    return request.param


@pytest.fixture
def make(cert_pair, tls):
    servers = []

    def _make(mode="ok", **kw):
        srv = _start(cert_pair, tls, mode)
        servers.append(srv)
        return srv, _client(srv, tls, **kw)

    yield _make
    for s in servers:
        s.shutdown()
        s.server_close()


def test_same_thread_reuses_single_connection(make):
    # NOTE: deliberately uses the default constructor -- on the pre-KEEPALIVE
    # code this opens one connection per call and the first assert fails.
    srv, c = make()
    for _ in range(6):
        assert c.call_raw("eth_call", [{"to": "0x0"}, "latest"]) == {"ok": True, "result": "0x1"}
    assert srv.connections == 1
    assert srv.requests == 6
    st = c.stats()
    assert st["keepalive"] is True
    assert (st["new_connections"], st["reused"], st["transport_retries"]) == (1, 5, 0)
    assert c.request_count == 6 and c.transport_retries == 0


def test_server_closed_between_requests_reconnects_and_retries_once(make):
    srv, c = make(mode="close_after_response")
    r1 = c.call_raw("eth_call", [])
    assert r1 == {"ok": True, "result": "0x1"}
    time.sleep(0.05)  # let the server-side close land
    r2 = c.call_raw("eth_call", [])
    assert r2 == {"ok": True, "result": "0x1"}
    st = c.stats()
    assert st["transport_retries"] == 1
    assert st["new_connections"] == 2
    assert srv.connections == 2
    # retry is transport-level only: call_raw count (what RU follows) is 2, not 3
    assert c.request_count == 2
    # the server only ever processed 2 requests (the stale-socket send never reached its handler)
    assert srv.requests == 2


def test_http_500_is_not_retried_and_connection_stays_usable(make):
    srv, c = make(mode="http500")
    assert c.call_raw("eth_call", []) == {"ok": False, "error": "HTTP 500"}
    assert c.call_raw("eth_call", []) == {"ok": False, "error": "HTTP 500"}
    assert srv.requests == 2  # no duplicate sends
    assert c.stats()["transport_retries"] == 0
    assert srv.connections == 1  # error body was drained -> connection reused
    assert c.request_count == 2


def test_http_403_maps_like_httperror(make):
    srv, c = make(mode="http403")
    assert c.call_raw("eth_call", []) == {"ok": False, "error": "HTTP 403"}


def test_jsonrpc_error_passthrough(make):
    srv, c = make(mode="rpcerror")
    assert c.call_raw("eth_call", []) == {"ok": False, "error": {"code": -32000, "message": "boom"}}
    assert c.call_raw("eth_call", [])["ok"] is False
    assert srv.connections == 1


def test_threads_have_independent_connections_and_exact_request_count(make):
    srv, c = make()
    n_threads, per = 4, 5
    barrier = threading.Barrier(n_threads)
    results = []

    def work():
        barrier.wait()
        for _ in range(per):
            results.append(c.call_raw("eth_call", []))

    ts = [threading.Thread(target=work, name=f"w{i}") for i in range(n_threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(results) == n_threads * per and all(r["ok"] for r in results)
    assert srv.connections == n_threads
    assert c.request_count == n_threads * per
    st = c.stats()
    assert st["new_connections"] == n_threads
    assert st["reused"] == n_threads * (per - 1)
    assert sorted(st["threads"]) == [f"w{i}" for i in range(n_threads)]
    assert all(v == {"new_connections": 1, "reused": per - 1, "retries": 0} for v in st["threads"].values())
    # request ids were unique across threads
    assert c._id == n_threads * per


def test_keepalive_off_uses_legacy_urlopen_path(cert_pair, monkeypatch):
    srv = _start(cert_pair, False)
    try:
        calls = []
        import urllib.request as ur
        real = ur.urlopen
        monkeypatch.setattr(ur, "urlopen", lambda *a, **kw: calls.append(1) or real(*a, **kw))
        c = _client(srv, False, keepalive=False)
        for _ in range(3):
            assert c.call_raw("eth_call", []) == {"ok": True, "result": "0x1"}
        assert len(calls) == 3
        assert c.stats()["keepalive"] is False
        assert (c.stats()["new_connections"], c.stats()["reused"]) == (0, 0)
        assert c.request_count == 3
    finally:
        srv.shutdown()
        srv.server_close()


def test_keepalive_off_http_error_mapping_unchanged(cert_pair):
    srv = _start(cert_pair, False, "http500")
    try:
        c = _client(srv, False, keepalive=False)
        assert c.call_raw("eth_call", []) == {"ok": False, "error": "HTTP 500"}
    finally:
        srv.shutdown()
        srv.server_close()


def test_timeout_semantics(make):
    srv, c = make(mode="slow", timeout=0.3)
    srv.sleep_s = 1.0
    t0 = time.monotonic()
    assert c.call_raw("eth_call", []) == {"ok": False, "error": "connection error (TimeoutError)"}
    assert time.monotonic() - t0 < 0.9
    assert c.stats()["transport_retries"] == 0  # a timeout is never retried
    srv.mode = "ok"
    assert c.call_raw("eth_call", []) == {"ok": True, "result": "0x1"}  # timed-out conn was discarded
    assert c.stats()["new_connections"] == 2


def test_connection_refused_error_string_matches_legacy(tls):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    url = f"{'https' if tls else 'http'}://127.0.0.1:{port}/"
    exp = {"ok": False, "error": "connection error (ConnectionRefusedError)"}
    assert JsonRpcHttpClient(ProviderConfig(http_url=url)).call_raw("eth_call", []) == exp
    assert JsonRpcHttpClient(ProviderConfig(http_url=url), keepalive=False).call_raw("eth_call", []) == exp
    c = JsonRpcHttpClient(ProviderConfig(http_url=url))
    c.call_raw("eth_call", [])
    assert c.transport_retries == 0 and c.stats()["new_connections"] == 0


def test_fresh_connection_failure_is_not_retried(cert_pair):
    # a server that accepts then immediately hangs up: the connection was never
    # "reused", so this is a genuine failure, not a stale keep-alive -> no retry.
    import socket
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(8)
    accepted = []

    def acceptor():
        while True:
            try:
                s, _ = ls.accept()
            except OSError:
                return
            accepted.append(1)
            s.close()

    threading.Thread(target=acceptor, daemon=True).start()
    try:
        c = JsonRpcHttpClient(ProviderConfig(http_url=f"http://127.0.0.1:{ls.getsockname()[1]}/"))
        r = c.call_raw("eth_call", [])
        assert r["ok"] is False and r["error"].startswith("connection error (")
        assert c.transport_retries == 0
        assert len(accepted) == 1
    finally:
        ls.close()


def test_guard_blocks_write_methods_before_any_io():
    c = JsonRpcHttpClient(ProviderConfig(http_url="http://127.0.0.1:9/"))
    with pytest.raises(Exception):
        c.call_raw("eth_sendRawTransaction", ["0x00"])
    assert c.request_count == 0 and c.stats()["new_connections"] == 0


def test_proxy_env_falls_back_to_legacy_path(monkeypatch):
    for k in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    c = JsonRpcHttpClient(ProviderConfig(http_url="https://rpc.example.invalid/x"))
    assert c.keepalive is False  # urlopen honours the proxy, http.client would not


def test_unparseable_url_falls_back_to_legacy_path():
    assert JsonRpcHttpClient(ProviderConfig(http_url="not-a-url")).keepalive is False


def test_runner_cli_flag_default_on_and_off():
    p = runner_mod.build_parser()
    base = ["--registry-file", "r", "--liquidity-state-file", "l", "--out", "o",
            "--max-runtime-seconds", "1", "--cu-budget", "1"]
    assert p.parse_args(base).rpc_keepalive == "on"
    assert p.parse_args(base + ["--rpc-keepalive", "off"]).rpc_keepalive == "off"
    with pytest.raises(SystemExit):
        p.parse_args(base + ["--rpc-keepalive", "maybe"])
