#!/usr/bin/env python3
"""
tools/live/live_submit_adapter.py -- R20-LIVE-RUN: the ONE place live_runner touches LiveSubmitter.

live_runner.py talks only to `SubmitAdapter` (a stable, runner-shaped surface). Every call into
`tools.live.live_submitter` / `tools.live.executor_signer` -- constructor, submit(), poll_receipt(), key check,
halted / in-flight introspection and the exception -> outcome translation -- lives here, so a change of the
LiveSubmitter API (the r20/live-signer security-review fixes) is absorbed in this file alone.

Nothing here signs, sends or reads a key by itself: it only calls LiveSubmitter (which owns the single broadcast
point `_send_raw`) and maps its results/exceptions.
"""
from __future__ import annotations

import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import live_submitter as ls  # noqa: E402
from tools.live.executor_signer import ExecutorSigner, SignRefused  # noqa: E402

# outcome kinds
DRY_SIGNED = "dry_signed"
REFUSED_AT_SEND_RAW = "refused_at_send_raw"
SENT = "sent"
SIGN_REFUSED = "sign_refused"
SEND_REFUSED = "send_refused"  # refused before anything was charged (keys, Governor, kill file, caps)
HALTED = "halted"  # submitter halted (unexpected error / nonce mismatch / failed send): needs a human
HALTED_AFTER_CHARGE = "halted_after_charge"  # refused inside _send_raw after the charge was booked
CONDITIONAL_REJECTED = "conditional_rejected"  # free sequencer rejection: nothing sent, charge/reservation released
INTERRUPTED = "interrupted"  # a stop signal ended submit() (SystemExit) -- inspect `in_flight` for what was booked


class AdapterConfigError(Exception):
    """The submitter refused its configuration at construction (e.g. live needs absolute kill/state paths,
    the real clock, os.environ; a state lock held by another process; a state-file binding mismatch)."""


@dataclass
class AdapterOutcome:
    kind: str
    tx_hash: Optional[str] = None
    nonce: Optional[int] = None
    signed_path: Optional[str] = None
    error: str = ""
    in_flight: Optional[Dict[str, Any]] = None  # the submitter's in-flight record when relevant
    recovered_from_receipt: bool = False


