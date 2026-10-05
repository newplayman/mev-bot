#!/usr/bin/env python3
"""R20-LIVE-SIGN: mutation experiments for executor_signer.py / live_submitter.py (+ the Governor additions).

Copies the repo's ``tools/`` tree to temp directories (the working tree is NEVER modified), removes/weakens ONE
guard at a time in a COPY, runs the offline test files against it and requires every mutant to be KILLED.

A mutant counts as KILLED only if pytest exits with code 1 (tests FAILED) and the output contains "failed" --
a collection/syntax error (rc 2) or a timeout is reported as INVALID, never as a kill. The failing test names
are printed for every kill. Exit code 0 only if the unmutated control passes and every mutant is killed.

    python3 -m tools.live.mutation_check_live_signer [--only M01,M05] [--jobs 4]

Mutant format: (id, file, [(old, new, expected_count), ...], description). Several pairs are applied together
when a guard is deliberately duplicated (defence in depth) and only the removal of all copies is meaningful.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
S = "tools/live/executor_signer.py"
L = "tools/live/live_submitter.py"
G = "tools/live/governor.py"
R = "tools/live/live_runner.py"
P = "tools/live/live_plan.py"
REC = "tools/live/receipt_ledger.py"
TESTS = [
    "tools/live/test_executor_signer.py",
    "tools/live/test_live_submitter.py",
    "tools/live/test_executor_signer_v2.py",
    "tools/live/test_receipt_ledger_v2.py",
    "tools/live/test_live_runner_v2.py",
    "tools/live/test_live_plan_v2.py",
    "tools/live/test_live_plan.py",
]


Pair = Tuple[str, str, int]
MUTANTS: List[Tuple[str, str, List[Pair], str]] = []


def m(mid: str, rel: str, old: str, new: str, desc: str, count: int = 1) -> None:
    MUTANTS.append((mid, rel, [(old, new, count)], desc))


def mm(mid: str, rel: str, pairs: List[Pair], desc: str) -> None:
    MUTANTS.append((mid, rel, pairs, desc))


# ---------------------------------------------------------------- signer: original rails (M01-M20)
m("M01", S, 'if not isinstance(tx["to"], str) or tx["to"].lower() != self._executor.lower():', "if False:", "signer: drop `to == pinned executor`")
m("M02", S, 'if len(data) < 10 or data[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:', "if False:", "signer: drop executeArb selector check")
m("M03", S, 'if not _is_int(tx["value"]) or tx["value"] != 0:', "if False:", "signer: drop value == 0")
m("M04", S, 'if not _is_int(tx["chainId"]) or tx["chainId"] != CHAIN_ID:', "if False:", "signer: drop chainId == 4663")
m("M05", S, 'if d["minProfit"] <= 0:', "if False:", "signer: drop minProfit > 0")
m("M06", S, 'if not (d["deadline"] > now):', "if False:", "signer: drop deadline-in-the-future")
m("M07", S, 'if not (d["maxBlockNumber"] > current_block):', "if False:", "signer: drop maxBlockNumber-not-expired")
m("M08", S, 'if not _is_int(tx["gas"]) or not (0 < tx["gas"] <= self._max_gas):', 'if not _is_int(tx["gas"]) or not (0 < tx["gas"]):', "signer: drop gas hard cap")
m("M09", S, 'if not _is_int(mf) or not (0 < mf <= self._max_fee):', 'if not _is_int(mf) or not (0 < mf):', "signer: drop maxFeePerGas hard cap")
m("M10", S, 'if tq not in self._tokens:', "if False:", "signer: drop tokenQuote whitelist")
m("M11", S, 'if parse_leg_pool_id(d["legA"]) not in self._pools:', "if False:", "signer: drop legA pool whitelist")
m("M12", S, 'if not (0 < d["amountIn"] <= cap):', 'if not (0 < d["amountIn"]):', "signer: drop amountIn cap")
m("M13", S, 'if canon.lower() != data.lower():', "if False:", "signer: drop canonical-calldata check")
m("M14", S, 'if stat.S_IMODE(st.st_mode) != 0o600:\n        problems.append(f"key file mode', 'if False:\n        problems.append(f"key file mode', "key file: drop mode == 0600")
m("M15", S, 'if stat.S_ISLNK(st.st_mode):\n        return ["key file is a symlink"]', "if False:\n        return []", "key file: drop symlink check")
m("M16", S, 'if stat.S_IMODE(pst.st_mode) != 0o700:', "if False:", "key file: drop parent-dir 0700")
m("M17", S, 'return "Redacted(****)"\n\n    __str__ = __repr__', 'return "Redacted(" + self._v.hex() + ")"\n\n    __str__ = __repr__', "Redacted: repr leaks the key")
m("M18", S, 'if 1 <= int.from_bytes(key.reveal(), "big") < SECPK1_N:', "if True:", "signer: accept zero/out-of-range key")
m("M19", S, 'if not _is_int(current_block) or current_block <= L2_BLOCK_SANITY_MIN:', "if False:", "signer: drop L2-scale current_block check")
m("M20", S, 'if not (d["deadline"] <= now + self._deadline_horizon):', "if False:", "signer: drop deadline horizon")
# ---------------------------------------------------------------- signer: more rails + review items
m("S21", S, "    return type(v) is int  # excludes bool and subclasses", "    return isinstance(v, int)", "signer: _is_int accepts bool")
m("S22", S, 'if tq == tb:', "if False:", "signer: drop tokenQuote != tokenBase")
m("S23", S, '        _word_address(leg[128:160], "V4 hooks")\n', "", "signer: V4 hooks word may be dirty")
m("S24", S, "        if fee >= V2_FEE_BPS_DENOMINATOR:", "        if False:", "signer: drop V2 fee < 10000")
m("S25", S, 'if not (d["maxBlockNumber"] <= current_block + self._block_horizon):', "if False:", "signer: drop maxBlock horizon")
m("S26", S, 'if d["direction"] not in (1, 2):', "if False:", "signer: drop direction in {1,2}")
m("S26b", S, 'if d["direction"] not in (1, 2):', 'if d["direction"] not in (0, 1, 2):', "signer: direction 0 accepted")
m("S26c", S, 'if d["direction"] not in (1, 2):', 'if d["direction"] not in (1,):', "signer: direction 2 refused (S4r has 27% of them)")
m("S26d", S, 'if d["direction"] not in (1, 2):', 'if d["direction"] not in (1, 2, 3):', "signer: direction 3 accepted")
m("S27", S, 'if not _is_int(mp) or not (0 <= mp <= mf):', 'if not _is_int(mp) or not (0 <= mp):', "signer: drop prio <= maxFee")
m("S28", S, 'if parse_leg_pool_id(d["legB"]) not in self._pools:', "if False:", "signer: drop legB pool whitelist")
m("S29", S, 'if tb not in self._tokens:', "if False:", "signer: drop tokenBase whitelist")
m("S30", S, '    def __reduce__(self):  # blocks pickle/copy\n        raise TypeError("Redacted cannot be serialized")',
  '    def __reduce__(self):\n        return (Redacted, (self._v,))', "Redacted: picklable")
m("S31", S, 'if not isinstance(executor_address, str) or not eu.is_checksum_address(executor_address):',
  'if not isinstance(executor_address, str):', "signer: executor need not be checksummed")
m("S32", S, '        if executor_address.lower() == ZERO_ADDRESS:', "        if False:", "signer: executor may be the zero address")
m("S33", S, 'not (0 < max_gas_limit <= ABSOLUTE_MAX_GAS_LIMIT)', 'not (0 < max_gas_limit)', "signer ctor: drop absolute gas ceiling")
m("S34", S, 'not (0 < max_fee_per_gas <= ABSOLUTE_MAX_FEE_PER_GAS_WEI)', 'not (0 < max_fee_per_gas)', "signer ctor: drop absolute fee ceiling")
m("S35", S, '            or (hasattr(os, "getuid") and st.st_uid != os.getuid())\n        ):\n            problem', '        ):\n            problem', "load_key_file: drop post-open owner check")
m("S36", S, 'os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)', 'os.O_RDONLY', "load_key_file: drop O_NOFOLLOW")
m("S37", S, '    if hasattr(os, "getuid") and st.st_uid != os.getuid():\n        problems.append("key file is not owned', "    if False:\n        problems.append(\"key file is not owned", "check_key_file_perms: drop owner check")
m("S38", S, '    def __reduce__(self):\n        raise TypeError("ExecutorSigner cannot be serialized")', "    def _noop(self):\n        pass", "ExecutorSigner: picklable")
m("S39", S, 'if type(data) is not str or not data.startswith("0x"):', 'if not isinstance(data, str):', "signer: data check loosened")
m("S40", S, 'or not (0 <= tx["nonce"] <= MAX_NONCE):', 'or not (0 <= tx["nonce"]):', "signer: nonce < 2**64 not enforced (minor 4)")
m("S41", S, 'if not _is_int(tx["type"]) or tx["type"] != 2:', "if False:", "signer: drop type == 2")
m("S42", S, 'if not isinstance(tx, dict) or set(tx) != _EXPECTED_TX_KEYS:', 'if not isinstance(tx, dict):', "signer: drop exact key-set check")
m("S43", S, '    if n == 32:\n        return _word_address(leg, "V3 leg")', '    if n == 32:\n        return "0x" + leg[12:].hex()', "signer: V3 32-byte leg dirty bits tolerated")
m("S44", S, '        if kind != LEG_KIND_V2:', "        if False:", "signer: V2 kind unchecked")
m("S45", S, '        cap = self._max_amount_in.get(tq)\n        if cap is None:', '        cap = self._max_amount_in.get(tq, 10**60)\n        if cap is None:', "signer: missing cap => unlimited")
m("S46", S, '        if not tokens or not pools:', "        if False:", "signer ctor: allow empty whitelists")
m("S47", S, '        if not caps or any((not _is_int(v)) or v <= 0 for v in caps.values()):', "        if False:", "signer ctor: allow empty/zero caps")
m("S48", S, 'if len(caps) != len(raw_caps):', "if False:", "signer ctor: duplicate (case-variant) cap keys accepted (minor 5)")
m("S49", S, '    if not allow_zero and int(a, 16) == 0:', "    if False:", "signer: zero address allowed in token whitelist (minor 6)")
m("S50", S, '            if int(p, 16) == 0:', "            if False:", "signer: zero address/id allowed in pool whitelist (minor 6)")
m("S51", S, 'if min_profit_floor is not None and not (d["minProfit"] >= min_profit_floor):', "if False:", "signer: min_profit_floor ignored (minor 15)")
m("S52", S, 'if type(t) not in (int, float) or not math.isfinite(t) or t <= 0:', "if False:", "signer: `now` unvalidated")
m("S53", S, '    def __setattr__(self, name: str, value: Any) -> None:  # pinned settings are immutable after construction\n        raise AttributeError("ExecutorSigner is immutable")',
  '    def _noop2(self):\n        pass', "signer: settings mutable after construction")
m("S54", S, "from tools.live.arbplan_decode import decode_execute_arb_calldata  # R20-LIVE-SIGN: no tools.shadow.pipeline import chain",
  "from tools.live.verify_arbplan_calldata import decode_execute_arb_calldata", "signer: imports the decoder that pulls in tools.shadow.pipeline (minor 14)")
m("S55", S, '    def __getstate__(self):\n        raise TypeError("Redacted cannot be serialized")\n', "", "Redacted: __getstate__ exposes the key")
m("S56", S, '        except BaseException as ex:  # noqa: BLE001\n            failure = ex', '        except ZeroDivisionError as ex:  # noqa: BLE001\n            failure = ex', "signer: signing failure NOT wrapped (B3)")
m("S57", S, '        if failure is not None:\n            failure = None\n            signed = None\n            raise SignRefused("signing failed") from None',
  '        if failure is not None:\n            raise SignRefused("signing failed") from failure', "signer: signing failure keeps the eth-account traceback chain (B3)")
mm("S58", S, [('        content = b""\n        problem = "cannot read key file"\n', '        problem = "cannot read key file"\n', 1),
              ('    finally:\n        content = b""\n        if fd != -1:', '    finally:\n        if fd != -1:', 1),
              ('                problem = "key file is not 64 hex characters"\n            content = b""\n', '                problem = "key file is not 64 hex characters"\n', 1)],
   "load_key_file: failure path keeps file contents in locals (B3)")
m("S59", S, '            except BaseException:  # noqa: BLE001 -- never leak details; raised below, outside the except block',
  '            except ZeroDivisionError:  # noqa: BLE001', "signer ctor: eth-account failure not converted (B3)")
m("S60", S, 'if not isinstance(a, str) or not _ADDR.fullmatch(a):', 'if not isinstance(a, str) or not _ADDR.match(a):', "signer: address regex not fullmatch (minor 7)")
m("S61", S, "_HEX_KEY.fullmatch(content)", "_HEX_KEY.match(content)", "load_key_file: key regex not fullmatch (minor 7)")
m("S62", S, "(_ADDR.fullmatch(p) or _POOL_ID.fullmatch(p))", "(_ADDR.match(p) or _POOL_ID.match(p))", "signer: pool regex not fullmatch (minor 7)")
for n, (k, v) in enumerate([("to", '"0x" + "11" * 20'), ("value", "1"), ("chainId", "1"), ("gas", 'tx["gas"] * 100'),
                            ("data", 'tx["data"] + "00"'), ("maxFeePerGas", 'tx["maxFeePerGas"] * 10'), ("nonce", 'tx["nonce"] + 1'),
                            ("maxPriorityFeePerGas", 'tx["maxFeePerGas"] * 5')]):
    m(f"S{63 + n}", S, "signed = self._acct.sign_transaction(dict(tx))", f"signed = self._acct.sign_transaction(dict(tx, {k}={v}))",
      f"signer: signs a DIFFERENT dict than it validated ({k})")
m("S71", S, '            tx_hash = "0x" + bytes(signed.hash).hex()', '            tx_hash = "0x" + "00" * 32', "signer: returned tx_hash wrong")

# ---------------------------------------------------------------- submitter: four keys, kill file, caps (M21-M43)
m("M21", L, 'if self._env.get(ARMED_ENV_VAR) != "1":', "if False:", "submitter: drop key 2 (RH_LIVE_ARMED)")
m("M22", L, "if self.cfg.i_understand_this_sends_real_transactions is not True:", "if False:", "submitter: drop key 3 (CLI flag)")
m("M23", L, "if not self._governor_live_trading():", "if False:", "submitter: drop key 4 (Governor LIVE_TRADING)")
m("M24", L, 'if self.cfg.mode != "live":\n            reasons.append', 'if False:\n            reasons.append', "submitter: drop key 1 (mode == live)")
m("M25", L, "        self._require_keys()\n        if not isinstance(signed, SignedExecArb):", "        if not isinstance(signed, SignedExecArb):", "submitter: _send_raw no longer re-checks keys")
m("M26", L, "        if live:\n            self._require_keys()  # before signing / charging anything", "        if live:\n            pass", "submitter: drop early key check")
m("M27", L, 'self._check_kill("before signing")', "pass", "submitter: drop kill check #1")
m("M28", L, 'self._check_kill("before send")', "pass", "submitter: drop kill check #2")
m("M29", L, "        if pending != nonce:", "        if False:", "submitter: drop nonce reconciliation")
m("M30", L, "        if live:\n            # charge-then-send", "        if False:\n            # charge-then-send", "submitter: skip charge-then-send booking")
m("M31", L, "if self.spent_upper + worst > self.cfg.max_spend_wei:", "if False:", "submitter: drop session spend cap")
m("M32", L, "        if options is not None:\n            self._validate_options(options)", "        if False:\n            self._validate_options(options)", "submitter: never use the conditional method")
m("M33", L, '        self._halt(reason)\n        raise SubmitterHalted(f"send failed: {reason}")', '        self.in_flight = None\n        raise SubmitterHalted(f"send failed: {reason}")', "submitter: a failed send does not halt")
m("M34", L, 'if u.scheme != "https" or host not in allowed_hosts:', "if False:", "submitter: drop endpoint host allow-list")
m("M35", L, "        if method not in READ_ONLY_METHODS:", "        if False:", "submitter: drop read-method allow-list")
m("M36", L, "            and outcome.result.lower() == signed.tx_hash\n", "\n", "submitter: accept a mismatching returned hash")
mm("M37", L, [("        mode = self.cfg.mode\n        live = mode == \"live\"\n        if self.in_flight is not None:", "        mode = self.cfg.mode\n        live = mode == \"live\"\n        if False:", 1),
              ("            if self.in_flight is not None:\n                raise SendRefused(\"a transaction is already in flight (max 1)\")", "            if False:\n                raise SendRefused(\"x\")", 1)],
   "submitter: allow more than one in-flight tx (both copies of the check)")
m("M38", L, "            if not gov_allowed:", "            if False:", "submitter: ignore the Governor's decision")
m("M39", L, "            if worst > gc.max_gas_wei_per_trade:", "            if False:", "submitter: drop Governor per-trade gas cap")
m("M40", L, "        except Exception as ex:  # noqa: BLE001 -- ANY unexpected error halts, never retried", "        except ZeroDivisionError as ex:  # noqa: BLE001", "submitter: unexpected send errors do not halt")
m("M41", L, 'if not isinstance(options, dict) or set(options) != {"timestampMax"}:', "if False:", "submitter: stop validating conditional options")
m("M42", L, "        if not (ts > now):", "        if False:", "submitter: allow expired timestampMax")
m("M43", L, "                self.clock.sleep(self._last_receipt_read + RECEIPT_MIN_INTERVAL - self.clock.monotonic())", "                pass", "submitter: receipt polling not rate limited")
m("N07", L, "            if g is not None:\n                # keep the caller's earlier target block", "            if False:\n                # keep the caller's earlier target block", "charge: no Governor reservation")
m("N08", L, "            if used + worst > gc.max_gas_wei_per_day:", "            if False:", "charge: drop Governor DAILY gas cap")
m("N09", L, "                self.in_flight = None\n                self._write_state()\n                return parsed", "                self._write_state()\n                return parsed", "poll_receipt never frees the in-flight slot")
m("N10", L, "            try:\n                self._write_state()\n            except OSError:\n                self.spent_upper,", "            try:\n                pass\n            except OSError:\n                self.spent_upper,", "charge: not persisted before the send")
m("N12", L, "        if not (ts <= now + self.cfg.max_conditional_horizon_s):", "        if False:", "drop timestampMax horizon")
m("N13", L, "        limit = min(max(limit, 0.0), HARD_MAX_RECEIPT_SECONDS)", "        limit = max(limit, 0.0)", "poll_receipt: drop the hard time clamp")
m("N14", L, "        os.fchmod(fd, 0o600)\n", "        os.fchmod(fd, 0o644)\n", "private file: 0644 instead of 0600")
m("N15", L, '    if stat.S_IMODE(st.st_mode) != 0o700:\n        raise SendRefused("directory mode must be 0700 (fix it yourself)")', "    pass", "dir: drop 0700 check")
m("N16", L, '        if "error" in res.body:', "        if False:", "Reader: ignore JSON-RPC error objects")
m("N17", L, "        if res.error or res.body is None:", "        if False:", "Reader: ignore transport errors")
m("N18", L, "        if self.in_flight and not self.halted:", "        if False:", "load_state: unresolved in_flight at start no longer halts")
m("N42", L, "        if not isinstance(order_id, str) or not _SAFE_ID.fullmatch(order_id):", "        if False:", "drop order_id validation")
m("N45", L, '        if self.halted:\n            raise SubmitterHalted(f"submitter halted: {self.halted}")\n        if not isinstance(order_id', '        if False:\n            raise SubmitterHalted("x")\n        if not isinstance(order_id', "submit: ignore the persisted halted flag")
m("N46", L, "        self._validate_options(options)\n        if not isinstance(calldata_hex, str):", "        if not isinstance(calldata_hex, str):", "submit: options validated only inside _send_raw (after the charge)")
m("N53", L, '        "eth_getBlockByNumber",  # R20-LIVE-RUN: startup clock-skew check (latest block timestamp vs the local clock)\n    }', '        "eth_getBlockByNumber", "eth_s" + "endRawTransaction",\n    }', "READ_ONLY_METHODS gains the plain broadcast method")
m("N69", L, '    if os.path.islink(path):\n        raise SendRefused("directory is a symlink")', "    pass", "dir: allow symlink")
m("N70", L, "            self.n_sent += 1\n", "", "charge: n_sent not incremented")
m("N81", L, "self._env = os.environ if env is None else env", "self._env = dict(os.environ) if env is None else env", "submitter: snapshot os.environ at construction")
m("N82", L, 'if self._env.get(ARMED_ENV_VAR) != "1":', 'if self._env.get(ARMED_ENV_VAR) not in ("1", "true", "yes"):', "key 2 accepts 'true'/'yes'")
m("N87", L, "        worst = signed.gas_limit * signed.max_fee_per_gas\n", "        worst = signed.gas_limit * signed.max_fee_per_gas // 2\n", "worst-case cost halved")
m("N90", L, '[self.signer.address, "pending"]', '[self.signer.address, "latest"]', "nonce reconcile asks 'latest'")
m("N91", L, '[self.signer.address, "pending"]', '[self.signer.executor_address, "pending"]', "nonce reconcile asks the executor's nonce")
m("N92", L, 'self.reader.call("eth_getTransactionReceipt", [tx_hash])', 'self.reader.call("eth_getTransactionReceipt", [])', "receipt poll sends no hash")
m("N93", L, '["0x" + signed.raw.hex(), options]', '["0x" + signed.raw.hex(), {"timestampMax": hex(options["timestampMax"])}]', "conditional timestampMax sent as hex string")
m("N94", L, '["0x" + signed.raw.hex(), options]', '["0x" + signed.raw.hex(), {"timestampmax": options["timestampMax"]}]', "conditional option key mis-cased")
m("N95", L, '"method": method, "params": params}', '"method": method, "params": params[:1]}', "conditional options dropped from payload")
# ---------------------------------------------------------------- review: B1 concurrency / persistence
m("B1a", L, "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)", "fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)", "B1: state lock is shared instead of exclusive")
m("B1b", L, "        self._acquire_lock()\n        try:\n            self._load_state()", "        try:\n            self._load_state()", "B1: no state lock at all")
m("B1c", L, "self._mutex = threading.Lock()", 'self._mutex = __import__("contextlib").nullcontext()', "B1: no submit mutex")
m("B1d", L, "            self._reload_state()  # reconcile with disk BEFORE trusting in-memory counters", "            pass", "B1: no disk reload before charge")
m("B1e", L, "        fd, self._lock_fd = self._lock_fd, -1\n        if fd != -1:\n            try:\n                fcntl.flock(fd, fcntl.LOCK_UN)\n            finally:\n                os.close(fd)",
  "        pass", "B1: close() never releases the lock")
# ---------------------------------------------------------------- review: B2 kill file fail-open
m("B2a", G, '    if path is None or str(path) == "":\n        return True', '    if path is None or str(path) == "":\n        return False', "B2: empty kill path means no kill")
m("B2b", G, "    except OSError:\n        return True\n    return True\n", "    except OSError:\n        return False\n    return True\n", "B2: other OSErrors mean no kill")
m("B2c", G, "        os.lstat(p)\n    except FileNotFoundError:", "        if not os.path.exists(p):\n            raise FileNotFoundError\n    except FileNotFoundError:", "B2: os.path.exists (dangling symlink / EACCES fail open)")
m("B2d", G, "            return not _stat.S_ISDIR(os.stat(os.path.dirname(p)).st_mode)\n        except OSError:\n            return True",
  "            return False\n        except OSError:\n            return False", "B2: missing parent directory means no kill")
m("B2e", L, 'if not isinstance(kf, str) or not kf or "\\x00" in kf or not os.path.isabs(kf):', "if False:", "B2: live kill_file may be empty/relative/~")
m("B2f", L, "                if not stat.S_ISDIR(os.stat(os.path.dirname(kf)).st_mode):\n                    raise OSError", "                pass", "B2: live kill_file parent not stat'ed at construction")
m("B2g", L, 'return self.kill_file if self.mode == "live" else os.path.expanduser(self.kill_file)', "return self.kill_file", "B2: ~ never expanded outside live")
m("B2h", L, 'if not isinstance(sf, str) or not sf or "\\x00" in sf or not os.path.isabs(sf):', "if False:", "M5: live state_file may be implicit/relative")
# ---------------------------------------------------------------- review: M1..M5
m("R1a", L, 'if type(amount) is not int or amount != plan["amountIn"]:', "if False:", "M1: order amount unchecked vs plan.amountIn")
m("R1b", L, 'if asset is None or asset != plan["tokenQuote"].lower():', "if False:", "M1: order asset unchecked vs plan.tokenQuote")
m("R1c", L, "return WETH_ADDR.lower() if int(low, 16) == 0 else low", "return low", "M1: 0x0 not treated as WETH")
m("R1d", L, "        if order is not None:\n            self._check_order_binding(order, signed.plan)", "        if False:\n            self._check_order_binding(order, signed.plan)", "M1: order binding not called")
m("R2a", L, 'if flight is None or flight.get("tx_hash") != signed.tx_hash:', "if False:", "M2: _send_raw sends an uncharged / different tx")
m("R2b", L, "        if _keccak_hex(signed.raw) != signed.tx_hash:", "        if False:", "M2: _send_raw ignores keccak(raw) != tx_hash")
m("R2c", L, '        self._check_kill("at broadcast")', "        pass", "M2: _send_raw does not re-check the kill file")
m("R2d", L, "        if not isinstance(signed, SignedExecArb):", "        if False:", "M2: _send_raw accepts non-SignedExecArb")
m("R2e", L, "        if options is not None:\n            self._validate_options(options)\n            method", "        if options is not None:\n            method", "M2: _send_raw does not re-validate options")
m("R3a", L, "timeout=self.timeout, allow_redirects=False)", "timeout=self.timeout)", "M3: HttpTransport follows redirects")
m("R3b", L, "        s.trust_env = False  # never pick up", "        s.trust_env = True  # never pick up", "M3: HttpTransport trust_env True")
m("R3c", L, "        s.trust_env = False  # never pick up HTTP(S)_PROXY / NETRC / CA-bundle env overrides", "        s.trust_env = False\n        s.verify = False", "M3: HttpTransport disables TLS verification")
m("R3d", L, "            outcome.http_status == 200\n            and outcome.transport_error is None\n            and outcome.rpc_error is None", "            True\n            and outcome.transport_error is None\n            and outcome.rpc_error is None", "M3: send ok without HTTP 200")
m("R3e", L, "        if res.http_status != 200:", "        if False:", "minor 13: Reader ignores HTTP status")
m("R3f", L, 'if res.body.get("id") != payload["id"] or res.body.get("jsonrpc") != "2.0":', "if False:", "minor 13: Reader ignores JSON-RPC id/version")
m("R3g", L, 'if transport_error is None and res.body is not None and body.get("id") != payload["id"]:', "if False:", "send: JSON-RPC id mismatch ignored")
m("R5a", L, 'if st.get("binding") != self._binding():', "if False:", "M5: state binding not verified on load")
m("R5b", L, '            "binding": self._binding(),', '            "binding": {},', "M5: state binding not written")
mm("R5c", L, [("order_id in self.seen_order_ids or", "False or", 2)], "M5: reused order_id accepted")
mm("R5d", L, [("calldata_hash in self.seen_calldata_hashes", "False", 2)], "M5: reused calldata accepted")
# ---------------------------------------------------------------- integration items (R20-LIVE-RUN, folded in)
m("I1", L, '        "eth_getCode",  # R20-LIVE-RUN: startup self-check (runtime code hash of the deployed executor)\n', "", "integ 5: eth_getCode not on the read allow-list")
m("I2a", L, "                data=(data if isinstance(data, str) and len(data) <= 4096 else None),", "                data=None,", "integ 6: RpcError.data dropped")
m("I2b", L, "isinstance(data, str) and len(data) <= 4096", "isinstance(data, str)", "integ 6: RpcError.data unbounded")
m("I2c", L, "isinstance(data, str) and len(data) <= 4096", "True", "integ 6: RpcError.data any type")
m("I3", L, '                parsed["raw"] = rc  # R20-LIVE-RUN: the full receipt (logs) so the ledger can price ArbExecuted\n', "", "integ 4: poll_receipt drops the raw receipt")
m("I4a", L, 'kw = {"eoa_balance_wei": eoa_balance_wei} if _accepts_kw(self.governor.evaluate, "eoa_balance_wei") else {}', "kw = {}", "integ 3: EOA balance not forwarded to Governor.evaluate")
m("I4b", L, 'kw = {"eoa_balance_wei": eoa_balance_wei} if _accepts_kw(self.governor.evaluate, "eoa_balance_wei") else {}', 'kw = {"eoa_balance_wei": eoa_balance_wei}', "integ 3: balance kw passed to a Governor that does not know it")
m("I5a", L, 'g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"), **self._reserve_kw(g, prev))\n', "g.reserve(order_id, worst)\n", "integ 2: charge overwrites the runner's reservation (target block + worst_loss_usd lost)")
m("I5b", L, 'g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"), **self._reserve_kw(g, prev))', 'g.reserve(order_id, worst, prev.get("target_block"), **self._reserve_kw(g, prev))', "integ 2: a larger pre-reservation is lowered")
m("I5c", L, 'return {"worst_loss_usd": prev.get("worst_loss_usd")} if _accepts_kw(g.reserve, "worst_loss_usd") else {}', "return {}", "integ 2: worst_loss_usd dropped")
m("I5d", L, 'g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"), **self._reserve_kw(g, prev))', 'g.reserve(order_id, max(worst, prev_gas), None, **self._reserve_kw(g, prev))', "integ 2: target block dropped")
m("I5e", L, " + g.state.daily_gas_wei_reserved - prev_gas  # own pre-reservation is not double counted", " + g.state.daily_gas_wei_reserved", "integ 2: own pre-reservation double counted in the daily cap")
m("I5f", L, "                    if prev:  # put the runner's own reservation back exactly as it was", "                    if False:", "integ 2: failed persist deletes the runner's reservation")
m("I5g", L, 'if _accepts_kw(g.reserve, "worst_loss_usd")', 'if True', "integ 2: worst_loss_usd passed to a Governor that does not know it")
m("G1", G, "        self.state.daily_gas_wei_reserved = max(0, self.state.daily_gas_wei_reserved - reserved[\"gas_wei_estimate\"])\n        self.state.orders_total = max(0, self.state.orders_total - 1)\n        self._persist_state()\n        return True\n", "        self.state.orders_total = max(0, self.state.orders_total - 1)\n        self._persist_state()\n        return True\n", "Governor.release_reservation: reserved gas not released")
m("R5g", L, "            self.seen_order_ids.append(order_id)\n", "", "M5: order_id never recorded")
m("R5h", L, "            self.seen_calldata_hashes.append(calldata_hash)\n", "", "M5: calldata hash never recorded")
# ---------------------------------------------------------------- review: MINOR
m("R6a", L, "        if self._is_conditional_rejection(outcome):", "        if False:", "minor 1: conditional rejection halts")
m("R6b", L, "        if _COND_EXCLUDE.search(msg) or _NONCE_ERR.search(msg) or _COMPLIANCE_ERR.search(msg):", "        if False:", "minor 1: exclusion words ignored")
m("R6c", L, "        if not outcome.method.endswith(CONDITIONAL_METHOD_SUFFIX) or outcome.http_status != 200:", "        if False:", "minor 1: plain sends / non-200 treated as conditional rejection")
m("R6d", L, '        self.spent_upper -= int(flight.get("worst_wei", 0))\n', "", "minor 1: spend not released")
m("R6e", L, "            self.governor.release_reservation(order_id)", "            pass", "minor 1: Governor reservation not released")
m("R6f", L, "        if order_id in self.seen_order_ids:\n            self.seen_order_ids.remove(order_id)", "        if False:\n            pass", "minor 1: replay mark not released")
m("R6g", L, "        self.in_flight = None\n        if self.governor is not None:\n            self.governor.release_reservation", "        if self.governor is not None:\n            self.governor.release_reservation", "minor 1: in-flight slot not released")
m("R6h", L, "return outcome.rpc_error.get(\"code\") in COND_REJECT_CODES and _COND_PHRASE.search(msg) is not None", "return True", "minor 1: any message/code counts")
m("R7a", L, '        "expires_at": expires,\n', '        "expires_at": 0,\n', "minor 3: dry_sign expires_at wrong")
m("R7b", L, 'name = f"signed_{signed.nonce}_{signed.tx_hash[2:12]}_exp{expires}.json"', 'name = f"signed_{signed.nonce}_{signed.tx_hash[2:12]}.json"', "minor 3: expiry not in file name")
m("R8a", L, 'or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\\\#?%@" for c in url):', "or False:", "minor 8: control characters allowed in endpoints")
m("R8b", L, '    return f"https://{host}"', "    return url", "minor 8: endpoint not normalised")
m("R9a", L, "        if live and env is not None:", "        if False:", "minor 9: live accepts an injected env")
m("R9b", L, "        if live and clock is not None and type(clock) is not RealClock:", "        if False:", "minor 9: live accepts a simulated clock")
m("R10", L, "            and read_live_trading_env_flag() is True  # re-read from the environment on EVERY call\n", "\n", "minor 10: LIVE_TRADING env var not re-read")
m("R12a", L, "        options = copy.deepcopy(options)  # snapshot", "        options = options  # snapshot", "minor 12: options not snapshotted")
m("R12b", L, "        if options is None:\n            return\n        if not isinstance(options, dict)", "        if not options:\n            return\n        if not isinstance(options, dict)", "minor 12: empty options accepted")
m("R15", L, "            min_profit_floor=min_profit_floor,\n        )", "        )", "minor 15: floor not passed to the signer")
m("R16", L, "if type(m) is not int or not (0 < m <= ABSOLUTE_MAX_SPEND_WEI):", "if type(m) is not int or not (0 < m):", "minor 16: no absolute spend ceiling")
m("R17a", L, "        for attempt in range(READ_RETRIES + 1):", "        for attempt in range(1):", "minor 17: reads not retried")
m("R17b", L, "        for attempt in range(READ_RETRIES + 1):", "        for attempt in range(READ_RETRIES + 6):", "minor 17: reads retried too often")
m("R18a", L, "        if not self._busy:\n            raise SystemExit(130)", "        if True:\n            raise SystemExit(130)", "minor 18: signal exits in the middle of a send")
m("R18b", L, "        try:\n            self._write_stop_json(self._stop_requested)\n        except OSError:\n            pass\n        if not self._busy:", "        if not self._busy:", "minor 18: no stop.json written by the handler")
m("R18c", L, "            raise SystemExit(130)\n\n    # ---- keys ----", "            pass\n\n    # ---- keys ----", "minor 18: deferred exit never happens")
# ---------------------------------------------------------------- signer: ArbExecutorV2 rails (V01-V06)
m("V01", S, 'if not (1 <= len(guards) <= 4):\n                    raise SignRefused("guards count must be between 1 and 4")', 'if False:\n                    raise SignRefused("guards count must be between 1 and 4")', "signer v2: drop guards <= 4 check")
m("V02", S, 'if tgt not in v3_pools:\n                            raise SignRefused("guard kind 2 target must be a V3 pool in the plan")', 'if False:\n                            raise SignRefused("guard kind 2 target must be a V3 pool in the plan")', "signer v2: drop guard target in plan check")
mm("V03", S, [('if g["lo"] > g["hi"]:\n                        raise SignRefused("guard lo > hi")', 'if False:\n                        raise SignRefused("guard lo > hi")', 1)], "signer v2: drop guard lo <= hi check")
m("V04", S, 'if canon_guarded.lower() != data.lower():\n                    raise SignRefused("guarded calldata is not in canonical ABI form")', 'if False:\n                    raise SignRefused("guarded calldata is not in canonical ABI form")', "signer v2: drop guarded canonical calldata check")
m("V05", S, 'if len(data) < 10 or data[:10].lower() != EXECUTE_ARB_SELECTOR_LITERAL:', 'if len(data) < 10 or data[:10].lower() not in (EXECUTE_ARB_SELECTOR_LITERAL, EXECUTE_ARB_GUARDED_SELECTOR_LITERAL):', "signer v2: v1 erroneously accepts guarded selector")
m("V06", S, 'if pid not in v4_pool_ids:\n                            raise SignRefused("guard kind 3 poolId not in plan")', 'if False:\n                            raise SignRefused("guard kind 3 poolId not in plan")', "signer v2: drop kind 3 poolId in plan check")
# ---------------------------------------------------------------- v2 fix1 additions (V07-V10)
m("V07", R, 'gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)',
  'gate = self._simulate(pr.calldata, hex(self._max_head), estimate=False)',
  "runner v2: gate simulates using guarded calldata instead of un-guarded calldata",
  count=2)
m("V08", S, '                fields = ("legA", "legB", "tokenQuote", "tokenBase", "direction", "amountIn", "minProfit", "deadline", "maxBlockNumber")\n                for f in fields:',
  '                fields = ()\n                for f in fields:',
  "signer v2: drop sim_calldata vs guarded_calldata plan mismatch check")
m("V09", REC, 'read_failed = (observed == UINT256_MAX)',
  'read_failed = False',
  "receipt_ledger v2: drop sentinel UINT256_MAX observed_read_failed detection")
m("V10", P, 'if cfg.executor_version == "v2":',
  'if cfg.executor_version in ("v1", "v2"):',
  "live_plan: v1 path altered to run v2 guarded plan logic")



def run_tests(workdir: Path) -> Tuple[int, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
            cwd=workdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    return p.returncode, p.stdout


def judge(rc: int, out: str) -> Tuple[str, str]:
    if rc == 1 and "failed" in out.lower():
        names = re.findall(r"^FAILED (\S+)", out, re.M)
        return "KILLED", ", ".join(n.split("::")[-1] for n in names[:2]) or "?"
    return ("SURVIVED" if rc == 0 else f"INVALID(rc={rc})"), ""


def one(args: Tuple[Path, Tuple[str, str, List[Pair], str]]) -> Tuple[str, str, str, str]:
    work, (mid, rel, pairs, desc) = args
    original = (ROOT / rel).read_text()
    text = original
    for old, new, count in pairs:
        if text.count(old) != count:
            return mid, "INVALID(pattern)", f"{text.count(old)} occurrence(s), expected {count}", desc
        text = text.replace(old, new)
    target = work / rel
    target.write_text(text)
    try:
        rc, out = run_tests(work)
    finally:
        target.write_text(original)
    status, tests = judge(rc, out)
    return mid, status, tests, desc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    todo = [mu for mu in MUTANTS if not only or mu[0] in only]
    ids = [mu[0] for mu in MUTANTS]
    assert len(ids) == len(set(ids)), "duplicate mutant ids"
    base = Path(tempfile.mkdtemp(prefix="mutlive_"))
    try:
        dirs = []
        for j in range(max(1, args.jobs)):
            d = base / f"w{j}"
            shutil.copytree(ROOT / "tools", d / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            for sub in ("contracts", "config", "fixtures"):
                src = ROOT / sub
                if src.exists():
                    (d / sub).symlink_to(src)
            dirs.append(d)
        rc, out = run_tests(dirs[0])
        print(f"control (unmutated): {'PASS' if rc == 0 else 'FAIL'}")
        if rc != 0:
            print(out[-2000:])
            return 2
        results = []
        # one worker per directory: mutants are assigned round-robin so a directory is never used concurrently
        buckets = [[(dirs[j], mu) for mu in todo[j::len(dirs)]] for j in range(len(dirs))]

        def run_bucket(b):
            return [one(item) for item in b]

        with ThreadPoolExecutor(max_workers=len(dirs)) as ex:
            for res in ex.map(run_bucket, buckets):
                results.extend(res)
        order = {mid: i for i, mid in enumerate(ids)}
        results.sort(key=lambda r: order[r[0]])
        bad = []
        for mid, status, tests, desc in results:
            print(f"{mid} {status}: {desc}" + (f"  [{tests}]" if tests else ""))
            if status != "KILLED":
                bad.append(mid)
        print(f"{len(results)} mutants, {len(results) - len(bad)} killed; survivors/invalid: {bad or 'none'}")
        return 0 if not bad else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
