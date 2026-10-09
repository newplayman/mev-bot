#!/usr/bin/env python3
"""Offline fixtures for R010 scheduling and exact-block rules."""
from datetime import datetime, timezone

import os
import threading
import time

from r010_rpc_compare import (MethodGate, exact_block_matches, load_endpoint, retry_after_seconds,
                              disable_endpoint_group_for_status, safe_error_class, sanitize_text, valid_block_result,
                              valid_eth_call_result, valid_null_result)

HERE = os.path.dirname(__file__)


class FakeTime:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_shared_method_gate_and_deadline():
    t = FakeTime()
    gate = MethodGate(1.05, t.clock, t.sleep)
    with gate.request_slot(102) as first:
        pass
    with gate.request_slot(102) as second:
        pass
    assert first == 100.0 and second == 101.05
    try:
        with gate.request_slot(100.4):
            pass
    except TimeoutError:
        pass
    else:
        raise AssertionError("deadline must stop a queued request")
    try:
        with gate.request_slot(102, stopped=lambda: True):
            pass
    except InterruptedError:
        pass
    else:
        raise AssertionError("stop signal must prevent a queued request")
    before = len(gate.sent_starts)
    gate.disabled = True
    try:
        with gate.request_slot(102):
            pass
    except InterruptedError:
        pass
    else:
        raise AssertionError("disabled endpoint gate must prevent another alias request")
    assert len(gate.sent_starts) == before
    print("PASS shared_method_gate interval/deadline/stop/group-disable")


def test_4xx_disables_alias_group_except_429():
    for status in (400, 403):
        gate = MethodGate(1.05)
        assert disable_endpoint_group_for_status(gate, status)
        try:
            with gate.request_slot(time.monotonic() + 0.1):
                pass
        except InterruptedError:
            pass
        else:
            raise AssertionError("client-error endpoint alias must stop")
    gate = MethodGate(1.05)
    assert not disable_endpoint_group_for_status(gate, 429)
    assert not gate.disabled
    print("PASS same-endpoint 400/403 disable alias group; 429 remains on Retry-After path")


def test_retry_after_backoff_blocks_shared_gate():
    t = FakeTime()
    gate = MethodGate(1.05, t.clock, t.sleep)
    gate.defer(retry_after_seconds("2.5", datetime(2026, 10, 9, tzinfo=timezone.utc)))
    with gate.request_slot(104) as start:
        assert start == 102.5
    print("PASS 429 Retry-After defers the shared provider gate")


def test_concurrent_requests_serialize_endpoint_gate():
    gate = MethodGate(0.03)
    starts = []
    def worker():
        with gate.request_slot(time.monotonic() + 1.0) as start:
            starts.append(start)
    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(starts) == 2 and abs(starts[0] - starts[1]) >= 0.03
    print("PASS concurrent source workers serialize a shared endpoint gate")


def test_retry_after_429_forms():
    now = datetime(2026, 10, 9, tzinfo=timezone.utc)
    assert retry_after_seconds("2.5", now) == 2.5
    assert retry_after_seconds("Fri, 09 Oct 2026 00:00:03 GMT", now) == 3.0
    assert retry_after_seconds("bad", now) is None
    print("PASS retry_after numeric/date/malformed")


def test_exact_block_match_does_not_infer_from_height():
    data = {
        "official": {10: "0xaaa", 11: "0xbbb", 12: "0xccc"},
        "main": {10: "0xaaa", 11: "0xbbb", 12: "0xddd"},
        "shadow": {10: "0xaaa", 11: "0xeee", 12: "0xccc"},
    }
    assert exact_block_matches(data) == {10: "0xaaa"}
    print("PASS exact_block_match equal height with divergent hashes excluded")


def test_null_and_header_validation():
    null_row = {"http_status": 200, "valid_jsonrpc": True, "result_is_null": True, "result": None}
    error_row = {"http_status": 200, "valid_jsonrpc": False, "result_is_null": False, "result": None}
    header = {"http_status": 200, "valid_jsonrpc": True,
              "result": {"number": "0x10", "hash": "0x" + "a" * 64}}
    wrong_number = {"http_status": 200, "valid_jsonrpc": True,
                    "result": {"number": "0x11", "hash": "0x" + "a" * 64}}
    assert valid_null_result(null_row) and not valid_null_result(error_row)
    assert valid_block_result(header, 16) and not valid_block_result(wrong_number, 16)
    print("PASS only valid JSON-RPC null counts as unseen; header number/hash validated")


