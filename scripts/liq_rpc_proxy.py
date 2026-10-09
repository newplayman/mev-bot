#!/usr/bin/env python3
"""Local serializing JSON-RPC forwarder with a hard one-request-per-second ceiling."""
import datetime as dt
import json
import os
import threading
import time
import urllib.error
from urllib.parse import urlparse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


UPSTREAM = os.environ.get("LIQ_RPC_UPSTREAM", "https://robinhood.api.pocket.network")
PORT = int(os.environ.get("LIQ_RPC_PROXY_PORT", "8765"))
LOG_PATH = os.environ.get("LIQ_RPC_PROXY_LOG", "")
INTERVAL = float(os.environ.get("LIQ_RPC_MIN_START_INTERVAL", "1.0"))
LOCK = threading.Lock()
LAST_REQUEST = 0.0
COUNT = 0
READ_ONLY_METHODS = {
    "eth_blockNumber", "eth_chainId", "net_version", "eth_getBlockByNumber", "eth_getBlockByHash",
    "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getCode", "eth_getStorageAt",
    "eth_getProof", "eth_getBalance", "eth_getTransactionCount", "eth_call", "eth_estimateGas",
    "eth_getLogs", "eth_gasPrice", "eth_feeHistory", "debug_traceTransaction", "debug_traceCall",
}


def write_record(record):
    line = json.dumps(record, separators=(",", ":"))
    if LOG_PATH:
        with open(LOG_PATH, "a", encoding="utf-8") as output:
            output.write(line + "\n")
    print(line, flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def do_POST(self):
        global COUNT, LAST_REQUEST
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
            if isinstance(payload, list):
                raise ValueError("JSON-RPC batches are disabled")
            method = payload.get("method", "UNKNOWN")
            if method not in READ_ONLY_METHODS:
                raise ValueError(f"method is outside the read-only allowlist: {method}")
        except Exception as exc:
            body = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}).encode()
            self.send_response(400)
            self.send_header("Connection", "close")
            self.close_connection = True
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        with LOCK:
            attempt = 0
            while True:
                wait = max(0.0, INTERVAL - (time.monotonic() - LAST_REQUEST))
                if wait:
                    time.sleep(wait)
                started = time.monotonic()
                start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
                LAST_REQUEST = started
                COUNT += 1
                try:
                    request = urllib.request.Request(
                        UPSTREAM,
                        data=raw,
                        headers={"Content-Type": "application/json", "User-Agent": "liq-rpc-proxy/1"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=45) as response:
                        status = response.status
                        response_body = response.read()
                    break
                except urllib.error.HTTPError as error:
                    status = error.code
                    response_body = error.read()
                    if status != 429:
                        break
                    attempt += 1
                    backoff = min(60.0, 2.0 ** min(attempt, 6))
                    write_record({
                        "seq": COUNT,
                        "method": method,
                        "http_status": status,
                        "start_utc": start_utc,
                        "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                        "backoff_seconds": backoff,
                    })
                    time.sleep(backoff)
                except Exception as error:
                    status = 502
                    response_body = json.dumps({"jsonrpc": "2.0", "id": payload.get("id"), "error": {"code": -32000, "message": type(error).__name__}}).encode()
                    break
            write_record({
                "seq": COUNT,
                "method": method,
                "http_status": status,
                "start_utc": start_utc,
                "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "response_bytes": len(response_body),
            })

        self.send_response(200 if status < 400 else status)
        self.send_header("Connection", "close")
        self.close_connection = True
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"proxy_listening=127.0.0.1:{PORT}", flush=True)
    print(f"upstream_host={urlparse(UPSTREAM).hostname}", flush=True)
    server.serve_forever()
