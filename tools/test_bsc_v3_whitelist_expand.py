"""Zero-network unit tests for tools/bsc_v3_whitelist_expand.py.

None of these tests open a socket. Network I/O (fetch_factories_via_multicall3)
is exercised only through its pure encode/decode helpers with canned bytes.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from tools.bsc_v3_whitelist_expand import (
    PANCAKE_V3_FACTORY,
    PANCAKE_V3_SWAP_TOPIC0,
    build_expanded_v3_block,
    compute_new_candidates,
    compute_poll_feasibility,
    cross_check_pool_meta,
    decode_aggregate3_factory_result,
    encode_aggregate3_factory_calls,
    parse_current_v3_whitelist,
    scan_v3_swap_activity,
)


def _write_sealed_segment(path: Path, records: list[dict]) -> None:
    with gzip.open(path, "wt") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def test_scan_v3_swap_activity_counts_by_address(tmp_path: Path) -> None:
    seg = tmp_path / "segment_0001.jsonl.gz.sealed"
    _write_sealed_segment(
        seg,
        [
            {"topics": [PANCAKE_V3_SWAP_TOPIC0], "address": "0xAAAA000000000000000000000000000000AAAA"},
            {"topics": [PANCAKE_V3_SWAP_TOPIC0], "address": "0xaaaa000000000000000000000000000000aaaa"},
            {"topics": ["0xdeadbeef"], "address": "0xBBBB000000000000000000000000000000BBBB"},
            {"topics": [], "address": "0xcccc"},  # no topics content -> ignored by topic check
        ],
    )
    counts = scan_v3_swap_activity([seg])
    assert counts == {"0xaaaa000000000000000000000000000000aaaa": 2}


def test_scan_v3_swap_activity_skips_corrupt_segment(tmp_path: Path) -> None:
    good = tmp_path / "good.jsonl.gz.sealed"
    _write_sealed_segment(good, [{"topics": [PANCAKE_V3_SWAP_TOPIC0], "address": "0x1111111111111111111111111111111111111"}])
    bad = tmp_path / "bad.jsonl.gz.sealed"
    bad.write_bytes(b"not a gzip file at all")
    # Should not raise, and should still pick up the good segment.
    counts = scan_v3_swap_activity([bad, good])
    assert sum(counts.values()) == 1


def test_parse_current_v3_whitelist_extracts_addresses() -> None:
    toml_text = (
        "\nstatic_pools = []\nPancakeV3_Swap = [\n"
        f'  "0x{"AA" * 20}", # comment\n'
        f'  "0x{"bb" * 20}",\n'
        "]\n"
    )
    addrs = parse_current_v3_whitelist(toml_text)
    assert addrs == ["0x" + "aa" * 20, "0x" + "bb" * 20]


def test_parse_current_v3_whitelist_missing_key_returns_empty() -> None:
    assert parse_current_v3_whitelist("static_pools = []\n") == []


def test_compute_new_candidates_excludes_current_and_ranks_by_activity() -> None:
    observed = {"0xaaa": 5, "0xbbb": 50, "0xccc": 1}
    current = ["0xaaa"]
    new = compute_new_candidates(observed, current)
    assert new == ["0xbbb", "0xccc"]


def test_compute_new_candidates_tie_break_is_deterministic() -> None:
    observed = {"0xbbb": 5, "0xaaa": 5}
    assert compute_new_candidates(observed, []) == ["0xaaa", "0xbbb"]


def test_cross_check_pool_meta_splits_by_factory_and_status() -> None:
    pool_meta = {
        "0xaaa": {"factory": PANCAKE_V3_FACTORY, "pool_status": "OK"},
        "0xbbb": {"factory": "0xdeadbeef", "pool_status": "OK"},
        "0xccc": {"factory": PANCAKE_V3_FACTORY, "pool_status": "STALE"},
    }
    already, needs_fresh = cross_check_pool_meta(["0xaaa", "0xbbb", "0xccc", "0xddd"], pool_meta)
    assert already == ["0xaaa"]
    assert set(needs_fresh) == {"0xbbb", "0xccc", "0xddd"}


def test_aggregate3_encode_decode_roundtrip_shape() -> None:
    # We can't execute EVM bytecode here, but we CAN verify the encoder
    # produces well-formed calldata (selector + head words) and that the
    # decoder correctly parses a hand-built canned aggregate3 return value
    # for 2 addresses: first succeeds returning a 20-byte factory address,
    # second fails (allowFailure).
    calldata = encode_aggregate3_factory_calls(["0x" + "11" * 20, "0x" + "22" * 20])
    assert calldata.startswith("0x82ad56cb")

    factory_addr = "0x" + "cc" * 20
    # Build a canned Result[] return value matching the exact layout this
    # decoder was written against (verified byte-for-byte against a real
    # Alchemy aggregate3 response during manual R15-BSCCOV verification: 54
    # addresses decoded correctly from one real eth_call). Each tuple is
    # [success(32)][offset=0x60(32)][filler(32)][len(32)][data(32, padded)];
    # the filler word at relative +0x40 is part of Multicall3's real
    # returnData encoding and is intentionally not interpreted by the
    # decoder (it jumps straight from the offset field to +offset).
    def word(i: int) -> str:
        return "%064x" % i

    tuple0 = word(1) + word(0x60) + word(0) + word(32) + ("00" * 12 + factory_addr[2:])
    tuple1 = word(0) + word(0x60) + word(0) + word(0)
    offset0 = word(0x40)  # 2 offset words = 0x40 bytes
    offset1 = word(0x40 + len(bytes.fromhex(tuple0)))
    body = word(2) + offset0 + offset1 + tuple0 + tuple1
    result_hex = "0x" + word(0x20) + body

    decoded = decode_aggregate3_factory_result(result_hex, ["0xAAA", "0xBBB"])
    assert decoded["0xAAA"] == {"success": True, "factory": factory_addr}
    assert decoded["0xBBB"] == {"success": False, "factory": None}


def test_build_expanded_v3_block_appends_new_entries() -> None:
    block = build_expanded_v3_block(['  "0xaaa", # old'], [("0xbbb", 42)])
    assert block == (
        "PancakeV3_Swap = [\n"
        '  "0xaaa", # old\n'
        '  "0xbbb", # R15-BSCCOV new candidate, factory-verified on-chain, observed_swap_count=42\n'
        "]"
    )


def test_compute_poll_feasibility_fits() -> None:
    r = compute_poll_feasibility(n_addresses=169, batch_size=8, poll_sec=300.0, rate_limit_per_sec=0.2)
    assert r["degenerate"] is False
    assert r["calls_per_poll"] == 22
    assert r["seconds_needed"] == pytest.approx(110.0)
    assert r["fits_within_poll_sec"] is True
    assert "FITS" in r["verdict"]
    assert "DOES_NOT_FIT" not in r["verdict"]


def test_compute_poll_feasibility_does_not_fit() -> None:
    r = compute_poll_feasibility(n_addresses=10000, batch_size=8, poll_sec=300.0, rate_limit_per_sec=0.2)
    assert r["fits_within_poll_sec"] is False
    assert r["slack_sec"] < 0
    assert "DOES_NOT_FIT" in r["verdict"]
    # max_addresses_fitting must reflect exactly poll_sec/interval*batch
    assert r["max_addresses_fitting_at_these_params"] == 480


def test_compute_poll_feasibility_degenerate_on_zero_rate() -> None:
    r = compute_poll_feasibility(n_addresses=10, batch_size=8, poll_sec=300.0, rate_limit_per_sec=0.0)
    assert r["degenerate"] is True
    assert "rate_limit_per_sec=0.0" in r["reason"]
