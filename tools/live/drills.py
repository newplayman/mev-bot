#!/usr/bin/env python3
"""
tools/live/drills.py -- R20-LIVE (A9 + A7 rehearsal): zero-money drills of the live bookkeeping chain.

Everything here runs against a FAKE submitter and FAKE receipts. Nothing is signed, nothing is sent, no key
is read; the "transaction" handed to the fake submitter is an opaque placeholder byte string.

Drills (each returns a DrillResult; each also has a pytest in tools/live/test_drills.py):
  kill_file            kill file present -> evaluate stops, submitter never called; removing it re-opens.
  consecutive_failures 3 reverted receipts -> breaker trips, 4th order refused, submitter not called.
  crash_restart        a child process is SIGKILLed mid-session; the restarted Governor+ledger recover the
                       in-flight reservations and the order<->tx<->nonce mapping, and still settle them.
  state_corrupt        garbage in the Governor state file -> permanent STATE_CORRUPT refusal.
  probe_receipts       the 100 real W2 probe receipts drive reserve/record_outcome; daily_gas_wei_used must
                       equal the receipt total and the measured balance difference exactly.

    python3 -m tools.live.drills --workdir DIR            # run all, JSON report, exit 1 on any failure
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.governor import Governor, GovernorConfig  # noqa: E402
from tools.live.limits import DEFAULT_LIMITS_PATH, load_live_limits  # noqa: E402
from tools.live.receipt_ledger import OUTCOME_LATE_IGNORED, OUTCOME_SETTLED, ReceiptLedger  # noqa: E402
from tools.live.submitter import Submitter  # noqa: E402

FIXTURE_DIR = ROOT / "tools" / "fixtures" / "live"
PROBE_RECORDS = FIXTURE_DIR / "probe_w2_final_records.jsonl"
PROBE_SUMMARY = FIXTURE_DIR / "probe_w2_summary_subset.json"

DRILL_ETH_USD = 2700.0  # drill-only conversion constant; real runs pass the live price
DRILL_EOA_BALANCE_WEI = 5_000_000_000_000_000  # drill-only EOA balance handed to the floor gate


@dataclass
class DrillOrder:
    """Satisfies governor.ShadowOrderLike (+ the audit fields evaluate() reads) without importing shadow."""

    flashloan_amount_wei: int = 25_000_000
    flashloan_asset: str = "USDG"
    gas_estimate_units: int = 1_000_000
    gas_price_wei: int = 20_000_000
    gas_cost_usd: float = 0.05
    est_net_profit_usd: float = 0.2
    run_id: str = "drill"
    target_block: int = 77_000_000


class FakeSubmitter(Submitter):
    """Records what it was asked to submit; never signs, never touches a network."""

    def __init__(self) -> None:
        self.submitted: List[bytes] = []
        self._status: Dict[str, str] = {}

    def submit(self, signed_tx: bytes) -> str:
        self.submitted.append(bytes(signed_tx))
        tx_hash = "0x" + format(len(self.submitted), "064x")
        self._status[tx_hash] = "pending"
        return tx_hash

    def get_transaction_status(self, tx_hash: str) -> str:
        return self._status.get(tx_hash, "unknown")


@dataclass
class DrillResult:
    name: str
    passed: bool
    checks: Dict[str, bool] = field(default_factory=dict)
    details: Dict[str, Any] = field(default_factory=dict)


def make_governor_config(workdir: Path, **overrides: Any) -> GovernorConfig:
    """Placeholder limits (UNAPPROVED -- drills only) with both LIVE_TRADING halves True so that `allowed`
    can be asserted; the drills have no way to send anything regardless."""
    limits = load_live_limits(
        DEFAULT_LIMITS_PATH, state_dir=workdir, allow_unapproved=True,
        live_trading_env_flag=True, live_trading_config_flag=True,
    )
    cfg = limits.governor
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


class DrillRunner:
    """The minimal evaluate -> reserve -> submit -> bind -> receipt chain a live runner will have."""

    def __init__(self, governor: Governor, ledger: ReceiptLedger, submitter: FakeSubmitter) -> None:
        self.governor = governor
        self.ledger = ledger
        self.submitter = submitter
        self._nonce = 0

    def try_order(self, order: DrillOrder, order_id: str, *, eoa_balance_wei: Optional[int] = None) -> Dict[str, Any]:
        balance = DRILL_EOA_BALANCE_WEI if eoa_balance_wei is None else eoa_balance_wei
        decision = self.governor.evaluate(order, order_id, eoa_balance_wei=balance)
        if decision.stop or not decision.allowed:
            return {"submitted": False, "decision": decision}
        gas_wei = order.gas_estimate_units * order.gas_price_wei
        self.ledger.register_order(
            order_id, gas_wei_estimate=gas_wei, worst_loss_usd=order.gas_cost_usd, target_block=order.target_block
        )
        tx_hash = self.submitter.submit(b"drill-placeholder-bytes")
        nonce = self._nonce
        self._nonce += 1
        self.ledger.bind_tx(order_id, tx_hash, nonce)
        return {"submitted": True, "tx_hash": tx_hash, "nonce": nonce, "decision": decision}

    def deliver(self, tx_hash: str, *, status: int, gas_used: int = 400_000, effective_gas_price: int = 20_000_000):
        receipt = {
            "transactionHash": tx_hash, "status": hex(status), "gasUsed": hex(gas_used),
            "effectiveGasPrice": hex(effective_gas_price), "logs": [],
        }
        return self.ledger.settle_from_receipt(receipt, eth_usd=DRILL_ETH_USD)


def _build(workdir: Path, **overrides: Any):
    cfg = make_governor_config(workdir, **overrides)
    gov = Governor(cfg)
    ledger = ReceiptLedger(workdir / "ledger", gov)
    sub = FakeSubmitter()
    return cfg, gov, ledger, sub, DrillRunner(gov, ledger, sub)


# ---------------------------------------------------------------------------
def drill_kill_file(workdir: Path) -> DrillResult:
    cfg, gov, ledger, sub, runner = _build(workdir)
    checks: Dict[str, bool] = {}
    first = runner.try_order(DrillOrder(), "kf-1")
    checks["order_allowed_before_kill"] = first["submitted"] is True
    cfg.kill_switch_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.kill_switch_file.write_text("drill")
    calls_before = len(sub.submitted)
    blocked = runner.try_order(DrillOrder(), "kf-2")
    d = blocked["decision"]
    checks["refused_with_kill_file"] = blocked["submitted"] is False and d.stop is True and d.allowed is False
    checks["reason_names_kill_switch"] = "KILL_SWITCH_FILE_PRESENT" in (d.stop_reason or "")
    checks["submitter_not_called"] = len(sub.submitted) == calls_before
    # the in-flight order can still be settled while the switch is on (we must be able to close books)
    settled = runner.deliver(first["tx_hash"], status=1)
    checks["inflight_order_still_settles"] = settled.outcome == OUTCOME_SETTLED
    cfg.kill_switch_file.unlink()
    reopened = runner.try_order(DrillOrder(), "kf-3")
    checks["reopens_when_file_removed"] = reopened["submitted"] is True
    return DrillResult("kill_file", all(checks.values()), checks)


def drill_consecutive_failures(workdir: Path) -> DrillResult:
    cfg, gov, ledger, sub, runner = _build(workdir)
    checks: Dict[str, bool] = {}
    limit = cfg.max_consecutive_failures
    for i in range(limit):
        r = runner.try_order(DrillOrder(), f"cf-{i}")
        checks[f"order_{i}_allowed_before_limit"] = r["submitted"] is True
        if not r["submitted"]:
            break
        runner.deliver(r["tx_hash"], status=0)
    checks["streak_reached_limit"] = gov.state.consecutive_failures >= limit
    calls = len(sub.submitted)
    blocked = runner.try_order(DrillOrder(), "cf-blocked")
    d = blocked["decision"]
    checks["breaker_trips"] = blocked["submitted"] is False and d.stop is True
    checks["reason_names_consecutive_failures"] = "consecutive failures" in (d.stop_reason or "")
    checks["submitter_not_called"] = len(sub.submitted) == calls
    return DrillResult("consecutive_failures", all(checks.values()), checks,
                       {"consecutive_failures": gov.state.consecutive_failures, "limit": limit})


def _child_crash(workdir: Path) -> None:
    """Runs in the child process: builds the stack, leaves 1 settled + 1 submitted + 1 reserved-only order,
    prints the facts the parent asserts on, then dies by SIGKILL (no cleanup, no atexit)."""
    _, gov, ledger, sub, runner = _build(workdir)
    o1 = runner.try_order(DrillOrder(), "cr-1")
    o2 = runner.try_order(DrillOrder(), "cr-2")
    runner.deliver(o1["tx_hash"], status=1)
    ledger.register_order("cr-3", gas_wei_estimate=2_000_000_000_000, worst_loss_usd=0.05, target_block=1)
    facts = {"tx2": o2["tx_hash"], "nonce2": o2["nonce"], "tx1": o1["tx_hash"]}
    sys.stdout.write(json.dumps(facts) + "\n")
    sys.stdout.flush()
    os.kill(os.getpid(), signal.SIGKILL)


def drill_crash_restart(workdir: Path) -> DrillResult:
    workdir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-m", "tools.live.drills", "--child-crash", "--workdir", str(workdir)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )
    checks: Dict[str, bool] = {"child_died_by_sigkill": proc.returncode == -signal.SIGKILL}
    facts = json.loads(proc.stdout.strip().splitlines()[-1])

    cfg = make_governor_config(workdir)
    gov = Governor(cfg)
    ledger = ReceiptLedger(workdir / "ledger", gov)
    checks["governor_pending_recovered"] = set(gov.state.pending_orders) == {"cr-2", "cr-3"}
    checks["governor_reserved_gas_recovered"] = gov.state.daily_gas_wei_reserved == sum(
        p["gas_wei_estimate"] for p in gov.state.pending_orders.values()
    ) > 0
    checks["settled_gas_recovered"] = gov.state.daily_gas_wei_used == 400_000 * 20_000_000
    checks["ledger_tx_mapping_recovered"] = ledger.order_for_tx(facts["tx2"]) == "cr-2"
    checks["ledger_nonce_mapping_recovered"] = ledger.order_for_nonce(facts["nonce2"]) == "cr-2"
    checks["ledger_inflight_matches_governor"] = {e["order_id"] for e in ledger.in_flight()} == set(gov.state.pending_orders)
    checks["settled_order_stays_settled"] = (ledger.get("cr-1") or {}).get("state") == "settled"
    sub = FakeSubmitter()
    runner = DrillRunner(gov, ledger, sub)
    after = runner.deliver(facts["tx2"], status=1, gas_used=300_000)
    checks["recovered_inflight_order_settles"] = after.outcome == OUTCOME_SETTLED and "cr-2" not in gov.state.pending_orders
    dup = runner.deliver(facts["tx1"], status=1)
    checks["duplicate_receipt_of_settled_order_is_late"] = dup.outcome == OUTCOME_LATE_IGNORED
    checks["duplicate_did_not_double_count"] = gov.state.daily_gas_wei_used == (400_000 + 300_000) * 20_000_000
    return DrillResult("crash_restart", all(checks.values()), checks, {"child_returncode": proc.returncode})


def drill_state_corrupt(workdir: Path) -> DrillResult:
    cfg = make_governor_config(workdir)
    cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.state_file.write_text("{ this is not json")
    gov = Governor(cfg)
    ledger = ReceiptLedger(workdir / "ledger", gov)
    sub = FakeSubmitter()
    runner = DrillRunner(gov, ledger, sub)
    checks: Dict[str, bool] = {}
    r = runner.try_order(DrillOrder(), "sc-1")
    d = r["decision"]
    checks["refused"] = r["submitted"] is False and d.allowed is False and d.stop is True
    checks["reason_is_STATE_CORRUPT"] = "STATE_CORRUPT" in (d.stop_reason or "")
    checks["bad_file_quarantined"] = any(cfg.state_file.parent.glob(cfg.state_file.name + ".corrupt-*"))
    # permanent for this instance: even a perfectly valid file appearing afterwards does not re-open it
    cfg.state_file.write_text(json.dumps({"current_day": None}))
    again = runner.try_order(DrillOrder(), "sc-2")
    checks["still_refused_after_file_replaced"] = again["submitted"] is False and "STATE_CORRUPT" in (again["decision"].stop_reason or "")
    checks["submitter_never_called"] = len(sub.submitted) == 0
    return DrillResult("state_corrupt", all(checks.values()), checks)


def drill_probe_receipts(
    workdir: Path, records_path: Path = PROBE_RECORDS, summary_path: Path = PROBE_SUMMARY
) -> DrillResult:
    finals = [json.loads(line) for line in open(records_path, "r", encoding="utf-8") if line.strip()]
    finals = [r for r in finals if r.get("kind") == "final"]
    summary = json.load(open(summary_path, "r", encoding="utf-8"))
    cfg, gov, ledger, sub, runner = _build(workdir)
    checks: Dict[str, bool] = {"fixture_has_100_receipts": len(finals) == 100}

    # reserve all 100 first (so they are genuinely in flight together), exactly as the probe planned them
    for i, rec in enumerate(finals):
        order = DrillOrder(
            flashloan_amount_wei=1, gas_estimate_units=rec.get("gas_limit") or 40_000,
            gas_price_wei=int(rec["max_fee_per_gas"]), gas_cost_usd=0.0035, est_net_profit_usd=0.0,
        )
        decision = gov.evaluate(order, f"probe-{i}", eoa_balance_wei=DRILL_EOA_BALANCE_WEI)
        if not decision.allowed:
            checks[f"probe_{i}_allowed"] = False
            break
        ledger.register_order(
            f"probe-{i}", gas_wei_estimate=order.gas_estimate_units * order.gas_price_wei,
            worst_loss_usd=order.gas_cost_usd,
        )
        ledger.bind_tx(f"probe-{i}", rec["tx_hash"], int(rec["nonce"]))
    checks["all_reserved"] = len(gov.state.pending_orders) == 100
    reserved_total = gov.state.daily_gas_wei_reserved

    receipt_total = 0
    for rec in finals:
        res = ledger.settle_from_receipt(rec, eth_usd=DRILL_ETH_USD)
        receipt_total += int(rec["gas_used"]) * int(rec["effective_gas_price"])
        if res.outcome != OUTCOME_SETTLED or res.result != "success":
            checks["every_receipt_settled_success"] = False
            break
    else:
        checks["every_receipt_settled_success"] = True

    checks["reserved_covers_actual"] = reserved_total >= receipt_total
    checks["daily_gas_equals_receipt_total"] = gov.state.daily_gas_wei_used == receipt_total
    checks["receipt_total_equals_summary_spend"] = receipt_total == int(summary["spend_actual_wei"])
    checks["summary_spend_equals_balance_diff"] = (
        int(summary["spend_actual_wei"]) == int(summary["balance_start_wei"]) - int(summary["balance_end_wei"])
        == int(summary["spend_balance_diff_wei"])
    )
    checks["reservations_released"] = gov.state.daily_gas_wei_reserved == 0 and gov.state.pending_orders == {}
    checks["streak_zero_after_100_successes"] = gov.state.consecutive_failures == 0
    checks["per_receipt_actual_cost_matches"] = all(
        int(r["gas_used"]) * int(r["effective_gas_price"]) == int(r["actual_cost_wei"]) for r in finals
    )
    # re-delivering every receipt must not move the books
    used_before = gov.state.daily_gas_wei_used
    late = [ledger.settle_from_receipt(r, eth_usd=DRILL_ETH_USD).outcome for r in finals]
    checks["redelivery_is_all_late_and_inert"] = (
        all(o == OUTCOME_LATE_IGNORED for o in late) and gov.state.daily_gas_wei_used == used_before
    )
    return DrillResult(
        "probe_receipts", all(checks.values()), checks,
        {
            "daily_gas_wei_used": gov.state.daily_gas_wei_used, "receipt_total_wei": receipt_total,
            "summary_spend_actual_wei": int(summary["spend_actual_wei"]),
            "balance_diff_wei": int(summary["balance_start_wei"]) - int(summary["balance_end_wei"]),
            "daily_loss_usd": gov.state.daily_loss_usd,
        },
    )


DRILLS: Dict[str, Callable[[Path], DrillResult]] = {
    "kill_file": drill_kill_file,
    "consecutive_failures": drill_consecutive_failures,
    "crash_restart": drill_crash_restart,
    "state_corrupt": drill_state_corrupt,
    "probe_receipts": drill_probe_receipts,
}


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--workdir", type=Path, default=None, help="scratch directory (default: a fresh temp dir)")
    p.add_argument("--child-crash", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.child_crash:
        _child_crash(args.workdir)
        return 0
    base = args.workdir or Path(tempfile.mkdtemp(prefix="live_drills_"))
    results = []
    for name, fn in DRILLS.items():
        sub_dir = base / name
        sub_dir.mkdir(parents=True, exist_ok=True)
        results.append(fn(sub_dir))
    print(json.dumps([r.__dict__ for r in results], indent=2, sort_keys=True, default=str))
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
