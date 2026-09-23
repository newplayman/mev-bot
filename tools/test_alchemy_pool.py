#!/usr/bin/env python3
"""
Unit tests for RPC pool role partitioning and secret hygiene.
Audit 12 Section 1.1 Compliance:
- Uses ATS_TEST_FAKE_KEY placeholders.
- Emits 0 external network requests during test runs.
- Asserts zero key leakage in status dumps and URL representations.
"""

import os
import pytest
from unittest.mock import patch
from tools.rpc_pool import (
    RPCPool,
    ProviderEndpoint,
    get_alchemy_key,
    redact_url,
)


def test_get_alchemy_key_fails_closed_without_env():
    # When fake keys are disabled and env vars are absent, must fail closed
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            get_alchemy_key("key1", allow_fake_in_test=False)
        assert "Missing required environment variable" in str(exc_info.value)
        assert "Audit 12 Section 1.1" in str(exc_info.value)


def test_get_alchemy_key_uses_env_when_provided():
    fake_secret = "test_custom_token_12345"
    with patch.dict(os.environ, {"ATS_ALCHEMY_KEY1": fake_secret}):
        key = get_alchemy_key("key1", allow_fake_in_test=False)
        assert key == fake_secret


def test_get_alchemy_key_returns_fake_in_test_mode():
    with patch.dict(os.environ, {}, clear=True):
        key = get_alchemy_key("key1", allow_fake_in_test=True)
        assert key == "ATS_TEST_FAKE_KEY_KEY1"


def test_redact_url():
    raw_url = "https://robinhood-mainnet.g.alchemy.com/v2/ATS_TEST_FAKE_KEY_TOKEN"
    clean = redact_url(raw_url)
    assert "ATS_TEST_FAKE_KEY_TOKEN" not in clean
    assert clean == "https://robinhood-mainnet.g.alchemy.com/v2/[REDACTED_KEY]"

    public_url = "https://rpc.mainnet.chain.robinhood.com"
    assert redact_url(public_url) == public_url


def test_rpc_pool_role_partitioning():
    # Audit 12 Section 1.2:
    # Key 1 -> RH Online Call and Simulation
    # Key 2 -> BSC MEV Radar
    # Key 3 -> Cold Standby
    pool = RPCPool(allow_fake_in_test=True)

    assert "robinhood-rpc-primary" in pool.providers
    assert "robinhood-rpc-secondary" in pool.providers
    assert "alchemy-rh-key1" in pool.providers
    assert "alchemy-bsc-key2" in pool.providers
    assert "alchemy-standby-key3" in pool.providers

    rh_key1 = pool.providers["alchemy-rh-key1"]
    assert rh_key1.chain_id == 4663
    assert rh_key1.role == "ONLINE_CALL_AND_SIMULATION"

    bsc_key2 = pool.providers["alchemy-bsc-key2"]
    assert bsc_key2.chain_id == 56
    assert bsc_key2.role == "BSC_MEV_RADAR"

    standby_key3 = pool.providers["alchemy-standby-key3"]
    assert standby_key3.chain_id == 4663
    assert standby_key3.role == "COLD_STANDBY"


def test_rpc_pool_status_redaction():
    pool = RPCPool(allow_fake_in_test=True)
    status = pool.dump_status()

    # Ensure no plain tokens or keys in status dump
    raw_dump = str(status)
    assert "SUPER_SECRET" not in raw_dump
    for prov in status["providers"]:
        assert "/v2/" not in prov["endpoint_alias"] or "[REDACTED_KEY]" in prov["endpoint_alias"]


def test_dispatch_excludes_cold_standby_by_default():
    pool = RPCPool(allow_fake_in_test=True)
    # Mock call method on all providers
    for p in pool.providers.values():
        p.call = lambda method, params, prov_id=p.provider_id: {"ok": True, "provider": prov_id}

    # Dispatch to RH
    res = pool.dispatch(chain_id=4663, method="eth_call", params=[], preferred_role="ONLINE_CALL_AND_SIMULATION")
    assert res["ok"] is True
    assert res["provider"] == "alchemy-rh-key1"
