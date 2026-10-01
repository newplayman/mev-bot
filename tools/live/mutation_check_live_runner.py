#!/usr/bin/env python3
"""R20-LIVE-RUN: mutation experiments for live_runner.py / live_rpc.py / admin_tx.py / deploy_executor.py /
executor_admin.py / build_pins.py (+ the integration edits in executor_signer.py / live_submitter.py).

Copies ``tools/`` to a temp dir (the working tree is NEVER modified), removes/weakens one guard at a time in the
COPY, runs the offline test files against it and requires every mutant to be KILLED (tests must fail). Exit code 0
only if every mutant is killed and the unmutated control run passes.

    python3 -m tools.live.mutation_check_live_runner [--only R01,R05]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
RUN = "tools/live/live_runner.py"
RPC = "tools/live/live_rpc.py"
ADM = "tools/live/admin_tx.py"
DEP = "tools/live/deploy_executor.py"
ADMIN = "tools/live/executor_admin.py"
PINS = "tools/live/build_pins.py"
SIGNER = "tools/live/executor_signer.py"
SUB = "tools/live/live_submitter.py"
TESTS = [
    "tools/live/test_live_runner.py", "tools/live/test_deploy_executor.py", "tools/live/test_executor_admin.py",
    "tools/live/test_live_submitter.py", "tools/live/test_executor_signer.py",
]

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    ("R01", RUN, "        if age_ms > cfg.max_order_age_ms:", "        if False:", "runner: drop the order-freshness check"),
    ("R02", RPC, "        if self.calls >= self.max_calls:", "        if False:", "rpc: the call budget is not enforced"),
    ("R03", RUN, "        if self.budget.remaining < self._calls_needed():", "        if False:", "runner: drop the per-order RPC-budget precheck"),
    ("R04", RUN, '            used = m.sent if cfg.mode == "live" else m.orders_processed', "            used = 0",
     "runner: --max-orders no longer limits anything"),
    ("R05", RUN, "got == self.pins.runtime_sha256,", "True,", "runner startup: drop the executor code-hash check"),
    ("R06", RUN, "owner.lower() == str(self.sim_from).lower(),", "True,", "runner startup: drop owner() == signer"),
    ("R07", RUN, "paused is False,", "True,", "runner startup: drop paused() == false"),
    ("R08", RUN, "bal > floor if floor > 0 else True,", "True,", "runner startup: drop the EOA-balance floor"),
    ("R09", RUN, 'not os.path.exists(os.path.expanduser(cfg.kill_file)), f"kill file', 'True, f"kill file',
     "runner startup: drop the kill-file check"),
    ("R10", RUN, '        runner.request_stop(f"signal:{signal.Signals(signum).name}")', "        pass",
     "runner: SIGTERM/SIGINT handler does nothing"),
    ("R11", RUN, 'if cls == REVERT_OTHER and "EXPIRED" in reason:', "if False:", "runner: REVERT_DEADLINE is never classified"),
    ("R12", RUN, '        gov_ok = decision.allowed if cfg.mode == "live" else decision.would_allow_if_live',
     "        gov_ok = True", "runner: ignore the Governor's decision"),
    ("R13", RUN, '        if sim.cls != OK_PROFIT:\n            self._journal(oid, "sim_"', '        if False:\n            self._journal(oid, "sim_"',
     "runner: continue to sign/send plans whose simulation did not succeed"),
    ("R14", RUN, "        if sim.gas_estimate > gas_est_plan:", "        if False:", "runner: drop the estimateGas-above-plan-assumption guard"),
    ("R15", RUN, 'p.add_argument("--tax-cache", type=Path, required=True,', 'p.add_argument("--tax-cache", type=Path, required=False, default=None,',
     "runner: --tax-cache is optional"),
    ("R16", RUN, "if force or self._tax_cache is None or sig != self._tax_sig:", "if force or self._tax_cache is None:",
     "runner: the tax cache is never reloaded"),
    ("R17", RUN, "            algebra_pools=load_algebra_pools(),", "            algebra_pools=frozenset(),", "runner: Algebra pools unknown to the plan config"),
    ("R18", RUN, "        if drift > cfg.eth_usd_drift_max:", "        if False:", "runner: drop the ETH-price drift guard"),
    ("R19", RUN, "            self._first_offset = self.path.stat().st_size if start_at_end else 0", "            self._first_offset = 0",
     "runner: replays the whole orders file instead of only new lines"),
    ("R20", RUN, "            self.ledger.bind_tx(oid, out.tx_hash, nonce)", "            pass", "runner: a sent order is not bound to its tx in the ledger"),
    ("R21", RUN, "        if self.submitter is not None and self.submitter.in_flight is not None:", "        if False:",
     "runner: keep going while an order is still in flight"),
    ("R22", RUN, 'allow_unapproved=(cfg.mode != "live"),', "allow_unapproved=True,", "runner: live accepts an unapproved limits file"),
    ("R23", RUN, "dataclasses.replace(lim.governor, kill_switch_file=Path(os.path.expanduser(cfg.kill_file)))", "dataclasses.replace(lim.governor)",
     "runner: Governor kill switch no longer tied to the runner's kill file"),
    ("R24", RUN, "                        slot_hex(0): owner_slot0_value(self.sim_from),", '                        slot_hex(0): owner_slot0_value("0x" + "00" * 20),',
     "runner: state override does not make the sender the owner"),
    ("R25", RUN, "        if cfg.mode == \"live\" and self.eoa_address is not None:\n            try:\n                bal = self.chain.balance(self.eoa_address)",
     "        if False:\n            try:\n                bal = self.chain.balance(self.eoa_address)", "runner: live orders use a stale EOA balance"),
    ("D01", DEP, '        if tx["data"] != "0x" + self._creation.hex():', "        if False:", "deploy: signer accepts arbitrary creation data"),
    ("D02", ADM, "    if gas_limit > gas_cap:", "    if False:", "deploy/admin: drop the hard gas cap"),
    ("D03", DEP, "            if cid != CHAIN_ID:", "            if False:", "deploy: drop the chainId check"),
    ("D04", DEP, "checks[\"runtime_code_hash\"] = got == pins.runtime_sha256", "checks[\"runtime_code_hash\"] = True",
     "deploy: skip the post-deploy runtime-hash verification"),
    ("D05", ADM, "        self.require_keys()\n        if self._transport is None:", "        if self._transport is None:",
     "admin_tx: _send_raw no longer re-checks the keys"),
    ("D06", DEP, "    if send and record_path.exists():", "    if False:", "deploy: a second --send is allowed"),
    ("D07", DEP, "        _write_record(out_dir, result)  # charge-then-send: evidence on disk BEFORE the broadcast", "        pass",
     "deploy: no evidence written before the broadcast"),
    ("D08", DEP, "        if balance < fees.worst_case_wei:", "        if False:", "deploy: drop the balance >= worst-case-fee check"),
    ("D09", DEP, "            if pending != latest:", "            if False:", "deploy: ignore a stuck pending tx"),
    ("A01", ADMIN, "            if owner.lower() != signer.address.lower():", "            if False:", "admin: drop owner() == key address"),
    ("A02", ADMIN, "            if code_hash != pins.runtime_sha256:", "            if False:", "admin: drop the executor code-hash check"),
    ("A03", ADMIN, '        if not isinstance(tx["to"], str) or tx["to"].lower() != self._executor.lower():', "        if False:",
     "admin signer: drop the `to == pinned executor` check"),
    ("A04", ADMIN, '        raise AdminRefused("calldata is not a canonical setPaused(bool) / withdraw(address,uint256) call")',
     "        return", "admin signer: sign ANY calldata (transferOwnership, approve, ...)"),
    ("A05", ADMIN, "            except ls.RpcError as exc:\n                raise AdminRefused(f\"eth_call preview reverted/failed: {exc}\") from None",
     "            except ls.RpcError as exc:\n                pass", "admin: ignore a reverting eth_call preview"),
    ("A06", ADMIN, "                if to_send > bal:", "                if False:", "admin withdraw: drop the amount <= balance pre-check"),
    ("P01", PINS, "    if _sha256(raw) != want_file_sha.lower():", "    if False:", "build pins: skip the .hex FILE sha256 check"),
    ("P02", PINS, "    if _sha256(code) != want_bytes_sha.lower():", "    if False:", "build pins: skip the decoded-bytecode sha256 check"),
    ("S01", SIGNER, 'if d["direction"] not in (1, 2):', 'if d["direction"] not in (0, 1):', "signer: refuse direction 2 again (27% of real orders)"),
    ("S02", SUB, 'g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"), **self._reserve_kw(g, prev))', 'g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"))',
     "submitter: charge drops the ledger reservation's worst_loss_usd"),
    ("S03", SUB, "                parsed[\"raw\"] = rc", "                pass", "submitter: poll_receipt no longer returns the raw receipt"),
    ("S04", SUB, "decision = self.governor.evaluate(order, order_id, **kw)", "decision = self.governor.evaluate(order, order_id)",
     "submitter: the EOA balance is not forwarded to the Governor"),
]


def run_tests(workdir: Path) -> int:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=workdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    work = Path(tempfile.mkdtemp(prefix="mutrun_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        control = run_tests(work)
        print(f"control (unmutated): {'PASS' if control == 0 else 'FAIL'}")
        if control != 0:
            return 2
        survivors = []
        for mid, rel, old, new, desc in MUTANTS:
            if only and mid not in only:
                continue
            target = work / rel
            original = (ROOT / rel).read_text()
            if original.count(old) != 1:
                print(f"{mid} INVALID (pattern occurs {original.count(old)}x): {desc}")
                survivors.append(mid)
                continue
            target.write_text(original.replace(old, new))
            rc = run_tests(work)
            target.write_text(original)
            status = "KILLED" if rc != 0 else "SURVIVED"
            print(f"{mid} {status}: {desc}")
            if rc == 0:
                survivors.append(mid)
        print(f"survivors/invalid: {survivors or 'none'}")
        return 0 if not survivors else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
