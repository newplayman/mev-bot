#!/usr/bin/env python3
"""Mutation testing for Aerodrome Slipstream dynamic fee modeling (R20).
Mutants M1..M9 against tools/shadow/test_slipstream_fee.py.
All mutants must be KILLED.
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
TESTS = ["tools/shadow/test_slipstream_fee.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: local_quote still uses registry fee when dynamic onchain_fee_pips is present
    (
        "M1",
        "tools/shadow/local_quote.py",
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if False and onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        "M1: local_quote still uses registry fee when onchain_fee_pips is present",
    ),

    # M2: twap window wrong (600 -> 300)
    (
        "M2",
        "tools/shadow/slipstream_fee.py",
        "WINDOW_SECONDS = 600",
        "WINDOW_SECONDS = 300",
        "M2: twap window wrong (WINDOW_SECONDS = 300)",
    ),

    # M3: abs lost in delta (|tick - twap_tick| -> tick - twap_tick)
    (
        "M3",
        "tools/shadow/slipstream_fee.py",
        "    delta = abs(tick - twap_tick)",
        "    delta = tick - twap_tick",
        "M3: abs lost in delta (|tick - twap_tick| missing abs)",
    ),

    # M4: cap not enforced (min(cap, fee) -> fee)
    (
        "M4",
        "tools/shadow/slipstream_fee.py",
        "    return min(cap, fee)",
        "    return fee",
        "M4: cap not enforced (min(cap, fee) removed)",
    ),

    # M5: scale precision error (SCALING_PRECISION -> 100_000)
    (
        "M5",
        "tools/shadow/slipstream_fee.py",
        "    fee = base + (delta * scale) // SCALING_PRECISION",
        "    fee = base + (delta * scale) // 100_000",
        "M5: scale precision wrong (divides by 100_000 instead of SCALING_PRECISION)",
    ),

    # M6: window not full still quotes (fail-closed guard removed)
    (
        "M6",
        "tools/shadow/slipstream_fee.py",
        "        if self.pts[0][0] > now - window_seconds:\n            return None",
        "        if False and self.pts[0][0] > now - window_seconds:\n            return None",
        "M6: window not full still quotes (fail-closed guard removed)",
    ),

    # M7: detection layer still uses static fee (hurdle dynamic fee override bypassed)
    (
        "M7",
        "tools/shadow/pipeline.py",
        "                    if is_a:\n                        fee_a_bps = fee / 100.0\n                    else:\n                        fee_b_bps = fee / 100.0",
        "                    if is_a:\n                        pass\n                    else:\n                        pass",
        "M7: detection layer hurdle still uses static fee",
    ),

    # M8: effective even when disabled / unlisted
    (
        "M8",
        "tools/shadow/pipeline.py",
        '        if not self._slipstream_factories or pool_meta is None or not pool_meta.get("is_v3"):\n            return False',
        '        if pool_meta is not None and pool_meta.get("is_v3"):\n            return True\n        if not self._slipstream_factories or pool_meta is None or not pool_meta.get("is_v3"):\n            return False',
        "M8: slipstream dynfee effective even when disabled",
    ),

    # M9: fee_source_* not labeled as slipstream_dyn
    (
        "M9",
        "tools/shadow/pipeline.py",
        '        if self._is_slipstream_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "slipstream_dyn"',
        '        if False and self._is_slipstream_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "slipstream_dyn"',
        "M9: fee_source_* not marked as slipstream_dyn",
    ),

    # Review mutants X1..X23
    (
        "X1",
        "tools/shadow/slipstream_fee.py",
        "return trunc_div(integ, window_seconds)",
        "return integ // window_seconds",
        "X1: twap floor-div instead of trunc (negative ticks)",
    ),
    (
        "X2",
        "tools/shadow/slipstream_fee.py",
        "if self.pts[0][0] > now - window_seconds:\n            return None\n        integ",
        "if self.pts[0][0] >= now - window_seconds:\n            return None\n        integ",
        "X2: window-full check off by one (> -> >=)",
    ),
    (
        "X3",
        "tools/shadow/slipstream_fee.py",
        "self.pts[-1] = (ts, tick_after)",
        "pass",
        "X3: same-second: first swap wins",
    ),
    (
        "X4",
        "tools/shadow/slipstream_fee.py",
        "scale = scale if scale != 0 else default_scale",
        "pass",
        "X4: default_scale fallback removed",
    ),
    (
        "X5",
        "tools/shadow/slipstream_fee.py",
        "base = base if base != 0 else tick_spacing_fee",
        "pass",
        "X5: tickSpacingToFee base fallback removed",
    ),
    (
        "X6",
        "tools/shadow/slipstream_fee.py",
        "cap = cap if cap != 0 else default_cap",
        "pass",
        "X6: default_cap fallback removed",
    ),
    (
        "X7",
        "tools/shadow/slipstream_fee.py",
        "if self.gap_detected or not self.pts:\n            return None\n        now = int(now)",
        "if not self.pts:\n            return None\n        now = int(now)",
        "X7: gap flag ignored in twap_tick",
    ),
    (
        "X8",
        "tools/shadow/slipstream_fee.py",
        'if self.timeline.gap_detected:\n            return None, "SLIPSTREAM_SEQUENCE_GAP"',
        "pass",
        "X8: gap flag ignored in get_effective_fee",
    ),
    (
        "X9",
        "tools/shadow/slipstream_fee.py",
        "while len(self.pts) > 1 and self.pts[1][0] <= cutoff:",
        "while len(self.pts) > 0 and self.pts[0][0] <= cutoff:",
        "X9: prune never keeps anchor (<= -> <)... drops anchor too early",
    ),
    (
        "X10",
        "tools/shadow/slipstream_fee.py",
        "lo, hi = max(t, a), min(nxt, b)",
        "lo, hi = max(t, a), nxt",
        "X10: integral segment end uses last point only (no b clamp)",
    ),
    (
        "X11",
        "tools/shadow/slipstream_fee.py",
        "        if block_ts is None:\n            self.timeline.gap_detected = True\n            return",
        "        if block_ts is None:\n            return",
        "X11: swap with None ts ignored (no gap flag)",
    ),
    (
        "X12",
        "tools/shadow/slipstream_fee.py",
        "            self.gap_detected = True\n\n    def integral",
        "            pass\n\n    def integral",
        "X12: backwards ts silently accepted",
    ),
    (
        "X13",
        "tools/shadow/pipeline.py",
        'fac = str(pool_meta.get("factory", "")).strip().lower()',
        'fac = str(pool_meta.get("factory", "")).strip()',
        "X13: factory match case-sensitive",
    ),
    (
        "X14",
        "tools/shadow/pipeline.py",
        "fee_a_bps = fee / 100.0",
        "fee_a_bps = fee / 10000.0",
        "X14: fee pips->bps wrong (/10000) in hurdle",
    ),
    (
        "X15",
        "tools/shadow/pipeline.py",
        "fee_b_bps = fee / 100.0",
        "fee_b_bps = fee / 10000.0",
        "X15: fee pips->bps wrong (/10000) leg B",
    ),
    (
        "X16",
        "tools/shadow/pipeline.py",
        "tracker.on_swap(b_ts, updated.tick, block_number=updated.block_number)",
        "pass",
        "X16: tracker not fed from swaps",
    ),
    (
        "X17",
        "tools/shadow/pipeline.py",
        "if self.config.cu_budget is not None and self.stats.cu_used >= self.config.cu_budget:\n            return None\n        data = SEL_GET_FEE",
        "data = SEL_GET_FEE",
        "X17: fallback getFee ignores cu budget",
    ),
    (
        "X18",
        "tools/shadow/local_state.py",
        "slip_tsfee = int(ts_raw[:66], 16)",
        "slip_tsfee = 0",
        "X18: tickSpacingToFee read dropped (tsfee stays 0)",
    ),
    (
        "X19",
        "tools/shadow/local_state.py",
        """                        int(h[64:128], 16),
                        int(h[128:192], 16),
                    )
        k = 0""",
        """                        int(h[128:192], 16),
                        int(h[64:128], 16),
                    )
        k = 0""",
        "X19: cfg word order swapped (cap<->scale)",
    ),
    (
        "X20",
        "tools/shadow/pipeline.py",
        """                        self._request_window_async(meta, b)
                        return None

                    if win is not None:
                        win.onchain_fee_pips = fee""",
        """                        self._request_window_async(meta, b)

                    if win is not None and fee is not None:
                        win.onchain_fee_pips = fee""",
        "X20: untrusted fee does not drop signal (detection)",
    ),
    (
        "X21",
        "tools/shadow/pipeline.py",
        'if win is None or not win.initialized or win.onchain_fee_pips is None:\n                    reason = "SLIPSTREAM_UNTRUSTED"',
        'if win is None or not win.initialized:\n                    reason = "SLIPSTREAM_UNTRUSTED"',
        "X21: local2 prescreen does not require dyn fee (win.onchain_fee_pips None allowed)",
    ),
    (
        "X22",
        "tools/shadow/pipeline.py",
        "self._fee_computed_vs_registry_mismatch += 1",
        "pass",
        "X22: mismatch counter off",
    ),
    (
        "X23",
        "tools/shadow/pipeline.py",
        'summary["fee_untrusted_reasons"] = dict(self._slipstream_untrusted_reasons)',
        "pass",
        "X23: summary key untrusted_reasons missing",
    ),
    (
        'Y1',
        'tools/shadow/pipeline.py',
        'tracker.set_anchor(boot_ts, win.tick, block_number=win.pinned_block)',
        'pass',
        'Y1: set_anchor never called at window install',
    ),
    (
        'Y2',
        'tools/shadow/slipstream_fee.py',
        'ts - self._reset_ts >= WINDOW_SECONDS',
        'ts - self._reset_ts >= 0',
        'Y2: gap recovery after 0 s instead of 600 s',
    ),
    (
        'Y10',
        'tools/shadow/seq_feed.py',
        'on_block(block_number, received_ns, header_ts)',
        'on_block(block_number, received_ns, None)',
        'Y10: seq_feed does not forward header ts',
    ),
    (
        'Y11',
        'tools/shadow/pipeline.py',
        'if key not in self._slipstream_mismatch_pools:',
        'if True:',
        'Y11: mismatch pool dedupe removed',
    ),
    (
        'Y12',
        'tools/shadow/slipstream_fee.py',
        '            self.reset(ts, tick_after)\n            self.gap_resets += 1\n            self.gap_detected = True',
        '            self.gap_resets += 1\n            self.gap_detected = True',
        'Y12: backward timestamp does not reset the timeline',
    ),
    (
        'Y14',
        'tools/shadow/pipeline.py',
        'tracker.set_anchor(boot_ts, win.tick,',
        'tracker.set_anchor(boot_ts, win.tick + 1,',
        'Y14: anchor uses tick+1',
    ),
    (
        'Y15',
        'tools/shadow/slipstream_fee.py',
        '        self.pending.clear()\n        self.mark_gap()\n        self.last_untrusted_reason = "SLIPSTREAM_NO_TIMESTAMP"\n        return True',
        '        self.pending.clear()\n        self.last_untrusted_reason = "SLIPSTREAM_NO_TIMESTAMP"\n        return True',
        'Y15: pending timeout does not mark a gap',
    ),
    (
        'Y16',
        'tools/shadow/pipeline.py',
        'boot_ts = self._get_block_timestamp(win.pinned_block)',
        'boot_ts = self._get_block_timestamp((win.pinned_block or 0) + 1)',
        'Y16: anchor ts taken from the wrong block',
    ),
    (
        'Y18',
        'tools/shadow/local_state.py',
        '            ts_raw, _ = _eth_call_raw(client, slipstream_factory, SEL_TICK_SPACING_TO_FEE + ts_hex, block_ref)\n            self.bootstrap_calls += 1',
        '            ts_raw, _ = _eth_call_raw(client, slipstream_factory, SEL_TICK_SPACING_TO_FEE + ts_hex, block_ref)',
        'Y18: tickSpacingToFee eth_call not counted',
    ),
    (
        'Y6a',
        'tools/shadow/local_state.py',
        '                        if (exp_cap is None or chain_cap == exp_cap) and \\\n                           (exp_scale is None or chain_scale == exp_scale) and \\\n                           (chain_sec == WINDOW_SECONDS):\n                            v_ok = True\n                else:',
        '                        if (exp_cap is None or chain_cap == exp_cap) and \\\n                           (exp_scale is None or chain_scale == exp_scale):\n                            v_ok = True\n                else:',
        'Y6a: secondsAgo check removed (multicall path)',
    ),
    (
        'Y6b',
        'tools/shadow/local_state.py',
        '                        if (exp_cap is None or chain_cap == exp_cap) and \\\n                           (exp_scale is None or chain_scale == exp_scale) and \\\n                           (chain_sec == WINDOW_SECONDS):\n                            v_ok = True\n                self._slipstream_module_verified',
        '                        if (exp_cap is None or chain_cap == exp_cap) and \\\n                           (exp_scale is None or chain_scale == exp_scale):\n                            v_ok = True\n                self._slipstream_module_verified',
        'Y6b: secondsAgo check removed (eth_call fallback path)',
    ),
    (
        'Z1',
        'tools/shadow/local_state.py',
        '                v_ok = False\n                v_read_failed = True',
        '                v_ok = True\n                v_read_failed = True',
        'Z1: parameter read failure is fail-open',
    ),
    (
        'Z2',
        'tools/shadow/local_state.py',
        'if v_cached is True and (now_mono - v_ts < ttl):',
        'if v_cached is True:',
        'Z2: verification cached forever (no TTL)',
    ),
    (
        'Z3',
        'tools/shadow/local_state.py',
        'if v_cached is True and (now_mono - v_ts < ttl):',
        'if v_cached is True and (now_mono - v_ts < 0):',
        'Z3: verification never cached (TTL 0)',
    ),
    (
        'Z4',
        'tools/shadow/pipeline.py',
        'slipstream_params_refresh_s=config.v3_onchain_fee_refresh_s,',
        'slipstream_params_refresh_s=None,',
        'Z4: pipeline does not pass the TTL',
    ),
    (
        'Z5',
        'tools/shadow/pipeline.py',
        'self._slipstream_params_bad.add(_fac)',
        'pass',
        'Z5: failed re-verification does not mark the factory untrusted',
    ),
    (
        'Z6',
        'tools/shadow/pipeline.py',
        'self._slipstream_params_bad.discard(tracker.factory)',
        'pass',
        'Z6: factory stays untrusted after a good verification',
    ),
    (
        'Z7',
        'tools/shadow/pipeline.py',
        'elif str(meta.get("factory", "")).strip().lower() in self._slipstream_params_bad:',
        'elif False:',
        'Z7: fee path ignores the untrusted-factory flag',
    ),
    (
        'Z8',
        'tools/shadow/local_state.py',
        'return fail("SLIPSTREAM_PARAMS_MISMATCH: READ_FAILED", tick_spacing)',
        'return fail("SLIPSTREAM_PARAMS_MISMATCH", tick_spacing)',
        'Z8: read failure not distinguished from mismatch',
    ),
    (
        'Z9',
        'tools/shadow/local_state.py',
        '                        self.slipstream_params_read_failures += 1\n',
        '                        pass\n',
        'Z9: read-failure counter off',
    ),
    (
        'Z10',
        'tools/shadow/local_state.py',
        '                    if raw_cap and raw_scale and raw_sec:\n                        v_read_failed = False',
        '                    if raw_cap and raw_scale and raw_sec:\n                        pass',
        'Z10: fallback path never clears read_failed',
    ),
    (
        'Z11',
        'tools/shadow/local_state.py',
        '                    if r_cap and r_scale and r_sec:\n                        v_read_failed = False',
        '                    if r_cap and r_scale and r_sec:\n                        pass',
        'Z11: multicall path never clears read_failed',
    ),
    (
        'A1',
        'tools/shadow/slipstream_fee.py',
        '        if self.pending:\n            # a swap of this pool is not folded',
        '        if False:\n            # a swap of this pool is not folded',
        'A1: quoting allowed while a swap is still pending',
    ),
    (
        'A2',
        'tools/shadow/slipstream_fee.py',
        '(now_mono_s - t0) > max_age_s',
        '(now_mono_s - t0) > 1e18',
        'A2: pending never times out by age',
    ),
    (
        'A3',
        'tools/shadow/slipstream_fee.py',
        '(head_block - blk) > max_blocks',
        '(head_block - blk) >= max_blocks',
        'A3: block bound off by one',
    ),
    (
        'A4',
        'tools/shadow/slipstream_fee.py',
        'or len(self.pending) > max_entries',
        'or False',
        'A4: pending queue unbounded',
    ),
    (
        'A5',
        'tools/shadow/pipeline.py',
        'elif b_ts is not None and not tracker.pending:',
        'elif b_ts is not None:',
        'A5: swap overtakes an older pending swap (order lost)',
    ),
    (
        'A6',
        'tools/shadow/slipstream_fee.py',
        '            self.on_swap(ts, tick, block_number=blk)',
        '            self.on_swap(ts, tick)',
        'A6: flushed swap loses its block_number',
    ),
    (
        'A7',
        'tools/shadow/pipeline.py',
        '            for _pk in list(self._slipstream_pending_pools):\n                self._slipstream_flush_pending(_pk)',
        '            for _pk in list(self._slipstream_pending_pools):\n                pass',
        'A7: on_new_head does not flush pending swaps',
    ),
    (
        'A8',
        'tools/shadow/pipeline.py',
        '                        self._slipstream_pending_pools.add(pk)\n                        self._slipstream_flush_pending(pk)',
        '                        self._slipstream_pending_pools.add(pk)',
        'A8: handle_log does not check expiry after queuing',
    ),
    (
        'A9',
        'tools/shadow/slipstream_fee.py',
        'PENDING_MAX_BLOCKS = 3',
        'PENDING_MAX_BLOCKS = 4',
        'A9: block bound 3 -> 4',
    ),
    (
        'A10',
        'tools/shadow/slipstream_fee.py',
        'PENDING_MAX_AGE_S = 2.0',
        'PENDING_MAX_AGE_S = 3.0',
        'A10: age bound 2 s -> 3 s',
    ),
    (
        'A11',
        'tools/shadow/slipstream_fee.py',
        'PENDING_MAX_ENTRIES = 64',
        'PENDING_MAX_ENTRIES = 1',
        'A11: queue bound 64 -> 1',
    ),
    (
        'A12',
        'tools/shadow/pipeline.py',
        '                    if tracker.max_seen_block is None or updated.block_number > tracker.max_seen_block:\n                        tracker.max_seen_block = updated.block_number',
        '                    pass',
        'A12: max_seen_block never tracked',
    ),
    (
        'A13',
        'tools/shadow/pipeline.py',
        '                        tracker.defer_swap(updated.block_number, updated.tick, self._slipstream_clock())',
        '                        tracker.mark_gap()',
        'A13: swap before its frame wipes the timeline (pre-fix2 behaviour)',
    ),
    (
        'B1',
        'tools/shadow/pipeline.py',
        'tracker.on_swap(b_ts, updated.tick, block_number=updated.block_number)',
        'tracker.on_swap(b_ts, updated.tick)',
        'B1: production path drops block_number (M3)',
    ),
    (
        'B2',
        'tools/shadow/slipstream_fee.py',
        'if self.last_block_number is not None and block_number < self.last_block_number:',
        'if self.last_block_number is not None and block_number < self.last_block_number - 1000:',
        'B2: block-number regression detection weakened',
    ),
    (
        'C1',
        'tools/shadow/seq_feed.py',
        '    return n_pos >= 3',
        '    return False',
        'C1: probe never passes the header timestamp',
    ),
    (
        'C2',
        'tools/shadow/seq_feed.py',
        '        if prm.kind is inspect.Parameter.VAR_POSITIONAL:\n            return True',
        '        if prm.kind is inspect.Parameter.VAR_POSITIONAL:\n            pass',
        'C2: *args callbacks do not get the header timestamp',
    ),
    (
        'C3',
        'tools/shadow/seq_feed.py',
        '            if self._on_block_takes_ts:\n                self.on_block(block_number, received_ns, header_ts)',
        '            if True:\n                self.on_block(block_number, received_ns, header_ts)',
        'C3: always 3-arg call (breaks 2-arg callbacks)',
    ),
    (
        'C4',
        'tools/shadow/seq_feed.py',
        '            if self.on_block is not self._on_block_probed:',
        '            if False:',
        'C4: callback never (re)probed',
    ),
    (
        'D1',
        'tools/shadow/pipeline.py',
        'if header_timestamp is not None and self._slipstream_factories:',
        'if header_timestamp is not None:',
        'D1: timestamp table filled even when the feature is off',
    ),
    (
        'E1',
        'tools/shadow/pipeline.py',
        'tracker.reanchor_if_gap(boot_ts, win.tick, block_number=win.pinned_block)',
        'pass',
        'E1: no re-anchor after a gap',
    ),
    (
        'E2',
        'tools/shadow/slipstream_fee.py',
        'if self.max_seen_block is not None and self.max_seen_block > block_number:',
        'if False:',
        'E2: re-anchor ignores newer swaps',
    ),
    (
        'E3',
        'tools/shadow/slipstream_fee.py',
        '        if not self.timeline.gap_detected or self.pending:\n            return False',
        '        if not self.timeline.gap_detected:\n            return False',
        'E3: re-anchor ignores pending swaps',
    ),
    (
        'E4',
        'tools/shadow/slipstream_fee.py',
        '        if block_number is None:\n            return False\n        if self.max_seen_block',
        '        if self.max_seen_block',
        'E4: re-anchor without a block number',
    ),
    (
        'E5',
        'tools/shadow/slipstream_fee.py',
        '        self.timeline.reset(anchor_ts, anchor_tick)\n        self.last_block_number = block_number\n        return True',
        '        self.timeline.reset(anchor_ts, anchor_tick)\n        return True',
        'E5: re-anchor does not record the block number',
    ),
    (
        'Y4',
        'tools/shadow/slipstream_fee.py',
        '        if block_ts is None:\n            self.timeline.pts.clear()\n            self.timeline.gap_resets += 1\n            self.last_untrusted_reason = "SLIPSTREAM_NO_TIMESTAMP"\n',
        '        if block_ts is None:\n            pass\n',
        'Y4: None ts does not clear the timeline',
    ),
    (
        'Y5',
        'tools/shadow/local_state.py',
        'return fail("SLIPSTREAM_PARAMS_MISMATCH", tick_spacing)',
        'pass',
        'Y5: module-param mismatch not enforced',
    ),
    (
        'Y15b',
        'tools/shadow/pipeline.py',
        '                        tracker.mark_gap()\n                        self._record_slipstream_untrusted_reason("SLIPSTREAM_NO_TIMESTAMP")',
        '                        self._record_slipstream_untrusted_reason("SLIPSTREAM_NO_TIMESTAMP")',
        'Y15b: swap without tick does not mark a gap',
    ),
    (
        'Y17',
        'tools/shadow/local_state.py',
        'self._slipstream_module_verified[slip_mod] = v_ok',
        'self._slipstream_module_verified[slip_mod] = True',
        'Y17: failed verification cached as OK',
    ),
    (
        'F1',
        'tools/shadow/local_state.py',
        '            if slip_tsfee <= 0:',
        '            if False:',
        'F1: N1 tickSpacingToFee read failure treated as ok',
    ),
    (
        'F2',
        'tools/shadow/local_state.py',
        '            if slip_tsfee <= 0:',
        '            if slip_tsfee < 0:',
        'F2: N1 base fee == 0 allowed to proceed',
    ),
    (
        'F3',
        'tools/shadow/local_state.py',
        '                self.slipstream_base_fee_read_failures += 1\n',
        '                pass\n',
        'F3: N1 base fee read failure counter not incremented',
    ),
    (
        'F4',
        'tools/shadow/pipeline.py',
        '                    buf = self._slipstream_preinstall_swaps.setdefault(pk, [])\n                    if len(buf) < 256:\n                        buf.append((updated.block_number, updated.tick))\n                    else:\n                        if pk not in self._slipstream_preinstall_overflow_pools:\n                            self._slipstream_preinstall_overflow_pools.add(pk)\n                            self.slipstream_preinstall_buffer_overflow_count += 1',
        '                    pass',
        'F4: N2 swaps before install not buffered',
    ),
    (
        'F5',
        'tools/shadow/pipeline.py',
        '                        pre_swaps = self._slipstream_preinstall_swaps.pop(key, [])',
        '                        pre_swaps = []',
        'F5: N2 preinstall swaps not folded in on install',
    ),
    (
        'F6',
        'tools/shadow/local_state.py',
        '                    if not m_ok or onchain_mod is None or onchain_mod != expected_mod.lower():',
        '                    if False:',
        'F6: N4 factory swapFeeModule mismatch not enforced',
    ),
    (
        'F7',
        'tools/shadow/pipeline.py',
        '                            self._slipstream_params_bad.discard(tracker.factory)',
        '                            self._slipstream_params_bad.clear()',
        'F7: N33 params_bad cleared instead of discarded on success',
    ),
    (
        'F8',
        'tools/shadow/local_state.py',
        '(exp_scale is None or chain_scale == exp_scale) and \\\n                           (chain_sec == WINDOW_SECONDS):\n                            v_ok = True\n                self._slipstream_module_verified[slip_mod] = v_ok',
        '(True) and \\\n                           (chain_sec == WINDOW_SECONDS):\n                            v_ok = True\n                self._slipstream_module_verified[slip_mod] = v_ok',
        'F8: Y6d defaultScalingFactor check removed on eth_call fallback path',
    ),
    (
        'F9',
        'tools/shadow/local_state.py',
        '            if ts_raw and len(ts_raw) >= 2 + 64:\n                slip_tsfee = int(ts_raw[:66], 16)\n            if slip_tsfee <= 0:',
        '            if ts_raw and len(ts_raw) >= 2:\n                slip_tsfee = int(ts_raw[:66], 16)\n            if slip_tsfee <= 0:',
        'F9: R1 N1 short answer accepted (len>=2)',
    ),
    (
        'F10',
        'tools/shadow/local_state.py',
        '                elif onchain_mod:\n                    slip_mod = onchain_mod',
        '                elif False:\n                    slip_mod = onchain_mod',
        'F10: R10 N4 unknown factory module discovery removed',
    ),
    (
        'F11',
        'tools/shadow/local_state.py',
        'onchain_mod != expected_mod.lower():',
        'onchain_mod[:10] != expected_mod.lower()[:10]:',
        'F11: R11 N4 compare only low 20 bytes prefix (first 10 hex)',
    ),
    (
        'F12',
        'tools/shadow/local_state.py',
        '                    if not m_ok or onchain_mod is None or onchain_mod != expected_mod.lower():',
        '                    if m_ok and onchain_mod is not None and onchain_mod != expected_mod.lower():',
        'F12: R13 N4 failed read treated as ok (m_ok False skip)',
    ),
    (
        'F13',
        'tools/shadow/pipeline.py',
        'if win.pinned_block is not None and blk <= win.pinned_block:\n                                continue',
        'if win.pinned_block is not None and blk < win.pinned_block:\n                                continue',
        'F13: R14 N2 fold skips boundary blk<=pinned -> blk<pinned',
    ),
    (
        'F14',
        'tools/shadow/pipeline.py',
        'if win.pinned_block is not None and blk <= win.pinned_block:\n                                continue',
        'if False:\n                                continue',
        'F14: R15 N2 fold does not skip blk<=pinned',
    ),
    (
        'F15',
        'tools/shadow/pipeline.py',
        '                                tracker.pending.clear()\n                                self._slipstream_pending_pools.discard(key)\n                                tracker.mark_gap()',
        '                                tracker.pending.clear()\n                                self._slipstream_pending_pools.discard(key)',
        'F15: R18 N2 fold tick-None no gap',
    ),
    (
        'F16',
        'tools/shadow/pipeline.py',
        '                                tracker.defer_swap(blk, tk, self._slipstream_clock())\n                                self._slipstream_pending_pools.add(key)\n                                self._slipstream_flush_pending(key)',
        '                                pass',
        'F16: R19 N2 fold unknown-ts swaps silently dropped',
    ),
    (
        'F17',
        'tools/shadow/pipeline.py',
        'elif b_ts is not None and len(tracker.pending) == 0:\n                                tracker.on_swap(b_ts, tk, block_number=blk)',
        'elif b_ts is not None:\n                                tracker.on_swap(b_ts, tk, block_number=blk)',
        'F17: R20 N2 fold ignores pending order',
    ),
    (
        'F18',
        'tools/shadow/pipeline.py',
        '                    if len(buf) < 256:',
        '                    if len(buf) < 10**9:',
        'F18: R21 N2 buffer cap 256 -> huge (overflow semantics)',
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mut_slipfee_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new), encoding="utf-8")
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def verify_mutant_importability(m: Tuple[str, str, str, str, str]) -> None:
    """Pre-flight check: mutant must parse as valid AST and import cleanly."""
    import ast
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces SyntaxError: {e}") from e

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_slipfee_{mid}_"))
    try:
        _copy_tree(work)
        (work / rel).write_text(mutated_src, encoding="utf-8")
        mod_name = (rel[:-3] if rel.endswith(".py") else rel).replace("/", ".")
        p = subprocess.run(
            [sys.executable, "-c", f"import {mod_name}"],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        if p.returncode != 0:
            raise AssertionError(f"Mutant {mid} failed to import cleanly:\n{p.stdout}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mut_slipfee_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]

    print(f"Pre-flight import check on {len(ms)} mutants...")
    for m in ms:
        verify_mutant_importability(m)
    print("All mutants are syntactically valid and import cleanly!")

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
