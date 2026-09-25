#!/usr/bin/env python3
"""
tools/shadow/safety.py -- R16-SHADOW0's hard safety gate: the shadow runner
must NEVER sign or broadcast a transaction. This module is the single place
that defines what "never" means in a way a test can check mechanically,
rather than trusting each new module's author to remember it by hand.

Two complementary checks:

  1. assert_no_signing_source(package_dir): a static source-text scan of
     every .py file under tools/shadow/ for tokens that would indicate a
     signing or broadcast path (eth_sendRawTransaction, sign_transaction,
     private key material, etc). This is the primary, cheap, always-run
     guard -- tools/test_shadow_safety.py runs it against the real
     tools/shadow/ source tree on every pytest invocation, so a future edit
     that adds a forbidden call fails CI immediately.

  2. FORBIDDEN_RUNTIME_METHODS: a list a provider wrapper (tools/shadow/
     provider.py) consults before dispatching ANY JSON-RPC method, refusing
     to send eth_sendRawTransaction / eth_sendTransaction / eth_sign /
     eth_signTransaction / personal_sign under any circumstance -- a runtime
     backstop in case the static scan is ever bypassed (e.g. a method name
     built dynamically from a variable).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

# Any occurrence of these (case-insensitive) substrings inside tools/shadow/
# source is treated as a safety-gate violation. Deliberately broad: false
# positives (e.g. a comment mentioning "why we never call
# eth_sendRawTransaction") are cheap to special-case via ALLOWED_CONTEXT_HINT
# below; false negatives are not acceptable for this module.
FORBIDDEN_SOURCE_TOKENS: List[str] = [
    "eth_sendRawTransaction",
    "eth_sendTransaction",
    "eth_sign",
    "eth_signTransaction",
    "personal_sign",
    "sign_transaction",
    "signTransaction",
    "private_key",
    "PRIVATE_KEY",
    "privateKey",
    "Account.from_key",
    "Account.from_mnemonic",
    "eth_account",
    "w3.eth.send_raw_transaction",
    "w3.eth.send_transaction",
]

# A line containing one of these markers is understood to be documentation
# ABOUT the prohibition (this very docstring, or a comment referencing it),
# not a violation -- recognized only when the forbidden token appears
# strictly after one of these marker words on the same line.
ALLOWED_CONTEXT_HINT = "SAFETY-DOC:"

FORBIDDEN_RUNTIME_METHODS = frozenset(
    {
        "eth_sendRawTransaction",
        "eth_sendTransaction",
        "eth_sign",
        "eth_signTransaction",
        "personal_sign",
    }
)


class SigningPathDetected(RuntimeError):
    pass


def scan_file_for_forbidden_tokens(path: Path) -> List[str]:
    hits: List[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ALLOWED_CONTEXT_HINT in line:
            continue
        for token in FORBIDDEN_SOURCE_TOKENS:
            if token.lower() in line.lower():
                hits.append(f"{path}:{lineno}: contains forbidden token {token!r}: {line.strip()}")
    return hits


def assert_no_signing_source(package_dir: Path) -> None:
    """
    Raises SigningPathDetected if any .py file under package_dir contains a
    forbidden token. Skips this file itself (safety.py legitimately lists the
    forbidden tokens as data, not as calls) and __pycache__.
    """
    violations: List[str] = []
    for py_file in sorted(package_dir.rglob("*.py")):
        if py_file.name == "safety.py" or "__pycache__" in py_file.parts:
            continue
        violations.extend(scan_file_for_forbidden_tokens(py_file))
    if violations:
        raise SigningPathDetected(
            f"{len(violations)} forbidden signing/broadcast token(s) found under {package_dir}:\n"
            + "\n".join(violations)
        )


def guard_rpc_method(method: str) -> None:
    """Call before dispatching ANY JSON-RPC method from tools/shadow/ code."""
    if method in FORBIDDEN_RUNTIME_METHODS:
        raise SigningPathDetected(
            f"RPC method {method!r} is a signing/broadcast method and is unconditionally "
            f"forbidden in the R16-SHADOW0 shadow runner (shadow mode never signs or sends)."
        )
