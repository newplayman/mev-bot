#!/usr/bin/env python3
"""
tools/live/test_p2_golden.py -- Verification and regression tests for P2 golden samples.

Asserts:
  1. Re-running gen_p2_golden reproduces tools/live/golden/p2_golden_15dbb6e.jsonl byte-for-byte (anti-drift).
  2. Every OK sample re-encodes and re-signs byte-for-byte with the production ExecutorSigner (raw tx & tx hash).
  3. Every refuse sample is rejected with the exact recorded error code and message.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.live.arbplan import (
    ArbPlan,
    PoolGuard,
    encode_execute_arb_calldata,
    encode_execute_arb_guarded,
)
from tools.live.executor_signer import SignRefused
from tools.live.gen_p2_golden import (
    generate_all,
    get_default_signer,
)
from tools.live.live_plan import (
    LivePlanConfig,
    build_live_plan,
)

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "p2_golden_15dbb6e.jsonl"


def _read_golden() -> List[Dict[str, Any]]:
    assert GOLDEN_PATH.exists(), f"Golden file not found: {GOLDEN_PATH}"
    lines = [line.strip() for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def test_golden_file_deterministic_byte_exact(tmp_path: Path):
    """Requirement 4: Regenerating golden vectors matches committed golden file byte-for-byte."""
    n_ok, n_refuse, _ = generate_all(tmp_path)
    fresh_file = tmp_path / "p2_golden.jsonl"
    assert fresh_file.exists()

    fresh_bytes = fresh_file.read_bytes()
    golden_bytes = GOLDEN_PATH.read_bytes()

    assert len(fresh_bytes) == len(golden_bytes), f"Size mismatch: fresh={len(fresh_bytes)}, golden={len(golden_bytes)}"
    assert fresh_bytes == golden_bytes, "Freshly generated p2_golden.jsonl is not byte-exact to committed golden file!"


def test_verify_all_ok_samples():
    """Requirement 4: Verify all OK samples with production signer & encoders."""
    records = _read_golden()
    ok_samples = [r for r in records if r.get("expected") == "ok"]

    assert len(ok_samples) >= 300, f"Expected >= 300 OK samples, got {len(ok_samples)}"
    signer = get_default_signer()

    for idx, sample in enumerate(ok_samples):
        case_id = sample["case_id"]
        inputs = sample["inputs"]
        plan_dict = sample["plan"]
        guards_list = sample["guards"]

        plan_obj = ArbPlan(
            leg_a=bytes.fromhex(plan_dict["legA"][2:]),
            leg_b=bytes.fromhex(plan_dict["legB"][2:]),
            token_quote=plan_dict["tokenQuote"],
            token_base=plan_dict["tokenBase"],
            direction=plan_dict["direction"],
            amount_in=plan_dict["amountIn"],
            min_profit=plan_dict["minProfit"],
            deadline=plan_dict["deadline"],
            max_block_number=plan_dict["maxBlockNumber"],
        )

        guards_objs = [
            PoolGuard(
                kind=g["kind"],
                target=g["target"],
                pool_id=g["poolId"],
                lo=g["lo"],
                hi=g["hi"],
                which=g["which"],
            )
            for g in guards_list
        ]

        # 1. Byte-exact executeArbGuarded calldata re-encoding
        re_calldata = encode_execute_arb_guarded(plan_obj, guards_objs)
        assert re_calldata.lower() == sample["calldata_hex"].lower(), f"[{case_id}] Calldata mismatch"

        # 2. Byte-exact simulation calldata
        sim_calldata = encode_execute_arb_calldata(plan_obj)

        # 3. Byte-exact production signing
        signed = signer.sign_execute_arb(
            calldata_hex=re_calldata,
            nonce=inputs["nonce"],
            gas_limit=inputs["gas_limit"],
            max_fee_per_gas=inputs["max_fee_per_gas"],
            max_priority_fee_per_gas=inputs["max_priority_fee_per_gas"],
            current_block=inputs["l2_head_block"],
            now=float(inputs["now_unix"]),
            sim_calldata=sim_calldata,
        )

        signed_raw_hex = "0x" + signed.raw.hex()
        assert signed_raw_hex.lower() == sample["raw_tx_hex"].lower(), f"[{case_id}] Signed raw tx mismatch"
        assert signed.tx_hash.lower() == sample["tx_hash"].lower(), f"[{case_id}] Tx hash mismatch"


def test_verify_all_refuse_samples():
    """Requirement 4: Verify all refuse samples fail with exact error codes/messages."""
    records = _read_golden()
    refuse_samples = [r for r in records if r.get("expected") == "refuse"]

    assert len(refuse_samples) >= 50, f"Expected comprehensive refuse coverage, got {len(refuse_samples)}"
    signer = get_default_signer()

    for sample in refuse_samples:
        case_id = sample["case_id"]
        stage = sample["stage"]
        expected_err = sample["error"]
        inputs = sample["inputs"]

        if stage == "plan":
            cfg = LivePlanConfig(**inputs["config"])
            res = build_live_plan(
                inputs["order"],
                l2_head_block=inputs["l2_head_block"],
                now_unix=inputs["now_unix"],
                gas_price_wei=inputs["gas_price_wei"],
                eth_usd=inputs.get("eth_usd", 2705.0),
                quote_token_usd=inputs.get("quote_token_usd", 1.0),
                cfg=cfg,
                gas_limit_est=inputs.get("gas_limit_est", 600_000),
            )
            assert res.ok is False, f"[{case_id}] Expected plan refusal, but succeeded"
            assert res.reject_code == sample["reject_code"], f"[{case_id}] Reject code mismatch"
            assert res.reject_detail == expected_err, f"[{case_id}] Error detail mismatch"

        elif stage == "signer":
            with pytest.raises(SignRefused) as exc_info:
                if "tx" in inputs:
                    signer._assert_tx(
                        inputs["tx"],
                        inputs["now"],
                        inputs["current_block"],
                        sim_calldata=inputs.get("sim_calldata"),
                    )
                elif "min_profit_floor" in inputs:
                    signer.sign_execute_arb(
                        inputs["calldata"],
                        nonce=0,
                        gas_limit=600000,
                        max_fee_per_gas=50000000,
                        max_priority_fee_per_gas=0,
                        current_block=inputs["current_block"],
                        now=inputs["now"],
                        min_profit_floor=inputs["min_profit_floor"],
                        sim_calldata=inputs.get("sim_calldata"),
                    )
                elif "calldata" in inputs:
                    signer._validate_plan_calldata(
                        inputs["calldata"],
                        inputs.get("now", 1791174746.0),
                        inputs.get("current_block", 80507010),
                        sim_calldata=inputs.get("sim_calldata"),
                    )
                else:
                    raise ValueError(f"[{case_id}] Unknown signer input format")

            assert str(exc_info.value) == expected_err, f"[{case_id}] SignRefused message mismatch: got {str(exc_info.value)!r}, want {expected_err!r}"
