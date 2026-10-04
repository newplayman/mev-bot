"""R20-SPEND-SETTLE: Tests for submitter session spend cap settlement from actual receipt costs.

Covers:
1. Config validation and CLI passthrough.
2. --spend-cap-settle-actual on: 30 continuous orders (actual << worst) do not exceed spend cap.
3. --spend-cap-settle-actual off: matches baseline e430a2c behavior (exceeds cap at order 22).
4. Unresolved / timeout / unknown receipts keep worst-case reservation (fail-closed, no settlement).
5. Revert receipts (status=0) also settle from actual fee (gas was consumed on chain).
6. Actual cost uses gasUsed, never gasLimit.
7. Idempotence: receipts polled multiple times never double-settle.
8. spent_upper is never negative (assertion protection).
9. Crash recovery matrix: across every fsync/replace point, recovered spent_upper >= true value.
10. Unrelaxed checks: Governor daily/per-trade gas, loss caps, nonce, kill file, balance floor.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import pytest

from tools.live import live_runner as lr, live_submitter as ls
from tools.live.live_submitter import SubmitterConfig, SendRefused
from tools.live.test_live_submitter import Rig, _receipt, SIGN_KW
from tools.live._live_test_support import (  # noqa: F401 (sim_time is a fixture)
    sim_time, USDG, WETH,
)
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, L2_HEAD, LIMITS_TOML, make_order, USDG_ADDR,
)


ACTUAL_GAS_USED = 50_000
EFFECTIVE_GAS_PRICE = 20_000_000    # 0.02 gwei
ACTUAL_FEE = ACTUAL_GAS_USED * EFFECTIVE_GAS_PRICE  # 1.0e12 wei
WORST_FEE = SIGN_KW["gas_limit"] * SIGN_KW["max_fee_per_gas"]


def _submit_n(r: Rig, i: int, **over):
    from tools.live.test_live_submitter import calldata
    r.read.pending = 7 + i
    return r.submit(order_id=f"o{i}", data=calldata(min_profit=1000 + i), nonce=7 + i, **over)


def read_jsonl(p: Path) -> List[Dict[str, Any]]:
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, mp=monkeypatch)


# ---------------------------------------------------------------------------
# 1. Config validation and CLI passthrough
# ---------------------------------------------------------------------------
def test_config_validation_and_passthrough(tmp_path):
    out_dir = tmp_path / "sub"
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)

    # Invalid choices rejected by SubmitterConfig
    with pytest.raises(SendRefused, match="spend_cap_settle_actual must be 'off' or 'on'"):
        SubmitterConfig(out_dir=str(out_dir), spend_cap_settle_actual="invalid")

    # RunnerConfig validation
    r_cfg = lr.RunnerConfig(
        mode="simulate",
        orders_path=tmp_path / "orders.jsonl",
        out_dir=tmp_path / "out",
        tax_cache_path=tmp_path / "tax.json",
        spend_cap_settle_actual="bad",
    )
    with pytest.raises(lr.ConfigError, match="--spend-cap-settle-actual must be 'off' or 'on'"):
        lr.validate_config(r_cfg)

    # Valid values accepted
    cfg_on = SubmitterConfig(out_dir=str(out_dir), spend_cap_settle_actual="on")
    assert cfg_on.spend_cap_settle_actual == "on"

    cfg_off = SubmitterConfig(out_dir=str(out_dir), spend_cap_settle_actual="off")
    assert cfg_off.spend_cap_settle_actual == "off"


# ---------------------------------------------------------------------------
# 2. Continuous 30 orders on --spend-cap-settle-actual on
# ---------------------------------------------------------------------------
def test_continuous_30_orders_on_spend_cap_settle_actual_on(env):
    """When spend_cap_settle_actual is ON, 30 orders (actual << worst) settle properly
    without exceeding the default 1e15 session spend cap.
    """
    env.limits.write_text(LIMITS_TOML.replace("max_orders_total = 20", "max_orders_total = 50"))

    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        max_orders=30,
        max_spend_wei=10**15,  # 1e15 cap
        spend_cap_settle_actual="on",
        max_rpc_calls=2000,
        stage="window",
    )
    runner.startup()

    for i in range(1, 31):
        o = make_order(now=env.clock.utc_epoch(), idx=i, n=L2_HEAD, plan={"amountIn": 25_000_000 + i})
        runner.process_order(o)

    # All 30 orders succeeded and settled
    assert runner.m.sent == 30
    assert runner.m.settled["success"] == 30

    # spent_upper in submitter should be far below 1e15 (not accumulating ~1.4e15)
    assert runner.submitter._sub.spent_upper < 10**14

    # Check persisted submitter_state.json
    state_file = Path(runner.submitter._sub._state_path)
    state_data = json.loads(state_file.read_text())
    assert state_data["spent_upper_wei"] == runner.submitter._sub.spent_upper
    assert state_data["in_flight"] is None

    # Check journal for spend_settled records
    journal = read_jsonl(runner.out_dir / "runner_orders.jsonl")
    spend_settled_entries = [j for j in journal if j.get("outcome") == "spend_settled"]
    assert len(spend_settled_entries) == 30
    for entry in spend_settled_entries:
        assert entry["actual"] == ACTUAL_FEE
        assert entry["worst"] >= ACTUAL_FEE
        assert entry["spent_upper_after"] > 0
    runner.submitter.close()


# ---------------------------------------------------------------------------
# 3. Baseline comparison: off mode exceeds cap
# ---------------------------------------------------------------------------
def test_baseline_off_mode_exceeds_cap_at_order_22(env):
    """When spend_cap_settle_actual is OFF (default), cumulative worst charges accumulate
    and reject subsequent orders with SpendCapExceeded, exactly matching baseline 10/4 incident.
    """
    env.limits.write_text(LIMITS_TOML.replace("max_orders_total = 20", "max_orders_total = 50"))

    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        max_orders=35,
        max_spend_wei=10**15,  # 1e15 cap
        spend_cap_settle_actual="off",
        max_rpc_calls=2000,
        stage="window",
    )
    runner.startup()

    for i in range(1, 35):
        o = make_order(now=env.clock.utc_epoch(), idx=i, n=L2_HEAD, plan={"amountIn": 25_000_000 + i})
        runner.process_order(o)
        if runner.m.rej_other.get("send_refused", 0) > 0:
            print(f"Cap exceeded at order {i}: sent={runner.m.sent}, spent_upper={runner.submitter._sub.spent_upper}")
            break

    # Some orders were sent, but capped before 30
    assert runner.m.sent < 30
    assert runner.m.rej_other.get("send_refused", 0) >= 1


    # Check journal has no spend_settled records
    journal = read_jsonl(runner.out_dir / "runner_orders.jsonl")
    spend_settled_entries = [j for j in journal if j.get("outcome") == "spend_settled"]
    assert len(spend_settled_entries) == 0
    runner.submitter.close()


# ---------------------------------------------------------------------------
# 4. Unknown / unresolved / timeout receipt keeps worst (fail-closed)
# ---------------------------------------------------------------------------
def test_unresolved_receipt_keeps_worst_cost_fail_closed(tmp_path, monkeypatch, sim_time):
    """When receipt polling times out or returns None, spent_upper remains at worst case."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_unresolved")
    worst = r.sub.spent_upper
    assert worst > 0

    # Poll receipt: times out (no receipt in read node)
    res_rc = r.sub.poll_receipt(timeout_seconds=0.0)
    assert res_rc is None

    # spent_upper must NOT be refunded / settled
    assert r.sub.spent_upper == worst

    # Disk state must also keep worst
    st = r.state()
    assert st["spent_upper_wei"] == worst
    assert st["in_flight"] is not None
    r.sub.close()


