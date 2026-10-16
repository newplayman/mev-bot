"""Sender-owned derivation. No producer sidecar references or REVM gas claims."""
from __future__ import annotations
import json
import os
import time
from dataclasses import replace
from pathlib import Path
import arb_runtime_adapter as rt

SENDER_MATERIAL_LAYER = "SENDER_GAS_ASSET_DEPLOY_CROSS"
SHADOW_FILTER_SCHEMAS = frozenset({"rh-observation-allowlist.v1", "rh-pool-universe.v1"})


def exclusive(path, doc):
    raw = rt.canonical_json(doc) + b"\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    return rt.sha256(raw)


def reference(base, ref):
    if (not isinstance(ref, dict) or not isinstance(ref.get("path"), str)
            or not isinstance(ref.get("sha256"), str) or len(ref["sha256"]) != 64):
        raise rt.GateFailure("FOUR_INPUT_REFERENCE_REQUIRED")
    path = Path(ref["path"])
    if not path.is_absolute():
        path = base / path
    try:
        path, raw = rt.read_regular(path, expected_sha256=ref["sha256"])
    except rt.GateFailure as exc:
        raise rt.GateFailure(exc.code, path=str(path), expected_sha256=ref["sha256"]) from None
    return path, rt._json_bytes(raw, "FOUR_INPUT_JSON_INVALID"), rt.sha256(raw)


def source_files(path, doc):
    refs = doc.get("source_files")
    if not isinstance(refs, list) or not refs:
        raise rt.GateFailure("QUALIFICATION_SOURCE_FILES_REQUIRED", path=str(path))
    return [reference(path.parent, ref) for ref in refs]


