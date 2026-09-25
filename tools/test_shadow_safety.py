#!/usr/bin/env python3
"""
tools/test_shadow_safety.py -- R16-SHADOW0 requirement 6: asserts the shadow
runner package contains NO signing or broadcast path.

This is the test the R16-SHADOW0 task explicitly requires ("代码里不得存在
签名/发送交易的路径...加测试断言这一点"): it runs
tools.shadow.safety.assert_no_signing_source against the REAL tools/shadow/
source tree on every pytest invocation, so any future edit that introduces
eth_sendRawTransaction, a private-key import, etc. fails CI immediately.
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.shadow.safety import (
    SigningPathDetected,
    assert_no_signing_source,
    guard_rpc_method,
    scan_file_for_forbidden_tokens,
)

SHADOW_PACKAGE_DIR = ROOT / "tools" / "shadow"


def test_real_shadow_package_has_no_signing_path():
    # The primary assertion the task requires: run against the actual source tree.
    assert_no_signing_source(SHADOW_PACKAGE_DIR)  # raises SigningPathDetected on failure


def test_scan_detects_forbidden_token_in_synthetic_file(tmp_path: Path):
    bad_file = tmp_path / "evil.py"
    bad_file.write_text("client.call_raw('eth_sendRawTransaction', [signed_tx])\n", encoding="utf-8")
    hits = scan_file_for_forbidden_tokens(bad_file)
    assert len(hits) == 1
    assert "eth_sendRawTransaction" in hits[0]


def test_scan_ignores_doc_comment_with_allowed_context_hint(tmp_path: Path):
    doc_file = tmp_path / "doc.py"
    doc_file.write_text(
        "# SAFETY-DOC: this module must never call eth_sendRawTransaction\n", encoding="utf-8"
    )
    hits = scan_file_for_forbidden_tokens(doc_file)
    assert hits == []


def test_assert_no_signing_source_raises_on_synthetic_violation(tmp_path: Path):
    (tmp_path / "bad.py").write_text("private_key = os.environ['PK']\n", encoding="utf-8")
    with pytest.raises(SigningPathDetected):
        assert_no_signing_source(tmp_path)


def test_assert_no_signing_source_passes_on_clean_tree(tmp_path: Path):
    (tmp_path / "clean.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    assert_no_signing_source(tmp_path)  # must not raise


def test_guard_rpc_method_blocks_signing_methods():
    for method in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "personal_sign"):
        with pytest.raises(SigningPathDetected):
            guard_rpc_method(method)


def test_guard_rpc_method_allows_read_methods():
    for method in ("eth_call", "eth_getLogs", "eth_blockNumber", "eth_subscribe"):
        guard_rpc_method(method)  # must not raise
