"""R20-LIVE hard constraints, checked mechanically: nothing in the live-core files can sign or send, and
tools/shadow stays independent of them."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.shadow.safety import assert_no_signing_source

LIVE = Path(__file__).resolve().parent
SHADOW = LIVE.parent / "shadow"

NEW_MODULES = ["live_plan", "tax_gate", "limits", "plan_health", "receipt_ledger", "drills",
               "live_runner", "live_rpc", "live_submit_adapter", "build_pins", "fast_read"]  # R20-LIVE-RUN: the runner family holds no key/send tokens
# tokens assembled so this file itself carries none of the forbidden literals
FORBIDDEN = [
    "eth_send" + "RawTransaction",
    "eth_send" + "Transaction",
    "send_raw" + "_transaction",
    "eth_" + "account",
    "sign_" + "transaction",
    "private" + "_key",
    "PRIVATE" + "_KEY",
    "Account." + "from_key",
    "Account." + "sign",
    "from_" + "mnemonic",
]


@pytest.mark.parametrize("name", NEW_MODULES)
def test_new_live_core_modules_have_no_signing_or_broadcast_tokens(name: str):
    text = (LIVE / f"{name}.py").read_text(encoding="utf-8")
    hits = [tok for tok in FORBIDDEN if tok.lower() in text.lower()]
    assert hits == [], f"{name}.py contains forbidden tokens {hits}"


@pytest.mark.parametrize("name", NEW_MODULES + ["governor"])
def test_live_core_modules_import_no_signing_library(name: str):
    text = (LIVE / f"{name}.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+(eth_account|web3|eth_keys)\b", text, re.M)


def test_governor_has_no_send_path():
    text = (LIVE / "governor.py").read_text(encoding="utf-8")
    assert not [t for t in FORBIDDEN if t.lower() in text.lower()]


@pytest.mark.parametrize("name", NEW_MODULES)
def test_tools_shadow_does_not_reference_new_live_core_modules(name: str):
    for py in SHADOW.rglob("*.py"):
        text = py.read_text(encoding="utf-8")
        assert not re.search(rf"tools\.live\.{name}\b|from tools\.live import .*\b{name}\b", text), py


def test_shadow_package_still_passes_its_own_signing_scan():
    assert_no_signing_source(SHADOW)


def test_loader_never_turns_live_trading_on_from_the_file():
    text = (LIVE / "limits.py").read_text(encoding="utf-8")
    assert "live_trading_env_flag=bool(live_trading_env_flag)" in text
    assert "environ" not in text and "getenv" not in text  # the env var is read in exactly one place (governor.py)
