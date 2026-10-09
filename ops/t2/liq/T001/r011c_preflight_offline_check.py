#!/usr/bin/env python3
"""Offline-only R011C config check; never opens credential paths or sockets."""
from copy import deepcopy
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
RUNNER = ROOT / "scripts/liq_wsnet/r011_send_prepare.py"
CONFIG = Path(__file__).with_name("r011c-live-config.json")
spec = importlib.util.spec_from_file_location("r011_send_prepare", RUNNER)
runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = runner
spec.loader.exec_module(runner)

cfg = json.loads(CONFIG.read_text())
cfg.update({
    "starting_nonce": 731,  # synthetic offline fixture; not an operational nonce
    "eth_usd": "3000",  # SYNTHETIC FIXTURE ONLY; not a market quote
    "eth_usd_upper_bound": "3300",  # SYNTHETIC FIXTURE ONLY
    "eth_usd_asof_utc": "2099-01-01T00:00:00Z",  # replaced below with current UTC
    "eth_usd_sha256": "a" * 64,
})
from datetime import datetime, timezone
cfg["eth_usd_asof_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

class FakeTransport:
    def __init__(self):
        self.calls = []
    def call(self, route, method, params):
        self.calls.append((route["endpoint"], method, params))
        if method == "eth_chainId":
            if route.get("read_methods") is False:
                return runner._EXPECTED_SEND_ONLY_400
            return "0x1237"
        if method == "eth_getCode":
            return "0x"
        if method == "eth_getTransactionCount":
            return "0x2db"  # synthetic fixture value 731
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": "0x1"}
        if method == "eth_estimateGas":
            return "0x5208"
        raise AssertionError(f"unexpected fake call: {method}")

runner.validate_live_config(cfg, acknowledged=True)
reserve = (cfg["reserve_factor"] * Decimal(sum(cfg["pair_counts"]) * 2 * cfg["gas_hard_limit"])
           * cfg["max_fee_gwei"] / Decimal(10**9) * cfg["eth_usd_upper_bound"])
assert reserve == Decimal("0.3564000"), reserve
transport = FakeTransport()
credential_reads = []
original_read_text = Path.read_text
def tracked_read_text(path, *args, **kwargs):
    if str(path) in {cfg["key_file"], *(route["auth"].get("path", "") for route in cfg["routes"].values())}:
        credential_reads.append(str(path))
        raise AssertionError("offline fake check blocked credential file access")
    return original_read_text(path, *args, **kwargs)
Path.read_text = tracked_read_text
result = runner.run_preflight(cfg, transport)
Path.read_text = original_read_text
assert result["key_opened"] is False
assert credential_reads == [], credential_reads
assert all(route_result["send_support"] == "UNKNOWN"
           for route_result in result["routes"].values())
assert result["routes"]["blockrazor_us"] == {
    "identity": "SKIPPED_SEND_ONLY", "readonly_reachability": "HTTP400_EXPECTED",
    "send_support": "UNKNOWN"}
assert all(result["routes"][name]["identity"] == "PASS"
           and result["routes"][name]["readonly_reachability"] == "PASS"
           for name in ("eira_az3", "rh_official"))
assert len(transport.calls) == 8  # 5 canonical reads + 3 route identity reads
assert not any(method == "eth_sendRawTransaction" for _, method, _ in transport.calls)
print(json.dumps({
    "status": "OFFLINE_FAKE_PASS",
    "fixture": "SYNTHETIC ONLY; no market quote, nonce, credentials, or network",
    "reserve_usd": str(reserve),
    "calls": len(transport.calls),
    "key_reads": 0,
    "credential_reads": len(credential_reads),
    "sign_calls": 0,
    "send_calls": 0,
    "send_capability": "UNKNOWN",
}, sort_keys=True))
