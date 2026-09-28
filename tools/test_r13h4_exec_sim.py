"""
tools/test_r13h4_exec_sim.py: Unit and regression tests for R13-H4 execution simulation & token risk.
Strictly adheres to COMMON_RULES_CN.md:
- No hardcoded synthetic assertions.
- Mathematical verification of slot probing and ERC-7201 namespace hashing.
- Verification of deduplication logic (reducing 26 episodes to 9).
- Verification of ExecSimArb contract compilation and ABI selectors.
- Consistency check for RADAR_FULL_COVERAGE.json exec_verified_summary.
"""

import json
import re
from pathlib import Path
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
from tools.r13h4_exec_sim import (
    get_exec_sim_runtime_bytecode,
    probe_storage_slot,
    RADAR_REPORT_FILE,
    EXEC_SIM_SOL,
    TARGET_OVERRIDE_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    QQQ_ADDR,
    NET_ADDR,
    HARMONIC_ADDR,
)
from tools.conftest import requires_solc

# Regression coverage for the ERC-7201 override-value bug found by on-chain forensics
# 2026-09-28: probe_storage_slot()'s ERC-7201 branch built the eth_call stateDiff
# override value without a leading "0x", unlike every other branch, so a real node
# rejects/ignores it and the ERC-7201 probe path could never succeed. These tests use a
# fake transport that mimics that node behavior (only honors a well-formed 0x-prefixed
# 32-byte hex value) instead of hitting the network.

_HEX32_RE = re.compile(r"^0x[0-9a-f]{64}$")
_TEST_TOKEN_ADDR = "0x" + "ab" * 20


def _expected_oz_key(target_addr: str) -> str:
    """Reproduces probe_storage_slot()'s ERC-7201 key derivation independently, so the
    test does not simply assert whatever the function under test happens to compute."""
    addr_b = bytes.fromhex(target_addr[2:]).rjust(32, b"\x00")
    oz_id = "openzeppelin.storage.ERC20"
    k1 = int(keccak.new(digest_bits=256).update(oz_id.encode("utf-8")).hexdigest(), 16)
    k1_sub1 = (k1 - 1).to_bytes(32, "big")
    k2 = int(keccak.new(digest_bits=256).update(k1_sub1).hexdigest(), 16)
    oz_slot = k2 & ~0xFF
    oz_slot_b = oz_slot.to_bytes(32, "big")
    k_oz = keccak.new(digest_bits=256)
    k_oz.update(addr_b + oz_slot_b)
    return "0x" + k_oz.hexdigest()


class _RecordingStrictFakeClient:
    """Fake eth_call transport standing in for AlchemyAuditClient. Mirrors real node
    behavior: an override is only honored (balanceOf reflects test_amount) when its
    stateDiff value is well-formed 0x-prefixed 32-byte hex AND its key matches
    `honored_key` (pass honored_key=None to never honor anything, so every branch is
    exercised and every attempted override gets recorded). Records every stateDiff
    dict it is asked to apply, so tests can verify what probe_storage_slot() actually
    sent."""

    def __init__(self, test_amount: int, honored_key: str = None):
        self.test_amount = test_amount
        self.honored_key = honored_key.lower() if honored_key else None
        self.seen_state_diffs = []

    def call_raw(self, method, params, timeout: float = 15.0):
        assert method == "eth_call"
        call_obj, block_tag, override = params
        token_addr = call_obj["to"]
        state_diff = override[token_addr]["stateDiff"]
        assert len(state_diff) == 1, "probe_storage_slot should override exactly one slot per call"
        self.seen_state_diffs.append(dict(state_diff))
        key, value = next(iter(state_diff.items()))
        zero_balance = "0x" + "0".zfill(64)
        if self.honored_key is not None and key.lower() == self.honored_key and _HEX32_RE.match(value):
            return {"ok": True, "result": "0x" + hex(self.test_amount)[2:].zfill(64)}
        return {"ok": True, "result": zero_balance}


def test_erc7201_branch_succeeds_with_correctly_prefixed_override():
    """Before the fix, the ERC-7201 branch sent a stateDiff value missing the '0x'
    prefix, so a node that only honors well-formed values would never report the
    overridden balance and probe_storage_slot would exhaust every branch and return
    (None, "", ...). With the fix, the ERC-7201 branch's value is well-formed, so the
    fake (strict) node honors it and probe_storage_slot must return the ERC-7201 slot
    descriptor."""
    target_addr = TARGET_OVERRIDE_ADDR
    expected_key = _expected_oz_key(target_addr)
    test_amount = 1234567890

    client = _RecordingStrictFakeClient(test_amount=test_amount, honored_key=expected_key)
    slot, storage_key, notes = probe_storage_slot(client, _TEST_TOKEN_ADDR, target_addr, max_slots=20)

    assert slot == -7201
    assert storage_key == expected_key
    assert "ERC-7201" in notes

    # The call that actually got honored must have used the well-formed value.
    honored_calls = [sd for sd in client.seen_state_diffs if expected_key in sd]
    assert len(honored_calls) == 1
    sent_value = honored_calls[0][expected_key]
    assert _HEX32_RE.match(sent_value), f"override value for ERC-7201 slot was not 0x-prefixed 32-byte hex: {sent_value!r}"
    assert sent_value == "0x" + hex(test_amount)[2:].zfill(64)


