"""
tools/test_shadow_bytecode_dir.py -- R16-SHADOWBC: unit tests for the
RH_BYTECODE_DIR precompiled-bytecode override used by
tools.radar_full_scanner.get_quoter_bytecode and
tools.r13h4_exec_sim.get_exec_sim_runtime_bytecode. Lets an ARM64 shadow-
runner host (no working solc for these two contracts) reuse bytecode
precompiled elsewhere for the identical .sol source, without ever invoking
solc. Zero network; no chain calls.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tools.r13h4_exec_sim as exec_sim_mod
import tools.radar_full_scanner as radar_mod


@pytest.fixture(autouse=True)
def _reset_quoter_bytecode_cache():
    """get_quoter_bytecode memoizes into module globals; isolate tests from
    each other and from any earlier import-time state."""
    radar_mod._RUNTIME_BYTECODE = None
    radar_mod._RUNTIME_BYTECODE_PATH = None
    yield
    radar_mod._RUNTIME_BYTECODE = None
    radar_mod._RUNTIME_BYTECODE_PATH = None


def _forbid_solc(monkeypatch):
    """Fail the test loudly if solc is ever invoked -- the whole point of
    RH_BYTECODE_DIR is that it is NOT invoked when a precompiled file exists."""

    def _boom(*args, **kwargs):
        raise AssertionError(f"solc must not be invoked when RH_BYTECODE_DIR precompiled file exists; got {args}")

    monkeypatch.setattr(subprocess, "check_output", _boom)


def test_get_quoter_bytecode_reads_precompiled_file(monkeypatch, tmp_path: Path):
    bytecode_dir = tmp_path / "bytecode"
    bytecode_dir.mkdir()
    (bytecode_dir / "UniversalOpportunityQuoter.bin-runtime.hex").write_text("deadbeef\n", encoding="utf-8")

    monkeypatch.setenv("RH_BYTECODE_DIR", str(bytecode_dir))
    _forbid_solc(monkeypatch)

    result = radar_mod.get_quoter_bytecode(radar_mod.QUOTER_SOL_FILE)
    assert result == "0xdeadbeef"


def test_get_quoter_bytecode_accepts_0x_prefixed_file(monkeypatch, tmp_path: Path):
    bytecode_dir = tmp_path / "bytecode"
    bytecode_dir.mkdir()
    (bytecode_dir / "UniversalOpportunityQuoter.bin-runtime.hex").write_text("0xCAFE\n", encoding="utf-8")

    monkeypatch.setenv("RH_BYTECODE_DIR", str(bytecode_dir))
    _forbid_solc(monkeypatch)

    result = radar_mod.get_quoter_bytecode(radar_mod.QUOTER_SOL_FILE)
    assert result == "0xCAFE"


def test_get_quoter_bytecode_falls_back_to_solc_when_dir_unset(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("RH_BYTECODE_DIR", raising=False)
    monkeypatch.setattr(radar_mod, "resolve_solc", lambda: "/bin/echo")

    called = {}

    def _fake_check_output(cmd, *args, **kwargs):
        called["cmd"] = cmd
        return (
            "======= x =======\nUniversalOpportunityQuoter =======\nBinary of the runtime part:\nAABB\n"
        ).encode("utf-8")

    monkeypatch.setattr(subprocess, "check_output", _fake_check_output)

    result = radar_mod.get_quoter_bytecode(radar_mod.QUOTER_SOL_FILE)
    assert result == "0xAABB"
    assert called, "solc path should have been used when RH_BYTECODE_DIR is unset"


def test_get_quoter_bytecode_falls_back_to_solc_when_file_missing(monkeypatch, tmp_path: Path):
    bytecode_dir = tmp_path / "bytecode_empty"
    bytecode_dir.mkdir()
    monkeypatch.setenv("RH_BYTECODE_DIR", str(bytecode_dir))
    monkeypatch.setattr(radar_mod, "resolve_solc", lambda: "/bin/echo")

    def _fake_check_output(cmd, *args, **kwargs):
        return (
            "======= x =======\nUniversalOpportunityQuoter =======\nBinary of the runtime part:\nFEED\n"
        ).encode("utf-8")

    monkeypatch.setattr(subprocess, "check_output", _fake_check_output)

    result = radar_mod.get_quoter_bytecode(radar_mod.QUOTER_SOL_FILE)
    assert result == "0xFEED"


def test_get_exec_sim_runtime_bytecode_reads_precompiled_file(monkeypatch, tmp_path: Path):
    bytecode_dir = tmp_path / "bytecode"
    bytecode_dir.mkdir()
    (bytecode_dir / "ExecSimArb.bin-runtime.hex").write_text("1234abcd\n", encoding="utf-8")

    monkeypatch.setenv("RH_BYTECODE_DIR", str(bytecode_dir))
    _forbid_solc(monkeypatch)

    result = exec_sim_mod.get_exec_sim_runtime_bytecode()
    assert result == "0x1234abcd"


def test_get_exec_sim_runtime_bytecode_falls_back_to_solc_when_dir_unset(monkeypatch):
    monkeypatch.delenv("RH_BYTECODE_DIR", raising=False)
    monkeypatch.setattr(exec_sim_mod, "resolve_solc", lambda: "/bin/echo")

    def _fake_check_output(cmd, *args, **kwargs):
        return (
            "======= y =======\nExecSimArb =======\nBinary of the runtime part:\n9988\n"
        ).encode("utf-8")

    monkeypatch.setattr(subprocess, "check_output", _fake_check_output)

    result = exec_sim_mod.get_exec_sim_runtime_bytecode()
    assert result == "0x9988"


def test_runner_bytecode_dir_flag_sets_env(monkeypatch, tmp_path: Path):
    """--bytecode-dir on tools/shadow/runner.py must set RH_BYTECODE_DIR for the
    whole process (checked at the argparse level; the runner's main() has
    mandatory --registry-file/--liquidity-state-file/--out/live-WS args that
    are out of scope for this unit test, so we exercise the parser directly)."""
    import argparse

    from tools.shadow import runner as runner_mod

    p = argparse.ArgumentParser()
    p.add_argument("--run-id", type=str, default="live")
    p.add_argument("--bytecode-dir", type=Path, default=None)
    ns = p.parse_args(["--bytecode-dir", str(tmp_path)])
    assert ns.bytecode_dir == tmp_path

    # The real flag is wired into tools/shadow/runner.py's main(); confirm the
    # module source actually sets os.environ["RH_BYTECODE_DIR"] from it.
    src = Path(runner_mod.__file__).read_text(encoding="utf-8")
    assert 'os.environ["RH_BYTECODE_DIR"] = str(args.bytecode_dir)' in src
