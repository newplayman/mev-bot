#!/usr/bin/env python3
"""
Minimal, audited, read-only JSON-RPC client for R16-PROPAMM.

Design constraints (per task spec):
- Only reads ATS_ALCHEMY_KEY1 from ~/.config/ats/secrets.env (never printed).
- Never writes into the production repo's data/ or reports/ directories;
  all logs/artifacts go under ~/r14_artifacts/propamm/.
- Read-only JSON-RPC only (eth_call, eth_getCode, eth_chainId, eth_blockNumber).
  Never eth_sendRawTransaction / eth_sendTransaction / personal_sign / eth_sign.
- Tracks a local CU ledger (separate from the production RPC_REQUEST_AUDIT.jsonl)
  and enforces a hard cap passed in by the caller.
"""
import os
import sys
import time
import json
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
CU_LEDGER_FILE = ARTIFACT_DIR / "PROPAMM_CU_LEDGER.jsonl"

# Alchemy published CU weights for the methods this script uses.
CU_WEIGHTS = {
    "eth_call": 26,
    "eth_getCode": 26,
    "eth_chainId": 0,
    "eth_blockNumber": 10,
}

SEND_METHODS_FORBIDDEN = {
    "eth_sendRawTransaction", "eth_sendTransaction", "personal_sign",
    "eth_sign", "eth_signTransaction", "personal_sendTransaction",
}


def _load_key1() -> str:
    sec_file = Path.home() / ".config" / "ats" / "secrets.env"
    if not sec_file.exists():
        raise RuntimeError(f"secrets file not found: {sec_file}")
    with open(sec_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'").strip('"')
                if k == "ATS_ALCHEMY_KEY1" and v:
                    return v
    raise RuntimeError("ATS_ALCHEMY_KEY1 not found in secrets.env")


class RpcLiteClient:
    def __init__(self, min_interval_sec: float = 0.6, cu_hard_cap: int = 80000):
        self.key = _load_key1()
        self.url = f"https://robinhood-mainnet.g.alchemy.com/v2/{self.key}"
        self.min_interval = min_interval_sec
        self.cu_hard_cap = cu_hard_cap
        self.last_call_ts = 0.0
        self.cu_consumed = 0
        self.n_calls = 0

    def _log(self, method, params_summary, cu_cost, ok, extra=None):
        rec = {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "method": method,
            "params_summary": params_summary,
            "cu_cost": cu_cost,
            "cu_running_total": self.cu_consumed,
            "ok": ok,
        }
        if extra:
            rec.update(extra)
        with open(CU_LEDGER_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def call(self, method: str, params: list, params_summary: str = ""):
        if method in SEND_METHODS_FORBIDDEN:
            raise RuntimeError(f"FORBIDDEN_METHOD: {method} is a signing/broadcast method; this client is read-only")

        cu_cost = CU_WEIGHTS.get(method, 26)
        if self.cu_consumed + cu_cost > self.cu_hard_cap:
            raise RuntimeError(
                f"CU_HARD_CAP_EXCEEDED: consumed={self.cu_consumed} + {cu_cost} > cap={self.cu_hard_cap}"
            )

        elapsed = time.time() - self.last_call_ts
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)

        payload = json.dumps({
            "jsonrpc": "2.0", "id": self.n_calls + 1, "method": method, "params": params,
        }).encode()
        req = urllib.request.Request(
            self.url, data=payload, headers={"Content-Type": "application/json"}
        )
        backoff = 1.0
        while True:
            try:
                self.last_call_ts = time.time()
                with urllib.request.urlopen(req, timeout=20) as r:
                    body = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and backoff <= 30:
                    time.sleep(backoff)
                    backoff *= 2
                    self.last_call_ts = time.time()
                    continue
                raise

        self.cu_consumed += cu_cost
        self.n_calls += 1
        ok = "error" not in body
        self._log(method, params_summary, cu_cost, ok,
                   extra={"rpc_error": body.get("error")} if not ok else None)
        if not ok:
            return None, body["error"]
        return body.get("result"), None


def keccak_selector(signature: str) -> str:
    from Crypto.Hash import keccak
    h = keccak.new(digest_bits=256)
    h.update(signature.encode())
    return "0x" + h.hexdigest()[:8]


def enc_uint256(n: int) -> str:
    return format(n, "064x")


def enc_bool(b: bool) -> str:
    return format(1 if b else 0, "064x")


def enc_address(addr: str) -> str:
    return addr.lower().replace("0x", "").rjust(64, "0")
