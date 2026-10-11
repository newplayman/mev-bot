from decimal import Decimal
import hashlib
import json
import socket
import time

from scripts.liq_wsnet.r028_trigger_runner import R028TriggerRunner, R028_EOA, SWAP_TOPIC
from scripts.liq_wsnet.r046_triggered_mode import evaluate_results, seeded_routes


POOL = "0x" + "12" * 20
ROUTER = "0x" + "99" * 20
ZERO_TOPIC_ADDR = "0x" + "0" * 24 + "11" * 20


def valid_v3_swap_log(tx_hash, block, tx_index=0, log_index=0, **overrides):
    row = {"address": POOL, "topics": [SWAP_TOPIC, ZERO_TOPIC_ADDR, ZERO_TOPIC_ADDR],
           "data": "0x" + "00" * (32 * 5), "transactionHash": tx_hash,
           "transactionIndex": hex(tx_index), "blockHash": f"0x{block:064x}",
           "blockNumber": hex(block), "logIndex": hex(log_index), "removed": False}
    row.update(overrides)
    return row


def test_seeded_route_allocation_and_dynamic_quota_verdict():
    routes = seeded_routes(20261011)
    assert routes == seeded_routes(20261011)
    assert routes.count("rh_official") == routes.count("blockrazor_us") == 25
    rows = [{"route": route, "nonce": 100 + i, "tx_hash": f"0x{1000+i:064x}",
             "trigger_ref": "feed_message_seq", "frame_ordinal": i + 1,
             "tx_ordinal": 0, "trigger_hash": f"0x{i + 1:064x}",
             "trigger_selector_proof": {"classification": "router_selector_proxy_not_receipt_swap"},
             "trigger_swap_receipt_proof": {"status": "NO_SWAP"}, "k": 1,
             "own_transaction_index": 4} for i, route in enumerate(routes)]
    result = evaluate_results(rows)
    assert result["coverage_status"] == "UNKNOWN" and not result["included_in_total"]
    assert evaluate_results(rows[:4])["coverage_status"] == "DEGENERATE"
    identity_bad = [dict(row) for row in rows]
    identity_bad[1]["nonce"] = identity_bad[0]["nonce"]
    for row in identity_bad:
        row["trigger_swap_receipt_proof"] = {"status": "SWAP", "block_number": row["frame_ordinal"]}
    assert evaluate_results(identity_bad)["coverage_status"] == "UNKNOWN"


def test_mode_config_has_only_computed_conclusion_contract():
    from pathlib import Path
    from scripts.liq_wsnet.r046_triggered_mode import validate_mode_config
    doc = json.loads((Path(__file__).parents[1] / "scripts/liq_wsnet/r046_triggered_mode.json").read_text())
    assert validate_mode_config(doc)["minimum_canonical_swap_blocks"] == 25


class Clock:
    def __init__(self): self.value = 0.0
    def __call__(self): return self.value
    def sleep(self, seconds): self.value += seconds


class Journal:
    ledger_ready = True
    prior_spent = Decimal(0)
    cumulative_spent = Decimal(0)
    today_trigger_count = 0
    route_samples = {}
    run_id = "r046-fake-only"
    machine_id = "fake-machine"
    def __init__(self): self.rows = []
    def append(self, **row): self.rows.append(row)


class Source:
    latest_seen_seq = 0
    def __init__(self, adapter, count, clock): self.adapter = adapter; self.count = count; self.i = 0; self.clock = clock
    def next_event(self, deadline):
        if self.i >= self.count: return None
        next_at = 6.3 * (self.i + 1)
        if next_at > deadline:
            self.clock.value = deadline
            return None
        self.clock.value = next_at
        i = self.i; self.i += 1; self.latest_seen_seq = i + 1
        tx_hash = f"0x{i + 1:064x}"
        self.adapter.trigger_blocks[tx_hash] = 1000 + 2 * i
        self.adapter.latest_trigger = tx_hash
        calldata = "0x12345678" + "00" * 16
        return {"seq": i + 1, "frame_ordinal": i + 1, "tx_ordinal": i % 3,
                "recv_monotonic_ns": time.monotonic_ns(), "match_monotonic_ns": time.monotonic_ns(),
                "tx_hash": tx_hash, "pool_address": "", "candidate_pools": [POOL],
                "swap_topic": SWAP_TOPIC, "match_method": "router_selector_proxy",
                "router_address": ROUTER, "selector": "0x12345678", "calldata": calldata,
                "evidence_sha256": hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()}


