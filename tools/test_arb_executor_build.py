"""
tools/test_arb_executor_build.py

A1 pin checks for contracts/build/ArbExecutorV1.*: BUILD_INFO.json is consistent with the committed files,
sizes match the NOTES-recorded runtime, and the pinned ABI exposes only the documented (non-generic) surface.
Pure file checks: no compiler, no network, no chain access.
"""
import hashlib
import json
from pathlib import Path

BUILD = Path(__file__).resolve().parents[1] / "contracts" / "build"


def _hex_bytes(name: str) -> bytes:
    return bytes.fromhex((BUILD / name).read_text().strip().removeprefix("0x"))


def test_build_info_matches_files():
    info = json.loads((BUILD / "BUILD_INFO.json").read_text())
    c, r = _hex_bytes("ArbExecutorV1.creation.hex"), _hex_bytes("ArbExecutorV1.runtime.hex")
    assert info["solc_version"] == "0.8.26+commit.8a97fa7a"
    assert info["optimizer"] == {"enabled": True, "runs": 200, "via_ir": True}
    assert info["solc_binary_sha256_used"] in info["solc_official_sha256"].values()
    assert info["creation"]["bytes"] == len(c)
    assert info["runtime"]["bytes"] == len(r)
    assert info["creation"]["sha256_of_bytes"] == hashlib.sha256(c).hexdigest()
    assert info["runtime"]["sha256_of_bytes"] == hashlib.sha256(r).hexdigest()
    for k, fname in (("creation", "ArbExecutorV1.creation.hex"), ("runtime", "ArbExecutorV1.runtime.hex")):
        assert info[k]["sha256_of_file"] == hashlib.sha256((BUILD / fname).read_bytes()).hexdigest()


def test_runtime_size_matches_notes_and_eip170():
    # contracts/ArbExecutorV1_NOTES.md: 13,277 B after the F1 follow-up fix; 13,563 B after F6 (leg output token binding)
    assert len(_hex_bytes("ArbExecutorV1.runtime.hex")) == 13563
    assert len(_hex_bytes("ArbExecutorV1.runtime.hex")) < 24576


def test_source_hash_matches_build_info():
    root = BUILD.parent.parent
    info = json.loads((BUILD / "BUILD_INFO.json").read_text())
    assert info["source_sha256"] == hashlib.sha256((root / "contracts" / "ArbExecutorV1.sol").read_bytes()).hexdigest(), (
        "contracts/ArbExecutorV1.sol changed since the artifact was pinned: rebuild with contracts/build/build_executor.py"
    )
    assert info["imports_sha256"]["contracts/ExecSimArbV4.sol"] == hashlib.sha256(
        (root / "contracts" / "ExecSimArbV4.sol").read_bytes()
    ).hexdigest()


def test_abi_has_only_documented_surface():
    abi = json.loads((BUILD / "ArbExecutorV1.abi.json").read_text())
    funcs = {e["name"] for e in abi if e["type"] == "function"}
    assert funcs == {
        "ARBSYS", "MORPHO_BLUE", "POOL_MANAGER", "WETH_ADDR",
        "acceptOwnership", "algebraSwapCallback", "executeArb", "onMorphoFlashLoan", "owner",
        "pancakeV3SwapCallback", "paused", "pendingOwner", "ramsesSwapCallback", "ramsesV3SwapCallback",
        "setPaused", "swapCallback", "transferOwnership", "uniswapV3SwapCallback", "unlockCallback", "withdraw",
    }
    # no generic call surface, and withdraw has no recipient parameter
    wd = next(e for e in abi if e.get("name") == "withdraw")
    assert [i["name"] for i in wd["inputs"]] == ["token", "amount"]
    assert not any(e["type"] == "function" and e["name"] in {"execute", "call", "multicall", "delegatecall"} for e in abi)
    assert {e["type"] for e in abi} <= {"function", "event", "constructor", "fallback", "receive"}