def load_inputs(path, config):
    path, raw = rt.read_regular(path)
    manifest = rt._json_bytes(raw, "FOUR_INPUT_MANIFEST_INVALID")
    if manifest.get("schema") in SHADOW_FILTER_SCHEMAS:
        raise rt.GateFailure("SHADOW_SCREEN_IS_NOT_SENDER_MATERIALS")
    if (manifest.get("schema") != "t579-four-inputs/v1"
            or set(manifest.get("inputs", {})) != {"gas", "asset", "deploy", "cross"}):
        raise rt.GateFailure("FOUR_INPUT_MANIFEST_SCHEMA_INVALID")
    if manifest.get("test_only_fixture") is True and not config.test_only_fixture:
        raise rt.GateFailure("SYNTHETIC_INPUTS_CANNOT_QUALIFY_PRODUCTION")
    loaded = {name: reference(path.parent, ref) for name, ref in manifest["inputs"].items()}
    gas_path, gas, _ = loaded["gas"]
    asset_path, asset, _ = loaded["asset"]
    _, deploy, _ = loaded["deploy"]
    cross_path, cross, _ = loaded["cross"]
    if (gas.get("schema") != "rh-early-smoke-gas-plan/v1"
            or gas.get("runtime_sha256") != config.runtime_sha256
            or gas.get("candidate_source_sha256") != {
                "early_smoke.py": rt.ac.EARLY_SMOKE_SHA256,
                "create_entrypoint.py": rt.AUDITED_CREATE_ENTRYPOINT_SHA256}
            or gas.get("gas_rules_sha256") != rt.sha256(rt.canonical_json(gas.get("gas_rules")))):
        raise rt.GateFailure("GAS_SOURCE_BINDING_INVALID")
    _, gas_review, _ = reference(gas_path.parent, {"path": gas.get("gas_bound_review_path"),
                                "sha256": gas.get("gas_bound_review_sha256")})
    if gas_review.get("verdict") != "ACCEPT":
        raise rt.GateFailure("GAS_ORIGINAL_REVIEW_NOT_ACCEPTED")
    if (asset.get("schema") != "rh-early-smoke-asset-probes/v1" or asset.get("complete") is not True
            or any(not isinstance(asset.get(k), list) for k in ("tokens", "allowances", "debts"))):
        raise rt.GateFailure("ASSET_SOURCE_INVALID")
    if (deploy.get("schema") != "rh-early-smoke-deployment-evidence/v1"
            or deploy.get("chain_id") != config.chain_id
            or rt.rpc_address(deploy.get("contract_address"), "DEPLOY_ADDRESS_INVALID") != config.contract
            or rt.rpc_address(deploy.get("owner"), "DEPLOY_OWNER_INVALID") != config.owner
            or rt.rpc_address(deploy.get("deployer"), "DEPLOY_DEPLOYER_INVALID") != config.owner
            or deploy.get("runtime_sha256") != config.runtime_sha256
            or deploy.get("receipt_canonical_15") is not True
            or rt.rpc_address(deploy.get("pool_manager"), "DEPLOY_POOL_MANAGER_INVALID") != "0x8366a39CC670B4001A1121B8F6A443A643e40951"
            or deploy.get("paused") is not False or deploy.get("locked") != 1
            or deploy.get("pending_owner") != "0x" + "0" * 40):
        raise rt.GateFailure("DEPLOY_SOURCE_BINDING_INVALID")
    if (cross.get("schema") != "rh-cross-sender-ledger-reconcile/v1"
            or cross.get("chain_id") != config.chain_id
            or rt.rpc_address(cross.get("deployer"), "CROSS_DEPLOYER_INVALID") != config.owner
            or any(type(cross.get(k)) is not int or cross[k] != 0
                   for k in ("open_intents", "unknown_unresolved", "uncovered_nonces"))
            or cross.get("verdict") != "RECONCILED"):
        raise rt.GateFailure("CROSS_SOURCE_BINDING_INVALID")
    for ref, (_, payload, _) in zip(cross.get("source_files", []), source_files(cross_path, cross)):
        cls = ref.get("source_class")
        if cls not in ("family_archive", "sender_fresh_rpc") or payload.get("provenance_class") != cls:
            raise rt.GateFailure("CROSS_SOURCE_CLASS_INVALID")
        if cls == "family_archive" and (ref.get("sender_budget_count") != 0
                or not ref.get("archive_id") or payload.get("archive_id") != ref["archive_id"]):
            raise rt.GateFailure("CROSS_ARCHIVE_BINDING_INVALID")
        if cls == "sender_fresh_rpc" and (type(ref.get("logical_rpc_count")) is not int
                or ref["logical_rpc_count"] < 0 or payload.get("logical_rpc_count") != ref["logical_rpc_count"]):
            raise rt.GateFailure("CROSS_FRESH_BINDING_INVALID")
    # This is a sender qualification overlay on the four immutable originals.
    # It is supplied by review, never demanded from the producer's nine fields.
    qpath, qualification, qsha = reference(path.parent, manifest.get("arb_qualification"))
    if (qualification.get("schema") != "t579-arb-qualification/v1"
            or qualification.get("input_sha256") != {k: row[2] for k, row in loaded.items()}
            or qualification.get("chain_id") != config.chain_id
            or qualification.get("runtime_sha256") != config.runtime_sha256):
        raise rt.GateFailure("ARB_QUALIFICATION_INPUT_BINDING_INVALID")
    fixture = qualification.get("test_only_fixture") is True
    if fixture != config.test_only_fixture:
        raise rt.GateFailure("ARB_QUALIFICATION_FIXTURE_MISMATCH")
    expected_origin = "synthetic-test-fixture" if fixture else "primary"
    if (qualification.get("origin") != expected_origin
            or qualification.get("review_verdict") != ("MOCK_ACCEPT" if fixture else "ACCEPT")
            or not qualification.get("author_id") or not qualification.get("reviewer_id")
            or qualification["author_id"] == qualification["reviewer_id"]):
        raise rt.GateFailure("ARB_QUALIFICATION_REVIEW_INVALID")
    for _, original, _ in source_files(qpath, qualification):
        if original.get("origin") != expected_origin:
            raise rt.GateFailure("ARB_QUALIFICATION_ORIGINAL_NOT_PRIMARY")
    policy = qualification.get("gas_policy")
    if policy != {"method": "eth_estimateGas", "rh_l1_included": True,
                  "margin_numerator": 13, "margin_denominator": 10}:
        raise rt.GateFailure("ARB_GAS_POLICY_NOT_REVIEWED")
    return {"material_layer": SENDER_MATERIAL_LAYER, "path": path, "sha256": rt.sha256(raw), "loaded": loaded,
            "qualification": qualification, "qualification_path": qpath,
            "qualification_sha256": qsha}


def _qualify_sender_asset_registry(inputs, plan, config):
    q = inputs["qualification"]
    tokens = sorted({leg.token_in.lower() for leg in plan.legs} | {leg.token_out.lower() for leg in plan.legs})
    admitted = {}
    for row in q.get("tokens", []):
        addr = rt.rpc_address(row.get("address"), "TAX_TOKEN_ADDRESS_INVALID").lower()
        if addr in admitted or row.get("state") != "PROVEN_ZERO_TAX":
            raise rt.GateFailure("TAX_QUALIFICATION_INVALID")
        originals = source_files(inputs["qualification_path"], row)
        for _, evidence, _ in originals:
            if (evidence.get("schema") != "rh-asset-tax-proof/v1"
                    or evidence.get("chain_id") != config.chain_id
                    or evidence.get("token", "").lower() != addr
                    or evidence.get("state") != "PROVEN_ZERO_TAX"
                    or evidence.get("origin") != ("synthetic-test-fixture" if config.test_only_fixture else "primary")
                    or evidence.get("evidence_kind") != "asset_tax_gate"):
                raise rt.GateFailure("TAX_ORIGINAL_NOT_ASSET_GATE_PROOF")
        admitted[addr] = True
    if any(token not in admitted for token in tokens):
        raise rt.GateFailure("ROUTE_TAX_PROOF_MISSING", missing_tokens=[t for t in tokens if t not in admitted],
                             asset_source=str(inputs["loaded"]["asset"][0]))
    pools = {rt.rpc_address(p, "QUALIFIED_POOL_INVALID").lower() for p in q.get("approved_v3_pools", [])}
    if pools != {p.lower() for p in config.approved_v3_pools} or any(leg.pool.lower() not in pools for leg in plan.legs):
        raise rt.GateFailure("ROUTE_POOL_QUALIFICATION_MISMATCH")
    return tokens