class Adapter:
    def __init__(self): self.trigger_blocks = {}; self.own_blocks = {}; self.sent_routes = []
    def preflight(self): return {"status": "READ_ONLY_PREFLIGHT", "chainId": 4663, "key_opened": False}
    def load_signer(self): return object()
    def estimate_gas(self, deadline): return 21000
    def fee_status(self, deadline): return 1, 1
    def warm_status(self, route): return {"socket_alive": True, "connection_reused": True,
                                          "warm_seconds": 2, "limiter_wait_seconds": 0}
    def sign(self, signer, nonce):
        tx_hash = f"0x{nonce:064x}"
        return b"FAKE_ONLY", tx_hash
    def send(self, route, raw, expected, nonce):
        self.sent_routes.append(route)
        self.own_blocks[expected] = self.trigger_blocks[self.latest_trigger] + 1
        return {"send_start_ns": time.monotonic_ns(), "send_end_ns": time.monotonic_ns()}
    def receipt(self, tx_hash, deadline):
        if tx_hash in self.trigger_blocks:
            block = self.trigger_blocks[tx_hash]
            index = 0
            log = valid_v3_swap_log(tx_hash, block, index)
            log.update(getattr(self, "bad_log", {}))
            logs = [log]
        else:
            block, index, logs = self.own_blocks[tx_hash], 0, []
        return {"transactionHash": tx_hash, "blockHash": f"0x{block:064x}", "blockNumber": hex(block),
                "status": "0x1", "gasUsed": "0x5208", "gasUsedForL1": "0x0",
                "transactionIndex": hex(index), "effectiveGasPrice": "0x3b9aca00",
                "from": R028_EOA, "to": R028_EOA, "logs": logs}
    def block(self, number, deadline):
        trigger = next((h for h, b in self.trigger_blocks.items() if b == number), None)
        own = next((h for h, b in self.own_blocks.items() if b == number), None)
        hashes = ([trigger, own] if trigger and own else [trigger] if trigger else [own] if own else [])
        return {"hash": f"0x{number:064x}", "number": hex(number),
                "transactions": [{"hash": h} for h in hashes]}
    def head(self, deadline): return 10000
    def latest_nonce(self, deadline): return 10000


def test_r046_triggered_fake_only_50_run_preserves_journal_and_posthoc_receipt_quota():
    adapter, journal, clock = Adapter(), Journal(), Clock()
    source = Source(adapter, 600, clock)
    config = {"gas_limit": 21000, "gas_hard_limit": 21000, "gas_margin": 0,
              "eth_usd_upper_bound": Decimal("1000"), "max_fee_gwei": Decimal("0.1"),
              "reserve_factor": Decimal("1"), "timeout_seconds": 1, "run_timeout_seconds": 600,
              "fee_refresh_threshold_gwei": "0", "confirmations": 1,
              "eoa": R028_EOA, "starting_nonce": 500,
              "trusted_router_selectors": {ROUTER: ["0x12345678"]},
              "pool_protocols": {POOL: "V3"}}
    probe = R028TriggerRunner(config, POOL, adapter, source, journal, max_triggers=50,
                              r046_triggered_mode=True, seed=20261011,
                              clock=clock, sleep=clock.sleep, observation_timeout_seconds=0)
    results = probe.run()
    evaluation = evaluate_results(results)
    assert evaluation["trigger_count"] == 50
    assert evaluation["route_counts"] == {"rh_official": 25, "blockrazor_us": 25}
    assert evaluation["canonical_swap_blocks"] == 50 and evaluation["coverage_status"] == "PASS"
    assert all(len(row["routes_attempted"]) == 1 for row in results)
    assert all(row["k"] == 1 and row["own_transaction_index"] == 0 for row in results)
    starts = [row for row in journal.rows if row.get("status") == "SEND_START"]
    assert len(starts) == 50
    assert all(b["cadence_clock_seconds"] - a["cadence_clock_seconds"] >= 6
               for a, b in zip(starts, starts[1:]))
    assert all(row["trigger_swap_receipt_proof"].get("basis") == "canonical_receipt_logs"
               for row in results)
    assert sum(row["status"] == "SETTLED" for row in journal.rows) == 50
    no_swap_rows = []
    for row in results:
        changed = dict(row)
        proof = dict(row["trigger_swap_receipt_proof"])
        proof.update(status="NO_SWAP", swap_logs=[])
        changed["trigger_swap_receipt_proof"] = proof
        no_swap_rows.append(changed)
    no_swap = evaluate_results(no_swap_rows)
    assert no_swap["canonical_receipt_n"] == 50
    assert no_swap["canonical_swap_blocks"] == 0
    assert no_swap["coverage_status"] == "UNKNOWN" and not no_swap["included_in_total"]