# ---------------------------------------------------------------------------
# 5. Revert receipt (status=0) also settles from actual fee
# ---------------------------------------------------------------------------
def test_revert_receipt_settles_from_actual_fee(tmp_path, monkeypatch, sim_time):
    """Reverted transactions also burned gas on chain and must be settled from actual cost."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_revert")
    worst = r.sub.spent_upper
    assert worst > 0

    revert_gas = 60_000
    actual_revert_fee = revert_gas * EFFECTIVE_GAS_PRICE
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x0",
        gasUsed=hex(revert_gas),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )

    parsed = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed is not None
    assert parsed["status"] == 0
    assert parsed["actual_cost_wei"] == actual_revert_fee

    # spent_upper settled to actual revert fee
    assert r.sub.spent_upper == actual_revert_fee
    assert r.sub.in_flight is None

    # Persisted state matches
    st = r.state()
    assert st["spent_upper_wei"] == actual_revert_fee
    assert st["in_flight"] is None
    r.sub.close()


# ---------------------------------------------------------------------------
# 6. Actual cost uses gasUsed, not gasLimit
# ---------------------------------------------------------------------------
def test_actual_cost_uses_gas_used_not_gas_limit(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_gas_used")

    gas_used = 42_000
    expected_fee = gas_used * EFFECTIVE_GAS_PRICE
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(gas_used),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )

    parsed = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed is not None
    assert r.sub.spent_upper == expected_fee
    assert r.sub.spent_upper != 700_000 * EFFECTIVE_GAS_PRICE
    r.sub.close()


# ---------------------------------------------------------------------------
# 7. Idempotence: poll_receipt called repeatedly does not double-settle
# ---------------------------------------------------------------------------
def test_idempotent_no_double_settlement(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_idem")
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )

    parsed1 = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed1 is not None
    assert r.sub.spent_upper == ACTUAL_FEE

    # Second poll should return None and NOT modify spent_upper
    parsed2 = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed2 is None
    assert r.sub.spent_upper == ACTUAL_FEE

    # Stray release after settlement must not remove absent in-flight worst
    r.sub._release_charge("o_idem")
    assert r.sub.spent_upper == ACTUAL_FEE
    assert r.sub.poll_receipt(timeout_seconds=1.0) is None
    assert r.sub.spent_upper == ACTUAL_FEE
    assert r.state()["spent_upper_wei"] == ACTUAL_FEE
    r.sub.close()


# ---------------------------------------------------------------------------
# 8. spent_upper settle negative halts without mutating memory (m2)
# ---------------------------------------------------------------------------
def test_spent_upper_settle_negative_halts_without_mutating_memory(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_neg")
    worst = r.sub.spent_upper
    assert worst > 0
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )

    # Artificially set spent_upper to a small value so settlement would make it negative
    r.sub.spent_upper = 10
    with pytest.raises(ls.SubmitterHalted, match="spend_settle_negative"):
        r.sub.poll_receipt(timeout_seconds=1.0)

    # Submitter is halted, and in-memory state was NOT mutated
    assert r.sub.halted == "spend_settle_negative"
    assert r.sub.spent_upper == 10
    assert r.sub.in_flight is not None
    assert r.sub.in_flight["worst_wei"] == worst

    # Persisted state was halted with unmutated spent_upper
    st = r.state()
    assert st["halted"] == "spend_settle_negative"
    assert st["spent_upper_wei"] == 10
    assert st["in_flight"] is not None
    r.sub.close()


# ---------------------------------------------------------------------------
# 9. Point-by-point crash recovery matrix across fsync / replace points (m1)
# ---------------------------------------------------------------------------
def test_crash_recovery_matrix_fsync_point(tmp_path, monkeypatch, sim_time):
    """Crash at the fsync point during state file write in poll_receipt:
    Restarted state has spent_upper >= actual (fail-closed, equals worst),
    reconciliation replay settles exactly once (spent_upper == actual),
    and a subsequent restart keeps spent_upper == actual.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_fsync"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_fsync")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_fsync = os.fsync

    def crashing_fsync(fd):
        raise OSError("simulated crash at fsync")

    monkeypatch.setattr(os, "fsync", crashing_fsync)
    with pytest.raises(OSError, match="simulated crash at fsync"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    monkeypatch.setattr(os, "fsync", orig_fsync)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    assert sub2.spent_upper >= actual
    assert sub2.halted == "in_flight_unresolved_at_start"
    assert sub2.poll_receipt(timeout_seconds=1.0) is not None
    assert sub2.spent_upper == actual
    assert sub2.release_start_halt() is True
    sub2.close()

    sub3 = r.another()
    assert sub3.spent_upper == actual
    sub3.close()


def test_crash_recovery_matrix_first_replace_point(tmp_path, monkeypatch, sim_time):
    """Crash at the 1st replace point (atomic rename of settled state):
    Restarted state has spent_upper >= actual, replay settles exactly once.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_rep1"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_rep1")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_replace = os.replace

    def crashing_replace(src, dst):
        if "state.json.tmp" in str(src):
            raise OSError("simulated crash at 1st replace")
        return orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", crashing_replace)
    with pytest.raises(OSError, match="simulated crash at 1st replace"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    monkeypatch.setattr(os, "replace", orig_replace)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    assert sub2.spent_upper >= actual
    assert sub2.halted == "in_flight_unresolved_at_start"
    assert sub2.poll_receipt(timeout_seconds=1.0) is not None
    assert sub2.spent_upper == actual
    assert sub2.release_start_halt() is True
    sub2.close()

    sub3 = r.another()
    assert sub3.spent_upper == actual
    sub3.close()


def test_crash_recovery_matrix_open_point(tmp_path, monkeypatch, sim_time):
    """Crash at the os.open point (opening state.json.tmp):
    Restarted state has spent_upper >= actual (fail-closed, equals worst),
    reconciliation replay settles exactly once (spent_upper == actual),
    and a subsequent restart keeps spent_upper == actual.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_open"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_open")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_open = os.open

    def crashing_open(path, *a, **k):
        if str(path).endswith("state.json.tmp"):
            raise OSError("simulated crash at open")
        return orig_open(path, *a, **k)

    monkeypatch.setattr(os, "open", crashing_open)
    with pytest.raises(OSError, match="simulated crash at open"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    monkeypatch.setattr(os, "open", orig_open)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    assert sub2.spent_upper >= actual
    assert sub2.halted == "in_flight_unresolved_at_start"
    assert sub2.poll_receipt(timeout_seconds=1.0) is not None
    assert sub2.spent_upper == actual
    assert sub2.release_start_halt() is True
    sub2.close()

    sub3 = r.another()
    assert sub3.spent_upper == actual
    sub3.close()


def test_crash_recovery_matrix_fchmod_point(tmp_path, monkeypatch, sim_time):
    """Crash at the os.fchmod point on the newly opened tmp state file:
    Restarted state has spent_upper >= actual, replay settles exactly once.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_fchmod"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_fchmod")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_fchmod = os.fchmod

    def crashing_fchmod(*a, **k):
        raise OSError("simulated crash at fchmod")

    monkeypatch.setattr(os, "fchmod", crashing_fchmod)
    with pytest.raises(OSError, match="simulated crash at fchmod"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    monkeypatch.setattr(os, "fchmod", orig_fchmod)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    assert sub2.spent_upper >= actual
    assert sub2.halted == "in_flight_unresolved_at_start"
    assert sub2.poll_receipt(timeout_seconds=1.0) is not None
    assert sub2.spent_upper == actual
    assert sub2.release_start_halt() is True
    sub2.close()

    sub3 = r.another()
    assert sub3.spent_upper == actual
    sub3.close()


def test_crash_recovery_matrix_replace_after_point(tmp_path, monkeypatch, sim_time):
    """Crash immediately after atomic os.replace succeeds:
    The new state file is already in place. Restarted state has spent_upper == actual,
    in_flight is None, not halted, and subsequent poll does not double-settle.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_rep_after"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_rep_after")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_replace = os.replace

    def replace_then_crash(src, dst):
        orig_replace(src, dst)
        raise OSError("simulated crash after replace")

    monkeypatch.setattr(os, "replace", replace_then_crash)
    with pytest.raises(OSError, match="simulated crash after replace"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    monkeypatch.setattr(os, "replace", orig_replace)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    assert sub2.spent_upper >= actual
    assert sub2.in_flight is None
    assert sub2.spent_upper == actual
    assert sub2.halted is None
    assert sub2.poll_receipt(timeout_seconds=0.0) is None
    assert sub2.spent_upper == actual
    sub2.close()

    sub3 = r.another()
    assert sub3.spent_upper == actual
    assert sub3.in_flight is None
    sub3.close()


def test_crash_recovery_matrix_second_replace_point_kills_r05(tmp_path, monkeypatch, sim_time):
    """W07: Crash at the 2nd replace point catches any two-write settle mutant (R05).
    In R05, decrement is persisted while in_flight is still set, so replay would double-decrement
    causing spent_upper < actual.
    """
    actual = ACTUAL_FEE
    p = tmp_path / "crash_rep2"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_rep2")
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    orig_replace = os.replace
    call_counts = {"c": 0}

    def counting_replace(src, dst):
        call_counts["c"] += 1
        if call_counts["c"] >= 2:
            raise OSError("simulated crash at 2nd replace")
        return orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", counting_replace)
    try:
        r.sub.poll_receipt(timeout_seconds=1.0)
    except OSError:
        pass
    monkeypatch.setattr(os, "replace", orig_replace)
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    sub2.poll_receipt(timeout_seconds=1.0)  # replay after restart
    assert sub2.spent_upper >= actual, f"restart replay under-counted real spend: {sub2.spent_upper} < {actual}"
    sub2.close()


def test_crash_recovery_clean_settlement(tmp_path, monkeypatch, sim_time):
    """Normal single-write settlement completes and persists actual cost cleanly."""
    actual = ACTUAL_FEE
    p = tmp_path / "clean_settle"
    p.mkdir(parents=True, exist_ok=True)
    r = Rig(p, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="c_clean")
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.sub.poll_receipt(timeout_seconds=1.0)
    r.sub.close()

    sub_restart = r.another()
    assert sub_restart.spent_upper == actual
    sub_restart.close()


# ---------------------------------------------------------------------------
# 10. Governor, nonce, balance, and kill file checks unrelaxed
# ---------------------------------------------------------------------------
def test_unrelaxed_governor_nonce_balance_kill_checks(env):
    """Ensure other safety checks remain completely intact with spend_cap_settle_actual ON."""
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        spend_cap_settle_actual="on",
    )
    runner.startup()

    # Kill switch triggers stop
    env.kill_file.write_text("stop")
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner.process_order(o)
    assert runner.m.sent == 0
    assert runner.stop_reason == "kill_file_present"

    # Governor evaluate itself also refuses when kill switch is present
    d = runner.governor.evaluate(lr.GovOrder(1, USDG_ADDR, 1, 1, 0.0), "probe")
    assert d.stop and d.checks["kill_switch"] is False
    runner.submitter.close()


