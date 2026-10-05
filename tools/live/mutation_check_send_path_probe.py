#!/usr/bin/env python3
"""
tools/live/mutation_check_send_path_probe.py -- Mutation testing for send_path_probe.py.

Verifies that every safety rule in tools/live/send_path_probe.py is enforced: if a check is weakened or deleted,
the offline test suite (tools/live/test_send_path_probe.py) MUST fail. Mutant groups:
  M*  foundational ceilings / receipts / Eira / secret files
  A*  the 22 adversarial review mutants (A01-A22) of the safety review
  F*  fix1 mutants (F1 simulate from + dual condition, F2 BlockRazor, F3 required args, F4 feed trigger,
      F5 rate limit before trigger, F6 fail-closed engine detection, F7 secret scrubbing, F8 secret files,
      F9 start state + limits, F10 pre-send checks (+ W* engine watcher, P* V3 pool selection), F11/F12 loop + report, F14 read RPC budget)

Mechanism: each mutant is applied IN MEMORY through an import hook (sitecustomize + custom loader) in a fresh pytest
subprocess; nothing in the repository is copied, written or removed (the only temp artefact is one small directory
holding the hook and the current mutated sources, one sub-directory per mutant id).

Usage:
    python3 -m tools.live.mutation_check_send_path_probe [--jobs 3] [--only A01,A05]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
PROBE_FILE = "tools/live/send_path_probe.py"
TEST_FILES = ["tools/live/test_send_path_probe.py"]
MUTANT_TIMEOUT_S = 120

SITECUSTOMIZE = '''
import importlib.abc, importlib.machinery, importlib.util, os, sys

sys.dont_write_bytecode = True
_TARGET = "tools.live.send_path_probe"
_SRC = os.environ.get("PROBE_MUTANT_SRC")
_ORIG = os.environ.get("PROBE_MUTANT_ORIG")


class _MutLoader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        with open(_SRC, "rb") as f:
            data = f.read()
        return self.source_to_code(data, self.path)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != _TARGET or not _SRC:
            return None
        loader = _MutLoader(fullname, _ORIG)
        return importlib.util.spec_from_file_location(fullname, _ORIG, loader=loader)


if _SRC:
    sys.meta_path.insert(0, _Finder())
'''

# (id, file, old, new, description) -- `old` must occur exactly once
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ------------------------------------------------------------------ foundational
    ("M01", PROBE_FILE, "        if per_path > ABSOLUTE_MAX_PER_PATH:", "        if False:", "drop per_path absolute ceiling check (40)"),
    ("M02", PROBE_FILE, "        if max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:", "        if False:", "drop max_total_spend_wei absolute ceiling check (1e15 wei)"),
    ("M05", PROBE_FILE, 'raise ReceiptTimeout(f"Receipt for {tx_hash} timed out after {self.receipt_timeout_s}s")', "return {}", "drop receipt timeout halt"),
    ("M06", PROBE_FILE, "    if len(executed) > 0:", "    if False:", "drop ArbExecuted fund swap check in receipt"),
    ("M07", PROBE_FILE, "    if status != 1:\n        raise NonSkipReceipt", "    if False:\n        raise NonSkipReceipt", "drop receipt status != 1 check"),
    ("M09", PROBE_FILE, "    if host not in allowed_hosts:", "    if False:", "drop endpoint host allow-list check"),
    ("M10", PROBE_FILE, '    if res_guarded.result != "0x":', "    if False:", "drop eth_call guarded simulation result check"),
    ("M11", PROBE_FILE, "        if is_429:", "        if False:", "drop Eira 429 rate limit backoff retry"),
    ("M12", PROBE_FILE, 'if isinstance(err, dict) and err.get("code") == -32006:', "if False:", "drop Eira -32006 already submitted handling"),
    ("M13", PROBE_FILE, "    if mode != 0o600:", "    if False:", "drop secret file mode 0600 permissions check"),
    ("M14", PROBE_FILE, "    if p.is_symlink():", "    if False:", "drop secret file symlink check"),
    ("M15", PROBE_FILE, '    if not content:\n        raise ProbeRefused(f"{what} file is empty")', '    if False:\n        raise ProbeRefused(f"{what} file is empty")', "drop empty secret file check"),
    ("M16", PROBE_FILE, '    if not p.exists():\n        raise ProbeRefused(f"{what} file does not exist', '    if False:\n        raise ProbeRefused(f"{what} file does not exist', "drop missing secret file check"),
    # ------------------------------------------------------------------ review mutants A01-A22
    ("A01", PROBE_FILE, "        for feed_block, feed_mono_ns, feed_utc in feed_source:\n            check_probe_kill_file(self.kill_file)\n", "        for feed_block, feed_mono_ns, feed_utc in feed_source:\n            pass\n", "A01 drop loop-top kill check"),
    ("A02", PROBE_FILE, "            watcher.assert_clear()  # cached (<= max_age_s), fail-closed; no ps on the trigger path\n", "", "A02 drop pre-send engine check inside the loop"),
    ("A03", PROBE_FILE, "        simulate_probe_tx(\n            self.reader,\n            self.signer.executor_address,\n            probe_plan.calldata_hex,", "        (lambda *a, **k: None)(\n            self.reader,\n            self.signer.executor_address,\n            probe_plan.calldata_hex,", "A03 drop pre-arm dual-condition simulation"),
    ("A04", PROBE_FILE, "if last_sent_block > 0 and (feed_block - last_sent_block) < self.block_step_interval:", "if False:", "A04 drop block step interval gap check"),
    ("A05", PROBE_FILE, "            last_sent_block = feed_block\n            nonce += 1", "            last_sent_block = feed_block\n            pass", "A05 drop nonce increment"),
    ("A06", PROBE_FILE, "            if res.http_status != 200 or res.error is not None:\n                entry.error", "            if False:\n                entry.error", "A06 drop broadcast failure halt"),
    ("A07", PROBE_FILE, "                self._write_ledger_entry(entry)\n                raise\n", "                self._write_ledger_entry(entry)\n                pass\n", "A07 swallow receipt-loop exception (NonSkipReceipt / timeout)"),
    ("A08", PROBE_FILE, "            if self.path_counts[self.paths[j]] < self.per_path:", "            if self.path_counts[self.paths[j]] <= self.per_path:", "A08 per_path boundary < mutated to <="),
    ("A09", PROBE_FILE, '    if lo <= observed_price <= hi:\n        raise ProbeRefused("Safety violation', '    if False and (lo <= observed_price <= hi):\n        raise ProbeRefused("Safety violation', "A09 drop guard-range-excludes-observed-price assertion"),
    ("A10", PROBE_FILE, "    if pids:\n        raise EngineRunningError", "    if False and pids:\n        raise EngineRunningError", "A10 drop engine-running raise (fail open)"),
    ("A11", PROBE_FILE, '    if u.username is not None or u.password is not None or port not in (None, 443):\n        raise ProbeRefused("URL contains', '    if u.username is not None or u.password is not None:\n        raise ProbeRefused("URL contains', "A11 drop non-standard port rejection"),
    ("A12", PROBE_FILE, "allow_redirects=False,", "allow_redirects=True,", "A12 allow HTTP redirects"),
    ("A13", PROBE_FILE, "        while time.monotonic() - start < self.receipt_timeout_s:\n            check_probe_kill_file(self.kill_file)", "        while time.monotonic() - start < self.receipt_timeout_s:\n            pass", "A13 drop poll_receipt kill check"),
    ("A14", PROBE_FILE, "        if elapsed >= self.min_interval_s:\n            return 0.0", "        if True:\n            return 0.0", "A14 drop rate-limit wait"),
    ("A15", PROBE_FILE, "                self.cumulative_spent_wei += cost_wei", "                pass", "A15 drop cumulative spend accumulation"),
    ("A16", PROBE_FILE, "        if self.cumulative_spent_wei >= self.max_total_spend_wei:", "        if False:", "A16 drop spend cap check"),
    ("A17", PROBE_FILE, "self._session.trust_env = False  # Ignore system proxies", "self._session.trust_env = True", "A17 enable trust_env (proxy hijack)"),
    ("A18", PROBE_FILE, "max_fee = max(gas_price * 2, 10**8)", "max_fee = max(gas_price * 200, 10**8)", "A18 maxFee multiplier 2x -> 200x"),
    ("A19", PROBE_FILE, "PROBE_GAS_LIMIT = 150_000", "PROBE_GAS_LIMIT = 1_500_000", "A19 gas limit 150k -> 1.5M"),
    ("A20", PROBE_FILE, "PROBE_AMOUNT_IN = 1000", "PROBE_AMOUNT_IN = 10**15", "A20 amountIn 1000 -> 1e15"),
    ("A21", PROBE_FILE, "    elif observed_price > 10_000:\n        lo = 1\n        hi = 10", "    elif observed_price > 10_000:\n        lo = observed_price\n        hi = observed_price + 10", "A21 guard range includes observed price"),
    ("A22", PROBE_FILE, "    if len(skipped) == 0:\n        raise NonSkipReceipt", "    if False and len(skipped) == 0:\n        raise NonSkipReceipt", "A22 drop ArbSkipped-missing check"),
    # ------------------------------------------------------------------ F1 simulation
    ("F1a", PROBE_FILE, 'payload_guarded = [{"from": sender_address, "to": executor_address, "data": calldata_hex}, "latest"]', 'payload_guarded = [{"to": executor_address, "data": calldata_hex}, "latest"]', "F1 guarded eth_call without from"),
    ("F1b", PROBE_FILE, 'payload_unguarded = [{"from": sender_address, "to": executor_address, "data": sim_calldata}, "latest"]', 'payload_unguarded = [{"to": executor_address, "data": sim_calldata}, "latest"]', "F1 unguarded eth_call without from"),
    ("F1c", PROBE_FILE, "    if not rpc_error_present(res_unguarded):", "    if False:", "F1 drop 'unguarded must revert' condition"),
    ("F1d", PROBE_FILE, "    if res_unguarded.http_status != 200:", "    if False:", "F1 treat transport failure of the unguarded call as a revert"),
    ("F1e", PROBE_FILE, "    if not isinstance(sender_address, str) or not re.fullmatch(", "    if False and not re.fullmatch(", "F1 allow simulation without a wallet address"),
    ("F1f", PROBE_FILE, "    if res_guarded.http_status != 200 or res_guarded.error is not None or rpc_error_present(res_guarded):", "    if False:", "F1 drop guarded-call success requirement"),
    ("F1g", PROBE_FILE, "        probe_tx = construct_probe_plan(\n            self.pool_address,\n            observed,\n            current_block=latest_b,\n            current_time=time.time(),\n        )", "        probe_tx = construct_probe_plan(\n            self.pool_address,\n            observed,\n            current_time=time.time(),\n        )", "F1 preflight construct_probe_plan drops current_block"),
    # ------------------------------------------------------------------ F2 BlockRazor / preflight
    ("F2a", PROBE_FILE, 'headers={"Authorization": f"Bearer {blockrazor_header}"}', 'headers={"X-Blockrazor-Token": blockrazor_header}', "F2 BlockRazor uses a custom header instead of Authorization: Bearer"),
    ("F2b", PROBE_FILE, 'resp = sender.transport.post_json_rpc("eth_sendRawTransaction", ["0xdeadbeef"])', 'resp = sender.transport.post_json_rpc("eth_chainId", [])', "F2 preflight C uses eth_chainId (400 on BlockRazor)"),
    ("F2c", PROBE_FILE, '                if resp.http_status == 401:\n                    raise ProbeRefused("BlockRazor authentication failed', '                if False:\n                    raise ProbeRefused("BlockRazor authentication failed', "F2 drop BlockRazor 401 auth failure refusal"),
    ("F2d", PROBE_FILE, 'headers={"X-Api-Key": eira_header}', 'headers={"Authorization": eira_header}', "F2 Eira header changed"),
    ("F2e", PROBE_FILE, '    if "C" in req_paths:\n        t_c = ProbeTransport(', '    if True:\n        t_c = ProbeTransport(', "F2 instantiate BlockRazor channel even when not selected"),
    ("F2f", PROBE_FILE, "        for p in self.paths:\n            sender = self.senders[p]\n            rtts", "        for p in self.senders:\n            sender = self.senders[p]\n            rtts", "F2 preflight checks all senders instead of the selected paths"),
    # ------------------------------------------------------------------ F3 required key / executor
    ("F3a", PROBE_FILE, 'sp.add_argument("--key-file", type=Path, required=True,', 'sp.add_argument("--key-file", type=Path, required=False,', "F3 --key-file optional"),
    ("F3b", PROBE_FILE, 'sp.add_argument("--executor-address", required=True,', 'sp.add_argument("--executor-address", required=False,', "F3 --executor-address optional"),
    # ------------------------------------------------------------------ F4 feed trigger
    ("F4a", PROBE_FILE, "        self._drain_feed(feed_source)\n\n        for feed_block", "        pass\n\n        for feed_block", "F4 no drain of stale feed events after the first arm"),
    ("F4b", PROBE_FILE, "            armed = self._arm_next_tx(self.paths[path_idx], nonce, gas_price)\n            self._drain_feed(feed_source)", "            armed = self._arm_next_tx(self.paths[path_idx], nonce, gas_price)", "F4 no drain of stale feed events after later arms"),
    ("F4c", PROBE_FILE, "            if feed_block - armed.sim_block > self.max_stale_blocks:", "            if False:", "F4 never rebuild a stale pre-signed tx"),
    ("F4d", PROBE_FILE, "            if feed_block - armed.sim_block > self.max_stale_blocks:", "            if feed_block - armed.sim_block >= self.max_stale_blocks:", "F4 stale boundary > mutated to >="),
    ("F4e", PROBE_FILE, "                armed = self._arm_next_tx(armed.path, nonce, gas_price, ref_block=feed_block)\n                self._drain_feed(feed_source)\n                continue", "                armed = self._arm_next_tx(armed.path, nonce, gas_price, ref_block=feed_block)\n                self._drain_feed(feed_source)", "F4 send in the same stale trigger iteration instead of skipping that block"),
    ("F4f", PROBE_FILE, "            trigger_to_send_ms = (t_send_start - feed_mono_ns) / 1_000_000.0", "            trigger_to_send_ms = 0.0", "F4 trigger->send latency not recorded"),
    ("F4p", PROBE_FILE, "            pre_send_check_ms = (t_send_start - t_check_start) / 1_000_000.0", "            pre_send_check_ms = 0.0", "F4 engine+kill check time on the trigger path not recorded"),
    ("F4g", PROBE_FILE, "                except queue.Empty:\n                    pass\n\n    def start", "                except queue.Empty:\n                    pass\n                return\n\n    def start", "F4 feed queue drops the newest instead of the oldest when full"),
    ("F4h", PROBE_FILE, "                if not self._thread.is_alive():", "                if False:", "F4 dead feed thread not detected"),
    ("F4i", PROBE_FILE, "                if time.monotonic() - self._last_item_mono > self._stall_timeout_s:", "                if False:", "F4 stalled feed not detected"),
    ("F4j", PROBE_FILE, "    if host not in ALLOWED_FEED_HOSTS:", "    if False:", "F4 feed host not whitelisted"),
    ("F4k", PROBE_FILE, '    if args.feed_mode == "feed":\n        feed_source: Any = SeqFeedSource(args.feed_url)', '    if True:\n        feed_source: Any = SeqFeedSource(args.feed_url)', "F4 --feed-mode ignored (always feed)"),
    ("F4l", PROBE_FILE, '    if args.feed_mode == "feed":\n        feed_source: Any = SeqFeedSource(args.feed_url)', '    if False:\n        feed_source: Any = SeqFeedSource(args.feed_url)', "F4 --feed-mode ignored (always poll)"),
    ("F4m", PROBE_FILE, "        self._write_run_meta(feed_mode, start_nonce)", "        self._write_run_meta('feed', start_nonce)", "F4 run meta always claims feed time base"),
    ("F4n", PROBE_FILE, 'effective_mode = feed_mode or meta.get("feed_mode") or "unknown"', 'effective_mode = "feed"', "F4 report always claims feed time base"),
    ("F4o", PROBE_FILE, "                if b > self._last_block:", "                if b >= 0:", "F4 poll feed re-yields the same block"),
    # ------------------------------------------------------------------ F5 rate limit before trigger
    ("F5a", PROBE_FILE, "        sender.wait_rate_limit(on_tick=lambda: check_probe_kill_file(self.kill_file))", "        pass", "F5 no rate-limit wait while arming"),
    ("F5b", PROBE_FILE, '        """Send tx immediately on trigger. NO sleeping / waiting here (F5)."""\n', '        """Send tx immediately on trigger. NO sleeping / waiting here (F5)."""\n        self.wait_rate_limit()\n', "F5 rate-limit sleep after the trigger (in send_tx)"),
    ("F5c", PROBE_FILE, "            if on_tick is not None:\n                on_tick()", "            pass", "F5 rate-limit wait not kill-aware"),
    ("F5d", PROBE_FILE, "        self.last_send_mono = time.monotonic()\n        resp = self.transport.post_json_rpc(\"eth_sendRawTransaction\", [raw_tx_hex])\n        return resp, False", "        resp = self.transport.post_json_rpc(\"eth_sendRawTransaction\", [raw_tx_hex])\n        return resp, False", "F5 send time not recorded for the channel rate limiter"),
    # ------------------------------------------------------------------ F6 engine detection
    ("F6a", PROBE_FILE, '        if res.returncode != 0:\n            raise ProbeRefused(f"Failed to inspect processes via ps', '        if False:\n            raise ProbeRefused(f"Failed to inspect processes via ps', "F6 ps non-zero exit is fail-open"),
    ("F6b", PROBE_FILE, 'raise ProbeRefused(f"Failed to inspect processes for engine check: {type(ex).__name__}") from None', "return", "F6 ps missing / failing is fail-open"),
    ("F6c", PROBE_FILE, '        if not res.stdout.strip():\n            raise ProbeRefused("Failed to inspect processes via ps (empty output)")', '        if False:\n            raise ProbeRefused("x")', "F6 empty ps output is fail-open"),
    ("F6d", PROBE_FILE, '        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE:', '        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE and "agy" not in args_str:', "F6 'agy' substring exemption"),
    ("F6e", PROBE_FILE, '        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE:', '        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE and "test_send_path_probe" not in args_str:', "F6 'test_send_path_probe' substring exemption"),
    ("F6f", PROBE_FILE, '        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE:', "        if ENGINE_MODULE in t:", "F6 substring match instead of argv match (false positives)"),
    ("F6g", PROBE_FILE, '        if t == "-m" + ENGINE_MODULE:\n            return True', "        if False:\n            return True", "F6 '-mtools.live.engine' form not detected"),
    ("F6h", PROBE_FILE, "    return sorted(pid for pid, (_pp, args) in table.items() if pid not in excluded and argv_is_engine(args))", "    return sorted(pid for pid, (_pp, args) in table.items() if argv_is_engine(args))", "F6 own / ancestor pids not excluded"),
    ("F6i", PROBE_FILE, "    return sorted(pid for pid, (_pp, args) in table.items() if pid not in excluded and argv_is_engine(args))", "    return sorted(pid for pid, (_pp, args) in table.items() if pid != self_pid and argv_is_engine(args))", "F6 ancestor chain not excluded"),
    ("F6j", PROBE_FILE, "    check_no_engine_running()\n    try:\n        check_probe_kill_file(args.kill_file)", "    try:\n        check_probe_kill_file(args.kill_file)", "F6 main() skips the start-up engine check"),
    ("F6k", PROBE_FILE, "        self._engine_check()\n        check_probe_kill_file(self.kill_file)\n        if eoa_balance_wei", "        check_probe_kill_file(self.kill_file)\n        if eoa_balance_wei", "F6 loop skips the start-up engine check"),
    ("F6l", PROBE_FILE, "        self._engine_check()\n        check_probe_kill_file(self.kill_file)\n\n        balance_wei, nonce", "        check_probe_kill_file(self.kill_file)\n\n        balance_wei, nonce", "F6 preflight skips the engine check"),
    # ------------------------------------------------------------------ F7 secrets never leak
    ("F7a", PROBE_FILE, '        raise ProbeRefused("Malformed URL: illegal characters")', '        raise ProbeRefused(f"Malformed URL: {url!r}")', "F7 malformed URL error echoes the URL"),
    ("F7b", PROBE_FILE, "        super().__init__(scrub_text(message), *args)", "        super().__init__(message, *args)", "F7 probe exceptions are not scrubbed"),
    ("F7c", PROBE_FILE, "                return RpcResponse(http_status=0, body=None, error=type(ex).__name__, result=None, rtt_ms=rtt_ms)", "                return RpcResponse(http_status=0, body=None, error=str(ex), result=None, rtt_ms=rtt_ms)", "F7 transport keeps the exception text"),
    ("F7d", PROBE_FILE, '                entry.error = scrub_text(f"{type(ex).__name__}: {ex}")', '                entry.error = f"{type(ex).__name__}: {ex}"', "F7 ledger error not scrubbed"),
    ("F7e", PROBE_FILE, "    register_secret(red)\n    return red", "    return red", "F7 loaded secrets are not registered with the scrubber"),
    ("F7f", PROBE_FILE, '        print(f"ERROR: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)', '        print(f"ERROR: {type(ex).__name__}: {ex}", file=sys.stderr)', "F7 main prints unscrubbed unexpected errors"),
    ("F7g", PROBE_FILE, "    if not raw or not all(0x21 <= b <= 0x7E for b in raw):", "    if not raw:", "F7 token header value not validated (header injection / non-ascii echo)"),
    ("F7h", PROBE_FILE, "error=scrub_text(err) if err else None, result=res", "error=str(err) if err else None, result=res", "F7 RPC error text not scrubbed"),
    ("F7i", PROBE_FILE, '        print(f"REFUSED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)', '        print(f"REFUSED: {type(ex).__name__}: {ex}", file=sys.stderr)', "F7 refusal printed unscrubbed"),
    # ------------------------------------------------------------------ F8 secret files at start-up
    ("F8a", PROBE_FILE, 'eira_header = secret_header_value(load_probe_secret_file(str(args.eira_key_file), "Eira API key"), "Eira API key")', 'eira_header = ""', "F8 Eira key file not required"),
    ("F8b", PROBE_FILE, 'blockrazor_header = secret_header_value(\n            load_probe_secret_file(str(args.blockrazor_token_file), "BlockRazor token"), "BlockRazor token"\n        )', 'blockrazor_header = ""', "F8 BlockRazor token file not required"),
    ("F8c", PROBE_FILE, '    load_probe_secret_file(str(args.key_file), "Signer key")', "    pass", "F8 signer key file not checked up-front"),
    # ------------------------------------------------------------------ F9 start state + limits
    ("F9a", PROBE_FILE, "        if balance_wei < floor:", "        if False:", "F9 drop balance floor"),
    ("F9b", PROBE_FILE, "        if pending_nonce != latest_nonce:", "        if False:", "F9 drop pending==latest nonce check"),
    ("F9c", PROBE_FILE, "            floor = max(floor, self.limits.governor.min_eoa_balance_wei)", "            floor = floor", "F9 limits-file EOA floor ignored"),
    ("F9d", PROBE_FILE, '        raise ProbeRefused(f"Failed to read {what}: status={res.http_status}, err={res.error}")', "        return 0", "F9 read failure falls back to 0"),
    ("F9e", PROBE_FILE, "            if worst > self.limits.governor.max_gas_wei_per_trade:", "            if False:", "F9 limits per-trade gas cap ignored"),
    ("F9f", PROBE_FILE, "        if cap is not None and PROBE_AMOUNT_IN > cap:", "        if False:", "F9 limits amountIn cap ignored"),
    ("F9g", PROBE_FILE, "    if max_total_spend_wei > gov.max_gas_wei_per_day:", "    if False:", "F9 limits per-day gas cap ignored"),
    ("F9h", PROBE_FILE, "    if PROBE_GAS_LIMIT * 10**8 > gov.max_gas_wei_per_trade:", "    if False:", "F9 limits worst-case per-trade gas ignored"),
    ("F9i", PROBE_FILE, "            allow_unapproved=False,", "            allow_unapproved=True,", "F9 unapproved limits file accepted"),
    ("F9j", PROBE_FILE, "        max_amount_in_by_token=dict(limits.plan.max_amount_in_by_asset),", "        max_amount_in_by_token={WETH_ADDR: 10**17, ASSET_LABEL_TO_ADDRESS['USDG']: 10**8},", "F9 signer amountIn caps hard-coded instead of from the limits file"),
    ("F9k", PROBE_FILE, "        if eoa_balance_wei < self.min_balance_wei:", "        if False:", "F9 loop start balance floor dropped"),
    ("F9l", PROBE_FILE, "        if self.ledger_path.exists():", "        if False:", "F9 append to an earlier run's ledger allowed"),
    ("F9m", PROBE_FILE, '        gp = _read_hex_int(self.reader.post_json_rpc("eth_gasPrice", []), "gas price")\n        if gp <= 0:\n            raise ProbeRefused("eth_gasPrice returned 0")', "        gp = 10**8", "F9 gas price read failure falls back to a constant"),
    ("F9n", PROBE_FILE, "        if args.pool.lower() not in {x.lower() for x in pool_list}:", "        if False:", "F9 --pool not required to be whitelisted"),
    ("F9o", PROBE_FILE, "    if len(set(req)) != len(req) or any(x not in PATH_CHOICES for x in req):", "    if False:", "F9 --paths not validated"),
    ("F9p", PROBE_FILE, '    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(args.executor_address)):', "    if False:", "F9 executor address not validated"),
    # ------------------------------------------------------------------ F10 pre-send kill check
    ("F10a", PROBE_FILE, "            check_probe_kill_file(self.kill_file)  # synchronous stat\n", "", "F10 drop final (synchronous) kill check right before send"),
    ("F10b", PROBE_FILE, "    except ProbeHalted as ex:  # nothing has been sent yet: this is a refusal to start\n        raise ProbeRefused(str(ex)) from None", "    except ProbeHalted as ex:\n        pass", "F10 start-up kill file ignored in main()"),
    # ------------------------------------------------------------------ F10 engine watcher (cached check off the trigger path)
    ("W1", PROBE_FILE, "        self._engine_check()  # full synchronous check at arming time (off the trigger path)\n", "", "W1 no full synchronous engine check when arming"),
    ("W2", PROBE_FILE, "        if last_ok is None or (self._clock() - last_ok) > self.max_age_s:", "        if last_ok is None:", "W2 stale engine cache accepted"),
    ("W3", PROBE_FILE, "        if self._thread is None or not self._thread.is_alive():", "        if False:", "W3 dead watcher thread accepted"),
    ("W4", PROBE_FILE, "        if failure is not None:\n            raise EngineGuardStale(f\"Engine check unavailable", "        if False:\n            raise EngineGuardStale(f\"Engine check unavailable", "W4 failed (ps) engine check treated as clear"),
    ("W5", PROBE_FILE, "        if latched is not None:\n            raise EngineRunningError(latched)", "        if False:\n            raise EngineRunningError(latched)", "W5 engine sighting not latched"),
    ("W6", PROBE_FILE, '                self._failure = ("unavailable", f"{type(ex).__name__}: {scrub_text(ex)}")', "                self._last_ok = self._clock()", "W6 ps failure in the watcher counts as a clean check (fail-open)"),
    ("W7", PROBE_FILE, "            watcher.assert_clear()  # cached (<= max_age_s), fail-closed; no ps on the trigger path\n", "            self._engine_check()\n", "W7 synchronous ps check back on the trigger path"),
    ("W8", PROBE_FILE, "        while not self._stop.wait(self.poll_s):\n            self.refresh()", "        while not self._stop.wait(self.poll_s):\n            pass", "W8 background thread never re-checks"),
    ("W9", PROBE_FILE, "    def start(self) -> None:\n        self.refresh()\n", "    def start(self) -> None:\n", "W9 watcher starts without an initial check"),
    ("P1", PROBE_FILE, "        try:\n            fetch_slot0_sqrt_price(reader, cand)\n        except ProbeRefused:\n            continue\n        return cand", "        return cand", "P1 probe pool = first whitelist entry instead of first V3 pool"),
    ("P2", PROBE_FILE, '    raise ProbeRefused("No V3 pool (slot0() readable) found in the pool whitelist: refusing to start")', "    return pool_list[0]", "P2 no V3 pool in whitelist does not refuse"),
    ("P3", PROBE_FILE, '        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", cand):\n            continue', "        pass", "P3 V4 pool ids probed as pool candidates"),
    # ------------------------------------------------------------------ F11 / F12 loop + report
    ("F11a", PROBE_FILE, "            entry.k = block_num - feed_block", "            entry.k = block_num - feed_block + 1", "F11 k computed off by one"),
    ("F11b", PROBE_FILE, "                cost_wei = gas_used * egp", "                cost_wei = 0", "F12 cost of a (non-skip) receipt not booked"),
    ("F11c", PROBE_FILE, "            last_sent_block = feed_block\n", "            pass\n", "F11 last_sent_block never recorded (step interval never applies)"),
    ("F11d", PROBE_FILE, "                and returned.lower() != armed.signed.tx_hash.lower()", "                and False", "F11 channel/local hash mismatch not recorded"),
    ("F11e", PROBE_FILE, '                entry.error = scrub_text(f"BroadcastFailed: status={res.http_status}, err={res.error}")', "                entry.error = None", "F12 broadcast failure not recorded in the ledger"),
    ("F11f", PROBE_FILE, "            self.path_counts[armed.path] += 1", "            pass", "F11 path count never incremented"),
    ("F12a", PROBE_FILE, "valid_receipts = [e for e in p_entries if e.k is not None and e.is_skipped and not e.retried_429]", "valid_receipts = [e for e in p_entries if e.k is not None and e.is_skipped]", "F12 429-retried txs counted in k statistics"),
    ("F12b", PROBE_FILE, '                    err_cls = e.error.split(":", 1)[0]\n                    failure_counts[err_cls] = failure_counts.get(err_cls, 0) + 1', "                    pass", "F12 failure reasons not counted"),
    ("F12c", PROBE_FILE, '            "trigger_to_send_p50_ms": round(_pct(trig, 0.5), 2),', '            "trigger_to_send_p50_ms": 0.0,', "F12 trigger->send latency missing from report"),
    ("F12d", PROBE_FILE, '            "send_to_receipt_p50_ms": round(_pct(rcpt, 0.5), 2),', '            "send_to_receipt_p50_ms": 0.0,', "F12 send->receipt latency missing from report"),
    ("F12e", PROBE_FILE, '            "total_spent_wei": sum(e.cost_wei or 0 for e in p_entries),', '            "total_spent_wei": 0,', "F12 per-path spend missing from report"),
    # ------------------------------------------------------------------ F14 read RPC budget
    ("F14a", PROBE_FILE, "            if self.call_count > self.max_calls:", "            if False:", "F14 read RPC call budget not enforced"),
    ("F14b", PROBE_FILE, "                if elapsed < self.min_interval_s:\n                    time.sleep(self.min_interval_s - elapsed)", "                if False:\n                    time.sleep(self.min_interval_s - elapsed)", "F14 read RPC rate not limited"),
    ("F14c", PROBE_FILE, "                if status == 429 and self.rate_limiter is not None and attempt < max_retries - 1:", "                if False:", "F14 no 429 backoff on read RPC"),
    ("F14d", PROBE_FILE, "                    time.sleep(1.0 * (2 ** attempt))", "                    time.sleep(0.0)", "F14 429 backoff is not exponential"),
    # ------------------------------------------------------------------ Review round 2 gap mutants (S1-S9 + Fix)
    ("S1a", PROBE_FILE, "        max_block_number=current_block + 60,", "        max_block_number=current_block + 1,", "S1 maxBlockNumber safety margin reduced to +1"),
    ("S1b", PROBE_FILE, "        deadline=int(current_time) + 60,", "        deadline=int(current_time) + 1,", "S1 deadline safety margin reduced to +1"),
    ("S2", PROBE_FILE, "        limits=limits,", "        limits=None,", "S2 main passes limits=None to SendPathProbe"),
    ("S3a", PROBE_FILE, '            "pool_address": self.pool_address,\n            "started_utc": time.time(),', '            "pool_address": self.pool_address,\n            "started_utc": time.time(),\n            "debug_headers": {p: getattr(s.transport, "headers", {}) for p, s in self.senders.items()},', "S3 run_meta leaks channel headers"),
    ("S3b", PROBE_FILE, r'            f.write(json.dumps(asdict(entry)) + "\n")', r'''            d = asdict(entry)
            d["debug_hdr"] = str([getattr(s.transport, "headers", {}) for s in self.senders.values()])
            f.write(json.dumps(d) + "\n")''', "S3 ledger leaks channel headers"),
    ("S4", PROBE_FILE, "    if mode != 0o600:", "    if (mode & 0o007) != 0:", "S4 secret file perms check mode & 0o007 loose (accepts 0640/0660)"),
    ("S5", PROBE_FILE, "            watcher.assert_clear()  # cached (<= max_age_s), fail-closed; no ps on the trigger path", "            watcher.assert_clear()\n            self.reader.post_json_rpc('eth_blockNumber', [])", "S5 unexpected RPC call on the trigger path"),
    ("S7a", PROBE_FILE, '    except ProbeHalted as ex:\n        print(f"HALTED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)\n        return 3', '    except ProbeHalted as ex:\n        print(f"HALTED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)\n        return 0', "S7 ProbeHalted returns exit code 0"),
    ("S7b", PROBE_FILE, '    except ProbeError as ex:\n        print(f"REFUSED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)\n        return 2', '    except ProbeError as ex:\n        print(f"REFUSED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)\n        return 0', "S7 ProbeError/ProbeRefused returns exit code 0"),
    ("S7c", PROBE_FILE, '            except KeyboardInterrupt as ex:\n                entry.error = scrub_text(f"KeyboardInterrupt: tx_hash={armed.signed.tx_hash}")\n                self._write_ledger_entry(entry)\n                raise ProbeHalted(f"Interrupted while waiting for receipt: tx_hash={armed.signed.tx_hash}") from ex', '            except KeyboardInterrupt as ex:\n                raise ProbeHalted(f"Interrupted while waiting for receipt: tx_hash={armed.signed.tx_hash}") from ex', "S7 KeyboardInterrupt drops ledger write before halt"),
    ("S8", PROBE_FILE, "        if self.cumulative_spent_wei >= self.max_total_spend_wei:", "        if self.cumulative_spent_wei > self.max_total_spend_wei:", "S8 spend cap boundary >= mutated to > (exact equality boundary)"),
    ("S9a", PROBE_FILE, "            trigger_to_send_ms = (t_send_start - feed_mono_ns) / 1_000_000.0", "            trigger_to_send_ms = (t_send_end - feed_mono_ns) / 1_000_000.0", "S9 trigger_to_send_ms uses send_end instead of send_start"),
    ("S9b", PROBE_FILE, "                entry.send_to_receipt_ms = (receipt_mono_ns - t_send_start) / 1_000_000.0", "                entry.send_to_receipt_ms = (receipt_mono_ns - t_send_end) / 1_000_000.0", "S9 send_to_receipt_ms uses send_end instead of send_start"),
]


def run_one_mutant(
    mid: str,
    target_rel: str,
    old_text: str,
    new_text: str,
    desc: str,
    test_args: List[str],
    workdir: Path,
) -> Tuple[str, bool, str]:
    """Apply one mutant in memory (import hook) and run the tests in a fresh subprocess."""
    target_file = ROOT / target_rel
    content = target_file.read_text(encoding="utf-8")
    n = content.count(old_text)
    if n != 1:
        return mid, False, f"{mid} INVALID: pattern occurs {n} times (expected 1): {old_text[:70]!r}"
    mutated = content.replace(old_text, new_text, 1)
    try:
        compile(mutated, target_rel, "exec")
    except SyntaxError as ex:
        return mid, False, f"{mid} INVALID: mutant has a syntax error: {ex}"

    mdir = workdir / mid
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
    src = mdir / "mutated_source.py.txt"
    src.write_text(mutated, encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(mdir), str(ROOT)])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PROBE_MUTANT_SRC"] = str(src)
    env["PROBE_MUTANT_ORIG"] = str(target_file)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x"] + test_args
    try:
        res = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, check=False, timeout=MUTANT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return mid, True, f"{mid} KILLED: {desc} [timeout: mutant made the tests hang]"

    out = res.stdout + res.stderr
    if res.returncode == 1:
        failed = []
        for line in out.splitlines():
            if line.startswith("FAILED") and "::" in line:
                failed.append(line.split("::", 1)[1].split()[0])
        return mid, True, f"{mid} KILLED: {desc}" + (f" [{', '.join(failed[:2])}]" if failed else "")
    if res.returncode == 0:
        return mid, False, f"{mid} SURVIVED: {desc} (tests unexpectedly passed)"
    return mid, False, f"{mid} INVALID: pytest exited with code {res.returncode}\n{out[-400:]}"


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description="Mutation check for send_path_probe.py")
    parser.add_argument("--jobs", "-j", type=int, default=3, help="Parallel worker threads")
    parser.add_argument("--only", default=None, help="Comma-separated mutant IDs to run")
    args = parser.parse_args(argv)

    mutants = MUTANTS
    if args.only:
        allowed = set(args.only.split(","))
        mutants = [m for m in mutants if m[0] in allowed]

    print(f"Running {len(mutants)} mutation checks on send_path_probe.py (jobs={args.jobs})...")

    # 1. Control run (unmutated)
    control_cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + TEST_FILES
    control_res = subprocess.run(control_cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
    if control_res.returncode != 0:
        print("ERROR: Control run failed before mutation testing!")
        print(control_res.stdout + control_res.stderr)
        return 2

    # 2. Run mutants (one small temp dir for hook + mutated sources; nothing is copied or deleted)
    workdir = Path(tempfile.mkdtemp(prefix="probe_mut_hook_"))
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futures = [
            ex.submit(run_one_mutant, mid, rel, old, new, desc, TEST_FILES, workdir)
            for mid, rel, old, new, desc in mutants
        ]
        for f in futures:
            results.append(f.result())

    results.sort(key=lambda x: x[0])
    killed = sum(1 for _, ok, _ in results if ok)
    total = len(results)

    for _, ok, msg in results:
        print(msg)

    print(f"\n{total} mutants, {killed} killed; survivors/invalid: {total - killed}")
    return 0 if killed == total else 1


if __name__ == "__main__":
    sys.exit(main())