def test_eth_call_result_must_be_abi_word():
    good = {"http_status": 200, "valid_jsonrpc": True, "error_class": None, "result": "0x" + "1" * 64}
    short = {"http_status": 200, "valid_jsonrpc": True, "error_class": None, "result": "0x01"}
    error = {"http_status": 200, "valid_jsonrpc": True, "error_class": "RpcError", "result": None}
    assert valid_eth_call_result(good)
    assert not valid_eth_call_result(short) and not valid_eth_call_result(error)
    print("PASS eth_call latency sample requires a valid uint256 ABI word")


def test_launch_wrapper_is_secret_free_and_has_hard_wall():
    path = os.path.join(HERE, "run_r010_rpc_compare_ohio.sh")
    with open(path, encoding="utf-8") as f:
        script = f.read()
    assert "timeout --signal=TERM --kill-after=0.1s 1800s" in script
    assert '"$HOME/rh/secrets.env"' in script
    assert '"$HOME/rh/rh_shadow_secrets.env"' in script
    assert '"$HOME/rh/secrets/rpc_bench.env"' in script
    assert "CHAINSTACK_RH_HTTP=" not in script and "https://" not in script
    print("PASS launch wrapper references only authorized files; task-only 1800s hard wall; no endpoints/credentials")


def test_errors_are_redacted_and_allowlisted():
    assert "secretvalue" not in sanitize_text("https://user:secretvalue@rpc.invalid/path")
    assert "api_key=[redacted]" in sanitize_text("api_key=secretvalue")
    assert safe_error_class(RuntimeError("https://u:p@host/key")) == "RequestError"
    print("PASS safe_error_class allowlist and endpoint/token redaction")


def test_same_name_credentials_are_source_isolated():
    main = load_endpoint(os.path.join(HERE, "fixtures", "r010_main.fixture"), "CHAINSTACK_RH_HTTP")
    shadow = load_endpoint(os.path.join(HERE, "fixtures", "r010_shadow.fixture"), None)
    alchemy = load_endpoint(os.path.join(HERE, "fixtures", "r010_alchemy.fixture"), "ATS_ALCHEMY_RH_HTTP")
    assert main.startswith("https://main-fixture.invalid/")
    assert shadow.startswith("https://shadow-fixture.p2pify.com/")
    assert alchemy.startswith("https://alchemy-fixture.invalid/")
    print("PASS same-name main/shadow env vars remain isolated; Alchemy named env resolves")


def test_shadow_discovery_is_http_chainstack_and_fail_closed():
    fixtures = os.path.join(HERE, "fixtures")
    alias = load_endpoint(os.path.join(fixtures, "r010_shadow_aliases.fixture"), None)
    assert alias == "https://same-fixture.p2pify.com/placeholder"
    try:
        load_endpoint(os.path.join(fixtures, "r010_shadow_ambiguous.fixture"), None)
    except RuntimeError as exc:
        assert "credential-source-ambiguous" in str(exc)
        assert "CHAINSTACK_RH_HTTP" in str(exc) and "RH_SHADOW_RPC_HTTP_URL" in str(exc)
    else:
        raise AssertionError("distinct shadow endpoint aliases must be ambiguous")
    try:
        load_endpoint(os.path.join(fixtures, "r010_shadow_unmatched.fixture"), None)
    except RuntimeError as exc:
        assert "credential-source-failed-22" in str(exc)
    else:
        raise AssertionError("WSS/unrelated provider fixture must not be selected")
    try:
        load_endpoint(os.path.join(fixtures, "r010_shadow_lookalikes.fixture"), None)
    except RuntimeError as exc:
        assert "endpoint-scheme-invalid" in str(exc)
    else:
        raise AssertionError("Chainstack lookalike domains and userinfo must not be selected")
    try:
        load_endpoint(os.path.join(fixtures, "r010_shadow_trusted_domains.fixture"), None)
    except RuntimeError as exc:
        assert "credential-source-ambiguous" in str(exc)
    else:
        raise AssertionError("all three explicitly trusted domain suffixes must be eligible")
    print("PASS shadow discovery selects unique HTTPS endpoint, deduplicates equal aliases, rejects ambiguity/lookalikes/userinfo/non-HTTP providers, accepts only explicit trusted suffixes")


if __name__ == "__main__":
    test_shared_method_gate_and_deadline()
    test_4xx_disables_alias_group_except_429()
    test_retry_after_backoff_blocks_shared_gate()
    test_concurrent_requests_serialize_endpoint_gate()
    test_retry_after_429_forms()
    test_exact_block_match_does_not_infer_from_height()
    test_null_and_header_validation()
    test_eth_call_result_must_be_abi_word()
    test_launch_wrapper_is_secret_free_and_has_hard_wall()
    test_errors_are_redacted_and_allowlisted()
    test_same_name_credentials_are_source_isolated()
    test_shadow_discovery_is_http_chainstack_and_fail_closed()
