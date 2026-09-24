#!/usr/bin/env python3
"""
tools/test_bsc_alchemy_client.py: zero-network tests for tools/bsc_alchemy_client.py.

No test in this file makes a real HTTP request -- BSCAlchemyClient is always
constructed with an injected `http_opener` callable, or with a directly-supplied
`key=` (bypassing secrets.env/env lookup entirely).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tools.bsc_alchemy_client import (
    ALLOWED_HOST,
    BSCAlchemyClient,
    DisallowedHostError,
    ENDPOINT_ALIAS,
    MonthlyBudgetExceeded,
    RunBudgetExceeded,
    load_bsc_key,
)


def make_client(tmp_path: Path, cu_cap: int = 100_000, rate_per_sec: float = 1000.0, responses=None, key="TEST_KEY"):
    responses = list(responses or [])

    def fake_opener(req, timeout):
        if responses:
            return responses.pop(0)
        return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x1"}).encode("utf-8")

    return BSCAlchemyClient(
        run_cu_cap=cu_cap,
        key=key,
        rate_per_sec=rate_per_sec,
        audit_log_file=tmp_path / "audit.jsonl",
        raw_dir=tmp_path / "raw",
        http_opener=fake_opener,
    )


# --------------------------------------------------------------------------------------
# Key loading
# --------------------------------------------------------------------------------------

def test_load_bsc_key_missing_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("ATS_ALCHEMY_BSC_KEY", raising=False)
    monkeypatch.delenv("ATS_ALCHEMY_KEY2", raising=False)
    monkeypatch.setattr("tools.bsc_alchemy_client.SECRETS_ENV_PATH", tmp_path / "nonexistent.env")
    with pytest.raises(RuntimeError, match="Missing BSC Alchemy key"):
        load_bsc_key()


def test_load_bsc_key_never_falls_back_to_key1_or_key3(monkeypatch, tmp_path):
    monkeypatch.delenv("ATS_ALCHEMY_BSC_KEY", raising=False)
    monkeypatch.delenv("ATS_ALCHEMY_KEY2", raising=False)
    monkeypatch.setenv("ATS_ALCHEMY_KEY1", "SHOULD_NEVER_BE_USED")
    monkeypatch.setenv("ATS_ALCHEMY_KEY3", "SHOULD_NEVER_BE_USED_EITHER")
    monkeypatch.setattr("tools.bsc_alchemy_client.SECRETS_ENV_PATH", tmp_path / "nonexistent.env")
    with pytest.raises(RuntimeError):
        load_bsc_key()


def test_load_bsc_key_from_env(monkeypatch, tmp_path):
    monkeypatch.setattr("tools.bsc_alchemy_client.SECRETS_ENV_PATH", tmp_path / "nonexistent.env")
    monkeypatch.setenv("ATS_ALCHEMY_BSC_KEY", "abc123")
    assert load_bsc_key() == "abc123"


def test_load_bsc_key_from_secrets_file_prefers_bsc_key_name(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("ATS_ALCHEMY_KEY1=rh_key_value\nATS_ALCHEMY_BSC_KEY=bsc_key_value\nATS_ALCHEMY_KEY2=fallback_value\n")
    monkeypatch.setattr("tools.bsc_alchemy_client.SECRETS_ENV_PATH", secrets)
    assert load_bsc_key() == "bsc_key_value"


# --------------------------------------------------------------------------------------
# Host allowlist
# --------------------------------------------------------------------------------------

def test_host_allowlist_accepts_correct_host(tmp_path):
    c = make_client(tmp_path)
    assert ALLOWED_HOST in c.url


def test_host_allowlist_rejects_mismatched_host(tmp_path):
    with pytest.raises(DisallowedHostError):
        BSCAlchemyClient(
            run_cu_cap=1000, key="TEST_KEY", allowed_host="some-other-host.example.com",
            audit_log_file=tmp_path / "a.jsonl", raw_dir=tmp_path / "raw",
            http_opener=lambda req, timeout: (200, b"{}"),
        )


# --------------------------------------------------------------------------------------
# CU accounting / run cap
# --------------------------------------------------------------------------------------

def test_call_raw_accounts_cu_and_writes_audit_log_without_key(tmp_path):
    c = make_client(tmp_path, cu_cap=1000)
    res = c.eth_chain_id()
    assert res["ok"] is True
    assert c.run_cu_used == 10  # eth_chainId weight
    audit_lines = (tmp_path / "audit.jsonl").read_text().strip().splitlines()
    assert len(audit_lines) == 1
    rec = json.loads(audit_lines[0])
    assert rec["endpoint_alias"] == ENDPOINT_ALIAS
    assert rec["method"] == "eth_chainId"
    assert "TEST_KEY" not in json.dumps(rec)
    assert rec["cu_cost"] == 10


def test_run_cu_cap_enforced_before_dispatch(tmp_path):
    c = make_client(tmp_path, cu_cap=5)  # eth_chainId costs 10 > cap
    with pytest.raises(RunBudgetExceeded):
        c.eth_chain_id()
    # No audit record should have been written for a call that never dispatched.
    assert not (tmp_path / "audit.jsonl").exists() or (tmp_path / "audit.jsonl").read_text() == ""


def test_run_cu_cap_stops_mid_batch(tmp_path):
    c = make_client(tmp_path, cu_cap=15)  # allows exactly one eth_chainId (10) then blocks a second
    c.eth_chain_id()
    with pytest.raises(RunBudgetExceeded):
        c.eth_chain_id()
    assert c.run_cu_used == 10


# --------------------------------------------------------------------------------------
# Rate limiting
# --------------------------------------------------------------------------------------

def test_rate_limit_enforces_minimum_interval(tmp_path, monkeypatch):
    c = make_client(tmp_path, rate_per_sec=5.0)
    assert c.min_interval_sec == pytest.approx(0.2)

    times = [100.0]
    sleeps = []

    def fake_time():
        return times[0]

    def fake_sleep(sec):
        sleeps.append(sec)
        times[0] += sec

    monkeypatch.setattr("tools.bsc_alchemy_client.time.time", fake_time)
    monkeypatch.setattr("tools.bsc_alchemy_client.time.sleep", fake_sleep)

    c.eth_chain_id()
    times[0] += 0.01  # only 10ms elapsed before the second call
    c.eth_chain_id()
    assert sleeps, "expected a sleep to enforce the >=0.2s interval"
    assert sleeps[0] == pytest.approx(0.19, abs=0.01)


# --------------------------------------------------------------------------------------
# Monthly guard
# --------------------------------------------------------------------------------------

def _write_audit_entry(path: Path, cu_cost: int, when: datetime):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "timestamp_utc": when.isoformat(),
            "endpoint_alias": ENDPOINT_ALIAS,
            "method": "eth_call",
            "cu_cost": cu_cost,
        }) + "\n")


def test_monthly_guard_passes_when_projection_under_threshold(tmp_path):
    c = make_client(tmp_path)
    now = datetime(2026, 9, 10, tzinfo=timezone.utc)  # day 10 of a 30-day month
    _write_audit_entry(c.audit_log_file, cu_cost=1000, when=now)
    # used=1000 over 10/30 days -> projected 3000 by month end, well under 55% of 30M.
    result = c.check_monthly_guard(planned_additional_cu=0, now=now)
    assert result["passed"] is True
    assert result["projected_month_end_cu"] == pytest.approx(3000.0, rel=0.01)


def test_monthly_guard_trips_when_projection_exceeds_threshold(tmp_path):
    c = make_client(tmp_path)
    now = datetime(2026, 9, 10, tzinfo=timezone.utc)
    # used=6,000,000 over 10/30 days -> projected 18,000,000 by month end, which is
    # exactly 60% of 30,000,000 -- above the 55% threshold.
    _write_audit_entry(c.audit_log_file, cu_cost=6_000_000, when=now)
    with pytest.raises(MonthlyBudgetExceeded):
        c.check_monthly_guard(planned_additional_cu=0, now=now)


def test_monthly_guard_ignores_other_months_and_other_keys(tmp_path):
    c = make_client(tmp_path)
    now = datetime(2026, 9, 10, tzinfo=timezone.utc)
    last_month = datetime(2026, 8, 15, tzinfo=timezone.utc)
    _write_audit_entry(c.audit_log_file, cu_cost=29_000_000, when=last_month)
    with open(c.audit_log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "timestamp_utc": now.isoformat(), "endpoint_alias": "alchemy-rh-key1", "method": "eth_call", "cu_cost": 29_000_000,
        }) + "\n")
    result = c.check_monthly_guard(planned_additional_cu=0, now=now)
    assert result["used_cu_this_month"] == 0
    assert result["passed"] is True


def test_monthly_guard_includes_planned_additional_cu(tmp_path):
    c = make_client(tmp_path)
    now = datetime(2026, 9, 1, tzinfo=timezone.utc)  # day 1: no extrapolation multiplier beyond 1x
    with pytest.raises(MonthlyBudgetExceeded):
        c.check_monthly_guard(planned_additional_cu=17_000_000, now=now)  # > 55% of 30M alone


# --------------------------------------------------------------------------------------
# R14-BSCMETA2 additions: eth_getCode / eth_blockNumber / eth_getTransactionByHash
# convenience wrappers (needed by tools/bsc_pool_meta_v2_fetch.py's Multicall3 pool
# metadata fetch and V4/Infinity-CL PoolKey probe; added here rather than duplicated in
# a second client, per main-reviewer instruction to keep one audited BSC Alchemy client).
# --------------------------------------------------------------------------------------

def test_eth_get_code_lowercases_address_and_accounts_cu(tmp_path):
    responses = [(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x6001600155"}).encode())]
    c = make_client(tmp_path, responses=responses)
    res = c.eth_get_code("0xABCDEF0000000000000000000000000000000001")
    assert res["ok"] is True
    assert res["result"] == "0x6001600155"
    assert c.run_cu_used == 26  # eth_getCode weight
    rec = json.loads((tmp_path / "audit.jsonl").read_text().strip().splitlines()[0])
    assert rec["method"] == "eth_getCode"
    assert rec["params"][0] == "0xabcdef0000000000000000000000000000000001"


def test_eth_get_code_empty_bytecode_is_still_ok_true(tmp_path):
    responses = [(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x"}).encode())]
    c = make_client(tmp_path, responses=responses)
    res = c.eth_get_code("0x" + "11" * 20)
    assert res["ok"] is True
    assert res["result"] == "0x"


def test_eth_block_number_returns_hex_result(tmp_path):
    responses = [(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x7614bae"}).encode())]
    c = make_client(tmp_path, responses=responses)
    res = c.eth_block_number()
    assert res["ok"] is True
    assert res["result"] == "0x7614bae"
    assert c.run_cu_used == 10  # eth_blockNumber weight


def test_eth_get_transaction_by_hash_lowercases_hash_and_returns_to_field(tmp_path):
    tx_result = {"to": "0xDEADBEEF00000000000000000000000000000001", "hash": "0xabc"}
    responses = [(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": tx_result}).encode())]
    c = make_client(tmp_path, responses=responses)
    res = c.eth_get_transaction_by_hash("0xABC123")
    assert res["ok"] is True
    assert res["result"]["to"] == "0xDEADBEEF00000000000000000000000000000001"
    assert c.run_cu_used == 20  # eth_getTransactionByHash weight
    rec = json.loads((tmp_path / "audit.jsonl").read_text().strip().splitlines()[0])
    assert rec["params"][0] == "0xabc123"


def test_eth_get_transaction_by_hash_not_found_returns_ok_with_none_result(tmp_path):
    responses = [(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": None}).encode())]
    c = make_client(tmp_path, responses=responses)
    res = c.eth_get_transaction_by_hash("0x" + "ff" * 32)
    assert res["ok"] is True
    assert res["result"] is None