class SubmitAdapter:
    def __init__(
        self,
        *,
        mode: str,
        out_dir: str,
        state_file: Optional[str],
        signer: ExecutorSigner,
        governor: Any,
        read_transport: Any,
        send_transport: Any,
        clock: Any,
        env: Optional[Mapping[str, str]],
        kill_file: str,
        max_spend_wei: int,
        sequencer_url: str,
        read_rpc_url: str,
        receipt_timeout_s: float,
        i_understand_this_sends_real_transactions: bool,
        nonce_source: str = "rpc",
        on_before_send_raw: Optional[Callable[[str, Any], None]] = None,
        head_source: Optional[Callable[[], int]] = None,
        pre_send_hook: Optional[Callable[..., None]] = None,
        send_keepalive: str = "off",
        send_idle_reconnect_s: float = 20.0,
        send_keepalive_interval_s: float = 15.0,
        send_keepalive_max_per_hour: int = 300,
        send_uncertain_receipt_check_s: float = 0.0,
        dedupe_reserve_fsync: str = "off",
        receipt_poll_interval_s: float = 0.5,
        spend_cap_settle_actual: str = "off",
        presend_durability: str = "strict",
    ) -> None:
        live = mode == "live"
        self.mode = mode
        # LiveSubmitter (live mode) reads os.environ itself and accepts only the real clock: never inject either
        try:
            cfg = ls.SubmitterConfig(
                out_dir=out_dir,
                mode=mode,
                i_understand_this_sends_real_transactions=i_understand_this_sends_real_transactions,
                kill_file=kill_file,
                max_spend_wei=max_spend_wei,
                sequencer_url=sequencer_url,
                read_rpc_url=read_rpc_url,
                receipt_timeout_seconds=receipt_timeout_s,
                state_file=state_file,
                send_keepalive=send_keepalive,
                send_idle_reconnect_s=send_idle_reconnect_s,
                send_keepalive_interval_s=send_keepalive_interval_s,
                send_keepalive_max_per_hour=send_keepalive_max_per_hour,
                send_uncertain_receipt_check_s=send_uncertain_receipt_check_s,
                dedupe_reserve_fsync=dedupe_reserve_fsync,
                receipt_poll_interval_s=receipt_poll_interval_s,
                spend_cap_settle_actual=spend_cap_settle_actual,
                presend_durability=presend_durability,
            )
            self._sub = ls.LiveSubmitter(
                cfg, signer, governor=governor, send_transport=send_transport, read_transport=read_transport,
                clock=(None if live else clock), env=(None if live else env),
                nonce_source=nonce_source, on_before_send_raw=on_before_send_raw,
                head_source=head_source, pre_send_hook=pre_send_hook,
            )
        except ls.SendRefused as exc:
            raise AdapterConfigError(str(exc)) from None

    def close(self) -> None:
        self._sub.close()

    def release_start_halt(self) -> bool:
        return self._sub.release_start_halt()

    @property
    def presend_journal(self) -> Any:
        return getattr(self._sub, "presend_journal", None)

    def halt(self, reason: str) -> None:
        """Fail-closed stop (R20-ENGINE nonce check): halts the submitter through LiveSubmitter._halt -- persisted in its state file,
        so it needs a human, also across a restart. Every later submit() refuses."""
        self._sub._halt(reason)

    def install_signal_handlers(self, on_signal: Any) -> None:
        """Calls LiveSubmitter.install_signal_handlers() (stop.json on SIGTERM/SIGINT), then chains the runner's
        own callback in front of it. The submitter's handler would end the process with SystemExit(130) when no
        submit is running; that exit is swallowed here because the runner's main loop stops by itself (it
        has to write its summary first). A SystemExit that is deferred to the END of a submit() is handled in
        `submit` (INTERRUPTED)."""
        self._sub.install_signal_handlers()
        prev = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}

        def handler(signum: int, frame: Any) -> None:
            on_signal(signal.Signals(signum).name)
            try:
                prev[signal.Signals(signum)](signum, frame)
            except SystemExit:
                pass

        signal.signal(signal.SIGTERM, handler)
        signal.signal(signal.SIGINT, handler)

    # ---- introspection ----
    @property
    def halted(self) -> Optional[str]:
        return self._sub.halted

    @property
    def in_flight(self) -> Optional[Dict[str, Any]]:
        return self._sub.in_flight

    @property
    def n_sent(self) -> int:
        return int(self._sub.n_sent)

    @property
    def seen_order_ids(self) -> list:
        return list(self._sub.seen_order_ids)

    @property
    def state_path(self) -> str:
        return self._sub._state_path

    def require_keys(self) -> Optional[str]:
        """None when all four live keys are turned, else the refusal text."""
        try:
            self._sub._require_keys()
        except ls.SendRefused as exc:
            return str(exc)
        return None

    # ---- submit ----
    def submit(
        self,
        calldata_hex: str,
        *,
        order_id: str,
        nonce: int,
        gas_limit: int,
        max_fee_per_gas: int,
        gov_order: Any,
        current_block: int,
        eoa_balance_wei: Optional[int],
        min_profit_floor: int,
        options: Optional[Dict[str, Any]] = None,
        sim_calldata: Optional[str] = None,
    ) -> AdapterOutcome:
        try:
            res = self._sub.submit(
                calldata_hex, order_id=order_id, nonce=nonce, gas_limit=gas_limit, max_fee_per_gas=max_fee_per_gas,
                max_priority_fee_per_gas=0, order=gov_order, options=options, current_block=current_block,
                min_profit_floor=min_profit_floor, eoa_balance_wei=eoa_balance_wei,
                sim_calldata=sim_calldata,
            )
        except SignRefused as exc:
            return AdapterOutcome(SIGN_REFUSED, error=str(exc)[:200])
        except FileExistsError:
            # dry_sign only: an identical calldata/nonce/fee set signs to the same tx hash, i.e. the same file
            return AdapterOutcome(SIGN_REFUSED, error="duplicate signed tx (identical calldata + nonce + fees)")
        except ls.SubmitterHalted as exc:
            return AdapterOutcome(HALTED, error=str(exc)[:200], in_flight=self._sub.in_flight)
        except ls.SendRefused as exc:
            if self._sub.halted:
                return AdapterOutcome(HALTED_AFTER_CHARGE, error=str(exc)[:200], in_flight=self._sub.in_flight)
            if self.mode == "refuse":
                return AdapterOutcome(REFUSED_AT_SEND_RAW, error=str(exc)[:200])
            return AdapterOutcome(SEND_REFUSED, error=str(exc)[:200])
        except SystemExit:
            # a stop signal arrived during submit(); the submitter re-raises it when submit() ends. What happened is
            # recoverable from its persisted in-flight record (a booked send has an in_flight entry).
            return AdapterOutcome(INTERRUPTED, error="stop signal during submit", in_flight=self._sub.in_flight)
        if res.mode == "dry_sign":
            return AdapterOutcome(DRY_SIGNED, tx_hash=res.tx_hash, nonce=res.nonce, signed_path=res.signed_path)
        if res.sent:
            return AdapterOutcome(SENT, tx_hash=res.tx_hash, nonce=res.nonce, recovered_from_receipt=getattr(res, "recovered_from_receipt", False))
        if res.note == "conditional_rejected":
            return AdapterOutcome(CONDITIONAL_REJECTED, tx_hash=res.tx_hash, nonce=res.nonce, error=res.note)
        return AdapterOutcome(SEND_REFUSED, error="submit returned without sending")  # pragma: no cover

    # ---- counters ----
    @property
    def send_keepalive_pings(self) -> int:
        return int(self._sub.send_keepalive_pings)

    @property
    def send_keepalive_failures(self) -> int:
        return int(self._sub.send_keepalive_failures)

    @property
    def send_reconnects_idle(self) -> int:
        return int(self._sub.send_reconnects_idle)

    @property
    def send_uncertain_recovered(self) -> int:
        return int(self._sub.send_uncertain_recovered)

    @property
    def send_uncertain_unrecovered(self) -> int:
        return int(self._sub.send_uncertain_unrecovered)

    # ---- receipts ----
    def poll_receipt(self, timeout_seconds: float) -> Optional[Dict[str, Any]]:
        """Parsed receipt dict including the raw JSON-RPC receipt under "raw", or None. Raises SubmitterHalted
        (translated by the caller via `is_halt`) on a malformed receipt."""
        try:
            return self._sub.poll_receipt(timeout_seconds=timeout_seconds)
        except SystemExit:
            # deferred stop signal (the submitter exits at the end of its critical section): the runner's own
            # stop flag was set by the chained callback and its loop leaves; the receipt stays unresolved
            return None


HaltError = ls.SubmitterHalted