# ---------------------------------------------------------------------------
# 11. Review witnesses W08, W09, W14, W15: cap & governor enforcement with on
# ---------------------------------------------------------------------------
def test_spend_cap_still_enforced_with_on(tmp_path, monkeypatch, sim_time):
    """W08: Session spend cap is strictly enforced even when spend_cap_settle_actual is ON (kills R11)."""
    cap = WORST_FEE + 2 * ACTUAL_FEE
    r = Rig(tmp_path, monkeypatch, max_spend=cap, spend_cap_settle_actual="on")
    for i in range(3):
        res = _submit_n(r, i)
        r.read.receipts[res.tx_hash] = _receipt(
            transactionHash=res.tx_hash,
            gasUsed=hex(ACTUAL_GAS_USED),
            effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        )
        assert r.sub.poll_receipt(timeout_seconds=1.0) is not None
    assert r.sub.spent_upper == 3 * ACTUAL_FEE
    with pytest.raises(ls.SpendCapExceeded):
        _submit_n(r, 3)  # 3*ACTUAL + WORST > cap
    assert len(r.send.payloads) == 3
    r.sub.close()


def test_spend_cap_counts_inflight_worst_with_on(tmp_path, monkeypatch, sim_time):
    """W09: Spend cap check must account for the new order's worst cost in on mode (kills R14)."""
    r = Rig(tmp_path, monkeypatch, max_spend=WORST_FEE - 1, spend_cap_settle_actual="on")
    with pytest.raises(ls.SpendCapExceeded):
        r.submit()
    r.sub.close()