def test_swap_receipt_evidence_requires_full_identity_registry_and_v3_abi():
    import pytest

    def inspect(log_override=None):
        tx_hash, block = "0x" + "ab" * 32, 1234
        adapter = Adapter()
        adapter.trigger_blocks[tx_hash] = block
        if log_override:
            adapter.bad_log = log_override
        config = {"gas_limit": 21000, "gas_hard_limit": 21000, "eoa": R028_EOA,
                  "starting_nonce": 500, "trusted_router_selectors": {ROUTER: ["0x12345678"]},
                  "pool_protocols": {POOL: "V3"}}
        probe = R028TriggerRunner(config, POOL, adapter, None, Journal(), max_triggers=1,
                                  r046_triggered_mode=True, seed=1)
        try:
            return probe._posthoc_trigger_swap_evidence(tx_hash, time.monotonic() + 1)
        finally:
            probe.executor.shutdown(wait=True)

    valid = inspect()
    assert valid["status"] == "SWAP" and valid["swap_logs"][0]["abi_valid"] is True
    bad_rows = [
        {"topics": [SWAP_TOPIC]},
        {"transactionHash": None},
        {"blockHash": "0x" + "ff" * 32},
        {"logIndex": "0xGG"},
        {"removed": None},
        {"address": "0x" + "aa" * 19},
        {"data": "0x"},
        {"data": "0x" + "00" * 128 + "01" + "00" * 31},
    ]
    for override in bad_rows:
        result = inspect(override)
        assert result["status"] == "UNKNOWN", (override, result)


def test_swap_receipt_evidence_accepts_any_valid_emitter_but_rejects_known_protocol_mismatch():
    tx_hash, block = "0x" + "cd" * 32, 1235
    outsider = "0x" + "aa" * 20
    adapter = Adapter()
    adapter.trigger_blocks[tx_hash] = block
    adapter.bad_log = {"address": outsider}
    config = {"gas_limit": 21000, "gas_hard_limit": 21000, "eoa": R028_EOA,
              "starting_nonce": 500, "pool_protocols": {POOL: "V3"}}
    probe = R028TriggerRunner(config, POOL, adapter, None, Journal(), max_triggers=1,
                              r046_triggered_mode=True, seed=1)
    try:
        result = probe._posthoc_trigger_swap_evidence(tx_hash, time.monotonic() + 1)
    finally:
        probe.executor.shutdown(wait=True)
    assert result["status"] == "SWAP"
    assert result["swap_logs"][0]["pool_registry_binding"] == "canonical_event_abi"
    assert _evaluate_single_swap_result(result)

    adapter = Adapter()
    adapter.trigger_blocks[tx_hash] = block
    adapter.bad_log = {"address": POOL}
    config["pool_protocols"] = {POOL: "V2"}
    probe = R028TriggerRunner(config, POOL, adapter, None, Journal(), max_triggers=1,
                              r046_triggered_mode=True, seed=1)
    try:
        mismatch = probe._posthoc_trigger_swap_evidence(tx_hash, time.monotonic() + 1)
    finally:
        probe.executor.shutdown(wait=True)
    assert mismatch["status"] == "UNKNOWN"
    assert mismatch["reason"] == "swap_log_protocol_registry_mismatch"


def _evaluate_single_swap_result(proof):
    row = {"route": "rh_official", "nonce": 1, "tx_hash": "0x" + "01" * 32,
           "trigger_ref": "feed_message_seq", "frame_ordinal": 1, "tx_ordinal": 0,
           "trigger_hash": proof["transaction_hash"],
           "trigger_selector_proof": {"classification": "router_selector_proxy_not_receipt_swap"},
           "trigger_swap_receipt_proof": proof, "k": 1, "own_transaction_index": 1}
    return evaluate_results([row])["canonical_swap_blocks"] == 1


