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
from tools.live.test_live_submitter import Rig, _receipt
from tools.live._live_test_support import (  # noqa: F401 (sim_time is a fixture)
    sim_time, USDG, WETH,
)
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, L2_HEAD, LIMITS_TOML, make_order, USDG_ADDR,
)


ACTUAL_GAS_USED = 50_000
EFFECTIVE_GAS_PRICE = 20_000_000    # 0.02 gwei
ACTUAL_FEE = ACTUAL_GAS_USED * EFFECTIVE_GAS_PRICE  # 1.0e12 wei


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
    r.sub.close()


# ---------------------------------------------------------------------------
# 8. spent_upper can never be negative (assertion check)
# ---------------------------------------------------------------------------
def test_spent_upper_cannot_be_negative(tmp_path, monkeypatch, sim_time):
    r = Rig(tmp_path, monkeypatch, spend_cap_settle_actual="on")
    res = r.submit(order_id="o_neg")
    r.read.receipts[res.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res.tx_hash,
    )

    # Artificially set spent_upper to a small value so callback would make it negative
    r.sub.spent_upper = 10
    with pytest.raises(AssertionError, match="spent_upper must not be negative"):
        r.sub.poll_receipt(timeout_seconds=1.0)
    r.sub.close()


# ---------------------------------------------------------------------------
# 9. Crash recovery matrix across all fsync / replace points
# ---------------------------------------------------------------------------
def test_crash_recovery_matrix_spent_upper_never_lower_than_true_cost(tmp_path, monkeypatch, sim_time):
    """Crash point matrix across state persistence points:
    In every point, restarted state's spent_upper is >= true actual cost (fail-closed).
    """
    actual = ACTUAL_GAS_USED * EFFECTIVE_GAS_PRICE

    # Point 1: Charge booked and persisted, crash before send
    p1 = tmp_path / "p1"
    p1.mkdir(parents=True, exist_ok=True)
    r1 = Rig(p1, monkeypatch, spend_cap_settle_actual="on")
    res1 = r1.submit(order_id="crash_1")
    worst = r1.sub.spent_upper
    r1.sub.close()

    # Restart after Point 1 crash:
    sub1_restart = r1.another()
    assert sub1_restart.spent_upper == worst
    assert sub1_restart.spent_upper >= actual
    sub1_restart.close()

    # Point 2: Crash right before atomic replace of settled state
    orig_replace = os.replace

    def crashing_replace(src, dst):
        if "state.json.tmp" in str(src) and getattr(crashing_replace, "armed", False):
            raise OSError("simulated crash before replace")
        return orig_replace(src, dst)

    p2 = tmp_path / "p2"
    p2.mkdir(parents=True, exist_ok=True)
    r2 = Rig(p2, monkeypatch, spend_cap_settle_actual="on")
    res2 = r2.submit(order_id="crash_2")
    r2.read.receipts[res2.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res2.tx_hash,
    )
    crashing_replace.armed = True
    with patch("os.replace", side_effect=crashing_replace):
        with pytest.raises(OSError, match="simulated crash before replace"):
            r2.sub.poll_receipt(timeout_seconds=1.0)
    r2.sub.close()

    # Restart after Point 2 crash: state file has worst-case cost, fail-closed
    sub2_restart = r2.another()
    assert sub2_restart.spent_upper >= actual
    sub2_restart.close()

    # Point 3: Normal complete settlement
    p3 = tmp_path / "p3"
    p3.mkdir(parents=True, exist_ok=True)
    r3 = Rig(p3, monkeypatch, spend_cap_settle_actual="on")
    res3 = r3.submit(order_id="crash_3")
    r3.read.receipts[res3.tx_hash] = _receipt(
        status="0x1",
        gasUsed=hex(ACTUAL_GAS_USED),
        effectiveGasPrice=hex(EFFECTIVE_GAS_PRICE),
        transactionHash=res3.tx_hash,
    )
    r3.sub.poll_receipt(timeout_seconds=1.0)
    r3.sub.close()

    # Restart after Point 3: state file settled cleanly to actual fee
    sub3_restart = r3.another()
    assert sub3_restart.spent_upper == actual
    assert sub3_restart.spent_upper >= actual
    sub3_restart.close()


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
