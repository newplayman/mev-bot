"""Bounded, auditable event census helpers for G-025b."""
import hashlib
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from tools.onchain_research.keccak_topic import keccak256


def event_topic(signature):
    if not signature or " " in signature:
        raise ValueError("expected canonical event signature")
    return "0x" + keccak256(signature.encode("ascii")).hex()


def checked_result(payload):
    if not isinstance(payload, dict) or payload.get("error") is not None or "result" not in payload:
        raise ValueError("RPC error or missing result")
    return payload["result"]


class BoundedClient:
    """All HTTP attempts are journaled before network I/O; 429 permanently stops endpoint."""
    def __init__(self, root, max_attempts=3000, min_interval=0.51):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.max_attempts = max_attempts; self.min_interval = min_interval
        self.attempts = 0; self.last = 0.0; self.stopped = set(); self.entries = []

    def request(self, name, url, payload=None):
        if url in self.stopped: raise RuntimeError("endpoint stopped after HTTP 429")
        if self.attempts >= self.max_attempts: raise RuntimeError("attempt budget exhausted")
        self.attempts += 1
        req = {"url": url, "payload": payload}
        entry = {"attempt": self.attempts, "name": name, "request": req, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self.entries.append(entry); self._journal()
        delay = self.min_interval - (time.monotonic() - self.last)
        if delay > 0: time.sleep(delay)
        self.last = time.monotonic()
        try:
            body = (json.dumps(payload).encode() if payload is not None else None)
            http_req = Request(url, data=body, headers={"Content-Type":"application/json"} if body else {})
            with urlopen(http_req, timeout=20) as res:
                raw = res.read(); status = res.status
        except HTTPError as e:
            raw = e.read(); status = e.code
        except (URLError, TimeoutError) as e:
            raw = str(e).encode(); status = 0
        digest = hashlib.sha256(raw).hexdigest()
        (self.root / f"{self.attempts:05d}-{name}.body").write_bytes(raw)
        entry.update({"http_status": status, "sha256": digest, "bytes": len(raw)})
        self._journal()
        if status == 429:
            self.stopped.add(url); raise RuntimeError("HTTP 429: endpoint stopped")
        if status != 200: raise RuntimeError(f"HTTP {status}")
        parsed = json.loads(raw) if payload is not None else raw
        if payload is not None: checked_result(parsed)
        return parsed

    def _journal(self):
        (self.root / "requests.json").write_text(json.dumps(self.entries, indent=2) + "\n")


def parse_abi_events(source_bytes):
    """Extract canonical signatures from Solidity event declarations (including indexed fields)."""
    import re
    source = source_bytes.decode("utf-8")
    events = {}
    for m in re.finditer(r"event\s+(\w+)\s*\(([^;]*)\)\s*;", source, re.S):
        args=[]
        for arg in m.group(2).split(","):
            parts=arg.strip().split()
            if parts:
                typ=next((x for x in parts if x not in ("indexed",)), None)
                args.append(typ)
        events[m.group(1)] = f"{m.group(1)}({','.join(args)})"
    return events
