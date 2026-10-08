"""Stage11 tests for fail-closed live input and subscribed event consumption."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path

import pytest

from tools.shadow.w3leg_forward_runner import (
    RunnerConfig,
    W3LegForwardProductionRunner,
    build_arg_parser,
)
from tools.shadow.w3leg_sampling_prep import load_verified_policy
from tools.shadow.w3leg_forward_shadow import FakeWsTransport
from tools.shadow.w3leg_state_reader import (
    RustShadowBinaryInvoker,
    SecurityDisciplineViolation,
    TAX_CACHE_SCHEMA_VERSION,
    TAX_RULE_VERSION,
)


class ConnectSentinel:
    def __init__(self):
        self.connected = False

    async def connect(self):
        self.connected = True


def test_live_empty_f3_manifest_refuses_before_connect_and_bypass():
    runner = W3LegForwardProductionRunner(RunnerConfig(mode="live"))
    transport = ConnectSentinel()
    records, summary = asyncio.run(runner.run_session(transport=transport))
    assert records == []
    assert summary["status"] == "N0_REFUSED_BEFORE_CONNECT"
    assert summary["refusal_reason"] == "LIVE_TRANSPORT_INJECTION_REJECTED"
    assert transport.connected is False
    records, summary = asyncio.run(runner.run_session())
    assert records == []
    assert summary["refusal_reason"] == "QUALIFIED_ROUTE_RING_EMPTY"
    records, summary = asyncio.run(runner.run_pipeline_session(transport, []))
    assert records == []
    assert summary["refusal_reason"] == "LIVE_PIPELINE_BYPASS_REJECTED"
    assert transport.connected is False


def test_cli_exposes_staging_paths_and_external_e6_trust_digest():
    args = build_arg_parser().parse_args([
        "--candidate-manifest", "/staging/f3.json",
        "--trusted-candidate-manifest-sha256", "b" * 64,
        "--trusted-policy-sha256", "c" * 64,
        "--trusted-policy-sha256", "d" * 64,
        "--expected-source-commit", "12345678" * 5,
        "--formal-inputs-dir", "/staging/formal",
        "--binary-manifest", "/staging/e6.json",
        "--trusted-binary-manifest-sha256", "a" * 64,
    ])
    assert args.candidate_manifest == "/staging/f3.json"
    assert args.trusted_candidate_manifest_sha256 == "b" * 64
    assert set(args.trusted_policy_sha256) == {"c" * 64, "d" * 64}
    assert args.expected_source_commit == "12345678" * 5
    assert args.formal_inputs_dir == "/staging/formal"
    assert args.binary_manifest == "/staging/e6.json"
    assert args.trusted_binary_manifest_sha256 == "a" * 64


def test_live_portable_manifest_mismatch_fails_closed(tmp_path):
    manifest_file = tmp_path / "custom_manifest.json"
    manifest_file.write_text(json.dumps({"dummy": 1}))
    runner = W3LegForwardProductionRunner(RunnerConfig(
        mode="live",
        candidate_manifest_path=str(manifest_file),
        trusted_candidate_manifest_sha256="e" * 64,
    ))
    init = runner.initialize_and_validate()
    assert init["candidate_input_status"] == "REJECTED_N0"
    assert "CANDIDATE_MANIFEST_SHA256_MISMATCH" in init["candidate_input_error"]



def test_live_manual_registry_and_unregistered_f3_policy_never_qualify(tmp_path):
    manual_registry = tmp_path / "manual-registry.json"
    manual_registry.write_text(json.dumps(["0x" + "1" * 40]))
    runner = W3LegForwardProductionRunner(RunnerConfig(
        mode="live", factory_registry_path=str(manual_registry),
    ))
    init = runner.initialize_and_validate()
    assert runner.known_factories == set()
    assert init["factory_registry_status"] == "INSUFFICIENT_N0_REJECT"

    policy_path = tmp_path / "unregistered-policy.json"
    policy_raw = json.dumps({
        "schema": "w3leg-v2-source-policy/1", "policy_version": "test/1",
        "evidence_mode": "INDEPENDENTLY_VERIFIED", "factories": {}, "pools": {},
    }, sort_keys=True, separators=(",", ":")).encode()
    policy_path.write_bytes(policy_raw)
    digest = hashlib.sha256(policy_raw).hexdigest()
    wrapper = {"source_path": str(policy_path), "source_sha256": digest,
               "manifest_sha256": digest, "policy_version": "test/1"}
    assert load_verified_policy(wrapper, fixture_context=False, trusted_sha256s=set()) is None


def test_e6_trusted_manifest_api_requires_external_digest_and_host_match(tmp_path, monkeypatch):
    binary = tmp_path / "header-only-elf.fixture"
    elf = bytearray(64)
    elf[:7] = b"\x7fELF\x02\x01\x01"
    elf[16:18] = (2).to_bytes(2, "little")
    elf[18:20] = (62).to_bytes(2, "little")
    elf[20:24] = (1).to_bytes(4, "little")
    binary.write_bytes(elf)
    manifest = {
        "schema": "rh-w3leg-shadow-binary/v1",
        "source": {"stage": "fixture", "repo": "fixture", "branch": "fixture",
                   "commit": "1" * 40, "source_sha256": "2" * 64, "toolchain": "header-only fixture"},
        "target": {"os": "Linux", "arch": "x86_64", "format": "ELF"},
        "binary": {"path": str(binary), "sha256": hashlib.sha256(elf).hexdigest()},
    }
    manifest_path = tmp_path / "binary-manifest.json"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    trusted_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    verified = RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), trusted_digest)
    assert verified["verification_status"] == "MANIFEST_AND_BINARY_HASH_FORMAT_VERIFIED_NOT_EXECUTED"
    with pytest.raises(SecurityDisciplineViolation, match="TRUSTED_MANIFEST_SHA256_MISMATCH"):
        RustShadowBinaryInvoker.validate_trusted_binary_manifest(str(manifest_path), "0" * 64)
    monkeypatch.setattr("tools.shadow.w3leg_state_reader.platform.system", lambda: "Darwin")
    monkeypatch.setattr("tools.shadow.w3leg_state_reader.platform.machine", lambda: "arm64")
    with pytest.raises(SecurityDisciplineViolation, match="PLATFORM_UNSUPPORTED.*NOT_READY"):
        RustShadowBinaryInvoker.resolve_and_verify_binary(
            manifest_path=str(manifest_path), trusted_manifest_sha256=trusted_digest,
        )

@pytest.mark.asyncio
async def test_live_subscribed_log_routes_same_hash_getters_rust_and_qb1(tmp_path):
    p1, p2, p3 = ("0x" + c * 40 for c in ("1", "2", "3"))
    t0, t1, t2 = ("0x" + c * 40 for c in ("a", "b", "c"))
    factory = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
    h_qb, h_qb1, h_parent = ("0x" + c * 64 for c in ("9", "a", "8"))
    now = time.time()
    tax_cache = {
        "schema_version": TAX_CACHE_SCHEMA_VERSION,
        "meta": {"observed_slot_probe_cu_avg": 599.0, "observed_slot_probe_cu_samples": []},
        "slots": {},
        "tax_results": {},
    }
    for token in (t0, t1, t2):
        for pool in (p1, p2, p3):
            tax_cache["tax_results"][f"{token}|V2_PAIR|{pool}"] = {
                "status": "OK", "deficit_bps": 0.0, "rule_version": TAX_RULE_VERSION,
                "observed_timestamp": now,
            }

    route = {
        "route_id": "INJECTED_FIXTURE_ROUTE",
        "pools": [p1, p2, p3],
        "tokens": [t0, t1, t2],
        "amount_in_wei": 10**18,
        "pool_metas": {
            p1: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0},
            p2: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0},
            p3: {"pool_type": "V2", "factory": factory, "fee_bps": 30.0},
        },
    }
    runner = W3LegForwardProductionRunner(RunnerConfig(mode="live", scratch_dir=str(tmp_path)))
    runner.live_routes = [route]
    runner.live_tax_cache = tax_cache
    runner.frozen_binary_path, _sha = RustShadowBinaryInvoker.resolve_and_verify_binary()

    transport = FakeWsTransport()
    reserves = {
        p1: (1000 * 10**18, 4000 * 10**18),
        p2: (2000 * 10**18, 2000 * 10**18),
        p3: (2000 * 10**18, 1000 * 10**18),
    }
    block_timestamp_hex = hex(int(time.time()))

    def rpc_handler(req):
        method = req["method"]
        if method == "eth_subscribe":
            subscription = "heads" if req["params"][0] == "newHeads" else "logs"
            if subscription == "logs":
                async def push_events():
                    await asyncio.sleep(0)
                    await transport.inject_inbound({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "heads", "result": {
                            "number": "0x64", "hash": h_qb, "parentHash": h_parent, "timestamp": block_timestamp_hex}},
                    })
                    await transport.inject_inbound({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "logs", "result": {
                            "address": p1, "topics": [], "data": "0x", "blockNumber": "0x64",
                            "blockHash": h_qb, "logIndex": "0x1", "transactionHash": "0x" + "1" * 64,
                            "removed": False}},
                    })
                    await asyncio.sleep(1.5)
                    await transport.inject_inbound({
                        "jsonrpc": "2.0", "method": "eth_subscription",
                        "params": {"subscription": "heads", "result": {
                            "number": "0x65", "hash": h_qb1, "parentHash": h_qb, "timestamp": block_timestamp_hex}},
                    })
                asyncio.create_task(push_events())
            return {"jsonrpc": "2.0", "id": req["id"], "result": subscription}
        if method == "eth_call":
            block = req["params"][1]
            assert block["requireCanonical"] is True
            assert block["blockHash"] in (h_qb, h_qb1)
            pool = req["params"][0]["to"]
            r0, r1 = reserves[pool]
            return {"jsonrpc": "2.0", "id": req["id"], "result": "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex() + (1600000000).to_bytes(32, "big").hex()}
        raise AssertionError(f"unexpected RPC method: {method}")

    transport.set_request_handler(rpc_handler)
    records, summary = await runner._run_live_event_pipeline(transport, candidate_limit=1)
    assert len(records) == 1
    record = records[0]
    assert record.canonical_block_hash == h_qb
    assert record.timing_info["trigger_log_block_hash"] == h_qb
    assert record.timing_info["trigger_log_address"] == p1
    assert record.qb1_continuity_passed is True
    assert record.timing_info["qb_quote_completed_monotonic_ns"] < record.timing_info["next_head_received_monotonic_ns"]
    assert summary["call_counts_per_candidate"][0]["qb_quote_completed_before_qb1_head"] is True
    assert summary["rpc_eth_call_requests"] == 6, summary
    assert summary["call_counts_per_candidate"][0]["qb_and_qb1_required"] == 6
    assert summary["execution_context"] == "OFFLINE_FIXTURE"
    assert summary["live_node_status"] == "NOT_RUN"
    assert summary["node_sample"] == "NOT_RUN"
    assert summary["production_safety"]["live_node_status"] == "NOT_RUN"
    assert record.sendable is False and record.three_leg_default_off is True