def qualify_route(inputs, plan, config, *, scope_context=None, expected_context=None):
    tokens = _qualify_sender_asset_registry(inputs, plan, config)
    import tax_scope
    if expected_context is None:
        raise rt.GateFailure("TAX_SCOPE_SENDER_CONTEXT_REQUIRED_OR_CHANGED")
    tax_scope.assert_sender_plan(expected_context, plan, config)
    tax_scope.validate(inputs, expected_context, scope_context, config)
    return tokens


def derive_intent(record, proof, config, rpc, inputs, workdir):
    # Public original bytes -> frozen tightening; source gas_used is never used.
    event = record.get("event", record)
    began = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    header = rpc.call("eth_getBlockByNumber", ["latest", False])
    n = rt._rpc_int(header.get("number"), "DERIVE_HEAD_INVALID")
    if n != event["block"] or header.get("hash", "").lower() != event["block_hash"].lower():
        raise rt.GateFailure("DERIVE_SOURCE_HEAD_NOT_CURRENT")
    tight = rt.bind_sender_record_tightened(proof["bridge_binding"], observed_head=n,
            now_epoch=int(time.time()), provided_original_calldata=proof["calldata"])
    plan = rt.ac.decode_arb_calldata(tight["transformed_calldata"])
    import tax_scope
    expected_context = tax_scope.context(config, tight, block_hash=header["hash"],
        source_record_sha256=proof["source_record_sha256"], producer_mono_ns=proof["producer_constructed_mono_ns"],
        boot_id=proof["producer_boot_id"], clock_basis=proof["producer_clock_basis"])
    _qualify_sender_asset_registry(inputs, plan, config)
    scope_context = tax_scope.prepare(inputs, expected_context, config, rpc)
    tokens = qualify_route(inputs, plan, config, scope_context=scope_context, expected_context=expected_context)
    taxpath = workdir / "derived-tax.json"
    taxsha = exclusive(taxpath, {"state": "known_zero_tax", "covered_tokens": tokens,
        "input_manifest_sha256": inputs["sha256"], "qualification_sha256": inputs["qualification_sha256"]})
    intent = rt.RuntimeIntent(chain_id=config.chain_id, to=config.contract, owner=config.owner, value_wei=0,
        calldata=tight["transformed_calldata"], prepared_block=n, prepared_block_hash=header["hash"],
        prepared_unix_ns=0, prepared_max_fee_per_gas_wei=3 * rt._rpc_int(header.get("baseFeePerGas"), "DERIVE_BASE_FEE_INVALID"),
        measured_gas=1, gas_evidence_path=workdir / "not-yet-estimated.json", gas_evidence_sha256="0" * 64,
        tax_evidence_path=taxpath, tax_evidence_sha256=taxsha, kind="arb", tax_state="known_zero_tax", gas_includes_l1=False,
        bridge_binding=proof["bridge_binding"], bridge_final_sha256=tight["transformed_sha256"],
        bridge_min_profit_wei=tight["min_profit_wei"], bridge_max_block=tight["transformed_max_block"],
        bridge_original_sha256=tight["original_sha256"], bridge_observed_head=n,
        producer_constructed_mono_ns=proof["producer_constructed_mono_ns"], producer_boot_id=proof["producer_boot_id"],
        producer_clock_basis=proof["producer_clock_basis"], source_record_sha256=proof["source_record_sha256"],
        test_only_producer=config.test_only_fixture, inputs_path=inputs["path"], inputs_sha256=inputs["sha256"],
        derivation_dir=workdir, tax_scope_context=scope_context)
    exclusive(workdir / "derived-intent.json", {"source_record_sha256": intent.source_record_sha256,
        "tax_scope_context": scope_context,
        "inputs_sha256": inputs["sha256"], "qualification_sha256": inputs["qualification_sha256"],
        "original_calldata_sha256": tight["original_sha256"], "final_calldata_sha256": tight["transformed_sha256"],
        "observed_head": n, "min_profit_wei": plan.min_profit, "deadline": plan.deadline,
        "construct_mono_ns": intent.producer_constructed_mono_ns, "derive_begin_mono_ns": began,
        "derive_end_mono_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC)})
    return intent
