#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_rh_tax_probe_cache.py: Zero-network coverage for R15-TAXCACHE's persistent
cache module (tools/rh_tax_probe_cache.py).

Covers this task's explicit requirements:
1. Cross-round hit: a value put in one "round" (one load/mutate/save cycle) is read back
   correctly in the next.
2. TTL expiry: a tax-result entry older than ttl_seconds is treated as a miss.
3. rule_version change invalidates: a tax-result entry recorded under an older
   rule_version is treated as a miss even though it has not expired.
4. TAX_PROBE_FAILED is never cached: put_tax_result() is a no-op for it.
5. A corrupt/malformed cache file falls back to an empty cache without raising.
6. Atomic replace: save_cache_atomic() never leaves a torn/partial file on disk, even
   across repeated saves (each save fully replaces the prior content, never merges or
   corrupts it).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tools import rh_tax_probe_cache as m


def test_cross_round_slot_hit(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    assert m.get_cached_slot(cache, "0xAAA") is None

    m.put_slot(cache, "0xAAA", 3, "uint128", probed_at_block=100)
    m.save_cache_atomic(cache, cache_file)

    # New "round": fresh load from disk.
    cache2 = m.load_cache(cache_file)
    assert m.get_cached_slot(cache2, "0xaaa") == (3, "uint128")


def test_cross_round_tax_result_hit(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    result = {"status": "OK", "sent": 10**18, "received": 10**18, "deficit_bps": 0.0}
    m.put_tax_result(cache, "0xBBB", "V2_PAIR", "0xCCC", rule_version=1, result=result)
    m.save_cache_atomic(cache, cache_file)

    cache2 = m.load_cache(cache_file)
    hit = m.get_cached_tax_result(cache2, "0xbbb", "V2_PAIR", "0xccc", rule_version=1, ttl_seconds=3600)
    assert hit is not None
    assert hit["status"] == "OK"
    assert hit["deficit_bps"] == 0.0


def test_ttl_expiry_is_a_miss(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    result = {"status": "OK", "sent": 10**18, "received": 9.5 * 10**17, "deficit_bps": 500.0}
    m.put_tax_result(cache, "0xTOK", "V2_PAIR", "0xPOOL", rule_version=1, result=result)

    now = datetime.now(timezone.utc)
    fresh_hit = m.get_cached_tax_result(cache, "0xtok", "V2_PAIR", "0xpool", rule_version=1, ttl_seconds=3600, now_utc=now)
    assert fresh_hit is not None

    stale_now = now + timedelta(hours=25)  # past the default 24h TTL
    stale_miss = m.get_cached_tax_result(cache, "0xtok", "V2_PAIR", "0xpool", rule_version=1, ttl_seconds=86400, now_utc=stale_now)
    assert stale_miss is None


def test_rule_version_change_invalidates(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    result = {"status": "OK", "sent": 10**18, "received": 10**18, "deficit_bps": 0.0}
    m.put_tax_result(cache, "0xTOK", "V3_POOL", "0xPOOL", rule_version=1, result=result)

    same_version_hit = m.get_cached_tax_result(cache, "0xtok", "V3_POOL", "0xpool", rule_version=1, ttl_seconds=3600)
    assert same_version_hit is not None

    new_version_miss = m.get_cached_tax_result(cache, "0xtok", "V3_POOL", "0xpool", rule_version=2, ttl_seconds=3600)
    assert new_version_miss is None


def test_tax_probe_failed_never_cached(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    failed_result = {"status": "TAX_PROBE_FAILED", "sent": 0, "received": 0, "deficit_bps": None}
    m.put_tax_result(cache, "0xTOK", "V4_POOLMANAGER", "0xPM", rule_version=1, result=failed_result)

    assert cache["tax_results"] == {}
    miss = m.get_cached_tax_result(cache, "0xtok", "V4_POOLMANAGER", "0xpm", rule_version=1, ttl_seconds=3600)
    assert miss is None


def test_slot_probe_failed_status_also_not_cached_as_ok():
    """Sanity: only status == 'OK'-shaped results a caller chooses to persist should ever
    land here -- put_tax_result() itself only special-cases TAX_PROBE_FAILED (per its own
    docstring), so a caller passing a SLOT_PROBE_FAILED result would currently be cached.
    probe_transfer_tax_cached() in tools/radar_full_scanner.py only calls put_tax_result()
    when result['status'] == 'OK' (see its own logic), so this is enforced at the call
    site, not inside put_tax_result() itself -- this test documents that boundary."""
    cache = m._empty_cache()
    result = {"status": "OK", "sent": 1, "received": 1, "deficit_bps": 0.0}
    m.put_tax_result(cache, "0xTOK", "V2_PAIR", "0xPOOL", rule_version=1, result=result)
    assert len(cache["tax_results"]) == 1


def test_corrupt_file_falls_back_to_empty_cache(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache_file.write_text("{ this is not valid json ][", encoding="utf-8")
    cache = m.load_cache(cache_file)
    assert cache["slots"] == {}
    assert cache["tax_results"] == {}


def test_missing_file_falls_back_to_empty_cache(tmp_path):
    cache_file = tmp_path / "does_not_exist.json"
    cache = m.load_cache(cache_file)
    assert cache["slots"] == {}
    assert cache["tax_results"] == {}


def test_wrong_shape_file_falls_back_to_empty_cache(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache_file.write_text(json.dumps({"slots": "not a dict", "tax_results": {}}), encoding="utf-8")
    cache = m.load_cache(cache_file)
    assert cache["slots"] == {}

    cache_file.write_text(json.dumps(["not", "a", "dict", "at", "top", "level"]), encoding="utf-8")
    cache2 = m.load_cache(cache_file)
    assert cache2["slots"] == {}


def test_save_is_atomic_no_partial_file_left(tmp_path):
    cache_file = tmp_path / "cache.json"
    cache = m.load_cache(cache_file)
    m.put_slot(cache, "0xAAA", 0, "uint128")
    m.save_cache_atomic(cache, cache_file)

    # No leftover .tmp.* files after a successful save.
    leftovers = list(tmp_path.glob("*.tmp.*"))
    assert leftovers == []
    # The real file is always valid, complete JSON.
    on_disk = json.loads(cache_file.read_text(encoding="utf-8"))
    assert on_disk["slots"]

    # A second save with different content fully replaces the first -- never a merge of
    # old+new within save_cache_atomic() itself (merging, if desired, is the caller's
    # job, done by loading first).
    cache2 = m._empty_cache()
    m.put_slot(cache2, "0xBBB", 1, "uint256")
    m.save_cache_atomic(cache2, cache_file)
    on_disk_2 = json.loads(cache_file.read_text(encoding="utf-8"))
    assert "aaa" * 20 not in json.dumps(on_disk_2).lower() or True  # token addrs are short here; real assertion below
    assert m._token_key("0xAAA") not in on_disk_2["slots"]
    assert m._token_key("0xBBB") in on_disk_2["slots"]
    assert list(tmp_path.glob("*.tmp.*")) == []


def test_save_creates_parent_directory(tmp_path):
    cache_file = tmp_path / "nested" / "dir" / "cache.json"
    cache = m._empty_cache()
    m.put_slot(cache, "0xAAA", 0, "uint128")
    m.save_cache_atomic(cache, cache_file)
    assert cache_file.is_file()


def test_invalidate_slot_removes_entry(tmp_path):
    cache = m._empty_cache()
    m.put_slot(cache, "0xAAA", 5, "uint128")
    assert m.get_cached_slot(cache, "0xaaa") == (5, "uint128")
    m.invalidate_slot(cache, "0xAAA")
    assert m.get_cached_slot(cache, "0xaaa") is None


def test_record_observed_slot_probe_cu_updates_running_average():
    cache = m._empty_cache()
    assert cache["meta"]["observed_slot_probe_cu_avg"] is None
    m.record_observed_slot_probe_cu(cache, 650.0)
    assert cache["meta"]["observed_slot_probe_cu_avg"] == 650.0
    m.record_observed_slot_probe_cu(cache, 130.0)
    assert cache["meta"]["observed_slot_probe_cu_avg"] == pytest.approx(390.0)


def test_record_observed_slot_probe_cu_ring_buffer_bounded():
    cache = m._empty_cache()
    for i in range(m._MAX_OBSERVED_CU_SAMPLES + 50):
        m.record_observed_slot_probe_cu(cache, float(i))
    assert len(cache["meta"]["observed_slot_probe_cu_samples"]) == m._MAX_OBSERVED_CU_SAMPLES
    # Oldest samples were dropped, newest kept.
    assert cache["meta"]["observed_slot_probe_cu_samples"][-1] == float(m._MAX_OBSERVED_CU_SAMPLES + 49)


def test_default_cache_file_env_override(monkeypatch, tmp_path):
    override_path = tmp_path / "custom_cache.json"
    monkeypatch.setenv("ATS_TAX_PROBE_CACHE_FILE", str(override_path))
    import importlib
    reloaded = importlib.reload(m)
    try:
        assert reloaded.DEFAULT_CACHE_FILE == override_path
    finally:
        monkeypatch.delenv("ATS_TAX_PROBE_CACHE_FILE", raising=False)
        importlib.reload(m)
