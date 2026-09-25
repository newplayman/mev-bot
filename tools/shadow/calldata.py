#!/usr/bin/env python3
"""
tools/shadow/calldata.py -- R16-SHADOW0: builds the UNSIGNED ExecSimArbV4
executeArbMixed() calldata for a shadow order.

This is calldata only -- a hex string. It is never signed (no private key or
Account object exists anywhere in tools/shadow/, see tools/shadow/safety.py
and tools/test_shadow_safety.py) and never sent (SAFETY-DOC: guard_rpc_method()
unconditionally refuses the send/sign RPC methods listed in
tools/shadow/safety.py's FORBIDDEN_RUNTIME_METHODS). It exists purely so the
shadow-order record captures exactly what WOULD have been submitted.

Leg encoding reuses tools.exec_verify_v4's own encode_v2_leg /
encode_v4_pool_key_bytes / EXECUTE_ARB_MIXED_SELECTOR-based
encode_execute_arb_mixed byte-for-byte (PR #9's ExecSimArbV4 contract and its
Python-side calldata builder, already validated 60/60 against on-chain quotes
per the R16-SHADOW0 task background) -- not reimplemented here.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.exec_verify_v4 import (  # noqa: E402
    encode_execute_arb_mixed,
    encode_v2_leg,
)
from tools.radar_full_scanner import encode_v4_pool_key_bytes  # noqa: E402


def leg_bytes_for_pool(pool_key: str, meta: Dict[str, Any], fee_bps_if_v2: int) -> bytes:
    """
    Mirrors ExecSimArbV4._executeLeg's own dispatch-by-length convention (see
    tools/exec_verify_v4.py's module docstring): 20/32-byte raw address for a
    V3 leg, 96-byte encode_v2_leg() for a V2 leg, >=160-byte PoolKey for a V4
    leg (the pool_key parameter is unused in the V4 case: pool identity comes
    entirely from meta's token0/token1/fee/tickSpacing/hooks).
    """
    if meta.get("is_v4"):
        return encode_v4_pool_key_bytes(meta)
    if meta.get("is_v3"):
        return bytes.fromhex(pool_key.lower().replace("0x", "").zfill(64))
    return encode_v2_leg(pool_key, fee_bps_if_v2)


def build_exec_sim_arb_v4_calldata(
    pool_cheap_key: str,
    pool_cheap_meta: Dict[str, Any],
    fee_bps_cheap: int,
    pool_expensive_key: str,
    pool_expensive_meta: Dict[str, Any],
    fee_bps_expensive: int,
    tok_quote: str,
    tok_base: str,
    direction: int,
    amount_in: int,
) -> str:
    """Returns the 0x-prefixed unsigned executeArbMixed(...) calldata hex string."""
    leg_a = leg_bytes_for_pool(pool_cheap_key, pool_cheap_meta, fee_bps_cheap)
    leg_b = leg_bytes_for_pool(pool_expensive_key, pool_expensive_meta, fee_bps_expensive)
    return encode_execute_arb_mixed(
        leg_a_bytes=leg_a,
        leg_b_bytes=leg_b,
        tok_quote=tok_quote,
        tok_base=tok_base,
        direction=direction,
        amount_in=amount_in,
    )
