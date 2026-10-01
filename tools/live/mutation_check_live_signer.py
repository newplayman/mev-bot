#!/usr/bin/env python3
"""R20-LIVE-SIGN: mutation experiments for executor_signer.py / live_submitter.py.

Copies the repo's ``tools/`` tree to a temp directory (the working tree is NEVER modified), removes one guard
at a time from the COPY, runs the two offline test files against it and requires every mutant to be KILLED
(the tests must fail). Exit code 0 only if all mutants are killed and the unmutated control run passes.

    python3 -m tools.live.mutation_check_live_signer [--only M01,M05]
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
SIGNER = "tools/live/executor_signer.py"
SUBMITTER = "tools/live/live_submitter.py"
TESTS = ["tools/live/test_executor_signer.py", "tools/live/test_live_submitter.py"]

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    ("M01", SIGNER, 'if not isinstance(tx["to"], str) or tx["to"].lower() != self._executor.lower():', "if False:",
     "signer: drop the `to == pinned executor` check"),
    ("M02", SIGNER, 'if len(data) < 10 or data[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:', "if False:",
     "signer: drop the executeArb selector check"),
    ("M03", SIGNER, 'if not _is_int(tx["value"]) or tx["value"] != 0:', "if False:",
     "signer: drop the value == 0 check"),
    ("M04", SIGNER, 'if not _is_int(tx["chainId"]) or tx["chainId"] != CHAIN_ID:', "if False:",
     "signer: drop the chainId == 4663 check"),
    ("M05", SIGNER, 'if d["minProfit"] <= 0:', "if False:", "signer: drop the minProfit > 0 check"),
    ("M06", SIGNER, 'if not (d["deadline"] > now):', "if False:", "signer: drop the deadline-in-the-future check"),
    ("M07", SIGNER, 'if not (d["maxBlockNumber"] > current_block):', "if False:",
     "signer: drop the maxBlockNumber-not-expired check"),
    ("M08", SIGNER, 'if not _is_int(tx["gas"]) or not (0 < tx["gas"] <= self._max_gas):',
     'if not _is_int(tx["gas"]) or not (0 < tx["gas"]):', "signer: drop the gas-limit hard cap"),
    ("M09", SIGNER, 'if not _is_int(mf) or not (0 < mf <= self._max_fee):', 'if not _is_int(mf) or not (0 < mf):',
     "signer: drop the maxFeePerGas hard cap"),
    ("M10", SIGNER, 'if tq not in self._tokens:', "if False:", "signer: drop the tokenQuote whitelist"),
    ("M11", SIGNER, 'if parse_leg_pool_id(d["legA"]) not in self._pools:', "if False:", "signer: drop the legA pool whitelist"),
    ("M12", SIGNER, 'if not (0 < d["amountIn"] <= cap):', 'if not (0 < d["amountIn"]):', "signer: drop the amountIn cap"),
    ("M13", SIGNER, 'if canon.lower() != data.lower():', "if False:", "signer: drop the canonical-calldata check"),
    ("M14", SIGNER, 'if stat.S_IMODE(st.st_mode) != 0o600:\n        problems.append(f"key file mode', 'if False:\n        problems.append(f"key file mode',
     "key file: drop the mode == 0600 check"),
    ("M15", SIGNER, 'if stat.S_ISLNK(st.st_mode):\n        return ["key file is a symlink"]', "if False:\n        return []",
     "key file: drop the symlink check"),
    ("M16", SIGNER, 'if stat.S_IMODE(pst.st_mode) != 0o700:', "if False:", "key file: drop the parent-dir 0700 check"),
    ("M17", SIGNER, 'return "Redacted(****)"\n\n    __str__ = __repr__', 'return "Redacted(" + self._v.hex() + ")"\n\n    __str__ = __repr__',
     "Redacted: repr leaks the key"),
    ("M18", SIGNER, 'if not (1 <= int.from_bytes(key.reveal(), "big") < SECPK1_N):', "if False:",
     "signer: accept the all-zero / out-of-range key"),
    ("M19", SIGNER, 'if not _is_int(current_block) or current_block <= L2_BLOCK_SANITY_MIN:', "if False:",
     "signer: drop the L2-scale current_block sanity check"),
    ("M20", SIGNER, 'if not (d["deadline"] <= now + self._deadline_horizon):', "if False:",
     "signer: drop the deadline horizon cap"),
    ("M21", SUBMITTER, 'if self._env.get(ARMED_ENV_VAR) != "1":', "if False:", "submitter: drop key 2 (RH_LIVE_ARMED=1)"),
    ("M22", SUBMITTER, "if self.cfg.i_understand_this_sends_real_transactions is not True:", "if False:",
     "submitter: drop key 3 (--i-understand-this-sends-real-transactions)"),
    ("M23", SUBMITTER, "if not self._governor_live_trading():", "if False:", "submitter: drop key 4 (Governor LIVE_TRADING)"),
    ("M24", SUBMITTER, 'if self.cfg.mode != "live":\n            reasons.append', 'if False:\n            reasons.append',
     "submitter: drop key 1 (mode == live)"),
    ("M25", SUBMITTER, "        self._require_keys()\n        if self._send_transport is None:", "        if self._send_transport is None:",
     "submitter: _send_raw no longer re-checks the keys"),
    ("M26", SUBMITTER, "        if live:\n            self._require_keys()  # before signing / charging anything", "        if live:\n            pass",
     "submitter: drop the early key check (before signing/charging)"),
    ("M27", SUBMITTER, 'self._check_kill("before signing")', "pass", "submitter: drop kill-file check #1 (before signing)"),
    ("M28", SUBMITTER, 'self._check_kill("before send")', "pass", "submitter: drop kill-file check #2 (before send)"),
    ("M29", SUBMITTER, "        if pending != nonce:", "        if False:", "submitter: drop the nonce reconciliation"),
    ("M30", SUBMITTER, "        if live:\n            # charge-then-send", "        if False:\n            # charge-then-send",
     "submitter: skip charge-then-send booking"),
    ("M31", SUBMITTER, "if self.spent_upper + worst > self.cfg.max_spend_wei:", "if False:", "submitter: drop the session spend cap"),
    ("M32", SUBMITTER, "        if options:\n            if set(options)", "        if False:\n            if set(options)",
     "submitter: never use the conditional method"),
    ("M33", SUBMITTER, "        reason = self._classify_failure(outcome, signed.tx_hash)\n        # in_flight stays set (the tx may be on chain: ambiguous) and the state is persisted as halted\n        self._halt(reason)",
     "        reason = self._classify_failure(outcome, signed.tx_hash)\n        # in_flight stays set (the tx may be on chain: ambiguous) and the state is persisted as halted\n        self.in_flight = None",
     "submitter: a failed send does not halt"),
    ("M34", SUBMITTER, "if u.scheme != \"https\" or host not in allowed_hosts:", "if False:", "submitter: drop the endpoint host allow-list"),
    ("M35", SUBMITTER, "        if method not in READ_ONLY_METHODS:", "        if False:", "submitter: drop the read-method allow-list"),
    ("M36", SUBMITTER, "            and outcome.result.lower() == signed.tx_hash\n", "\n", "submitter: accept a mismatching returned hash"),
    ("M37", SUBMITTER, "        if self.in_flight is not None:\n            raise SendRefused", "        if False:\n            raise SendRefused",
     "submitter: allow more than one in-flight tx"),
    ("M38", SUBMITTER, "            if not gov_allowed:", "            if False:", "submitter: ignore the Governor's decision"),
    ("M39", SUBMITTER, "            if worst > gc.max_gas_wei_per_trade:", "            if False:", "submitter: drop the Governor per-trade gas cap"),
    ("M40", SUBMITTER, "        except Exception as ex:  # noqa: BLE001 -- ANY unexpected error halts, never retried",
     "        except ZeroDivisionError as ex:  # noqa: BLE001", "submitter: unexpected send errors do not halt"),
    ("M41", SUBMITTER, "            if set(options) != {\"timestampMax\"} or type(options[\"timestampMax\"]) is not int:", "            if False:",
     "submitter: _send_raw stops validating conditional options"),
    ("M42", SUBMITTER, "        if not (ts > now):", "        if False:", "submitter: allow an already-expired timestampMax"),
    ("M43", SUBMITTER, "                self.clock.sleep(self._last_receipt_read + RECEIPT_MIN_INTERVAL - self.clock.monotonic())", "                pass",
     "submitter: receipt polling no longer rate limited"),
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
    work = Path(tempfile.mkdtemp(prefix="mutlive_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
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
