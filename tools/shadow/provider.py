#!/usr/bin/env python3
"""
tools/shadow/provider.py -- R16-SHADOW0: pluggable JSON-RPC(+WS) provider
config for the LIVE shadow runner (tools/shadow/runner.py). Works with any
JSON-RPC+WS endpoint -- Alchemy, Chainstack, dRPC, a self-hosted node -- this
module has no provider-specific branching.

Hard rule (per the task's security constraints): the endpoint URL and any
embedded API key are read ONLY from the process environment or from a
--secrets-file dotenv-style file, NEVER from a CLI flag, and are never
written to a log line, an exception message, a repr(), or any record this
package writes to disk (ShadowOrder never carries a URL field). ProviderConfig
deliberately overrides __repr__/__str__ so an accidental `print(config)` or
f-string in a log statement cannot leak it either.

For the replay mode's quoting calls specifically (R16-SHADOW0 requirement 5:
"回放期间报价用 Alchemy key1 ... 只 source 用，绝不打印"), tools/shadow/replay.py
does NOT use this module -- it reuses tools.alchemy_audit_client.AlchemyAuditClient
directly, which already implements this exact same never-print convention plus
CU accounting (see that module's own _load_key()).
"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from tools.shadow.safety import guard_rpc_method

ENV_HTTP_URL = "RH_SHADOW_RPC_HTTP_URL"
ENV_WS_URL = "RH_SHADOW_RPC_WS_URL"
ENV_SECRETS_FILE = "RH_SHADOW_SECRETS_FILE"

REDACTED = "<redacted>"


def _read_dotenv(path: Path) -> dict:
    out: dict = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'").strip('"')
    return out


@dataclass
class ProviderConfig:
    http_url: str
    ws_url: Optional[str] = None

    def __repr__(self) -> str:  # never reveal the URL (usually key-bearing)
        return f"ProviderConfig(http_url={REDACTED}, ws_url={REDACTED if self.ws_url else None})"

    __str__ = __repr__


def load_provider_config(secrets_file: Optional[Path] = None) -> ProviderConfig:
    """
    Resolution order: process env first (ENV_HTTP_URL / ENV_WS_URL), then the
    given secrets_file (or ENV_SECRETS_FILE) as a fallback for whichever the
    environment didn't already supply.
    """
    http_url = os.environ.get(ENV_HTTP_URL)
    ws_url = os.environ.get(ENV_WS_URL)

    if not http_url or not ws_url:
        sec_path = secrets_file
        if sec_path is None and os.environ.get(ENV_SECRETS_FILE):
            sec_path = Path(os.environ[ENV_SECRETS_FILE])
        if sec_path is not None:
            env_from_file = _read_dotenv(sec_path)
            http_url = http_url or env_from_file.get(ENV_HTTP_URL)
            ws_url = ws_url or env_from_file.get(ENV_WS_URL)

    if not http_url:
        raise RuntimeError(
            f"Missing RPC endpoint: set {ENV_HTTP_URL} (and optionally {ENV_WS_URL}) in the "
            f"environment, or point {ENV_SECRETS_FILE} / --secrets-file at a dotenv file "
            f"containing them. Never pass the URL on the command line."
        )
    return ProviderConfig(http_url=http_url, ws_url=ws_url)


class JsonRpcHttpClient:
    """
    Minimal generic JSON-RPC HTTP client used by the live runner's detection
    layer (eth_getLogs fallback path) and quoting layer (eth_call). Exposes
    the same call_raw(method, params) -> {"ok": bool, "result"|"error": ...}
    shape tools.alchemy_audit_client.AlchemyAuditClient uses, so
    tools/shadow/quote.py's quote_signal() works unmodified against either.
    """

    def __init__(self, config: ProviderConfig, timeout: float = 15.0) -> None:
        self._url = config.http_url  # never logged; only used to open the connection
        self.timeout = timeout
        self._id = 0
        self.request_count = 0
        # R18-C2 (H2): this client is now shared across the async quote-
        # worker thread pool (tools/shadow/pipeline.py's SignalPipeline,
        # when --async-quoting is on) in addition to the caller's own
        # thread -- a plain `+= 1` on these two counters is not atomic
        # across threads (read-modify-write can race), so both are now
        # guarded by a lock. The actual HTTP request itself needs no lock
        # (urllib.request.urlopen is safe to call concurrently from
        # multiple threads against the same client instance).
        self._counter_lock = threading.Lock()

    def call_raw(self, method: str, params: list) -> dict:
        guard_rpc_method(method)
        with self._counter_lock:
            self._id += 1
            request_id = self._id
            self.request_count += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        ).encode("utf-8")
        req = urllib.request.Request(
            self._url, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"HTTP {e.code}"}
        except urllib.error.URLError as e:
            return {"ok": False, "error": f"connection error ({type(e.reason).__name__})"}
        except (TimeoutError, ConnectionError) as e:
            return {"ok": False, "error": f"connection error ({type(e).__name__})"}
        if "error" in payload:
            return {"ok": False, "error": payload["error"]}
        return {"ok": True, "result": payload.get("result")}