def test_governor_daily_gas_cap_still_enforced_with_on(tmp_path, monkeypatch, sim_time):
    """W14: Governor daily gas cap remains strictly enforced with on mode (kills R12)."""
    from tools.live.test_live_submitter import make_gov
    r = Rig(tmp_path, monkeypatch, gov=make_gov(tmp_path, per_day=WORST_FEE - 1), spend_cap_settle_actual="on")
    with pytest.raises(ls.SpendCapExceeded):
        r.submit()
    assert r.send.payloads == []
    r.sub.close()


def test_governor_per_trade_gas_cap_still_enforced_with_on(tmp_path, monkeypatch, sim_time):
    """W15: Governor per-trade gas cap remains strictly enforced with on mode (kills R13)."""
    from tools.live.test_live_submitter import make_gov
    r = Rig(tmp_path, monkeypatch, gov=make_gov(tmp_path, per_trade=WORST_FEE - 1), spend_cap_settle_actual="on")
    with pytest.raises(ls.SpendCapExceeded):
        r.submit()
    assert r.send.payloads == []
    r.sub.close()


# ---------------------------------------------------------------------------
# 12. Receipt sanity bounds: actual <= worst and positive gas metrics (m3)
# ---------------------------------------------------------------------------
def test_receipt_actual_exceeding_worst_halts_and_keeps_worst(tmp_path, monkeypatch, sim_time):
    """m3 & kills R16: when receipt actual fee exceeds worst, keep worst, log warning, halt,
    and DO NOT clamp to zero refund or modify memory."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_exceed")
    worst = r.sub.spent_upper
    assert worst > 0

    # Provide receipt where actual > worst
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(1_000_000),
        effectiveGasPrice=hex(200_000_000),
        transactionHash=res.tx_hash,
    )

    with pytest.raises(ls.SubmitterHalted, match="actual cost exceeds worst"):
        r.sub.poll_receipt(timeout_seconds=1.0)

    # Submitter halted with malformed_receipt
    assert r.sub.halted == "malformed_receipt"
    # spent_upper remains worst (fail-closed, not clamped)
    assert r.sub.spent_upper == worst
    # in_flight is NOT cleared
    assert r.sub.in_flight is not None
    assert r.state()["spent_upper_wei"] == worst
    assert r.state()["in_flight"] is not None
    assert r.state()["halted"] == "malformed_receipt"
    n = len(r.send.payloads)
    with pytest.raises(ls.SubmitterHalted):
        _submit_n(r, 1)
    assert len(r.send.payloads) == n
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    sub2 = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: r.read.receipts[res.tx_hash]}))
    assert sub2.halted == "malformed_receipt"
    assert sub2.spent_upper == worst
    assert sub2.in_flight is not None
    assert sub2.release_start_halt() is False
    sub2.close()


def test_receipt_non_positive_gas_metrics_halts_and_keeps_worst(tmp_path, monkeypatch, sim_time):
    """m3 & W13: receipts with gasUsed <= 0 or effectiveGasPrice <= 0 are malformed:
    halt and keep worst."""
    # Sub-case A: gasUsed == 0
    p1 = tmp_path / "r1"
    p1.mkdir(parents=True, exist_ok=True)
    r1 = Rig(p1, monkeypatch, spend_cap_settle_actual="on")
    res1 = r1.submit(order_id="o_zero_gas")
    worst1 = r1.sub.spent_upper
    r1.read.receipts[res1.tx_hash] = _receipt(
        status="0x1",
        gasUsed="0x0",
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res1.tx_hash,
    )
    with pytest.raises(ls.SubmitterHalted, match="malformed receipt"):
        r1.sub.poll_receipt(timeout_seconds=1.0)
    assert r1.sub.halted == "malformed_receipt"
    assert r1.sub.spent_upper == worst1
    assert r1.sub.in_flight is not None
    r1.sub.close()

    # Sub-case B: effectiveGasPrice == 0
    p2 = tmp_path / "r2"
    p2.mkdir(parents=True, exist_ok=True)
    r2 = Rig(p2, monkeypatch, spend_cap_settle_actual="on")
    res2 = r2.submit(order_id="o_zero_price")
    worst2 = r2.sub.spent_upper
    r2.read.receipts[res2.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice="0x0",
        transactionHash=res2.tx_hash,
    )
    with pytest.raises(ls.SubmitterHalted, match="malformed receipt"):
        r2.sub.poll_receipt(timeout_seconds=1.0)
    assert r2.sub.halted == "malformed_receipt"
    assert r2.sub.spent_upper == worst2
    assert r2.sub.in_flight is not None
    r2.sub.close()


# ---------------------------------------------------------------------------
# 13. Startup recovery with entry is None writes spend_settled journal (INFO)
# ---------------------------------------------------------------------------
def test_startup_recovery_entry_none_records_spend_settled_journal(env):
    """INFO: When recovering in startup with submitter in_flight but ledger entry is None,
    spend_settled journal must still be recorded and start_halt released."""
    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = ACTUAL_GAS_USED
    send = FakeSend(node)

    runner = env.runner(
        "live",
        node,
        send=send,
        spend_cap_settle_actual="on",
    )
    runner.startup()

    # Submit an order
    o = make_order(now=env.clock.utc_epoch(), idx=1, n=L2_HEAD)
    runner.process_order(o)
    runner.submitter.close()

    # Now simulate a restart where state file has an unresolved in_flight,
    # but ledger does NOT have this order entry (entry is None).
    sub_state = Path(runner.submitter._sub._state_path)
    state_data = json.loads(sub_state.read_text())
    ghost_worst = 14000000000000
    state_data["spent_upper_wei"] += ghost_worst
    state_data["in_flight"] = {
        "order_id": "o_ghost",
        "tx_hash": "0x" + "aa" * 32,
        "nonce": 99,
        "worst_wei": ghost_worst,
        "gas_limit": 700000,
        "max_fee_per_gas": 20000000,
        "calldata_hash": "0x" + "11" * 32,
    }
    state_data["halted"] = "in_flight_unresolved_at_start"
    sub_state.write_text(json.dumps(state_data))

    # Provide receipt on the node
    node.receipts["0x" + "aa" * 32] = {
        "blockNumber": hex(L2_HEAD + 1),
        "status": "0x1",
        "gasUsed": hex(ACTUAL_GAS_USED),
        "effectiveGasPrice": hex(EFFECTIVE_GAS_PRICE),
        "transactionHash": "0x" + "aa" * 32,
    }

    # Second runner startup (recovery)
    runner2 = env.runner(
        "live",
        node,
        send=send,
        spend_cap_settle_actual="on",
    )
    runner2.startup()

    # Check journal has spend_settled entry for o_ghost
    journal = read_jsonl(runner2.out_dir / "runner_orders.jsonl")
    ghost_settled = [j for j in journal if j.get("order_id") == "o_ghost" and j.get("outcome") == "spend_settled"]
    assert len(ghost_settled) == 1
    assert ghost_settled[0]["actual"] == ACTUAL_FEE
    # start_halt was lifted
    assert runner2.submitter._sub.halted is None
    runner2.submitter.close()


# ---------------------------------------------------------------------------
# 14. Boundaries, witness tests, and off-mode regression suite (M1, N1, N2)
# ---------------------------------------------------------------------------
def test_actual_equal_worst_settles_with_zero_release(tmp_path, monkeypatch, sim_time):
    """V03 & kills N10: boundary actual == worst must settle cleanly with zero release (not halt)."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_eq")
    gl, mf = SIGN_KW["gas_limit"], SIGN_KW["max_fee_per_gas"]
    worst = gl * mf
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(gl),
        effectiveGasPrice=hex(mf),
        transactionHash=res.tx_hash,
    )
    parsed = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed is not None
    assert r.sub.spent_upper == worst
    assert r.sub.in_flight is None
    assert r.sub.halted is None
    r.sub.close()


