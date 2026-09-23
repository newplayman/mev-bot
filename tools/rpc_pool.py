#!/usr/bin/env python3
"""
Multi-Tier RPC Connection Pool & Role Partitioning

Audit 12 Section 1.1 & 1.2 Compliance:
- Zero plaintext API keys in source code.
- Keys must be injected via environment variables (e.g. from ~/.config/ats/secrets.env).
- If environment variables are missing, fails closed with RuntimeError (no default keys).
- Strict Role Assignment per Audit 12 Section 1.2:
    Key 1: RH Online Call and Simulation (Chain 4663)
    Key 2: BSC MEV Radar (Chain 56)
    Key 3: Cold Standby (manual failover only)
- Endpoints only display sanitized provider aliases; keys and sensitive query paths are redacted.
"""

import os
import sys
import time
import json
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def load_secrets_file():
    """Loads ~/.config/ats/secrets.env if present into os.environ."""
    sec_file = Path.home() / ".config" / "ats" / "secrets.env"
    if sec_file.exists():
        try:
            with open(sec_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass

load_secrets_file()

OFFICIAL_RH_URL = os.environ.get("ATS_ROBINHOOD_RPC_HTTP", "https://rpc.mainnet.chain.robinhood.com")
PUBLICNODE_RH_URL = os.environ.get("ATS_ROBINHOOD_RPC_PUBLICNODE", "https://robinhood-rpc.publicnode.com")


def get_alchemy_key(key_name: str, allow_fake_in_test: bool = True) -> str:
    """
    Retrieves Alchemy key from environment variables.
    Fails closed if missing unless in test mode where fake test keys are explicitly permitted.
    """
    env_name = f"ATS_ALCHEMY_{key_name.upper()}"
    val = os.environ.get(env_name)
    if val and val.strip():
        return val.strip()

    # Also support ATS_ALCHEMY_KEY1, ATS_ALCHEMY_KEY2, ATS_ALCHEMY_KEY3 aliases
    if key_name.lower() in ("key1", "key2", "key3"):
        val = os.environ.get(f"ATS_ALCHEMY_{key_name.upper()}")
        if val and val.strip():
            return val.strip()

    if allow_fake_in_test and (os.environ.get("ATS_TEST_MODE") == "1" or "pytest" in sys.modules):
        return f"ATS_TEST_FAKE_KEY_{key_name.upper()}"

    raise RuntimeError(
        f"Missing required environment variable {env_name}. "
        "Plaintext default keys are strictly prohibited per Audit 12 Section 1.1. "
        "Please inject keys via ~/.config/ats/secrets.env or set ATS_TEST_MODE=1 for offline tests."
    )


def redact_url(url: str) -> str:
    """Strips secret key tokens from URLs for display and logging."""
    if "/v2/" in url:
        base = url.split("/v2/")[0]
        return f"{base}/v2/[REDACTED_KEY]"
    return url


def export_env_variables():
    """Exports non-sensitive sanitized environment variables for child processes."""
    os.environ["ATS_ROBINHOOD_RPC_HTTP"] = OFFICIAL_RH_URL
    os.environ["ATS_ROBINHOOD_RPC_PUBLICNODE"] = PUBLICNODE_RH_URL


export_env_variables()


class ProviderEndpoint:
    def __init__(
        self,
        provider_id: str,
        chain_id: int,
        url: str,
        role: str,
        min_interval_ms: int,
        quota_hard_cap: int,
        capabilities: List[str],
        max_logs_blocks: int,
    ):
        self.provider_id = provider_id
        self.chain_id = chain_id
        self.url = url
        self.role = role
        self.min_interval_s = min_interval_ms / 1000.0
        self.quota_hard_cap = quota_hard_cap
        self.capabilities = capabilities
        self.max_logs_blocks = max_logs_blocks

        # State tracking
        self.last_call_time = 0.0
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.http_429_count = 0
        self.total_latency_ms = 0.0

    def can_handle(self, method: str) -> bool:
        if method == "eth_getLogs":
            return "logs" in self.capabilities
        if method == "eth_call":
            return "call" in self.capabilities
        if method == "eth_blockNumber":
            return "block_number" in self.capabilities
        if method == "eth_chainId":
            return "identity" in self.capabilities
        return True

    def throttle_wait(self):
        elapsed = time.time() - self.last_call_time
        if elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)

    def call(self, method: str, params: list, timeout: float = 10.0) -> Dict[str, Any]:
        self.throttle_wait()
        self.last_call_time = time.time()
        self.total_requests += 1

        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": self.total_requests,
            "method": method,
            "params": params,
        }).encode("utf-8")

        req = urllib.request.Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "ATS-RPCPool/1.0"}
        )

        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                lat = (time.time() - t0) * 1000.0
                self.total_latency_ms += lat
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data and data["error"]:
                    self.failed_requests += 1
                    return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "error": data["error"]}
                self.successful_requests += 1
                return {"ok": True, "provider": self.provider_id, "latency_ms": lat, "result": data.get("result")}
        except urllib.error.HTTPError as e:
            lat = (time.time() - t0) * 1000.0
            self.total_latency_ms += lat
            self.failed_requests += 1
            if e.code == 429:
                self.http_429_count += 1
            err_body = e.read().decode("utf-8", errors="replace")
            return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "http_status": e.code, "error": err_body}
        except Exception as e:
            lat = (time.time() - t0) * 1000.0
            self.total_latency_ms += lat
            self.failed_requests += 1
            return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "error": str(e)}

    def to_status_dict(self) -> Dict[str, Any]:
        avg_lat = round(self.total_latency_ms / max(1, self.total_requests), 1)
        return {
            "provider_id": self.provider_id,
            "chain_id": self.chain_id,
            "role": self.role,
            "endpoint_alias": redact_url(self.url),
            "min_interval_ms": int(self.min_interval_s * 1000),
            "max_logs_blocks": self.max_logs_blocks,
            "capabilities": self.capabilities,
            "quota_hard_cap": self.quota_hard_cap,
            "total_requests": self.total_requests,
            "successful_requests": self.successful_requests,
            "failed_requests": self.failed_requests,
            "http_429_count": self.http_429_count,
            "avg_latency_ms": avg_lat,
        }