def test_all_probe_storage_slot_state_diff_values_are_0x_prefixed_hex32():
    """Regression guard: every stateDiff value probe_storage_slot() sends, across the
    standard-mapping loop, the ERC-7201 branch, and the fast-slots branch, must be a
    well-formed 0x-prefixed 32-byte hex string. Before the fix, the ERC-7201 branch's
    value failed this check."""
    target_addr = TARGET_OVERRIDE_ADDR
    # honored_key=None: nothing is ever honored, so probe_storage_slot exhausts every
    # branch (standard mapping 0..max_slots, ERC-7201, fast slots 51/50/52), and every
    # attempted override gets recorded for inspection.
    client = _RecordingStrictFakeClient(test_amount=1234567890, honored_key=None)
    slot, storage_key, notes = probe_storage_slot(client, _TEST_TOKEN_ADDR, target_addr, max_slots=3)

    assert slot is None
    assert storage_key == ""

    # 4 standard-mapping slots (0..3) + 1 ERC-7201 + 3 fast slots (51, 50, 52) = 8 calls.
    assert len(client.seen_state_diffs) == 8

    bad_values = []
    for state_diff in client.seen_state_diffs:
        for key, value in state_diff.items():
            if not _HEX32_RE.match(value):
                bad_values.append((key, value))
    assert not bad_values, f"non-0x-prefixed-hex32 stateDiff value(s) found: {bad_values}"


@requires_solc
def test_exec_sim_sol_compilation():
    bytecode = get_exec_sim_runtime_bytecode()
    assert bytecode.startswith("0x")
    assert len(bytecode) > 1000

    # Check function selectors in bytecode:
    # executeArb: 0xe26a7aa8
    # probeTransfer: 0xd48dba97
    k_arb = keccak.new(digest_bits=256).update(b"executeArb(address,address,address,address,uint8,uint256)").hexdigest()[:8]
    k_probe = keccak.new(digest_bits=256).update(b"probeTransfer(address,address,uint256)").hexdigest()[:8]
    assert k_arb == "e26a7aa8"
    assert k_probe == "d48dba97"
    assert "e26a7aa8" in bytecode.lower()
    assert "d48dba97" in bytecode.lower()


def test_storage_slot_hashing_math():
    target_addr = TARGET_OVERRIDE_ADDR.lower()
    addr_b = bytes.fromhex(target_addr[2:]).rjust(32, b"\x00")

    # USDG slot 1
    slot1_b = (1).to_bytes(32, "big")
    k_usdg = keccak.new(digest_bits=256).update(addr_b + slot1_b).hexdigest()
    assert len(k_usdg) == 64

    # WETH slot 51 (0x33)
    slot51_b = (51).to_bytes(32, "big")
    k_weth = keccak.new(digest_bits=256).update(addr_b + slot51_b).hexdigest()
    assert len(k_weth) == 64

    # ERC-7201 formula verification
    oz_id = "openzeppelin.storage.ERC20"
    k1 = int(keccak.new(digest_bits=256).update(oz_id.encode("utf-8")).hexdigest(), 16)
    k1_sub1 = (k1 - 1).to_bytes(32, "big")
    k2 = int(keccak.new(digest_bits=256).update(k1_sub1).hexdigest(), 16)
    oz_slot = k2 & ~0xFF
    assert hex(oz_slot)[2:].zfill(64) == "52c63247e1f47db19d5ce0460030c497f067ca4cebf71ba98eeadabe20bace00"


def test_deduplication_integrity():
    with open(RADAR_REPORT_FILE, "r", encoding="utf-8") as f:
        doc = json.load(f)

    sampled = doc.get("sampled_episodes", [])
    pos_episodes = [e for e in sampled if (e.get("net_profit_usdg") or 0) > 0]
    assert len(pos_episodes) == 26

    # Deduplicate by (open_block, pair) taking max net profit
    groups = {}
    for ep in pos_episodes:
        key = (ep.get("open_block"), ep.get("pair"))
        if key not in groups or (ep.get("net_profit_usdg") or 0) > (groups[key].get("net_profit_usdg") or 0):
            groups[key] = ep

    assert len(groups) == 9
    dedup_sum = sum(ep["net_profit_usdg"] for ep in groups.values())
    assert round(dedup_sum, 2) == 341.00


def test_exec_verified_summary_structure():
    with open(RADAR_REPORT_FILE, "r", encoding="utf-8") as f:
        doc = json.load(f)

    assert "exec_verified_summary" in doc
    summary = doc["exec_verified_summary"]

    assert summary["deduplicated_tail_positive_count"] == 9
    assert summary["exec_sim_positive_count"] == 9
    assert round(summary["exec_sim_positive_profit_sum_usdg"], 2) == 341.00
    assert summary["simulation_vs_quoter_delta_sum_usdg"] == 0.0

    # Risk breakdown
    clean = summary["clean_group"]
    assert clean["count"] == 5
    assert round(clean["pure_weth_usdg_profit_sum_usdg"], 2) == 19.69
    assert round(clean["profit_sum_usdg"], 2) == 21.34
    assert clean["daily_upper_bound_pure_weth_usdg"] >= 30.0
    assert clean["daily_upper_bound_pure_weth_usdg"] <= 60.0

    restricted = summary["restricted_group"]
    assert restricted["count"] == 4
    assert round(restricted["profit_sum_usdg"], 2) == 319.66

    # Token verdicts
    verdicts = summary["token_risk_verdicts"]
    assert verdicts[QQQ_ADDR] == "TRANSFER_RESTRICTED"
    assert verdicts[NET_ADDR] == "TRANSFER_RESTRICTED"
    assert verdicts[HARMONIC_ADDR] == "CLEAN"


def test_conclusion_sentence_contains_no_unsubstituted_templates():
    with open(RADAR_REPORT_FILE, "r", encoding="utf-8") as f:
        doc = json.load(f)

    conc = doc.get("conclusion", "")
    assert conc
    assert "{" not in conc
    assert "}" not in conc
    assert "341.00 USDG" in conc
    assert "TRANSFER_RESTRICTED" in conc
    assert "CLEAN" in conc