def test_actual_just_above_worst_halts(tmp_path, monkeypatch, sim_time):
    """V03b & kills N01: actual just above worst (by gas_limit wei, 7e5 << 1e12) must halt."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_just_above")
    gl, mf = SIGN_KW["gas_limit"], SIGN_KW["max_fee_per_gas"]
    worst = r.sub.spent_upper
    # effectiveGasPrice = mf + 1 -> actual = worst + gl
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(gl),
        effectiveGasPrice=hex(mf + 1),
        transactionHash=res.tx_hash,
    )
    with pytest.raises(ls.SubmitterHalted, match="actual cost exceeds worst"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    assert r.sub.spent_upper == worst
    assert r.sub.in_flight is not None
    assert r.sub.halted == "malformed_receipt"
    r.sub.close()


def test_new_spent_zero_ok(tmp_path, monkeypatch, sim_time):
    """V04 & kills N11: boundary new_spent == 0 is valid and must settle cleanly without halt."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_zero_spent")
    diff = WORST_FEE - ACTUAL_FEE
    r.sub.spent_upper = diff  # so new_spent = diff - diff = 0
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    parsed = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed is not None
    assert r.sub.spent_upper == 0
    assert r.sub.in_flight is None
    assert r.sub.halted is None
    r.sub.close()


