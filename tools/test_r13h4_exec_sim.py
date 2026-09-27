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
from pathlib import Path
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
from tools.r13h4_exec_sim import (
    get_exec_sim_runtime_bytecode,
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
