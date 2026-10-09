import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.error
from unittest.mock import MagicMock, patch

import pytest

# Ensure tools/onchain_research is on path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "onchain_research"))

from gen_rh_rpc_pool import (
    ALLOWED_METHODS,
    DEFAULT_CONFIG_PATH,
    EndpointPacer,
    RhRpcPool,
    redact_secret_url,
)


def test_pool_json_structure_and_chain_id():
    """Verify rh_rpc_pool.json loads with correct RH chain ID and defaults."""
    assert os.path.exists(DEFAULT_CONFIG_PATH)
    with open(DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["chain_id"] == 4663
    assert data["chain_id_hex"].lower() == "0x1237"
    assert data["defaults"]["hard_cap_rps"] <= 5.0
    assert data["defaults"]["default_rps"] <= 5.0

    # Ensure no API keys or token strings in URLs
    for ep in data["endpoints"]:
        url = ep.get("url", "")
        assert "key=" not in url
        assert "token=" not in url
        assert "secret=" not in url


def test_method_allowlist():
    """Verify method allowlist accepts safe read-only methods and rejects non-whitelisted."""
    pool = RhRpcPool(pacing_db=None)

    for method in ["eth_blockNumber", "eth_call", "eth_getCode", "eth_getLogs", "eth_chainId"]:
        assert pool.is_method_allowed(method) is True

    disallowed = ["eth_sendRawTransaction", "personal_sign", "debug_traceTransaction", "admin_nodeInfo"]
    for method in disallowed:
        assert pool.is_method_allowed(method) is False
        with pytest.raises(ValueError, match="not in allowed read-only RPC methods"):
            pool.request(method)


def test_endpoint_filtering_and_priority():
    """Verify routing matches capabilities (archive vs head) and research priority."""
    pool = RhRpcPool(pacing_db=None)

    # 1. Historical request must filter to archive-capable endpoints (Pocket, dRPC)
    hist_candidates = pool.get_candidate_endpoints("eth_call", block_param=hex(83000000))
    hist_aliases = [ep["alias"] for ep in hist_candidates]
    assert "rh_pocket" in hist_aliases
    assert "rh_drpc" in hist_aliases
    assert "rh_official" not in hist_aliases
    assert "rh_blxr" not in hist_aliases
    # Priority order: pocket (1) before drpc (2)
    assert hist_aliases.index("rh_pocket") < hist_aliases.index("rh_drpc")

    # 2. Latest head request allows official and blxr
    head_candidates = pool.get_candidate_endpoints("eth_blockNumber")
    head_aliases = [ep["alias"] for ep in head_candidates]
    assert "rh_pocket" in head_aliases
    assert "rh_drpc" in head_aliases
    assert "rh_official" in head_aliases
    assert "rh_blxr" in head_aliases
    # Research priority: non-official before official
    assert head_aliases.index("rh_pocket") < head_aliases.index("rh_official")
    assert head_aliases.index("rh_drpc") < head_aliases.index("rh_official")

    # 3. Large span getLogs (>100 blocks) filters out dRPC (free limit <= 100) and blxr (no getLogs)
    large_logs = pool.get_candidate_endpoints("eth_getLogs", span_blocks=1000)
    large_log_aliases = [ep["alias"] for ep in large_logs]
    assert "rh_pocket" in large_log_aliases
    assert "rh_official" in large_log_aliases
    assert "rh_drpc" not in large_log_aliases
    assert "rh_blxr" not in large_log_aliases


def test_offline_pacing_sqlite_and_in_process():
    """Verify SQLite cross-process safety flag and rate gap enforcement."""
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "test_pacing.db")

    # SQLite pacer
    pacer_sql = EndpointPacer(db_path=db_path, hard_cap_rps=5.0)
    assert pacer_sql.is_cross_process_safe is True

    # Pacing gap: at 4 rps, gap should be >= 0.24s
    t0 = time.time()
    pacer_sql.wait_and_mark("test_ep", target_rps=4.0)
    pacer_sql.wait_and_mark("test_ep", target_rps=4.0)
    elapsed = time.time() - t0
    assert elapsed >= 0.23

    # In-process pacer (db_path=None) must NOT claim cross-process safety
    pacer_inproc = EndpointPacer(db_path=None, hard_cap_rps=5.0)
    assert pacer_inproc.is_cross_process_safe is False


def test_offline_fallback_and_429_cooldown():
    """Verify 429 exponential cooldown and safe fallback to next candidate."""
    custom_config = {
        "chain_id": 4663,
        "defaults": {
            "hard_cap_rps": 5.0,
            "default_rps": 5.0,
            "cooldown_base_s": 2.0,
            "cooldown_multiplier": 2.0,
        },
        "endpoints": [
            {
                "alias": "ep_primary",
                "url": "http://127.0.0.1:9991",
                "tier": 0,
                "priority": 1,
                "enabled": True,
                "capabilities": {"head_state": True},
            },
            {
                "alias": "ep_secondary",
                "url": "http://127.0.0.1:9992",
                "tier": 0,
                "priority": 2,
                "enabled": True,
                "capabilities": {"head_state": True},
            },
        ],
    }

    pool = RhRpcPool(config_dict=custom_config, pacing_db=None)

    def mock_urlopen(req, timeout=10.0):
        url = req.full_url
        if "9991" in url:
            # Simulate 429 Too Many Requests on primary
            fp = MagicMock()
            fp.read.return_value = b'{"error": "rate limit"}'
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, fp)
        elif "9992" in url:
            resp = MagicMock()
            resp.read.return_value = b'{"jsonrpc": "2.0", "id": 1, "result": "0x502d000"}'
            resp.__enter__.return_value = resp
            return resp
        raise RuntimeError("Unexpected url")

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        res = pool.request("eth_blockNumber")
        assert res["result"] == "0x502d000"

    # Verify fallback event recorded
    assert pool.stats["fallback_events"] == 1
    assert "http_429:ep_primary" in pool.stats["fallback_reasons"]
    assert pool.stats["endpoint_attempts"]["ep_primary"] == 1
    assert pool.stats["endpoint_attempts"]["ep_secondary"] == 1
    assert pool.stats["endpoint_successes"]["ep_secondary"] == 1
    assert pool.get_fallback_share() == 1.0  # 1 fallback event / 1 request


def test_alchemy_verification_and_secret_redaction():
    """Verify Alchemy is UNCONFIGURED by default, and secrets are strictly redacted."""
    pool = RhRpcPool(pacing_db=None)
    alchemy_ep = next((ep for ep in pool.endpoints if ep["tier"] == 2), None)
    assert alchemy_ep is not None
    # No credentials in environment for RH
    assert alchemy_ep.get("status") == "UNCONFIGURED"
    assert alchemy_ep.get("enabled") is False

    # Test URL redaction utility
    secret_url = "https://rh-mainnet.g.alchemy.com/v2/secret_api_key_12345"
    redacted = redact_secret_url(secret_url)
    assert "secret_api_key_12345" not in redacted
    assert "<REDACTED>" in redacted

    query_secret_url = "https://rpc.example.com?apiKey=very_secret_token_abc"
    redacted_query = redact_secret_url(query_secret_url)
    assert "very_secret_token_abc" not in redacted_query
    assert "<REDACTED>" in redacted_query


def test_bounded_live_smoke():
    """Fast bounded live smoke test against live public RH endpoints."""
    pool = RhRpcPool(pacing_db=None)
    res = pool.request("eth_chainId")
    assert res.get("result") == "0x1237"

    bn_res = pool.request("eth_blockNumber")
    bn = int(bn_res["result"], 16)
    assert bn > 80_000_000