class RPCPool:
    def __init__(self, allow_fake_in_test: bool = True):
        self.providers: Dict[str, ProviderEndpoint] = {}
        self.allow_fake = allow_fake_in_test
        self._init_rh_pool()
        self._init_bsc_pool()
        self._rr_counters: Dict[str, int] = {}

    def _init_rh_pool(self):
        # 1. Robinhood Primary: logs up to 500 blocks, strict 4.0s
        self.providers["robinhood-rpc-primary"] = ProviderEndpoint(
            provider_id="robinhood-rpc-primary",
            chain_id=4663,
            url=OFFICIAL_RH_URL,
            role="BULK_LOGS_HARVEST",
            min_interval_ms=4000,
            quota_hard_cap=1_000_000,
            capabilities=["identity", "block_number", "block_by_hash", "logs"],
            max_logs_blocks=500,
        )
        # 2. Robinhood Secondary (publicnode): fallback
        self.providers["robinhood-rpc-secondary"] = ProviderEndpoint(
            provider_id="robinhood-rpc-secondary",
            chain_id=4663,
            url=PUBLICNODE_RH_URL,
            role="BULK_LOGS_HARVEST_BACKUP",
            min_interval_ms=4000,
            quota_hard_cap=1_000_000,
            capabilities=["identity", "block_number", "block_by_hash", "logs"],
            max_logs_blocks=500,
        )
        # 3. Alchemy RH Key 1 (Dedicated to RH Online Call & Simulation per Audit 12 Section 1.2)
        key1 = get_alchemy_key("key1", allow_fake_in_test=self.allow_fake)
        self.providers["alchemy-rh-key1"] = ProviderEndpoint(
            provider_id="alchemy-rh-key1",
            chain_id=4663,
            url=f"https://robinhood-mainnet.g.alchemy.com/v2/{key1}",
            role="ONLINE_CALL_AND_SIMULATION",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call"],
            max_logs_blocks=10,
        )
        # 4. Alchemy Cold Standby Key 3 (Only manual failover per Audit 12 Section 1.2)
        key3 = get_alchemy_key("key3", allow_fake_in_test=self.allow_fake)
        self.providers["alchemy-standby-key3"] = ProviderEndpoint(
            provider_id="alchemy-standby-key3",
            chain_id=4663,
            url=f"https://robinhood-mainnet.g.alchemy.com/v2/{key3}",
            role="COLD_STANDBY",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call"],
            max_logs_blocks=10,
        )

    def _init_bsc_pool(self):
        # Alchemy BSC Key 2 (Dedicated to BSC MEV Radar per Audit 12 Section 1.2)
        key2 = get_alchemy_key("key2", allow_fake_in_test=self.allow_fake)
        self.providers["alchemy-bsc-key2"] = ProviderEndpoint(
            provider_id="alchemy-bsc-key2",
            chain_id=56,
            url=f"https://bnb-mainnet.g.alchemy.com/v2/{key2}",
            role="BSC_MEV_RADAR",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call", "logs"],
            max_logs_blocks=10,
        )

    def dispatch(self, chain_id: int, method: str, params: list, preferred_role: Optional[str] = None) -> Dict[str, Any]:
        """
        Dispatches an RPC call to an appropriate provider respecting role, capability, and rate interval.
        """
        candidates = [
            p for p in self.providers.values()
            if p.chain_id == chain_id and p.can_handle(method) and p.role != "COLD_STANDBY"
        ]
        if preferred_role:
            role_filtered = [p for p in candidates if p.role == preferred_role]
            if role_filtered:
                candidates = role_filtered

        if not candidates:
            return {"ok": False, "error": f"NO_CAPABLE_PROVIDER_FOR_{method}_ON_CHAIN_{chain_id}"}

        rr_key = f"{chain_id}:{method}:{preferred_role or 'any'}"
        idx = self._rr_counters.get(rr_key, 0) % len(candidates)
        self._rr_counters[rr_key] = idx + 1

        ordered_candidates = candidates[idx:] + candidates[:idx]
        last_resp = None
        for prov in ordered_candidates:
            res = prov.call(method, params)
            if res.get("ok"):
                return res
            last_resp = res

        return last_resp or {"ok": False, "error": "ALL_CANDIDATES_FAILED"}

    def dump_status(self) -> Dict[str, Any]:
        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "rh_pool_size": len([p for p in self.providers.values() if p.chain_id == 4663]),
            "bsc_pool_size": len([p for p in self.providers.values() if p.chain_id == 56]),
            "providers": [p.to_status_dict() for p in self.providers.values()],
        }


_GLOBAL_POOL: Optional[RPCPool] = None


def get_rpc_pool(allow_fake: bool = True) -> RPCPool:
    global _GLOBAL_POOL
    if _GLOBAL_POOL is None:
        _GLOBAL_POOL = RPCPool(allow_fake_in_test=allow_fake)
    return _GLOBAL_POOL


if __name__ == "__main__":
    pool = get_rpc_pool(allow_fake=False)
    print("==================================================")
    print("ATS MULTI-TIER RPC POOL STATUS (Audit 12 Compliant)")
    print("==================================================")
    status = pool.dump_status()
    print(json.dumps(status, indent=2))