def test_v2_v3_v4_swap_abi_and_signed_int24_padding():
    from Crypto.Hash import keccak
    from scripts.liq_wsnet.r028_trigger_runner import (
        SWAP_V2_TOPIC, V4_SWAP_TOPIC, _swap_log_abi,
    )

    signatures = {
        "V2": (b"Swap(address,uint256,uint256,uint256,uint256,address)", SWAP_V2_TOPIC),
        "V3": (b"Swap(address,address,int256,int256,uint160,uint128,int24)", SWAP_TOPIC),
        "V4": (b"Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)", V4_SWAP_TOPIC),
    }
    for kind, (signature, topic) in signatures.items():
        digest = keccak.new(digest_bits=256, data=signature).hexdigest()
        assert topic.lower() == "0x" + digest

    addr = "0x" + "0" * 24 + "11" * 20
    v2 = {"topics": [SWAP_V2_TOPIC, addr, addr], "data": "0x" + "00" * 128}
    assert _swap_log_abi(v2, SWAP_V2_TOPIC)[0] == "V2"
    v3_negative_tick = "0x" + "00" * 128 + "ff" * 32
    v3 = {"topics": [SWAP_TOPIC, addr, addr], "data": v3_negative_tick}
    assert _swap_log_abi(v3, SWAP_TOPIC)[0] == "V3"
    malformed_tick = "0x" + "00" * 128 + "00" * 29 + "80" + "00" * 2
    assert _swap_log_abi({**v3, "data": malformed_tick}, SWAP_TOPIC) is None
    v4_topic = "0x" + "0" * 24 + "22" * 20
    v4 = {"topics": [V4_SWAP_TOPIC, "0x" + "33" * 32, v4_topic],
          "data": "0x" + "00" * 192}
    assert _swap_log_abi(v4, V4_SWAP_TOPIC)[0] == "V4"
    assert _swap_log_abi(v4, "0x" + "44" * 32) is None


def test_r046_route_error_settles_known_receipt_and_stops_before_next_nonce():
    class ErrorAdapter(Adapter):
        def __init__(self): super().__init__(); self.sign_nonces = []
        def sign(self, signer, nonce):
            self.sign_nonces.append(nonce)
            return super().sign(signer, nonce)
        def send(self, route, raw, expected, nonce):
            super().send(route, raw, expected, nonce)
            raise TimeoutError("FAKE_ONLY ambiguous route error")
    adapter, journal, clock = ErrorAdapter(), Journal(), Clock()
    source = Source(adapter, 600, clock)
    config = {"gas_limit": 21000, "gas_hard_limit": 21000, "gas_margin": 0,
              "eth_usd_upper_bound": Decimal("1000"), "max_fee_gwei": Decimal("0.1"),
              "reserve_factor": Decimal("1"), "timeout_seconds": 1, "run_timeout_seconds": 600,
              "fee_refresh_threshold_gwei": "0", "confirmations": 1,
              "eoa": R028_EOA, "starting_nonce": 500,
              "trusted_router_selectors": {ROUTER: ["0x12345678"]},
              "pool_protocols": {POOL: "V3"}}
    probe = R028TriggerRunner(config, POOL, adapter, source, journal, max_triggers=50,
                              r046_triggered_mode=True, seed=20261011, clock=clock,
                              sleep=clock.sleep, observation_timeout_seconds=0)
    import pytest
    with pytest.raises(RuntimeError, match="route outcome was UNKNOWN"):
        probe.run()
    assert adapter.sign_nonces == [500]
    assert any(row.get("status") == "SETTLED" and row.get("nonce") == 500 for row in journal.rows)
    assert not any(row.get("nonce") == 501 and row.get("status") in {"SIGNED", "SEND_START"}
                   for row in journal.rows)


def test_r040_fake_provider_three_trigger_r046_e2e(tmp_path):
    from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource

    client, peer = socket.socketpair()
    source = RustSidecarTriggerSource(tmp_path / "fake-sidecar.sock", POOL,
                                      connector=lambda *_: client, r046_seed=4)
    source.connect()
    calldata = "0x12345678" + "00" * 16
    for i in range(3):
        now = time.monotonic_ns()
        tx_hash = f"0x{i + 1:064x}"
        row = {"kind": "event", "protocol_version": 1, "seq": i + 1,
               "frame_ordinal": i + 1, "ordinal": 0, "tx_hash": tx_hash,
               "to": ROUTER, "selector": "0x12345678", "calldata": calldata,
               "calldata_sha256": hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest(),
               "recv_monotonic_ns": now, "decode_monotonic_ns": now + 1,
               "match_monotonic_ns": now + 2}
        peer.sendall((json.dumps(row, separators=(",", ":")) + "\n").encode())
    try:
        events = [source.next_event(time.monotonic() + 2) for _ in range(3)]
    finally:
        source.close(); peer.close()
    assert [row["frame_ordinal"] for row in events] == [1, 2, 3]
    assert [row["tx_ordinal"] for row in events] == [0, 0, 0]
    assert all(row["r046_frame_sampled"] is True for row in events)
    assert all(row["match_method"] == "router_selector_proxy" for row in events)


