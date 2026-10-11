#!/usr/bin/env python3
"""
tests/fake_localhost_harness.py

Test-only subprocess harness that explicitly intercepts network transport:
- Strictly restricts urlopen and socket connections to localhost / 127.0.0.1 only.
- Routes mock targets (api.robinhood.com, api.hyperliquid.xyz, *.g.alchemy.com, 192.168.3.111)
  to local test fake server port (127.0.0.1:<port>) over HTTP.
- Fails closed with RuntimeError on any external non-localhost network attempt.
- Preserves production allowlist rules without relaxing production code security.
"""
import http.client
import os
import pathlib
import runpy
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request

MOCK_HOSTS = {
    "api.robinhood.com",
    "api.hyperliquid.xyz",
    "192.168.3.111",
    "rpc.mainnet.chain.robinhood.com",
}

_installed = False
_orig_create_connection = socket.create_connection


class StrictNoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"HTTP redirect to {newurl} forbidden", headers, fp)


class LocalhostRewriterHandler(urllib.request.BaseHandler):
    """
    urllib handler that intercepts requests to mock hosts and rewrites them
    to local test server on 127.0.0.1:<port>, switching HTTPS to HTTP for local fixtures.
    Fails closed if attempting to access any external non-localhost address.
    """
    def __init__(self, fake_port: int):
        self.fake_port = fake_port

    def default_open(self, req: urllib.request.Request):
        orig_url = req.full_url
        parsed = urllib.parse.urlparse(orig_url)
        host = (parsed.hostname or "").lower()

        # If already localhost / 127.0.0.1, let standard HTTP handler handle it
        if host in ("127.0.0.1", "localhost", "::1"):
            return None

        # Check if it matches allowed mock hosts (e.g. *.g.alchemy.com, api.robinhood.com, etc.)
        is_alchemy = host.endswith(".g.alchemy.com")
        if host in MOCK_HOSTS or is_alchemy:
            # Rewrite target to local test server
            orig_host_header = parsed.netloc
            req.add_unredirected_header("X-Original-Host", orig_host_header)
            req.add_unredirected_header("X-Original-URL", orig_url)
            # Rewrite URL to local HTTP endpoint
            new_url = f"http://127.0.0.1:{self.fake_port}{parsed.path}"
            if parsed.query:
                new_url += f"?{parsed.query}"
            
            # Create a forwarded local request
            headers = dict(req.headers)
            headers.update(req.unredirected_hdrs)
            local_req = urllib.request.Request(
                new_url,
                data=req.data,
                headers=headers,
                method=req.get_method(),
            )
            opener = urllib.request.build_opener(StrictNoRedirectHandler(), urllib.request.HTTPHandler())
            return opener.open(local_req, timeout=8.0)

        # Disallow any non-localhost connection
        raise RuntimeError(f"SECURITY VIOLATION: Non-localhost network request blocked by test harness: {orig_url}")


def guarded_create_connection(address, timeout=None, source_address=None):
    host, port = address
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError(f"SECURITY VIOLATION: Socket connect to non-localhost blocked: {address}")
    return _orig_create_connection(address, timeout=timeout, source_address=source_address)


def build_localhost_opener(fake_port: int) -> urllib.request.OpenerDirector:
    rewriter = LocalhostRewriterHandler(fake_port)
    return urllib.request.build_opener(StrictNoRedirectHandler(), rewriter, urllib.request.HTTPHandler())


def install(fake_port: int) -> None:
    global _installed
    # Patch socket.create_connection to fail-closed on external hosts
    socket.create_connection = guarded_create_connection

    # Build local-only opener
    local_opener = build_localhost_opener(fake_port)
    urllib.request.install_opener(local_opener)

    # Patch tools module openers if already loaded
    for mod_name in ("tools.lb_weekend_observer", "tools.lb_state_rpc"):
        if mod_name in sys.modules:
            mod = sys.modules[mod_name]
            if hasattr(mod, "STRICT_OPENER"):
                mod.STRICT_OPENER = local_opener
    _installed = True


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: fake_localhost_harness.py <fake_port> <target_script> [args...]\n")
        sys.exit(1)

    port = int(sys.argv[1])
    target_script = sys.argv[2]
    script_args = sys.argv[2:]

    os.environ["LB_TEST_HARNESS_PORT"] = str(port)
    install(port)

    sys.argv = script_args
    runpy.run_path(target_script, run_name="__main__")
