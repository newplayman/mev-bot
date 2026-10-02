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
ADAPT = "tools/live/live_submit_adapter.py"
GOV = "tools/live/governor.py"
VER = "tools/live/verify_arbplan_calldata.py"
PLAN = "tools/live/live_plan.py"
LIM = "tools/live/limits.py"
TESTS = [
    "tools/live/test_live_runner.py", "tools/live/test_deploy_executor.py", "tools/live/test_executor_admin.py",
    "tools/live/test_live_submitter.py", "tools/live/test_executor_signer.py",
    "tools/live/test_live_plan.py", "tools/live/test_verify_arbplan_calldata.py", "tools/live/test_governor_r20.py",
    "tools/live/test_live_runner_review.py",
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
    ("R09", RUN, 'not kill_file_present(cfg.kill_file), f"kill file', 'True, f"kill file',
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
    ("R23", RUN, "dataclasses.replace(lim.governor, kill_switch_file=Path(os.path.expanduser(cfg.kill_file)), kill_switch_fail_closed=True)", "dataclasses.replace(lim.governor)",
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
    ("D06", DEP, "    if send and os.path.lexists(record_path):", "    if False:", "deploy: a second --send is allowed"),
    ("D07", DEP, "        _write_record(out_dir, result, first=True)  # charge-then-send: evidence on disk BEFORE the broadcast (O_EXCL)", "        pass",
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
    # ---- live-integ merge (adapter / runner adaptation to the signer API) ----
    ("I01", RUN, "            min_profit_floor=pr.min_profit_raw,  # gas + tax + target-net floor, raw tokenQuote units (build_live_plan)",
     "            min_profit_floor=None,", "runner: submit() no longer passes the min-profit floor"),
    ("I02", RUN, "        if out.kind == adapter.CONDITIONAL_REJECTED:", "        if False:",
     "runner: conditional_rejected is treated like a sent order"),
    ("I03", RUN, '            self._journal(oid, "conditional_rejected")\n            self._release_pre(oid)', '            self._journal(oid, "conditional_rejected")\n            pass',
     "runner: conditional_rejected keeps the Governor/ledger reservation"),
    ("I04", RUN, "                if self.submitter is not None:\n                    self.submitter.close()", "                if False:\n                    self.submitter.close()",
     "runner: the submitter (state lock) is never closed"),
    ("I05", RUN, '        runner.submitter.install_signal_handlers(lambda name: runner.request_stop(f"signal:{name}"))', "        pass",
     "runner: LiveSubmitter.install_signal_handlers is never called"),
    ("I06", RUN, "        if cfg.state_dir is None or not os.path.isabs(str(cfg.state_dir)):", "        if False:",
     "runner: live accepts a missing / relative --state-file"),
    ("I07", RUN, "        if not os.path.isabs(kf) or not os.path.isdir(os.path.dirname(kf)):", "        if False:",
     "runner: live accepts a relative kill file"),
    ("I08", ADAPT, "clock=(None if live else clock), env=(None if live else env),", "clock=clock, env=env,",
     "adapter: live mode injects a clock/env instead of RealClock/os.environ"),
    ("I09", GOV, "    @_locked\n    def release_reservation(self, order_id: str) -> bool:", "    def release_reservation(self, order_id: str) -> bool:",
     "governor: release_reservation without the lock"),
    ("I10", GOV, "        self.state.orders_total = max(0, self.state.orders_total - 1)\n        self._persist_state()", "        self._persist_state()",
     "governor: a released reservation keeps its order-budget slot"),
    ("I11", GOV, "        projected_daily_gas = self.state.daily_gas_wei_used + self.state.daily_gas_wei_reserved - own_gas + gas_wei_estimate",
     "        projected_daily_gas = self.state.daily_gas_wei_used + self.state.daily_gas_wei_reserved + gas_wei_estimate",
     "governor: an order's own pre-reservation is double counted in the daily gas cap"),
    # ---- R2 diagnosis fixes ----
    ("H01", RUN, "            self._at_block(lambda: self.chain.call(tx, block, self.sim_override), block)", '            self._at_block(lambda: self.chain.call(tx, "latest", self.sim_override), block)',
     "runner: eth_call falls back to `latest` instead of the quote block"),
    ("H02", RUN, '{"from": self.sim_from, "to": self.sim_to, "data": calldata}, block, self.sim_override', '{"from": self.sim_from, "to": self.sim_to, "data": calldata}, "latest", self.sim_override',
     "runner: eth_estimateGas falls back to `latest`"),
    ("H03", RUN, "    return rpc_head if quote_block is None else max(quote_block, rpc_head)", "    return rpc_head",
     "runner: maxBlock base falls back to the (lagging) RPC head (plan_base_block ignores N; the call site is behind the post-wait rebuild)"),
    ("H04", RUN, "        if quote_block is None or head >= quote_block:\n            return head, 0.0, True", "        if True:\n            return head, 0.0, True",
     "runner: does not wait for the RPC head to reach the quote block"),
    ("H05", RUN, '        if not reached:\n            m.skipped_head_lag += 1\n            self._journal(oid, "skipped_head_lag", quote_block=quote_block, head=head, head_first',
     '        if False:\n            m.skipped_head_lag += 1\n            self._journal(oid, "skipped_head_lag", quote_block=quote_block, head=head, head_first',
     "runner: simulates even though the head wait timed out"),
    ("H06", RUN, "            if cfg.also_latest:\n                sim_l", "            if False:\n                sim_l", "runner: --also-latest does nothing"),
    ("H07", RUN, "            if quote_block is not None and h2 < quote_block:", "            if False:",
     "runner: no head re-check before the send"),
    ("H08", RUN, "    return rpc_head if quote_block is None else max(quote_block, rpc_head)", "    return rpc_head if quote_block is None else quote_block",
     "runner: maxBlock base ignores a head that is ahead of the quote block"),
    ("H09", VER, '            return "REVERT_NO_EDGE", decoded', '            return "REVERT_OTHER", decoded',
     "classifier: INSUFFICIENT_QUOTE_FOR_REPAY folded back into REVERT_OTHER"),
    ("H10", PLAN, "DEFAULT_SLACK_BLOCKS = 25\n", "DEFAULT_SLACK_BLOCKS = 3\n", "plan: default slack_blocks back to 3"),
    ("H11", PLAN, "DEFAULT_GAS_LIMIT_EST = 700_000", "DEFAULT_GAS_LIMIT_EST = 1_000_000", "plan: default gas_limit_est back to 1,000,000"),
    ("H12", LIM, 'plan.get("gas_limit_est", 700_000)', 'plan.get("gas_limit_est", 1_000_000)', "limits loader: default gas_limit_est back to 1,000,000"),
    ("H13", LIM, 'plan.get("slack_blocks", 25)', 'plan.get("slack_blocks", 3)', "limits loader: default slack_blocks back to 3"),
    ("H14", RUN, "            if limit_s - waited < 1e-6 or self.budget.remaining - 1 < keep:", "            if limit_s - waited < 1e-6:",
     "runner: head-wait polls ignore the RPC budget the rest of the order needs"),
    ("H15", RUN, "            m.head_lag_blocks.append(float(head_lag))", "            pass", "runner: head lag is not recorded"),
    ("H16", RUN, '        if quote_block is None and cfg.mode == "live":', "        if False:", "runner: live accepts an order without a quote block"),
    ("H17", RUN, "            sim_q = sim = self._simulate(pr.sim_calldata or pr.calldata, hex(quote_block))", "            sim_q = sim = self._simulate(pr.sim_calldata or pr.calldata, \"latest\")",
     "runner: the decision simulation runs on `latest`"),
    # ---- coordinator rulings: pre-send latest gate + plan rebuild after the head wait ----
    ("L01", RUN, "            if gate.cls != OK_PROFIT:", "            if False:", "runner: the pre-send latest gate is removed (a dead opportunity is signed)"),
    ("L02", RUN, '            gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)  # pinned to the highest head seen, not `latest`', "            gate = SimOutcome(OK_PROFIT)",
     "runner: the gate no longer calls eth_call on latest"),
    ("L03", RUN, '        if cfg.mode != "simulate":\n            # ---- pre-send (every mode that would sign) ----', '        if False:\n            # ---- pre-send (every mode that would sign) ----',
     "runner: no pre-send gate / head re-check in dry_sign, refuse and live"),
    ("L04", RUN, '        pr = self._build_plan(order, quote_block, head, gas_price, float(eth_usd), quote_usd)\n        if not pr.ok:\n            m.rej_plan[pr.reject_code] += 1\n            self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="after_head_wait")',
     '        pass\n        if not pr.ok:\n            m.rej_plan[pr.reject_code] += 1\n            self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="after_head_wait")',
     "runner: the plan is not rebuilt after the head wait"),
    ("L05", RUN, "                m.skipped_dead_at_latest += 1\n", "                pass\n", "runner: skipped_dead_at_latest is not counted"),
    ("L06", RUN, 'CALLS_PER_ORDER = {"simulate": 4, "dry_sign": 7, "refuse": 9, "live": 10}', 'CALLS_PER_ORDER = {"simulate": 4, "dry_sign": 4, "refuse": 7, "live": 8}',
     "runner: the gate's two calls are not in CALLS_PER_ORDER"),
    ("L07", RUN, "            send_head = max(head, h2)\n", "            send_head = head\n", "runner: the fresher pre-send head is not used as current_block"),
    ("Q01", RUN, "self.process_order(rec, observed, backlog=backlog)", "self.process_order(rec, observed)", "runner: queue backlog rows are not passed to process_order"),
    ("Q02", RUN, "            m.stale_age_ms.append(age_ms)\n", "            pass\n", "runner: the age of stale-dropped orders is not recorded"),
    ("Q03", RUN, "        m.detect_to_start_ms.append(age_ms)\n", "        pass\n", "runner: detect-to-start delay is not recorded"),
    ("Q04", RUN, "        m.observe_to_start_ms.append((self.clock.monotonic() - observed) * 1000.0)\n", "        pass\n", "runner: observe-to-start delay is not recorded"),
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