def test_r046_triggered_cli_50_fake_only_journal(tmp_path, monkeypatch, capsys):
    from scripts.liq_wsnet import r028_trigger_runner as runner
    from scripts.liq_wsnet import r028_feed_provider as provider_module

    config = {"gas_limit": 21000, "gas_hard_limit": 21000, "gas_margin": 0,
              "eth_usd_upper_bound": "1000", "max_fee_gwei": "0.1", "reserve_factor": "1",
              "timeout_seconds": 1, "run_timeout_seconds": 600, "fee_refresh_threshold_gwei": "0",
              "confirmations": 1, "eoa": R028_EOA, "key_file": runner.R028_KEY_FILE,
              "starting_nonce": 500, "target_pool": POOL,
              "trusted_router_selectors": {ROUTER: ["0x12345678"]},
              "routes": {"rh_official": {"endpoint": "fake"}, "blockrazor_us": {"endpoint": "fake"},
                         "eira_az3": {"endpoint": "fake"}}}
    config_path, evidence_path, proof_path, budget_path = [tmp_path / name for name in
        ("config.json", "evidence.json", "proof.json", "budget.json")]
    config["target_pool_evidence_path"] = str(evidence_path)
    config["target_pool_evidence_sha256"] = "a" * 64
    config_path.write_text(json.dumps(config))
    evidence = {"status": "PASS", "method": "unique_signed_tx_to_selector_calldata_contains_registry_pool",
                "feed_raw_sha256": "c" * 64, "target_pool": POOL,
                "trusted_router_selectors": config["trusted_router_selectors"],
                "candidates": [{"pool_address": POOL}],
                "top_candidates": [{"pool_address": POOL, "router_address": ROUTER,
                                    "selector": "0x12345678", "unique_tx_count": 5,
                                    "pool_registry_basis": {"pair": "WETH/USDG", "swap_topic": SWAP_TOPIC,
                                                             "sample_topic_count": 1}}]}
    evidence_path.write_text(json.dumps(evidence)); budget_path.write_text("{}")
    proof_path.write_text(json.dumps({"status": "PREFLIGHT_PASS", "key_opened": False,
                                      "runner_sha256": "a" * 64, "config_sha256": "a" * 64}))
    monkeypatch.setattr(runner, "_config_sha", lambda path: "a" * 64)
    monkeypatch.setattr(runner, "validate_live_config", lambda value: {**value,
        "eth_usd_upper_bound": Decimal(str(value["eth_usd_upper_bound"])),
        "max_fee_gwei": Decimal(str(value["max_fee_gwei"])),
        "reserve_factor": Decimal(str(value["reserve_factor"]))})
    monkeypatch.setattr(runner, "validate_budget_ledger", lambda *a, **k:
                        {"cumulative_spent": Decimal(0), "today_spent": Decimal(0)})
    monkeypatch.setattr(runner, "summarize_r028_journal", lambda *a, **k:
                        {"cumulative_spent": Decimal(0), "today_spent": Decimal(0), "today_trigger_count": 0})
    adapter = Adapter()
    class Provider:
        def connect(self): pass
        def close(self): pass
    def fake_build(config, target_pool, adapter, journal, **options):
        clock = Clock()
        src = Source(adapter, 600, clock)
        obj = R028TriggerRunner(config, target_pool, adapter, src, journal,
            max_triggers=options["max_triggers"], r046_triggered_mode=options["r046_triggered_mode"],
            seed=options["seed"], results_path=options["results_path"], clock=clock,
            sleep=clock.sleep, observation_timeout_seconds=0)
        return obj, Provider()
    monkeypatch.setattr(provider_module, "build_feed_runner", fake_build)
    journal_path = tmp_path / "realistic-fake-journal.jsonl"
    args = ["--live", "--ack-live-risk", "--accepted-runner-sha256", "a" * 64,
            "--config", str(config_path), "--preflight-proof", str(proof_path),
            "--budget-ledger", str(budget_path), "--target-pool-evidence", str(evidence_path),
            "--journal", str(journal_path), "--task-run-id", "r046-fake-only-cli",
            "--max-triggers", "50", "--r046-triggered-probe", "--seed", "20261011"]
    assert runner.main(args, _fake_deps={"adapter": adapter}) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["trigger_count"] == 50 and output["fixture_scope"] == "FAKE_ONLY"
    rows = [json.loads(line) for line in journal_path.read_text().splitlines()]
    assert sum(row.get("status") == "SETTLED" for row in rows) == 50
    assert any(row.get("status") == "ROUTE_RESULT" and row.get("r046_coverage_status") == "PASS" for row in rows)
