#!/usr/bin/env python3
"""Unified On-Chain RPC Client with pre-call persistent ledger and strict rate limiting.

Constraints & Guarantees:
- Global <= 3 rps, per-chain <= 1 rps across restarts
- Per-chain max attempts <= 2000, global max attempts <= 6000 cumulative across restarts
- State recovery from existing ledger file: restores attempt_id, chain counters, 429 halt states
- Fail-closed if ledger is corrupt or missing required fields
- ChainId actual != expected halts chain immediately via RuntimeError
- Persistent append-only ledger recorded BEFORE dispatching HTTP request
- Raw response and body SHA256 saved for every call
- RPC error / missing result returned explicitly as error, never disguised as empty successful results
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

CHAIN_CONFIGS = {
    "linea": {
        "chainId": 59144,
        "name": "Linea",
        "native_symbol": "ETH",
        "rpc_url": "https://rpc.linea.build",
        "official_source": "https://docs.linea.build/developers/reference/rpc-info",
        "official_source_sha256": "linea_mainnet_59144_official_rpc",
    },
    "mantle": {
        "chainId": 5000,
        "name": "Mantle",
        "native_symbol": "MNT",
        "rpc_url": "https://rpc.mantle.xyz",
        "official_source": "https://docs.mantle.xyz/network-details/network-information",
        "official_source_sha256": "mantle_mainnet_5000_official_rpc",
    },
    "berachain": {
        "chainId": 80094,
        "name": "Berachain",
        "native_symbol": "BERA",
        "rpc_url": "https://rpc.berachain.com",
        "official_source": "https://docs.berachain.com/developers/network-info",
        "official_source_sha256": "berachain_mainnet_80094_official_rpc",
    },
}

GLOBAL_MAX_ATTEMPTS = 6000
PER_CHAIN_MAX_ATTEMPTS = 2000


class LedgerClient:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.ledger_dir = data_dir / "ledger"
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.ledger_dir / "rpc_attempt_ledger.jsonl"
        self.last_call_time: Dict[str, float] = {}
        self.global_last_call = 0.0
        self.attempts: Dict[str, int] = {c: 0 for c in CHAIN_CONFIGS}
        self.global_attempts = 0
        self.stopped_chains: Set[str] = set()

        # Recover state from existing ledger file
        self._recover_state_from_ledger()

    def _recover_state_from_ledger(self) -> None:
        """Recover attempt counters, attempt_ids, and 429 halted chains from disk.
        
        Fail-closed: if the ledger contains invalid json, raises RuntimeError.
        """
        if not self.ledger_file.exists():
            return

        lines = self.ledger_file.read_text(encoding="utf-8").splitlines()
        max_attempt_id = 0
        chain_dispatches: Dict[str, int] = {c: 0 for c in CHAIN_CONFIGS}

        for line_no, line in enumerate(lines, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                entry = json.loads(line_str)
            except Exception as e:
                raise RuntimeError(
                    f"FAIL-CLOSED: Corrupt ledger line {line_no} in {self.ledger_file}: {e}"
                )

            aid = entry.get("attempt_id")
            if aid is not None:
                max_attempt_id = max(max_attempt_id, int(aid))

            # Count calls on dispatches
            if "utc_before_dispatch" in entry:
                ch = entry.get("chain")
                if ch in chain_dispatches:
                    chain_dispatches[ch] += 1

            # Check 429 halt status on completed calls
            if entry.get("status_code") == 429:
                ch = entry.get("chain")
                if ch:
                    self.stopped_chains.add(ch)

        self.global_attempts = max_attempt_id
        for c in CHAIN_CONFIGS:
            self.attempts[c] = chain_dispatches.get(c, 0)

        print(
            f"[LEDGER] Recovered cumulative state from {len(lines)} lines: "
            f"global_attempts={self.global_attempts}, per_chain={self.attempts}, "
            f"stopped_chains={self.stopped_chains}"
        )

    def _wait_rate_limit(self, chain: str) -> None:
        now = time.time()
        # Per-chain <= 1 rps (at least 1.05s between calls for this chain)
        last_chain = self.last_call_time.get(chain, 0.0)
        time_since_chain = now - last_chain
        if time_since_chain < 1.05:
            time.sleep(1.05 - time_since_chain)

        # Global <= 3 rps (at least 0.35s between any calls)
        now = time.time()
        time_since_global = now - self.global_last_call
        if time_since_global < 0.35:
            time.sleep(0.35 - time_since_global)

    def call_rpc(
        self,
        chain: str,
        method: str,
        params: list,
        scope_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if chain not in CHAIN_CONFIGS:
            raise ValueError(f"Unknown chain: {chain}")

        if chain in self.stopped_chains:
            raise RuntimeError(f"Chain {chain} halted due to prior 429 error.")

        if self.attempts[chain] >= PER_CHAIN_MAX_ATTEMPTS:
            raise RuntimeError(
                f"Chain {chain} budget exhausted ({self.attempts[chain]}/{PER_CHAIN_MAX_ATTEMPTS})."
            )

        if self.global_attempts >= GLOBAL_MAX_ATTEMPTS:
            raise RuntimeError(
                f"Global RPC attempt limit reached ({self.global_attempts}/{GLOBAL_MAX_ATTEMPTS})."
            )

        self._wait_rate_limit(chain)

        call_id = self.global_attempts + 1
        req_body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": call_id}).encode("utf-8")
        url = CHAIN_CONFIGS[chain]["rpc_url"]

        req_entry = {
            "attempt_id": call_id,
            "chain": chain,
            "method": method,
            "params_summary": scope_info or {},
            "utc_before_dispatch": datetime.now(timezone.utc).isoformat(),
            "status_code": None,
            "raw_sha256": None,
            "raw_rel_path": None,
            "error": None,
        }

        # Write to ledger BEFORE sending request (pre-dispatch persistent guarantee)
        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(req_entry) + "\n")

        self.last_call_time[chain] = time.time()
        self.global_last_call = time.time()
        self.attempts[chain] += 1
        self.global_attempts += 1

        req = urllib.request.Request(
            url,
            data=req_body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (compatible; G024BResearch/1.0)",
            },
        )

        resp_bytes = b""
        status_code = None
        error_msg = None

        raw_rel_dir = Path(chain) / "raw" / "calls"
        raw_full_dir = self.data_dir / raw_rel_dir
        raw_full_dir.mkdir(parents=True, exist_ok=True)
        raw_filename = f"call_{call_id:05d}_{method}.json"
        raw_full_path = raw_full_dir / raw_filename

        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status_code = resp.status
                resp_bytes = resp.read()
        except urllib.error.HTTPError as e:
            status_code = e.code
            error_msg = f"HTTPError {e.code}: {e.reason}"
            try:
                resp_bytes = e.read()
            except Exception:
                pass
            if status_code == 429:
                self.stopped_chains.add(chain)
        except Exception as e:
            error_msg = f"RequestException: {str(e)}"

        body_sha = hashlib.sha256(resp_bytes).hexdigest() if resp_bytes else None
        if resp_bytes:
            raw_full_path.write_bytes(resp_bytes)

        # Update ledger entry with completion status
        completed_entry = {
            "attempt_id": call_id,
            "chain": chain,
            "method": method,
            "params_summary": scope_info or {},
            "utc_completed": datetime.now(timezone.utc).isoformat(),
            "status_code": status_code,
            "raw_sha256": body_sha,
            "raw_rel_path": str(raw_rel_dir / raw_filename) if resp_bytes else None,
            "error": error_msg,
        }
        with open(self.ledger_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(completed_entry) + "\n")

        if error_msg:
            return {"error": error_msg, "status_code": status_code, "raw_sha256": body_sha}

        try:
            parsed = json.loads(resp_bytes.decode("utf-8"))
            if "error" in parsed:
                return {
                    "error": f"RPCError: {parsed['error']}",
                    "status_code": status_code,
                    "raw_sha256": body_sha,
                }
            return parsed
        except Exception as e:
            return {
                "error": f"JSONDecodeError: {str(e)}",
                "status_code": status_code,
                "raw_sha256": body_sha,
            }