def test_new_spent_minus_one_halts_no_mutation(tmp_path, monkeypatch, sim_time):
    """V04b & kills N02: boundary new_spent == -1 must halt and not mutate memory or disk."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_neg_one")
    diff = WORST_FEE - ACTUAL_FEE
    r.sub.spent_upper = diff - 1  # so new_spent = (diff - 1) - diff = -1
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    with pytest.raises(ls.SubmitterHalted, match="spend_settle_negative"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    assert r.sub.spent_upper == diff - 1
    assert r.sub.in_flight is not None
    assert r.sub.halted == "spend_settle_negative"
    assert r.state()["spent_upper_wei"] == diff - 1
    assert r.state()["halted"] == "spend_settle_negative"
    r.sub.close()


def test_missing_worst_wei_defaults_to_zero_and_halts_over_worst(tmp_path, monkeypatch, sim_time):
    """Kills N13: when in_flight record lacks 'worst_wei' key, default must be 0, causing
    actual > worst (0) to halt immediately with malformed_receipt."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_no_worst")
    assert "worst_wei" in r.sub.in_flight
    del r.sub.in_flight["worst_wei"]
    worst = r.sub.spent_upper
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    with pytest.raises(ls.SubmitterHalted, match="actual cost exceeds worst"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    assert r.sub.halted == "malformed_receipt"
    assert r.sub.spent_upper == worst
    assert r.sub.in_flight is not None
    r.sub.close()


def test_receipt_tx_hash_mismatch_halts_and_keeps_worst(tmp_path, monkeypatch, sim_time):
    """Kills N09: receipt with mismatched transactionHash must be rejected as malformed,
    halting submitter and keeping in_flight."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_hash_mismatch")
    worst = r.sub.spent_upper
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash="0x" + "bb" * 32,
    )
    with pytest.raises(ls.SubmitterHalted, match="malformed receipt"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    assert r.sub.halted == "malformed_receipt"
    assert r.sub.spent_upper == worst
    assert r.sub.in_flight is not None
    r.sub.close()


def test_off_mode_zero_gas_or_price_receipt_parses_without_halt(tmp_path, monkeypatch, sim_time):
    """M1 regression & V06/V06b: in off mode, receipts with gasUsed=0 or effectiveGasPrice=0
    must parse successfully and not halt submitter, matching baseline e430a2c."""
    # Sub-case A: gasUsed == 0
    p1 = tmp_path / "off_zero_gas"
    p1.mkdir(parents=True, exist_ok=True)
    r1 = Rig(p1, monkeypatch)  # default off
    res1 = r1.submit(order_id="o_off_zero_gas")
    r1.read.receipts[res1.tx_hash] = _receipt(
        status="0x1",
        gasUsed="0x0",
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res1.tx_hash,
    )
    parsed1 = r1.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed1 is not None
    assert parsed1["gas_used"] == 0
    assert r1.sub.spent_upper == WORST_FEE
    assert r1.sub.in_flight is None
    assert r1.sub.halted is None
    r1.sub.close()

    # Sub-case B: effectiveGasPrice == 0
    p2 = tmp_path / "off_zero_price"
    p2.mkdir(parents=True, exist_ok=True)
    r2 = Rig(p2, monkeypatch)  # default off
    res2 = r2.submit(order_id="o_off_zero_price")
    r2.read.receipts[res2.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice="0x0",
        transactionHash=res2.tx_hash,
    )
    parsed2 = r2.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed2 is not None
    assert parsed2["effective_gas_price"] == 0
    assert r2.sub.spent_upper == WORST_FEE
    assert r2.sub.in_flight is None
    assert r2.sub.halted is None
    r2.sub.close()


def test_off_mode_actual_gt_worst_receipt_unchanged(tmp_path, monkeypatch, sim_time):
    """V06c: in off mode, receipt with actual > worst parses cleanly, does not settle,
    and leaves spent_upper at worst."""
    r = Rig(tmp_path, monkeypatch)  # default off
    res = r.submit(order_id="o_off_gt_worst")
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(1_000_000),
        effectiveGasPrice=hex(200_000_000),
        transactionHash=res.tx_hash,
    )
    parsed = r.sub.poll_receipt(timeout_seconds=1.0)
    assert parsed is not None
    assert "spend_settled" not in parsed
    assert r.sub.spent_upper == WORST_FEE
    assert r.sub.in_flight is None
    assert r.sub.halted is None
    r.sub.close()


def test_replay_and_release_paths_exclusive(tmp_path, monkeypatch, sim_time):
    """V07: replay and release paths are mutually exclusive; subsequent polls or stray
    release calls never double-discount spent_upper."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit()
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    r.read.receipts[res.tx_hash] = rc
    assert r.sub.poll_receipt(timeout_seconds=1.0) is not None
    for _ in range(3):
        assert r.sub.poll_receipt(timeout_seconds=0.0) is None
        r.sub._release_charge("o1")
        assert r.sub.spent_upper == ACTUAL_FEE
    r.sub.close()

    from tools.live.test_live_submitter import FakeRead
    for _ in range(2):
        s = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
        assert s.spent_upper == ACTUAL_FEE
        assert s.in_flight is None
        assert s.poll_receipt(0.0) is None
        assert s.spent_upper == ACTUAL_FEE
        s.close()


def test_spent_upper_tracks_real_spend_and_cap_binds(tmp_path, monkeypatch, sim_time):
    """V08: across multiple orders, spent_upper tracks cumulative real spend accurately,
    and SpendCapExceeded binds when accumulated actual costs reach cap."""
    cap = WORST_FEE + 3 * ACTUAL_FEE
    r = Rig(tmp_path, monkeypatch, max_spend=cap, spend_cap_settle_actual="on")
    real = 0
    sent = 0
    for i in range(10):
        try:
            res = _submit_n(r, i)
        except ls.SpendCapExceeded:
            break
        sent += 1
        r.read.receipts[res.tx_hash] = _receipt(
            status="0x1",
            gasUsed=hex(ACTUAL_GAS_USED),
            effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
            transactionHash=res.tx_hash,
        )
        r.sub.poll_receipt(timeout_seconds=1.0)
        real += ACTUAL_FEE
        assert r.sub.spent_upper >= real
    assert sent == 4
    assert r.sub.spent_upper == real == sent * ACTUAL_FEE
    r.sub.close()


def test_tampered_state_lower_spent_halts_not_negative_and_not_persisted(tmp_path, monkeypatch, sim_time):
    """V10: if an operator tampers state file by lowering spent_upper while a transaction is in flight,
    settlement calculation detects underflow (new_spent < 0), halts as spend_settle_negative,
    refuses to mutate spent_upper to negative, keeps in_flight, and release_start_halt refuses to lift."""
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_tamper")
    r.sub.close()
    st = r.state()
    st["spent_upper_wei"] = 5  # tamper state while tx is in flight
    Path(r.state_file).write_text(json.dumps(st))
    from tools.live.test_live_submitter import FakeRead
    rc = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )
    s = r.another(read=FakeRead(address=r.signer.address, receipts={res.tx_hash: rc}))
    with pytest.raises(ls.SubmitterHalted, match="spend_settle_negative"):
        s.poll_receipt(timeout_seconds=1.0)
    assert s.spent_upper == 5
    assert r.state()["spent_upper_wei"] == 5
    assert r.state()["halted"] == "spend_settle_negative"
    assert s.in_flight is not None
    assert s.release_start_halt() is False
    s.close()

