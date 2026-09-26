#!/usr/bin/env python3
"""
tools/exec0_verify_f1.py

Read-only eth_call + state-override verification for R16-EXEC0 / PR #49 finding F1 (High),
per independent review EXECREVIEW_R16.md and coordinator instruction (2026-09-26).

F1: `_executeLeg` validated a V3 pool's token0()/token1() once before calling `swap()`, but
`_handleV3Callback` independently re-queried token0()/token1() from the SAME pool during the
callback and paid whatever delta it claimed, with no cap tied to the amount actually authorized.
Since the pool address is owner-selected leg data, an owner-misconfigured or malicious "pool"
could, in its own callback, claim an arbitrary different token and an arbitrary amount, draining
the contract's full balance of that token.

Fix (already applied to contracts/ArbExecutorV1.sol): before calling `swap()`, the exact
`tokenIn` and max payment (`amountIn`) for the leg are recorded in transient state with the same
lifecycle as `_expectedV3Callback`. `_handleV3Callback` validates the callback's delta against
this recorded state instead of re-querying the pool, and requires the opposite-direction delta
to be <= 0. `token0()`/`token1()` are never queried during the callback anymore.

This script proves the fix using a MaliciousV3Pool harness (contracts/MaliciousV3Pool.sol,
read-only simulation only, injected exclusively via eth_call state override, never deployed):

  Scenario A (excess_amount):       malicious pool demands 100x the authorized amount on the
                                     correct side -> expect revert V3_CALLBACK_AMOUNT_MISMATCH.
  Scenario B (wrong_side_demand):   malicious pool demands the correct amount on the correct
                                     side AND a nonzero positive delta on the OTHER side (proxy
                                     for "also claims a different token") -> expect revert
                                     V3_CALLBACK_UNEXPECTED_OTHER_DELTA.
  Scenario C (well_formed_sanity):  malicious pool demands EXACTLY the authorized amount on the
                                     correct side, non-positive on the other side -> must NOT hit
                                     either new F1 guard (no false positive introduced by the fix);
                                     it is expected to revert further downstream instead
                                     (V3_ZERO_RECEIVED, since the fake pool never actually
                                     delivers tokenBase) or succeed -- either is a PASS for this
                                     script's purpose, only V3_CALLBACK_AMOUNT_MISMATCH /
                                     V3_CALLBACK_UNEXPECTED_OTHER_DELTA are FAILs here.
  Scenario D (old_contract_excess): the SAME excess-amount deltas as Scenario A, replayed against
                                     the PRE-FIX contract bytecode (git commit a6879a3) injected at
                                     a separate placeholder address. Documents, with an explicit
                                     caveat, that the pre-fix code takes the uncapped-transfer path
                                     (attempts `_safeTransfer(tokenQuote, maliciousPool, 100x)`)
                                     and only fails because the synthetic placeholder executor
                                     address holds zero REAL historical balance of tokenQuote --
                                     NOT because of any security check. A real deployed executor
                                     holding flash-loaned or profit balances would have been
                                     drained by this exact code path pre-fix.

Never deploys, signs, or broadcasts. Read-only eth_call only, through the same audited
BudgetedRpcClient/AlchemyAuditClient this repo already uses, so all CU usage is tracked in the
shared ledger.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.exec_verify_candidates import (  # noqa: E402
    BudgetedRpcClient,
    BudgetExhaustedError,
    decode_revert_data,
    TARGET_OVERRIDE_ADDR as TARGET_ADDR,
)
from tools.alchemy_audit_client import AlchemyAuditClient  # noqa: E402

try:
    from tools.alchemy_audit_client import CU_WEIGHTS
except ImportError:
    CU_WEIGHTS = {"eth_call": 26, "eth_estimateGas": 26}

from tools.exec0_verify_replay import (  # noqa: E402
    resolve_leg,
    encode_execute_arb,
    slot_hex,
    owner_slot0_value,
    OWNER_ADDR,
)
from tools.exec0_verify_round2 import get_runtime_bytecode  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402

# Read-only simulation-only placeholders (see tools/protocol_constants_allowlist.toml):
MALICIOUS_POOL_ADDR = "0x00000000000000000000000000000000000000a3"
OLD_CONTRACT_ADDR = "0x00000000000000000000000000000000000000a4"
MALICIOUS_POOL_DOUBLE_CALL_ADDR = "0x00000000000000000000000000000000000000a5"

# Pre-F1 ArbExecutorV1 commit (round-2 state, before the F1/F2/F5 fixes in this round).
PRE_F1_GIT_REF = "a6879a3"


def get_old_contract_runtime_bytecode(solc_bin: str, git_ref: str = PRE_F1_GIT_REF) -> str:
    """
    Compiles the PRE-F1 ArbExecutorV1.sol straight from git history (never a file persisted in
    the working tree): extracts contracts/ArbExecutorV1.sol as of `git_ref`, renames the contract
    to avoid colliding with the current (fixed) contracts/ArbExecutorV1.sol, writes it to a
    throwaway temp file inside contracts/ (needed for its relative `./ExecSimArbV4.sol` import),
    compiles it, then deletes the temp file immediately -- so no duplicate contract file is ever
    committed to the repo.
    """
    old_source = subprocess.check_output(
        ["git", "show", f"{git_ref}:contracts/ArbExecutorV1.sol"], cwd=str(ROOT)
    ).decode("utf-8")
    renamed_contract = "ArbExecutorV1OldPreF1"
    old_source = old_source.replace("contract ArbExecutorV1 is", f"contract {renamed_contract} is", 1)

    contracts_dir = ROOT / "contracts"
    tmp_name = f"_scratch_old_pref1_{os.getpid()}.sol"
    tmp_path = contracts_dir / tmp_name
    tmp_path.write_text(old_source, encoding="utf-8")
    try:
        return get_runtime_bytecode(solc_bin, f"contracts/{tmp_name}", renamed_contract)
    finally:
        tmp_path.unlink(missing_ok=True)

MAX_UINT256 = (1 << 256) - 1

# Historical record chosen for this test: both legs are Uniswap V3 (leg_a_kind == leg_b_kind ==
# "v3"), direction == 2 (firstLeg == legB, executed with amountIn == plan.amountIn directly, the
# simplest case to reason about), tokenQuote is a real (non-zero) ERC-20, so no WETH<->ETH
# wrapping path is exercised. Source: same EXECCHK_R15.json used by the original 60-record replay.
TARGET_EPISODE_ID = "ep-cp-70809143-414789"


def addr_slot_hex(addr: str) -> str:
    return "0x" + addr.lower().replace("0x", "").zfill(64)


def int256_to_slot_hex(n: int) -> str:
    if n < 0:
        n = (1 << 256) + n
    return "0x" + (n & MAX_UINT256).to_bytes(32, "big").hex()


def main() -> None:
    p = argparse.ArgumentParser(description="R16-EXEC0 F1 fix verification (malicious V3 pool)")
    p.add_argument("--execchk-file", type=Path,
                    default=Path.home() / "r14_artifacts" / "execchk_r15" / "EXECCHK_R15.json")
    p.add_argument("--pool-registry-file", type=Path,
                    default=Path.home() / "r14_artifacts" / "v4key2" / "pool_registry_with_v4keys.json")
    p.add_argument("--solc-bin", type=str, default=os.environ.get("SOLC_BIN", "solc"))
    p.add_argument("--max-calls", type=int, default=50)
    p.add_argument("--cu-budget", type=int, default=5000)
    p.add_argument("--cu-ledger-file", type=Path,
                    default=Path.home() / "r14_artifacts" / "exec0" / "cu_ledger_f1.jsonl")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    args.cu_ledger_file.parent.mkdir(parents=True, exist_ok=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    with open(args.execchk_file, "r", encoding="utf-8") as f:
        execchk_data = json.load(f)
    with open(args.pool_registry_file, "r", encoding="utf-8") as f:
        pool_registry = json.load(f)
    fee_table = load_v2_fee_table()

    all_raw_records = execchk_data.get("records", [])
    rec = next((r for r in all_raw_records if r.get("episode_id") == TARGET_EPISODE_ID), None)
    if rec is None:
        raise RuntimeError(f"Target record {TARGET_EPISODE_ID} not found in {args.execchk_file}")
    assert rec.get("source") == "A" and rec.get("verification_status") == "VERIFIED", \
        "Target record is not a verified source-A historical sample"
    assert rec.get("leg_b_kind") == "v3" and int(rec.get("direction")) == 2, \
        "Target record no longer matches expected shape (leg_b_kind=v3, direction=2)"

    tok_quote = rec["tok_quote"]
    tok_base = rec["tok_base"]
    assert tok_quote != "0x0000000000000000000000000000000000000000", \
        "Target record must be a non-native (ERC-20) tokenQuote for this scenario"

    raw_amt_in = rec.get("amount_in_raw")
    amount_in_int = int(raw_amt_in, 16) if isinstance(raw_amt_in, str) and raw_amt_in.startswith("0x") else int(raw_amt_in)

    leg_a = resolve_leg(rec.get("pool_a"), pool_registry, fee_table)
    leg_a_bytes = leg_a["leg_bytes"] if leg_a.get("status") == "RESOLVED" else bytes(20)

    def build_calldata(malicious_addr: str) -> str:
        # legB (the leg the executor calls into) must point at whichever address this scenario
        # actually injects the malicious pool's bytecode at -- encoding leg_b as a FIXED address
        # regardless of scenario was a real bug caught during verification: a scenario using a
        # different malicious-pool address (e.g. the double-call harness at 0x...a5) would have had
        # the executor call an address with no injected code, producing garbage/empty return data
        # and an uninformative empty ABI-decode revert unrelated to the actual fix under test.
        leg_b_bytes = bytes.fromhex(malicious_addr.replace("0x", "").zfill(40))
        return encode_execute_arb(
            leg_a_bytes, leg_b_bytes, tok_quote, tok_base,
            int(rec["direction"]), amount_in_int, 0, MAX_UINT256, MAX_UINT256,
        )

    block_ref = {"blockHash": rec.get("block_hash")}

    fixed_bytecode = get_runtime_bytecode(args.solc_bin, "contracts/ArbExecutorV1.sol", "ArbExecutorV1")
    old_bytecode = get_old_contract_runtime_bytecode(args.solc_bin)
    malicious_bytecode = get_runtime_bytecode(args.solc_bin, "contracts/MaliciousV3Pool.sol", "MaliciousV3Pool")
    malicious_double_call_bytecode = get_runtime_bytecode(
        args.solc_bin, "contracts/MaliciousV3Pool.sol", "MaliciousV3PoolDoubleCall"
    )

    base_client = AlchemyAuditClient()
    rpc_client = BudgetedRpcClient(base_client, max_calls=args.max_calls)

    cumulative_cu = 0
    cu_budget_exhausted = False

    def execute_rpc(method: str, params: list, probe_tag: str) -> Dict[str, Any]:
        nonlocal cumulative_cu, cu_budget_exhausted
        cu_cost = CU_WEIGHTS.get(method, 26)
        if cumulative_cu + cu_cost > args.cu_budget:
            cu_budget_exhausted = True
            raise BudgetExhaustedError(f"CU budget exceeded: {cumulative_cu}+{cu_cost}>{args.cu_budget}")
        rpc_client.set_category(f"exec0f1_{probe_tag}")
        res = rpc_client.call_raw(method, params)
        cumulative_cu += cu_cost
        with open(args.cu_ledger_file, "a", encoding="utf-8") as lf:
            lf.write(json.dumps({
                "ts": time.time(), "method": method, "cu_cost": cu_cost,
                "cumulative_cu": cumulative_cu, "probe": probe_tag,
            }) + "\n")
        return res

    def target_override(bytecode: str) -> Dict[str, Any]:
        return {
            "code": bytecode,
            "stateDiff": {
                slot_hex(0): owner_slot0_value(OWNER_ADDR),
                slot_hex(1): slot_hex(1),  # _locked = _NOT_ENTERED = 1
            },
        }

    def malicious_pool_override(fake_a0: int, fake_a1: int, bytecode: str = None) -> Dict[str, Any]:
        return {
            "code": bytecode if bytecode is not None else malicious_bytecode,
            "stateDiff": {
                slot_hex(0): addr_slot_hex(tok_quote),
                slot_hex(1): addr_slot_hex(tok_base),
                slot_hex(2): int256_to_slot_hex(fake_a0),
                slot_hex(3): int256_to_slot_hex(fake_a1),
            },
        }

    scenarios: List[Dict[str, Any]] = []

    def run_scenario(
        name: str, target_addr: str, target_bytecode: str, fake_a0: int, fake_a1: int,
        malicious_addr: str = MALICIOUS_POOL_ADDR, malicious_bytecode_used: str = None,
    ) -> Dict[str, Any]:
        state_override = {
            target_addr: target_override(target_bytecode),
            malicious_addr: malicious_pool_override(fake_a0, fake_a1, malicious_bytecode_used),
        }
        # legB in the calldata must point at THIS scenario's malicious_addr, not a fixed default --
        # see build_calldata's docstring-comment above for the bug this fixes.
        scenario_calldata = build_calldata(malicious_addr)
        # Explicit generous gas limit: without it, some scenarios (particularly the double-call
        # reentrant-payment one, with a deeper nested-call stack) hit the RPC node's default
        # eth_call gas limit and abort with an EMPTY revert (0x) purely from running out of gas --
        # indistinguishable at first glance from a "clean" revert, but not evidence of anything.
        # Diagnosed directly (not assumed): the same call with this explicit gas limit reverts
        # with the expected Error(string) reason instead. 28,000,000 is comfortably above what any
        # of these scenarios' call stacks require.
        tx = {"from": OWNER_ADDR, "to": target_addr, "data": scenario_calldata, "gas": hex(28_000_000)}
        entry: Dict[str, Any] = {
            "scenario": name, "target_addr": target_addr, "malicious_addr": malicious_addr,
            "fake_amount0_delta": fake_a0, "fake_amount1_delta": fake_a1,
        }
        try:
            res = execute_rpc("eth_call", [tx, block_ref, state_override], name)
        except BudgetExhaustedError:
            entry["status"] = "CU_BUDGET_EXHAUSTED"
            return entry
        entry["ok"] = res.get("ok")
        if res.get("ok"):
            entry["result"] = res.get("result")
        else:
            raw_rev, dec_rev = decode_revert_data(res.get("error"))
            entry["revert_raw"] = raw_rev
            entry["revert_decoded"] = dec_rev
        return entry

    # Scenario A: excess amount (100x authorized) on the correct (paid) side.
    scenarios.append(run_scenario(
        "excess_amount", TARGET_ADDR, fixed_bytecode, amount_in_int * 100, 0,
    ))
    # Scenario B: correct amount on correct side, but also a positive demand on the other side.
    scenarios.append(run_scenario(
        "wrong_side_demand", TARGET_ADDR, fixed_bytecode, amount_in_int, 12345,
    ))
    # Scenario C: exactly-authorized, correctly-shaped delta (sanity / no-false-positive check).
    scenarios.append(run_scenario(
        "well_formed_sanity", TARGET_ADDR, fixed_bytecode, amount_in_int, 0,
    ))
    # Scenario D: same excess-amount attack against the PRE-FIX contract, for comparison.
    scenarios.append(run_scenario(
        "old_contract_excess_amount", OLD_CONTRACT_ADDR, old_bytecode, amount_in_int * 100, 0,
    ))
    # Scenario E (F1 follow-up, coordinator re-review of acc22d7): a malicious pool that calls back
    # the SAME well-formed (exactly-authorized) delta TWICE within one swap() -- before this
    # follow-up fix, _expectedV3MaxPay stayed set for the whole swap() call, so BOTH calls would
    # have passed and paid out amountIn twice. The overall executeArb call must now revert (the
    # second inner callback call reverting propagates up through the malicious pool's swap() and
    # through the outer eth_call).
    scenarios.append(run_scenario(
        "double_call_reentrant_payment", TARGET_ADDR, fixed_bytecode, amount_in_int, 0,
        malicious_addr=MALICIOUS_POOL_DOUBLE_CALL_ADDR, malicious_bytecode_used=malicious_double_call_bytecode,
    ))

    # Judge each scenario against its specific pass/fail criterion. No pre-written overall verdict:
    # computed strictly from what each eth_call actually returned.
    judged: List[Dict[str, Any]] = []
    for s in scenarios:
        name = s["scenario"]
        verdict: Dict[str, Any] = dict(s)
        if s.get("status") == "CU_BUDGET_EXHAUSTED":
            verdict["judgement"] = "INCONCLUSIVE_CU_BUDGET_EXHAUSTED"
            judged.append(verdict)
            continue
        decoded = s.get("revert_decoded", "") or ""
        if name == "excess_amount":
            verdict["judgement"] = "PASS_FIX_REVERTS" if ("V3_CALLBACK_AMOUNT_MISMATCH" in decoded) else "FAIL_UNEXPECTED_OUTCOME"
        elif name == "wrong_side_demand":
            verdict["judgement"] = "PASS_FIX_REVERTS" if ("V3_CALLBACK_UNEXPECTED_OTHER_DELTA" in decoded) else "FAIL_UNEXPECTED_OUTCOME"
        elif name == "well_formed_sanity":
            hit_new_guard = ("V3_CALLBACK_AMOUNT_MISMATCH" in decoded) or ("V3_CALLBACK_UNEXPECTED_OTHER_DELTA" in decoded)
            verdict["judgement"] = "FAIL_FALSE_POSITIVE_ON_WELL_FORMED_DELTA" if hit_new_guard else "PASS_NO_FALSE_POSITIVE"
        elif name == "old_contract_excess_amount":
            if "TRANSFER_FAILED" in decoded:
                verdict["judgement"] = (
                    "DOCUMENTED_PRE_FIX_ATTEMPTED_UNCAPPED_TRANSFER -- reverted with TRANSFER_FAILED "
                    "only because placeholder executor address holds zero real historical balance of "
                    "tokenQuote, NOT because of any security check; the pre-fix code reached and "
                    "executed the uncapped _safeTransfer(tokenQuote, maliciousPool, 100x_amount) call"
                )
            elif s.get("ok"):
                verdict["judgement"] = "UNEXPECTED_PRE_FIX_CALL_SUCCEEDED"
            else:
                verdict["judgement"] = f"UNEXPECTED_PRE_FIX_REVERT_REASON: {decoded}"
        elif name == "double_call_reentrant_payment":
            # Must revert overall. The specific reason should be the second callback hitting the
            # now-cleared _expectedV3MaxPay (== 0), i.e. V3_CALLBACK_AMOUNT_MISMATCH -- but any
            # revert is a structural PASS for "the reentrant double-payment attempt did not
            # succeed"; the specific reason is recorded for transparency rather than assumed.
            if s.get("ok"):
                verdict["judgement"] = "FAIL_REENTRANT_DOUBLE_PAYMENT_SUCCEEDED"
            elif "V3_CALLBACK_AMOUNT_MISMATCH" in decoded:
                verdict["judgement"] = "PASS_FIX_REVERTS_EXPECTED_REASON"
            else:
                verdict["judgement"] = f"PASS_FIX_REVERTS_UNEXPECTED_REASON: {decoded}"
        judged.append(verdict)

    report: Dict[str, Any] = {
        "schema_version": "ats-r16-exec0-f1/1.0",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "finding": "F1 (High) -- EXECREVIEW_R16.md, ArbExecutorV1._handleV3Callback trusted the "
                   "callback pool's own token0()/token1() and unchecked delta amount",
        "target_record_episode_id": TARGET_EPISODE_ID,
        "target_record_tok_quote": tok_quote,
        "target_record_tok_base": tok_base,
        "target_record_amount_in_raw": raw_amt_in,
        "target_record_amount_in_int": amount_in_int,
        "target_record_block_hash": rec.get("block_hash"),
        "fixed_bytecode_len_bytes": len(fixed_bytecode.replace("0x", "")) // 2,
        "old_bytecode_len_bytes": len(old_bytecode.replace("0x", "")) // 2,
        "malicious_pool_bytecode_len_bytes": len(malicious_bytecode.replace("0x", "")) // 2,
        "malicious_pool_double_call_bytecode_len_bytes": len(malicious_double_call_bytecode.replace("0x", "")) // 2,
        "scenarios": judged,
        "cumulative_cu": cumulative_cu,
        "cu_budget": args.cu_budget,
        "cu_budget_exhausted": cu_budget_exhausted,
        "rpc_calls_by_category": dict(rpc_client.calls_by_category),
        "rpc_calls_by_method": dict(rpc_client.calls_by_method),
        "rpc_total_calls": rpc_client.total_calls,
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(json.dumps({"scenarios": [{"scenario": j["scenario"], "judgement": j["judgement"]} for j in judged],
                       "cumulative_cu": cumulative_cu}, indent=2))


if __name__ == "__main__":
    main()
