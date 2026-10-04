#!/usr/bin/env python3
"""Final safety review (REQUEST_CHANGES @61d78f8): mutation experiments for the review fixes and for the mutants the
reviewer found SURVIVING (C01, C08, R06, N20, A01, A02, B13, R09, R14, B16, B10, B11, L07 -- ids kept).

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (the working tree is NEVER modified), applies ONE
mutation to the copy, runs every offline test file against it and requires the run to FAIL. Exit code 0 only if the
unmutated control passes and every mutant is killed (a pattern that does not occur exactly once is INVALID, never a kill).

    python3 -m tools.live.mutation_check_live_review [--only C01,X05] [--jobs 4]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
RUN = "tools/live/live_runner.py"
ADM = "tools/live/admin_tx.py"
DEP = "tools/live/deploy_executor.py"
ADMIN = "tools/live/executor_admin.py"
LED = "tools/live/receipt_ledger.py"
GOV = "tools/live/governor.py"
SUB = "tools/live/live_submitter.py"
LIM = "tools/live/limits.py"
AD = "tools/live/live_submit_adapter.py"
PLAN = "tools/live/live_plan.py"
TAX = "tools/live/tax_gate.py"

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ---------------- the 13 mutants the reviewer found surviving ----------------
    ("C01", LIM, '    approved = (raw.get("meta") or {}).get("approved_by_user") is True', '    approved = bool((raw.get("meta") or {}).get("approved_by_user"))',
     "limits: a truthy approved_by_user (1, \"yes\") approves"),
    ("C08", LIM, '        stop_loss_baseline_usd=float(gov["stop_loss_baseline_usd"]),', "        stop_loss_baseline_usd=0.0,", "limits: the baseline is forced to 0"),
    ("R06", RUN, "            equity = bal / 1e18 * float(eth_usd)", "            equity = bal / 1e9 * float(eth_usd)", "runner: equity unit error (baseline drawdown)"),
    ("N20", ADMIN, '        _write_record(out_dir, "admin_last.json", result)\n        try:\n            returned = sender.send', "        try:\n            returned = sender.send",
     "admin: no evidence on disk before the broadcast"),
    ("A01", AD, "            return AdapterOutcome(HALTED, error=str(exc)[:200], in_flight=self._sub.in_flight)", "            return AdapterOutcome(HALTED, error=str(exc)[:200], in_flight=None)",
     "adapter: a halted outcome hides the in-flight record"),
    ("A02", AD, "            if self._sub.halted:\n                return AdapterOutcome(HALTED_AFTER_CHARGE", "            if False:\n                return AdapterOutcome(HALTED_AFTER_CHARGE",
     "adapter: a refusal after the charge is treated as a free refusal"),
    ("B13", RUN, "        if not inf:\n            return False", "        if not inf:\n            return True", "runner: _keep_in_flight claims an in-flight tx when there is none"),
    ("R09", RUN, '        self._check("no_unresolved_in_flight", not left and self.submitter.in_flight is None,', '        self._check("no_unresolved_in_flight", True,',
     "runner: unresolved in-flight orders no longer block startup"),
    ("R14", RUN, "            if self.budget.remaining <= 0:\n                break\n            try:\n                parsed = self.submitter.poll_receipt(1.0)",
     "            try:\n                parsed = self.submitter.poll_receipt(1.0)", "runner: the receipt wait ignores an exhausted RPC budget"),
    ("B16", RUN, "            if self._stop:\n                break\n            if self.budget.remaining <= 0:", "            if False:\n                break\n            if self.budget.remaining <= 0:",
     "runner: the receipt wait ignores the stop flag"),
    ("B10", RUN, "LIVE_RECEIPT_CALL_ALLOWANCE = 20", "LIVE_RECEIPT_CALL_ALLOWANCE = 0", "runner: no RPC allowance for receipts"),
    ("B11", RUN, 'CALLS_PER_ORDER = {"simulate": 4, "dry_sign": 7, "refuse": 9, "live": 10}', 'CALLS_PER_ORDER = {"simulate": 4, "dry_sign": 7, "refuse": 9, "live": 3}',
     "runner: the live per-order budget is under-reserved"),
    ("L07", LED, "            self._append_line(record)\n            self._apply(record)", "            self._apply(record)\n            self._append_line(record)", "ledger: apply before the durable append"),
    # ---------------- BLOCKER-1: the CLI send path ----------------
    ("X01", ADM, "            transport = ls.HttpTransport(sequencer_url, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)", "            pass",
     "admin_tx: --send never builds the real sequencer transport"),
    ("X02", ADM, '        if not self._has_transport:\n            raise AdminTxError("no send transport: refusing before anything is signed or recorded")',
     '        if False:\n            raise AdminTxError("no send transport: refusing before anything is signed or recorded")', "admin_tx: require_transport does not refuse"),
    ("X03", DEP, "        sender.require_transport()  # before the key is read, anything is signed or any record is written\n        sender.check_kill()",
     "        sender.check_kill()", "deploy: a send without transport is only caught after signing/recording"),
    ("X04", ADMIN, "        sender.require_transport()  # before the key is read, anything is signed or any record is written\n        sender.check_kill()",
     "        sender.check_kill()", "admin: a send without transport is only caught after signing/recording"),
    ("X05", DEP, "_write_record(out_dir, result, first=True)", "_write_record(out_dir, result)", "deploy: the first record is not created exclusively"),
    ("X06", ADM, "        self.check_kill()\n        self._n += 1", "        self._n += 1", "admin_tx: _send_raw does not re-check the kill file"),
    ("X07", DEP, "        if want != pins.creation_sha256.lower():", "        if False:", "deploy: --expect-creation-sha256 need not match BUILD_INFO"),
    ("X08", DEP, '        if not want:\n            raise DeployRefused("--send needs --expect-creation-sha256', '        if False:\n            raise DeployRefused("--send needs --expect-creation-sha256',
     "deploy: --send without --expect-creation-sha256"),
    ("X09", ADMIN, '                          kill_file=(None if command == "set-paused" else kill_file))', "                          kill_file=kill_file)",
     "admin: set-paused honours the kill file (the emergency brake would stop working)"),
    ("X10", ADMIN, '                          kill_file=(None if command == "set-paused" else kill_file))', "                          kill_file=None)",
     "admin: withdraw ignores the kill file"),
    ("X11", ADM, "            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)", "            pass", "admin_tx: no single-instance lock"),
    ("X12", DEP, "        except Exception:  # noqa: BLE001 -- the eth-account frames hold the key: nothing of them may travel with the error\n            out = None",
     "        except ZeroDivisionError:\n            out = None", "deploy signer: a signing failure propagates the foreign exception (key-holding frames)"),
    ("X13", ADMIN, "        except Exception:  # noqa: BLE001 -- the eth-account frames hold the key: nothing of them may travel with the error\n            out = None",
     "        except ZeroDivisionError:\n            out = None", "admin signer: a signing failure propagates the foreign exception"),
    ("X14", ADM, "and fee_multiplier >= 1.0):", "and fee_multiplier > 0.0):", "admin_tx: fee multiplier below 1.0 accepted"),
    ("X15", DEP, '            os.unlink(out_dir / "deploy_record.json")  # a record that is not', '            pass  # a record that is not',
     "deploy: a refusal inside _send_raw leaves a record that blocks the retry"),
    ("X16", GOV, "            return not _stat.S_ISDIR(os.stat(os.path.dirname(p)).st_mode)", "            return False", "kill check: a missing kill-file directory is not fail-closed"),
    ("X17", RUN, "kill_switch_fail_closed=True)", "kill_switch_fail_closed=False)", "runner: the Governor's kill check is not the shared fail-closed one"),
    ("X18", RUN, '        self._check("kill_file_absent", not kill_file_present(cfg.kill_file),', '        self._check("kill_file_absent", not os.path.exists(cfg.kill_file),',
     "runner: startup kill check is not the shared fail-closed one"),
    # ---------------- MAJOR-1: the window that is signed ----------------
    ("M01", RUN, '            pr = self._build_plan(order, quote_block, send_head, gas_price, float(eth_usd), quote_usd)\n            if not pr.ok:\n                m.rej_plan[pr.reject_code] += 1\n                self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="before_send")',
     '            pass\n            if not pr.ok:\n                m.rej_plan[pr.reject_code] += 1\n                self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="before_send")',
     "runner: the signed plan is not rebuilt from the pre-send head and the signing time"),
    ("M02", RUN, "            if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:", "            if False:", "runner: no window-margin check"),
    ("M03", RUN, "            if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:", "            if deadline_margin < cfg.min_deadline_margin_s:",
     "runner: no block-margin check"),
    ("M04", RUN, "            if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:", "            if block_margin < cfg.min_block_margin:",
     "runner: no deadline-margin check"),
    ("M05", RUN, "                send_head = max(send_head, self._head())", "                send_head = send_head", "runner: the margin is measured against a stale head"),
    ("M06", PLAN, "DEFAULT_SLACK_BLOCKS = 25\n", "DEFAULT_SLACK_BLOCKS = 5\n", "plan: default slack_blocks back to 5"),
    ("M07", PLAN, "DEFAULT_SLACK_SECONDS = 3\n", "DEFAULT_SLACK_SECONDS = 2\n", "plan: default slack_seconds back to 2"),
    ("M08", LIM, 'plan.get("slack_blocks", 25)', 'plan.get("slack_blocks", 5)', "limits loader: default slack_blocks back to 5"),
    ("M09", LIM, 'plan.get("slack_seconds", 3)', 'plan.get("slack_seconds", 2)', "limits loader: default slack_seconds back to 2"),
    ("M10", SUB, "            # (a load-balanced RPC may answer with an older head than the caller's earlier read)\n            current_block = own_head if current_block is None else max(own_head, current_block)",
     "            # (a load-balanced RPC may answer with an older head than the caller's earlier read)\n            current_block = own_head",
     "submitter: current_block ignores the caller's (possibly newer) head"),
    ("M11", RUN, "            gov_order.target_block = int(plan.max_block_number)  # the reservation carries the window actually signed", "            pass",
     "runner: the reservation keeps the first plan's target block"),
    ("M12", RUN, "        worst_wei = gas_limit * max_fee\n", "        worst_wei = gas_est_plan * max_fee\n", "runner: in-flight worst loss uses the plan assumption, not the signed gas_limit"),
    ("M13", RUN, "            if quote_block is not None and h2 < quote_block:", "            if False:", "runner: a pre-send head below N is not skipped"),
    # ---------------- MAJOR-2: state dir / stage ----------------
    ("S01", RUN, '        if prev == "window" and cfg.stage == "canary":', "        if False:", "runner: window -> canary rollback allowed"),
    ("S02", RUN, "            done = n_sent >= cap and not self.submitter.in_flight and not (self.ledger.in_flight() if self.ledger else [])", "            done = True",
     "runner: window allowed before the canary budget is used and settled"),
    ("S03", RUN, '        self._check("submitter_sent_le_governor_orders", n_sent <= total,', '        self._check("submitter_sent_le_governor_orders", True,',
     "runner: no n_sent <= governor orders_total consistency check"),
    ("S04", RUN, '        if missing:\n            raise ConfigError(\n                "state file(s) missing: "', '        if False:\n            raise ConfigError(\n                "state file(s) missing: "',
     "runner: a missing state file is silently re-created"),
    ("S05", RUN, "            if os.path.lexists(root) and any(True for _ in os.scandir(root)):", "            if False:", "runner: --first-run accepted on a non-empty state dir"),
    ("S06", RUN, 'state_dir=self.state_root / "governor", allow_unapproved=', 'state_dir=self.out_dir / "governor", allow_unapproved=',
     "runner: Governor state lives in the per-run out-dir (counters reset every run)"),
    ("S07", RUN, 'self.state_root / "ledger", self.governor', 'self.out_dir / "ledger", self.governor', "runner: ledger lives in the per-run out-dir"),
    ("S08", RUN, "        if cfg.state_dir is None or not os.path.isabs(str(cfg.state_dir)):", "        if False:", "runner: live accepts a missing / relative --state-dir"),
    ("S09", RUN, '            if cfg.stage != "canary":\n                raise ConfigError("--first-run must start with --stage canary")', '            if False:\n                raise ConfigError("--first-run must start with --stage canary")',
     "runner: the first run may start at stage window"),
    ("S10", RUN, "self.governor = Governor(dataclasses.replace(gov_cfg, reservation_ttl_seconds=0.0) if cfg.mode == \"live\" else gov_cfg)", "self.governor = Governor(gov_cfg)",
     "runner: the Governor expires stale reservations at load, before the reconcile"),
    ("S11", RUN, "            self.governor.expire_stale_reservations()", "            pass", "runner: the TTL expiry never runs after the reconcile"),
    ("S12", RUN, "            self.governor.config = self._gov_cfg\n", "            pass\n", "runner: the Governor TTL is never restored after the reconcile"),
    ("S13", RUN, "        self._write_runner_state(\"window\")", "        pass", "runner: the stage is never persisted as window"),
    # ---------------- MAJOR-3: approved limits, spend cap ----------------
    ("T01", LIM, "        _enforce_approved_limits(gov, path)", "        pass", "limits: approved files are not strictly checked"),
    ("T02", LIM, '        if not (float(gov["total_stop_loss_usd"]) <= float(gov["stop_loss_baseline_usd"])):', "        if False:", "limits: total stop-loss may exceed the baseline"),
    ("T03", LIM, 'and gov["min_eoa_balance_wei"] > 0):', 'and gov["min_eoa_balance_wei"] >= 0):', "limits: a zero EOA floor is accepted"),
    ("T04", LIM, "and math.isfinite(v) and", "and True and", "limits: inf / nan accepted as a USD limit"),
    ("T05", RUN, '            self._check("max_spend_within_balance", cfg.max_spend_wei <= bal,', '            self._check("max_spend_within_balance", True,', "runner: --max-spend-wei may exceed the EOA balance"),
    ("T06", RUN, "DEFAULT_RUNNER_MAX_SPEND_WEI = 10**15", "DEFAULT_RUNNER_MAX_SPEND_WEI = 10**16", "runner: default spend cap back to 1e16"),
    ("T07", RUN, '"limits_file": str(self.cfg.limits_file), "limits_sha256": self.limits.source_sha256', '"limits_file": str(self.cfg.limits_file), "limits_sha256": ""', "runner: the limits file hash is not recorded"),
    ("T08", LIM, "        source_sha256 = hashlib.sha256(data).hexdigest()", '        source_sha256 = ""', "limits: the limits file hash is not computed"),
    ("T09", LIM, '    for key in ("max_loss_usd_per_day", "total_stop_loss_usd", "stop_loss_baseline_usd"):', '    for key in ("max_loss_usd_per_day", "total_stop_loss_usd"):',
     "limits: a zero stop_loss_baseline_usd is accepted in an approved file"),
    # ---------------- minors ----------------
    ("m04", RUN, '        if cfg.mode == "live" and not (cfg.receipt_timeout_s < gov_cfg.reservation_ttl_seconds):', "        if False:", "runner: receipt timeout may exceed the reservation TTL"),
    ("m05a", RUN, "                if self.submitter.release_start_halt():", "                if False:", "runner: a recovered in-flight order leaves the submitter halted"),
    ("m05b", RUN, '                    self.ledger.bind_tx(oid, txh, int(inf.get("nonce")))', "                    pass", "runner: the submitter's in-flight tx is not bound into the ledger"),
    ("m05c", RUN, '            elif e.get("order_id") not in self.submitter.seen_order_ids and self.submitter.in_flight is None:', "            elif False:",
     "runner: an uncharged reservation is never released at startup"),
    ("m09a", TAX, "        if age < 0 or age > ttl_seconds:\n            continue", "        if False:\n            continue", "tax: a stale entry vouches for a token"),
    ("m09b", TAX, "        (good if abs(float(deficit)) <= tolerance_bps else bad).add(token)", "        good.add(token)", "tax: a taxed token is whitelisted"),
    ("m09c", TAX, "    return good - bad", "    return good", "tax: a token with a taxed leg stays whitelisted"),
    ("m10a", RUN, "-cfg.max_clock_behind_s <= skew <= cfg.max_clock_ahead_s,", "True,", "runner: no clock-skew check"),
    ("m10b", RUN, "MAX_CLOCK_AHEAD_S = 5.0", "MAX_CLOCK_AHEAD_S = 50.0", "runner: clock-ahead limit 50 s"),
    # ---------------- incremental review (@8dbb631) ----------------
    ("V07", RUN, '            elif e.get("order_id") not in self.submitter.seen_order_ids and self.submitter.in_flight is None:', "            elif self.submitter.in_flight is None:",
     "runner: a reservation whose order id the submitter has seen is released at startup"),
    ("V10", SUB, '            if self.halted == "in_flight_unresolved_at_start" and self.in_flight is None:', '            if self.halted == "in_flight_unresolved_at_start":',
     "submitter: the start halt is lifted while a tx is still in flight"),
    ("K01", RUN, "-cfg.max_clock_behind_s <= skew <= cfg.max_clock_ahead_s,", "skew <= cfg.max_clock_ahead_s,", "runner: a local clock BEHIND the chain is accepted"),
    ("K02", RUN, "-cfg.max_clock_behind_s <= skew <= cfg.max_clock_ahead_s,", "-cfg.max_clock_behind_s <= skew,", "runner: a local clock AHEAD of the chain is accepted"),
    ("K03", RUN, "-cfg.max_clock_behind_s <= skew <= cfg.max_clock_ahead_s,", "-cfg.max_clock_ahead_s <= skew <= cfg.max_clock_ahead_s,", "runner: the clock check is symmetric again (behind uses the ahead limit)"),
    ("K04", RUN, "MAX_CLOCK_BEHIND_S = 1.0", "MAX_CLOCK_BEHIND_S = 2.0", "runner: default behind limit 2 s"),
    ("K05", RUN, "MAX_CLOCK_AHEAD_S = 5.0", "MAX_CLOCK_AHEAD_S = 2.0", "runner: default ahead limit 2 s"),
    ("K06", RUN, '"max_clock_behind_s": self.cfg.max_clock_behind_s, "max_clock_ahead_s": self.cfg.max_clock_ahead_s,', '"max_clock_behind_s": None, "max_clock_ahead_s": None,',
     "runner: the clock thresholds are not in the summary"),
    ("G01", RUN, "MIN_BLOCK_MARGIN = 15", "MIN_BLOCK_MARGIN = 10", "runner: default block margin back to 10"),
    ("F01", RUN, "                self._write_first_run_marker(executor)  # only now: the state was created successfully", "                pass",
     "runner: the external first-run marker is never written"),
    ("F02", RUN, "            self._check_first_run_marker(executor)  # before the submitter creates any state file", "            pass",
     "runner: --first-run is accepted although a marker exists"),
    ("F03", RUN, "    if os.path.lexists(m):\n        try:\n            info", "    if False:\n        try:\n            info", "runner: the marker is never looked at"),
    ("F04", RUN, "        write_first_run_marker(self.cfg.first_run_marker_dir, self.signer.address, executor,", "        write_first_run_marker(self.state_root, self.signer.address, executor,", "runner: the marker lives INSIDE the state dir"),
    ("F05", RUN, "str(self.state_root), self.limits.source_sha256, self.clock.utc_epoch())", 'str(self.state_root), "", self.clock.utc_epoch())', "runner: the marker does not record the limits hash"),
    ("m11", RUN, "    elif not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier >= 1.0):", "    elif not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier > 0.0):",
     "runner: a max-fee multiplier below 1.0 is accepted"),
]


def _tests(root: Path) -> List[str]:
    return sorted(str(p.relative_to(root)) for p in (root / "tools" / "live").glob("test_*.py")) + ["tools/test_live_governor.py"]


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutrev_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][7:100] + "]" if fails else "")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutrev_ctl_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
