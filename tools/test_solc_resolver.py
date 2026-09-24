"""
tools/test_solc_resolver.py

Unit tests for solc compiler resolution across local and CI environments.
"""

import os
import shutil
import pytest
from pathlib import Path
from tools.solc_resolver import resolve_solc


def test_resolve_solc_with_valid_env(monkeypatch, tmp_path: Path):
    fake_solc = tmp_path / "fake_solc"
    fake_solc.write_text("#!/bin/sh\necho 0.8.26\n")
    fake_solc.chmod(0o755)

    monkeypatch.setenv("SOLC_BIN", str(fake_solc))
    resolved = resolve_solc()
    assert resolved == str(fake_solc.resolve())


def test_resolve_solc_with_invalid_env(monkeypatch, tmp_path: Path):
    non_existent = tmp_path / "non_existent_solc"
    monkeypatch.setenv("SOLC_BIN", str(non_existent))

    with pytest.raises(FileNotFoundError, match="SOLC_BIN is set to"):
        resolve_solc()


def test_resolve_solc_fallback_which(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("SOLC_BIN", raising=False)
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir()
    fake_solc = fake_bin_dir / "solc"
    fake_solc.write_text("#!/bin/sh\necho 0.8.26\n")
    fake_solc.chmod(0o755)

    monkeypatch.setenv("PATH", f"{fake_bin_dir}:{os.environ.get('PATH', '')}")
    resolved = resolve_solc()
    assert resolved == str(fake_solc)


def test_resolve_solc_not_found_raises(monkeypatch):
    monkeypatch.delenv("SOLC_BIN", raising=False)
    monkeypatch.setenv("PATH", "/empty_non_existent_path")

    with pytest.raises(FileNotFoundError, match="solc compiler executable not found"):
        resolve_solc()
